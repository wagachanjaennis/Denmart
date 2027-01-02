"""Find Me Images: admin-only image discovery and safe local downloads.

This workspace never changes catalogue, stock, pricing or orders. Search results are
candidates; the owner can inspect and download one selected image at a time.
"""
from __future__ import annotations

import html
import ipaddress
import io
import json
import re
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from PIL import Image, ImageOps
from flask import Blueprint, current_app, jsonify, render_template, request, send_file
from sqlalchemy import or_

from models import Product
from routes.admin import admin_required

bp = Blueprint("find_images", __name__)

_MAX_PRODUCTS = 100
_MAX_CANDIDATES = 5
_MAX_SOURCE_BYTES = 12 * 1024 * 1024
_MAX_BULK_OUTPUT_BYTES = 100 * 1024 * 1024
_MIN_IMAGE_SIDE = 120


def _safe_filename(name: str, extension: str = ".webp") -> str:
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "", str(name or "product")).strip(" .-")
    stem = re.sub(r"\s+", "-", stem)[:100] or "product"
    extension = extension if extension.startswith(".") else "." + extension
    return stem + extension.lower()


def _public_http_url(url: str) -> bool:
    """Reject non-web URLs and destinations resolving to private/reserved IPs."""
    try:
        parsed = urlparse(str(url or ""))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return False
        if parsed.port and parsed.port not in {80, 443, 8080, 8443}:
            return False
        addresses = socket.getaddrinfo(
            parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
        return bool(addresses) and all(
            not ipaddress.ip_address(item[4][0]).is_private
            and not ipaddress.ip_address(item[4][0]).is_loopback
            and not ipaddress.ip_address(item[4][0]).is_link_local
            and not ipaddress.ip_address(item[4][0]).is_reserved
            and not ipaddress.ip_address(item[4][0]).is_multicast
            for item in addresses
        )
    except Exception:
        return False


def _decode_bing_value(raw: str) -> str:
    try:
        return json.loads('"' + raw + '"')
    except Exception:
        return html.unescape(str(raw or "")).replace("\\/", "/").replace("\\u0026", "&")


def _normal_words(value: str) -> set[str]:
    ignored = {"the", "and", "with", "for", "of", "in", "a", "an", "product", "products", "packaging", "package", "photo", "image", "images", "front", "view"}
    return {
        token for token in re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).split()
        if len(token) > 1 and token not in ignored
    }


def _relevance(query: str, title: str, description: str = "") -> float:
    expected = _normal_words(query)
    found = _normal_words(" ".join((title, description)))
    if not expected or not found:
        return 0.0
    overlap = len(expected & found) / len(expected)
    # Prefer exact pack-size evidence in the result title/description.
    measure = re.search(r"\b\d+(?:\.\d+)?\s?(?:kg|g|mg|ml|cl|l|litre|liter|pcs|pack)\b", query, re.I)
    size_bonus = 0.12 if measure and re.search(re.escape(measure.group(0)).replace(r"\ ", r"\s*"), title + " " + description, re.I) else 0.0
    return min(1.0, overlap + size_bonus)


