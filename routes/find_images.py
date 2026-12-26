"""Find Me Images: best-effort Bing Images HTML discovery; never writes catalogue data."""
import html
import io
import json
import re
import socket
import ipaddress
from urllib.parse import quote_plus, urlparse

import requests
from flask import Blueprint, current_app, jsonify, render_template, request, send_file
from flask_login import current_user
from sqlalchemy import or_

from models import Product
from routes.admin import admin_required

bp = Blueprint("find_images", __name__)


def _safe_filename(name):
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "", str(name or "product")).strip(" .-")
    stem = re.sub(r"\s+", "-", stem)[:100] or "product"
    return stem + ".jpg"


def _public_http_url(url):
    try:
        p = urlparse(url)
        if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
            return False
        if p.port and p.port not in {80, 443, 8080, 8443}:
            return False
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
        return bool(addresses) and all(not ipaddress.ip_address(a[4][0]).is_private and not ipaddress.ip_address(a[4][0]).is_loopback and not ipaddress.ip_address(a[4][0]).is_link_local and not ipaddress.ip_address(a[4][0]).is_reserved for a in addresses)
    except Exception:
        return False


def _bing_images(query, limit=5):
    url = "https://www.bing.com/images/search?q=" + quote_plus(query + " product packaging") + "&form=HDRSC2"
    response = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; DenmartImageFinder/1.0)", "Accept": "text/html"})
    response.raise_for_status()
    page = response.text
    # Bing embeds image metadata as JSON strings in murl/turl attributes.
    raw_urls = re.findall(r'"murl":"((?:\\.|[^"\\])+)"', page)
    thumbs = re.findall(r'"turl":"((?:\\.|[^"\\])+)"', page)
    seen, results = set(), []
    for i, raw in enumerate(raw_urls):
        try:
            image_url = json.loads('"' + raw + '"')
        except Exception:
            image_url = html.unescape(raw).replace('\\/', '/')
        if image_url in seen or not _public_http_url(image_url):
            continue
        seen.add(image_url)
        thumb = ""
        if i < len(thumbs):
            try: thumb = json.loads('"' + thumbs[i] + '"')
            except Exception: thumb = ""
        results.append({"image_url": image_url, "thumbnail": thumb or image_url, "source": urlparse(image_url).hostname or "Image source"})
        if len(results) >= limit:
            break
    return results


@bp.get("/control/find-me-images")
@admin_required()
def find_me_images_page():
    return render_template("admin/find_me_images.html")


@bp.post("/control/api/find-me-images/search")
@admin_required()
def find_me_images_search():
    payload = request.get_json(silent=True) or {}
    names = [x.strip() for x in str(payload.get("products") or "").splitlines() if x.strip()]
    # Also accept comma-separated lists, but preserve commas inside product names when line-separated.
    if len(names) == 1 and "," in names[0]:
        names = [x.strip() for x in names[0].split(",") if x.strip()]
    if not names:
        return jsonify(ok=False, error="Enter at least one product name."), 400
    if len(names) > 100:
        return jsonify(ok=False, error="A batch can contain at most 100 product names."), 400
    output = []
    for requested in names:
        match = Product.query.filter(db_or_name(requested)).order_by(Product.name.asc()).first()
        canonical = match.name if match else requested
        search_term = " ".join(x for x in [match.brand if match else "", canonical, match.pack_size if match else ""] if x)
        try:
            choices = _bing_images(search_term, 5)
            output.append({"requested": requested, "product_name": canonical, "product_id": match.id if match else None,
                           "barcode": match.barcode if match else "", "sku": match.sku if match else "",
                           "matched": bool(match), "matches": choices, "error": "" if choices else "No image results found."})
        except Exception as exc:
            current_app.logger.warning("Find Me Images search failed for %s: %s", requested, exc)
            output.append({"requested": requested, "product_name": canonical, "product_id": match.id if match else None,
                           "barcode": match.barcode if match else "", "sku": match.sku if match else "",
                           "matched": bool(match), "matches": [], "error": "Image search was blocked or unavailable. Try again later."})
    return jsonify(ok=True, results=output, count=len(output))


def db_or_name(value):
    # Exact match wins; then a conservative contains match. This is lookup-only.
    return or_(Product.name.ilike(value), Product.name.ilike("%" + value[:180] + "%"))


@bp.post("/control/api/find-me-images/download")
@admin_required()
def find_me_images_download():
    payload = request.get_json(silent=True) or {}
    image_url = str(payload.get("url") or "").strip()
    product_name = str(payload.get("product_name") or "Product").strip()[:240]
    if not _public_http_url(image_url):
        return jsonify(ok=False, error="That image address is not allowed."), 400
    try:
        response = requests.get(image_url, timeout=18, stream=True, allow_redirects=False,
                                headers={"User-Agent": "Mozilla/5.0 (compatible; DenmartImageFinder/1.0)", "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8"})
        if response.is_redirect:
            target = response.headers.get("Location", "")
            response.close()
            if not _public_http_url(target):
                return jsonify(ok=False, error="The image source redirected to an unsafe address."), 400
            response = requests.get(target, timeout=18, stream=True, allow_redirects=False,
                                    headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*"})
        response.raise_for_status()
        content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
        if not content_type.startswith("image/"):
            return jsonify(ok=False, error="The selected source did not return an image."), 415
        data = bytearray()
        for chunk in response.iter_content(64 * 1024):
            if chunk:
                data.extend(chunk)
                if len(data) > 12 * 1024 * 1024:
                    return jsonify(ok=False, error="Image is larger than 12 MB."), 413
        if not data:
            return jsonify(ok=False, error="The image source returned an empty file."), 502
        # Validate actual image bytes; do not trust a source's content-type header.
        from PIL import Image
        Image.open(io.BytesIO(data)).verify()
        mimetype = content_type if content_type in {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"} else "application/octet-stream"
        return send_file(io.BytesIO(data), mimetype=mimetype, as_attachment=True, download_name=_safe_filename(product_name), max_age=0)
    except Exception:
        current_app.logger.exception("Find Me Images download failed")
        return jsonify(ok=False, error="Could not download this image. Choose another result."), 502
