"""Strict, resumable product-photo recovery for Denmart.

Photos are accepted only when the public product catalogue has a verified match in
Open Food Facts / Open Beauty Facts or an explicitly curated Denmart source record.
Every accepted image is downloaded, decoded, resized and written into the existing
products/product_images tables. No filesystem-only cache, price, stock or order data
is modified.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import time
from datetime import datetime, timezone
from difflib import SequenceMatcher
from urllib.parse import urlparse

import requests
from PIL import Image, ImageOps
from sqlalchemy import and_, or_

from extensions import db
from models import Product, ProductImage, Store, StoreProduct, SystemSetting
from services.product_images import (IMAGE_REMOVED_SENTINEL, is_data_image_url,
                                      real_product_image_url, REAL_PRODUCT_IMAGES)

STATE_KEY = "catalogue_photo_recovery_state"
TARGET_NEW_PHOTOS = 500
BATCH_SIZE = 1
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MIN_EDGE = 320
HEADERS = {
    "User-Agent": "DenmartCataloguePhotoRecovery/3.0 (+https://denmart.co.ke; verified product-pack caching)",
    "Accept": "application/json,image/*;q=0.9,*/*;q=0.5",
}
PROVIDERS = {
    "food": "https://world.openfoodfacts.org",
    "beauty": "https://world.openbeautyfacts.org",
}
IMAGE_HOSTS = {"images.openfoodfacts.org", "images.openbeautyfacts.org"}
# Existing Denmart exact-name photo map is curated and removes any image URL that
# is shared by multiple product names. Restrict direct-downloads to its known hosts.
CURATED_IMAGE_HOSTS = {((urlparse(url).hostname or "").lower())
                       for url in REAL_PRODUCT_IMAGES.values()} | {"cdn.mafrservices.com"}

# The user supplied this exact retailer CDN image as a confirmed example for the
# 500 ml Mount Kenya milk SKU. It is pinned to the matching catalogue record only;
# it is never offered as a generic milk image or as a substitute for another pack.
CURATED_SOURCES = {
    "747fb6ff-acb2-446f-ad86-2bf8138e6c88": {
        "barcode": "290143474726",
        "name": "Mount Kenya Premium Fino Milk 500ml",
        "brand": "Mount Kenya",
        "size": ("volume", 500),
        "url": "https://cdn.mafrservices.com/sys-master-root/h94/h35/27553550073886/144550_main.jpg?im=Resize%3D480",
        "source": "User-supplied exact Mount Kenya Milk 500 ml image link (Carrefour/Mafretail CDN).",
    }
}

STOP_WORDS = {
    "the", "and", "with", "for", "pack", "pcs", "piece", "pieces", "each", "of",
    "product", "fresh", "premium", "new", "brand", "size", "food", "drink",
}
UNIT_SCALE = {
    "ml": ("volume", 1.0), "cl": ("volume", 10.0), "l": ("volume", 1000.0),
    "g": ("mass", 1.0), "kg": ("mass", 1000.0),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize(value) -> str:
    text = str(value or "").lower().replace("&", " and ")
    text = re.sub(r"\bmt\.?\b", "mount", text)
    text = re.sub(r"[^a-z0-9.]+", " ", text)
    return " ".join(text.split())


def _tokens(value) -> set[str]:
    return {word for word in _normalize(value).split() if len(word) > 1 and word not in STOP_WORDS and not word.isdigit()}


def _size_values(value) -> set[tuple[str, int]]:
    found = set()
    for number, unit in re.findall(r"(?<!\d)(\d+(?:\.\d+)?)\s*(ml|cl|kg|g|l)\b", str(value or "").lower()):
        dimension, scale = UNIT_SCALE[unit]
        found.add((dimension, int(round(float(number) * scale))))
    return found


def _product_size(product) -> set[tuple[str, int]]:
    # Product names and pack-size labels are primary; structured weight/volume
    # fields are included when the catalogue stores the quantity separately.
    values = [product.name, product.pack_size, product.unit]
    weight = getattr(product, "weight", None)
    volume = getattr(product, "volume", None)
    try:
        if weight not in (None, ""):
            values.append(f"{float(weight):g}kg")
    except (TypeError, ValueError):
        pass
    try:
        if volume not in (None, ""):
            values.append(f"{float(volume):g}l")
    except (TypeError, ValueError):
        pass
    return _size_values(" ".join(str(v or "") for v in values))


def _source_size(record) -> set[tuple[str, int]]:
    return _size_values(" ".join(str(record.get(k) or "") for k in ("quantity", "product_name", "product_name_en")))


def _brand_matches(target_brand: str, source_brand: str, source_name: str) -> bool:
    target = _tokens(target_brand)
    if not target:
        return True
    source = _tokens(f"{source_brand} {source_name}")
    return bool(source) and len(target & source) / max(1, len(target)) >= 0.70


def _identity_ok(product, record: dict, exact_barcode: bool) -> bool:
    source_name = str(record.get("product_name") or record.get("product_name_en") or "").strip()
    source_brand = str(record.get("brands") or "").strip()
    if not source_name:
        return False

    target_text = f"{product.brand or ''} {product.name or ''}"
    source_text = f"{source_brand} {source_name}"
    target_tokens = _tokens(target_text)
    source_tokens = _tokens(source_text)
    overlap = len(target_tokens & source_tokens) / max(1, len(target_tokens))
    similarity = SequenceMatcher(None, _normalize(target_text), _normalize(source_text)).ratio()

    brand_ok = _brand_matches(str(product.brand or ""), source_brand, source_name)
    if product.brand and source_brand and not brand_ok:
        return False

    wanted_sizes = _product_size(product)
    found_sizes = _source_size(record)
    if wanted_sizes and found_sizes and not (wanted_sizes & found_sizes):
        return False

    if exact_barcode:
        # A matching GTIN is strong evidence; still reject obviously unrelated
        # records and explicitly conflicting sizes/brands.
        return overlap >= 0.42 or similarity >= 0.52

    # Name-search fallback is deliberately much stricter than a generic image
    # search. A brand and a pack-size match are required where those fields exist.
    if product.brand and not brand_ok:
        return False
    if wanted_sizes and not (wanted_sizes & found_sizes):
        return False
    return similarity >= 0.84 or overlap >= 0.82


def _is_allowed_provider_image(url: str) -> bool:
    try:
        parsed = urlparse(str(url or "").strip())
        return parsed.scheme == "https" and (parsed.hostname or "").lower() in IMAGE_HOSTS
    except Exception:
        return False


def _image_url(record: dict) -> str:
    selected = record.get("selected_images") or {}
    front = selected.get("front") or {}
    display = front.get("display") or {}
    candidate = display.get("en") or display.get("xx") or record.get("image_front_url") or ""
    return str(candidate or "").strip()


def _decode_image(content: bytes, content_type: str) -> bytes:
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise ValueError("Image is empty or exceeds the 8 MB limit")
    if not (content_type or "").lower().split(";", 1)[0].startswith("image/"):
        raise ValueError("Image source did not return an image")
    with Image.open(io.BytesIO(content)) as opened:
        rgba = ImageOps.exif_transpose(opened).convert("RGBA")
    width, height = rgba.size
    image = Image.new("RGB", (width, height), "white")
    image.paste(rgba, mask=rgba.getchannel("A"))
    if min(width, height) < MIN_EDGE or not 0.40 <= width / max(1, height) <= 2.50:
        raise ValueError("Image dimensions/proportions are unsuitable for a product card")
    image.thumbnail((900, 900), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, "WEBP", quality=87, method=6)
    return output.getvalue()


def _is_existing_admin_or_local_image(product, image_rows: list[ProductImage]) -> bool:
    current = str(product.image_url or "").strip()
    if current == IMAGE_REMOVED_SENTINEL:
        return True
    # Preserve administrator/local images and every existing external choice.
    # The sole exception is when the current external URL is the exact, unique
    # URL already mapped to this exact product name in Denmart's curated catalogue:
    # in that case, cache those same bytes locally instead of replacing the photo.
    if current.startswith(("data:image/", "/static/")):
        return True
    if current:
        if current == real_product_image_url(product.name) and not image_rows:
            return False
        return True
    for row in image_rows:
        url = str(row.image_url or "").strip()
        source = str(row.source_type or "").upper()
        if source.startswith("ADMIN") or is_data_image_url(url) or url.startswith("/static/"):
            return True
    # Preserve any existing gallery row: the owner may have selected or uploaded it.
    return bool(image_rows)


def _provider_order(product) -> list[str]:
    text = _normalize(f"{product.name} {product.brand}")
    beauty_terms = ("soap", "shampoo", "lotion", "deodorant", "toothpaste", "mouthwash", "cream", "wipes", "perfume", "body wash", "razor", "sanitary pad")
    if any(term in text for term in beauty_terms):
        return [PROVIDERS["beauty"]]
    return [PROVIDERS["food"]]


def _lookup_provider_record(product, session: requests.Session) -> tuple[dict | None, str, bool]:
    barcode = re.sub(r"\D", "", str(product.barcode or ""))
    domains = _provider_order(product)
    fields = "code,product_name,product_name_en,brands,quantity,selected_images,image_front_url,image_url"

    if 8 <= len(barcode) <= 14:
        for domain in domains:
            try:
                response = session.get(f"{domain}/api/v2/product/{barcode}.json", params={"fields": fields}, timeout=(1.5, 3.0))
                if response.status_code != 200:
                    continue
                payload = response.json()
                record = payload.get("product") if payload.get("status") == 1 else None
                actual = re.sub(r"\D", "", str((record or {}).get("code") or payload.get("code") or ""))
                if record and actual == barcode and _identity_ok(product, record, exact_barcode=True):
                    image = _image_url(record)
                    if _is_allowed_provider_image(image):
                        return record, image, True
            except (requests.RequestException, ValueError, TypeError):
                continue

    # Internal Kenyan store barcodes may not have a public GTIN record. A name
    # search is accepted only with a strict brand + name + pack-size match.
    terms = " ".join(x for x in (str(product.brand or "").strip(), str(product.name or "").strip()) if x)
    if not terms:
        return None, "", False
    for domain in domains:
        try:
            response = session.get(
                f"{domain}/api/v2/search",
                params={"search_terms": terms, "page_size": 12, "fields": fields},
                timeout=(1.5, 3.0),
            )
            if response.status_code != 200:
                continue
            records = response.json().get("products") or []
            for record in records:
                if not isinstance(record, dict) or not _identity_ok(product, record, exact_barcode=False):
                    continue
                image = _image_url(record)
                if _is_allowed_provider_image(image):
                    return record, image, False
        except (requests.RequestException, ValueError, TypeError):
            continue
    return None, "", False


def _curated_source(product) -> tuple[str, str] | None:
    entry = CURATED_SOURCES.get(str(product.id))
    if not entry:
        exact_name_url = real_product_image_url(product.name)
        if exact_name_url:
            return exact_name_url, (
                "Denmart's exact-product-name curated image map. Shared source URLs are excluded "
                "from this map to prevent a single pack image being reused for different products."
            )
        return None
    barcode = re.sub(r"\D", "", str(product.barcode or ""))
    if barcode != entry["barcode"]:
        return None
    if _normalize(product.name) != _normalize(entry["name"]):
        return None
    if _normalize(product.brand) != _normalize(entry["brand"]):
        return None
    if entry["size"] not in _product_size(product):
        return None
    return entry["url"], entry["source"]


def _save_verified_photo(product, image_url: str, provenance: str, session: requests.Session, seen_hashes: set[str]) -> str:
    requested_host = (urlparse(image_url).hostname or "").lower()
    if not _is_allowed_provider_image(image_url) and requested_host not in CURATED_IMAGE_HOSTS:
        raise ValueError("The image host is not on Denmart's approved source list")
    response = session.get(image_url, timeout=(1.5, 3.5), headers={"Accept": "image/*"},
                           allow_redirects=True, stream=True)
    try:
        response.raise_for_status()
        final_host = (urlparse(response.url).hostname or "").lower()
        if final_host not in IMAGE_HOSTS and final_host not in CURATED_IMAGE_HOSTS:
            raise ValueError("The image redirected to an unapproved host")
        content_type = response.headers.get("Content-Type", "")
        declared_length = int(response.headers.get("Content-Length") or 0)
        if declared_length > MAX_IMAGE_BYTES:
            raise ValueError("Image exceeds the 8 MB download limit")
        chunks, total = [], 0
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                raise ValueError("Image exceeds the 8 MB download limit")
            chunks.append(chunk)
        webp = _decode_image(b"".join(chunks), content_type)
    finally:
        response.close()
    digest = hashlib.sha256(webp).hexdigest()
    if digest in seen_hashes:
        raise ValueError("Duplicate photo bytes already belong to another product")
    seen_hashes.add(digest)
    data_url = "data:image/webp;base64," + base64.b64encode(webp).decode("ascii")
    product.image_url = data_url
    provider = ("Open Food Facts / Open Beauty Facts" if any(host in image_url for host in IMAGE_HOSTS)
                else "Denmart/user-supplied exact-product curated image source")
    license_note = (
        f"{provider}. {provenance} Source URL: {image_url}. "
        "Open Food Facts/Beauty Facts images require their stated CC BY-SA attribution/share-alike terms. "
        "Retailer-supplied image: confirm retailer image-use permissions before redistribution."
    )
    db.session.add(ProductImage(
        product_id=product.id,
        image_url=data_url,
        thumbnail_url=data_url,
        alt_text=f"{product.name} exact product pack photo"[:240],
        source_type="denmart-offline-cache",
        license_info=license_note[:4000],
        sort_order=0,
        is_primary=True,
    ))
    db.session.commit()
    return digest


def _business_setting(business_id: str, key: str = STATE_KEY):
    return SystemSetting.query.filter_by(business_id=business_id, key=key).first()


def get_state(business_id: str) -> dict:
    row = _business_setting(business_id)
    if not row or not row.value:
        return {"status": "idle", "target": TARGET_NEW_PHOTOS, "checked": 0, "cached": 0, "skipped": 0, "errors": 0}
    try:
        data = json.loads(row.value)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {"status": "idle", "target": TARGET_NEW_PHOTOS, "checked": 0, "cached": 0, "skipped": 0, "errors": 0}


def _store_state(business_id: str, state: dict) -> None:
    row = _business_setting(business_id)
    serialized = json.dumps(state, separators=(",", ":"), ensure_ascii=False)
    if row:
        row.value = serialized
    else:
        db.session.add(SystemSetting(business_id=business_id, key=STATE_KEY, value=serialized))
    db.session.commit()


def start_recovery(business_id: str, store_id: str, target: int = TARGET_NEW_PHOTOS) -> dict:
    store = Store.query.filter_by(id=store_id, business_id=business_id, is_active=True).first()
    if not store:
        raise ValueError("Choose an active Denmart branch")
    eligible = (StoreProduct.query.filter_by(store_id=store.id, is_available=True, available_online=True)
                .join(Product, Product.id == StoreProduct.product_id)
                .filter(Product.status == "ACTIVE").count())
    # Reuse the existing cache hashes so the new run will not assign the same pack
    # photograph to another SKU merely because it already exists under a cache row.
    hashes = []
    own_cached_images = (db.session.query(ProductImage.image_url)
                         .join(Product, Product.id == ProductImage.product_id)
                         .join(StoreProduct, StoreProduct.product_id == Product.id)
                         .join(Store, Store.id == StoreProduct.store_id)
                         .filter(Store.business_id == business_id,
                                 ProductImage.source_type == "denmart-offline-cache").distinct())
    for (url,) in own_cached_images.all():
        raw = str(url or "")
        if raw.startswith("data:image/") and "," in raw:
            try:
                hashes.append(hashlib.sha256(base64.b64decode(raw.split(",", 1)[1])).hexdigest())
            except Exception:
                pass
    state = {
        "status": "running", "store_id": store.id, "store_code": store.code,
        "target": max(1, min(int(target or TARGET_NEW_PHOTOS), TARGET_NEW_PHOTOS)),
        "eligible": int(eligible), "checked": 0, "cached": 0, "skipped": 0, "errors": 0,
        "cursor_name": "", "cursor_id": "", "current_product": "",
        "hashes": sorted(set(hashes)), "started_at": _now_iso(), "updated_at": _now_iso(),
    }
    _store_state(business_id, state)
    return state


def pause_recovery(business_id: str) -> dict:
    state = get_state(business_id)
    if state.get("status") == "running":
        state["status"] = "paused"
        state["current_product"] = ""
        state["updated_at"] = _now_iso()
        _store_state(business_id, state)
    return state


def resume_recovery(business_id: str) -> dict:
    state = get_state(business_id)
    if state.get("status") == "paused":
        state["status"] = "running"
        state["updated_at"] = _now_iso()
        _store_state(business_id, state)
    return state


def process_batch(business_id: str, batch_size: int = BATCH_SIZE) -> dict:
    state = get_state(business_id)
    if state.get("status") != "running":
        return state
    store = Store.query.filter_by(id=state.get("store_id"), business_id=business_id, is_active=True).first()
    if not store:
        state["status"] = "error"
        state["message"] = "The selected branch is no longer active. Start a new recovery run."
        _store_state(business_id, state)
        return state
    if int(state.get("cached", 0)) >= int(state.get("target", TARGET_NEW_PHOTOS)):
        state["status"] = "completed"
        state["updated_at"] = _now_iso()
        _store_state(business_id, state)
        return state

    query = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
             .filter(StoreProduct.store_id == store.id, StoreProduct.is_available.is_(True),
                     StoreProduct.available_online.is_(True), Product.status == "ACTIVE"))
    cursor_name = str(state.get("cursor_name") or "")
    cursor_id = str(state.get("cursor_id") or "")
    if cursor_name or cursor_id:
        query = query.filter(or_(Product.name > cursor_name,
                                 and_(Product.name == cursor_name, Product.id > cursor_id)))
    candidates = query.order_by(Product.name, Product.id).limit(max(1, min(int(batch_size), 8))).all()
    if not candidates:
        state["status"] = "completed"
        state["current_product"] = ""
        state["updated_at"] = _now_iso()
        state["message"] = "Catalogue scan finished. No more eligible products remain."
        _store_state(business_id, state)
        return state

    product_ids = [p.id for p in candidates]
    image_rows = ProductImage.query.filter(ProductImage.product_id.in_(product_ids)).all()
    images_by_product: dict[str, list[ProductImage]] = {}
    for row in image_rows:
        images_by_product.setdefault(str(row.product_id), []).append(row)
    seen_hashes = set(state.get("hashes") or [])
    session = requests.Session()
    session.headers.update(HEADERS)

    for product in candidates:
        latest = get_state(business_id)
        if latest.get("status") != "running":
            state = latest
            break
        state["current_product"] = product.name
        if _is_existing_admin_or_local_image(product, images_by_product.get(str(product.id), [])):
            state["skipped"] = int(state.get("skipped", 0)) + 1
        else:
            try:
                curated = _curated_source(product)
                if curated:
                    image_url, provenance = curated
                else:
                    record, image_url, exact = _lookup_provider_record(product, session)
                    if not record or not image_url:
                        state["skipped"] = int(state.get("skipped", 0)) + 1
                        record = None
                    if record:
                        provenance = (
                            f"Verified {'exact barcode' if exact else 'strict name/brand/pack-size'} match: "
                            f"{record.get('product_name') or record.get('product_name_en')}; "
                            f"brand={record.get('brands') or 'not supplied'}; quantity={record.get('quantity') or 'not supplied'}."
                        )
                if image_url:
                    digest = _save_verified_photo(product, image_url, provenance, session, seen_hashes)
                    state["cached"] = int(state.get("cached", 0)) + 1
                    state.setdefault("hashes", []).append(digest)
                    print(f"CACHED PHOTO {state['cached']}/{state['target']}: {product.name}")
            except Exception as exc:
                db.session.rollback()
                state["errors"] = int(state.get("errors", 0)) + 1
                state["skipped"] = int(state.get("skipped", 0)) + 1
                state["last_error"] = f"{product.name}: {str(exc)[:220]}"
        state["checked"] = int(state.get("checked", 0)) + 1
        state["cursor_name"] = product.name or ""
        state["cursor_id"] = str(product.id)
        state["updated_at"] = _now_iso()
        # Save the cursor after each product. If a Render worker restarts, already
        # downloaded photos remain durable and this scan continues from the next SKU.
        _store_state(business_id, state)
        if int(state.get("cached", 0)) >= int(state.get("target", TARGET_NEW_PHOTOS)):
            break
        time.sleep(0.70)

    state = get_state(business_id)
    state["current_product"] = ""
    if int(state.get("cached", 0)) >= int(state.get("target", TARGET_NEW_PHOTOS)):
        state["status"] = "completed"
        state["message"] = "The requested photo-cache target has been reached."
    state["updated_at"] = _now_iso()
    _store_state(business_id, state)
    return state


def run_to_completion(business_id: str, store_id: str, target: int = TARGET_NEW_PHOTOS, batch_size: int = BATCH_SIZE) -> dict:
    state = start_recovery(business_id, store_id, target)
    while state.get("status") == "running":
        state = process_batch(business_id, batch_size=batch_size)
    return state