def _bing_images(query: str, limit: int = _MAX_CANDIDATES) -> list[dict]:
    """Discover image candidates from Bing's public image-search result HTML."""
    search_url = "https://www.bing.com/images/search?q=" + quote_plus(query) + "&form=HDRSC2"
    response = requests.get(
        search_url,
        timeout=(3.0, 9.0),
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; DenmartImageFinder/2.0; +https://denmart.co.ke)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    response.raise_for_status()
    page = response.text
    matches = list(re.finditer(r'"murl":"((?:\\.|[^"\\])+)"', page))
    output = []
    seen = set()
    for index, match in enumerate(matches):
        image_url = _decode_bing_value(match.group(1)).strip()
        if image_url in seen or not _public_http_url(image_url):
            continue
        seen.add(image_url)
        # Bing's result title is normally just before murl; its thumbnail is
        # normally just after it. Read those sides separately so neighbouring
        # result metadata is not accidentally assigned to this image.
        prefix = page[max(0, match.start() - 1800):match.start()]
        end = matches[index + 1].start() if index + 1 < len(matches) else min(len(page), match.end() + 1800)
        suffix = page[match.end():end]
        title_values = re.findall(r'"t":"((?:\\.|[^"\\])*)"', prefix)
        description_values = re.findall(r'"desc":"((?:\\.|[^"\\])*)"', prefix)
        title = _decode_bing_value(title_values[-1]) if title_values else ""
        description = _decode_bing_value(description_values[-1]) if description_values else ""
        thumb_match = re.search(r'"turl":"((?:\\.|[^"\\])*)"', suffix)
        thumbnail = _decode_bing_value(thumb_match.group(1)) if thumb_match else image_url
        if not _public_http_url(thumbnail):
            thumbnail = image_url
        host = urlparse(image_url).hostname or "Image source"
        output.append({
            "image_url": image_url,
            "thumbnail": thumbnail,
            "source": host,
            "title": title[:240],
            "description": description[:300],
            "relevance": round(_relevance(query, title, description), 3),
        })
    output.sort(key=lambda item: item.get("relevance", 0), reverse=True)
    return output[:max(1, min(int(limit or _MAX_CANDIDATES), 10))]


def db_or_name(value: str):
    # Exact name is queried first; partial lookup is only a fallback.
    return or_(Product.name.ilike(value), Product.name.ilike("%" + value[:180] + "%"))


def _search_one(requested: str) -> dict:
    exact = Product.query.filter(Product.name.ilike(requested)).order_by(Product.name.asc()).first()
    match = exact or Product.query.filter(Product.name.ilike("%" + requested[:180] + "%")).order_by(Product.name.asc()).first()
    canonical = str(match.name if match else requested)
    search_term = " ".join(
        str(value).strip() for value in (
            getattr(match, "brand", "") if match else "",
            canonical,
            getattr(match, "pack_size", "") if match else "",
            "product pack front photo",
        ) if str(value or "").strip()
    )
    try:
        choices = _bing_images(search_term, _MAX_CANDIDATES)
        return {
            "requested": requested,
            "product_name": canonical,
            "product_id": match.id if match else None,
            "barcode": match.barcode if match else "",
            "sku": match.sku if match else "",
            "matched": bool(match),
            "matches": choices,
            "search_term": search_term,
            "error": "" if choices else "No image results found for this product name.",
        }
    except Exception as exc:
        current_app.logger.warning("Find Me Images search failed for %s: %s", requested, exc)
        return {
            "requested": requested,
            "product_name": canonical,
            "product_id": match.id if match else None,
            "barcode": match.barcode if match else "",
            "sku": match.sku if match else "",
            "matched": bool(match),
            "matches": [],
            "search_term": search_term,
            "error": "Image search was blocked or unavailable. Retry this product later.",
        }


def _read_public_image(image_url: str) -> bytes:
    """Fetch, validate and normalize an image; never follow an unchecked redirect."""
    target = str(image_url or "").strip()
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; DenmartImageFinder/2.0; +https://denmart.co.ke)",
        "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8",
    }
    response = None
    try:
        for _ in range(4):
            if not _public_http_url(target):
                raise ValueError("Image source address is not allowed.")
            response = requests.get(target, timeout=(3.0, 8.0), stream=True, allow_redirects=False, headers=headers)
            if response.is_redirect:
                location = response.headers.get("Location", "")
                response.close()
                response = None
                if not location:
                    raise ValueError("Image source returned an incomplete redirect.")
                target = urljoin(target, location)
                continue
            response.raise_for_status()
            content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
            if not content_type.startswith("image/"):
                raise ValueError("The selected source did not return an image.")
            declared = int(response.headers.get("Content-Length") or 0)
            if declared > _MAX_SOURCE_BYTES:
                raise ValueError("Image is larger than 12 MB.")
            raw = bytearray()
            for chunk in response.iter_content(64 * 1024):
                if chunk:
                    raw.extend(chunk)
                    if len(raw) > _MAX_SOURCE_BYTES:
                        raise ValueError("Image is larger than 12 MB.")
            if not raw:
                raise ValueError("The image source returned an empty file.")
            # Verify image bytes, then produce a consistently named, compact WEBP.
            with Image.open(io.BytesIO(raw)) as check:
                check.verify()
            with Image.open(io.BytesIO(raw)) as source:
                source = ImageOps.exif_transpose(source)
                if getattr(source, "is_animated", False):
                    source.seek(0)
                if source.width < _MIN_IMAGE_SIDE or source.height < _MIN_IMAGE_SIDE:
                    raise ValueError("Image is too small for a product photograph (minimum 120 × 120 px).")
                source = source.convert("RGBA" if "A" in source.getbands() else "RGB")
                source.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
                canvas = Image.new("RGB", (1000, 1000), "white")
                x, y = (1000 - source.width) // 2, (1000 - source.height) // 2
                if source.mode == "RGBA":
                    canvas.paste(source, (x, y), source)
                else:
                    canvas.paste(source, (x, y))
                for quality in (86, 80, 74, 68, 62):
                    output = io.BytesIO()
                    canvas.save(output, format="WEBP", quality=quality, method=5, optimize=True)
                    encoded = output.getvalue()
                    if len(encoded) <= 900_000:
                        return encoded
                raise ValueError("Could not compress this image to the safe download size.")
        raise ValueError("Image source redirected too many times.")
    finally:
        if response is not None:
            response.close()


@bp.get("/control/find-me-images")
@admin_required()
def find_me_images_page():
    return render_template("admin/find_me_images.html")


@bp.post("/control/api/find-me-images/search")
@admin_required()
def find_me_images_search():
    payload = request.get_json(silent=True) or {}
    names = [str(value).strip() for value in str(payload.get("products") or "").splitlines() if str(value).strip()]
    # Keep commas inside a product name intact; the admin workspace uses one line per item.
    # Prevent accidental duplicate searches while preserving the user's order.
    unique_names = []
    seen_names = set()
    for name in names:
        key = re.sub(r"\s+", " ", name).casefold()
        if key not in seen_names:
            seen_names.add(key)
            unique_names.append(name[:240])
    if not unique_names:
        return jsonify(ok=False, error="Enter at least one product name."), 400
    if len(unique_names) > _MAX_PRODUCTS:
        return jsonify(ok=False, error="A batch can contain at most 100 unique product names."), 400

    results = [None] * len(unique_names)
    # Flask's request/app context is thread-local. Enter a fresh app context for each
    # worker so SQLAlchemy lookups and logger access remain valid in parallel.
    app = current_app._get_current_object()
    def search_in_app_context(name):
        with app.app_context():
            return _search_one(name)
    # The browser sends ten-name chunks so the owner sees progress and can retry.
    with ThreadPoolExecutor(max_workers=min(10, len(unique_names))) as executor:
        futures = {executor.submit(search_in_app_context, name): index for index, name in enumerate(unique_names)}
        for future in as_completed(futures):
            index = futures[future]
            try:
                results[index] = future.result()
            except Exception:
                current_app.logger.exception("Find Me Images worker failed for %s", unique_names[index])
                results[index] = {
                    "requested": unique_names[index], "product_name": unique_names[index],
                    "product_id": None, "barcode": "", "sku": "", "matched": False,
                    "matches": [], "error": "This product search failed unexpectedly. Retry it later.",
                }
    return jsonify(ok=True, results=results, count=len(results))


@bp.post("/control/api/find-me-images/download")
@admin_required()
def find_me_images_download():
    payload = request.get_json(silent=True) or {}
    image_url = str(payload.get("url") or "").strip()
    product_name = str(payload.get("product_name") or "Product").strip()[:240]
    try:
        data = _read_public_image(image_url)
        return send_file(
            io.BytesIO(data), mimetype="image/webp", as_attachment=True,
            download_name=_safe_filename(product_name), max_age=0,
        )
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except Exception:
        current_app.logger.exception("Find Me Images single download failed")
        return jsonify(ok=False, error="Could not download this image. Choose another result."), 502
