"""Conservative, database-persistent product photo discovery for Denmart.

Only product_images is changed. Prices, stock, orders and catalogue identity fields
are deliberately outside this service.
"""
from __future__ import annotations

import base64
import difflib
import json
import re
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import quote_plus

import requests
from PIL import Image, ImageOps
from sqlalchemy import or_

from extensions import db
from models import Business, Product, ProductImage, SystemSetting

TARGET_NEW_PHOTOS = "All active catalogue products without a saved product photograph"
_STATE_KEY = "catalogue_photo_recovery_v2"
_QUEUE_KEY = "catalogue_photo_recovery_queue_v2"
_ATTEMPTS_KEY = "catalogue_photo_lookup_attempts_v1"
_RATE_KEY = "catalogue_photo_lookup_rate_v1"
_RATE_SECONDS = 6.5  # Open Food Facts search allowance is 10 requests/minute/IP.
_ATTEMPT_TTL = 21 * 24 * 60 * 60
_MAX_SOURCE_BYTES = 5_000_000
_MAX_STORED_BYTES = 450_000
_LOCK = threading.Lock()

_FIELDS = "code,product_name,product_name_en,brands,quantity,image_front_url,image_url,image_small_url"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _setting(business_id: str, key: str) -> SystemSetting:
    row = SystemSetting.query.filter_by(business_id=business_id, key=key).with_for_update().first()
    if row is None:
        row = SystemSetting(business_id=business_id, key=key, value="{}")
        db.session.add(row)
        db.session.flush()
    return row


def _read_json(business_id: str, key: str, default):
    row = SystemSetting.query.filter_by(business_id=business_id, key=key).first()
    try:
        return json.loads(row.value or "{}") if row else default
    except (TypeError, ValueError):
        return default


def _write_json(business_id: str, key: str, value) -> None:
    row = _setting(business_id, key)
    row.value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    db.session.commit()


def _default_business_id() -> str:
    business = Business.query.order_by(Business.created_at).first()
    return str(business.id) if business else ""


def _empty_state() -> dict:
    return {
        "running": False, "paused": False, "total": 0, "processed": 0,
        "matched": 0, "not_found": 0, "skipped": 0, "errors": 0,
        "current_product": "", "last_message": "Ready to find missing product photos.",
        "started_at": None, "completed_at": None, "updated_at": _now_iso(),
    }


def get_state(business_id: str) -> dict:
    state = _read_json(business_id, _STATE_KEY, _empty_state())
    if not isinstance(state, dict):
        state = _empty_state()
    merged = _empty_state()
    merged.update(state)
    return merged


def _has_saved_photo(product: Product) -> bool:
    """True only for a locally durable image; an unresponsive CDN is not durable."""
    raw = str(product.image_url or "").strip()
    if raw.startswith("data:image/") or raw.startswith("/static/"):
        return True
    rows = ProductImage.query.filter(
        ProductImage.product_id == product.id,
        ProductImage.image_url.isnot(None),
        ProductImage.image_url != "",
    ).all()
    for row in rows:
        image = str(row.image_url or "").strip()
        if image.startswith("data:image/") or image.startswith("/static/"):
            return True
    return False


def start_recovery(business_id: str, store_id: str = "", target=TARGET_NEW_PHOTOS) -> dict:
    if not business_id:
        raise ValueError("The Denmart business record could not be found.")
    products = Product.query.filter_by(status="ACTIVE").order_by(Product.name, Product.id).all()
    image_product_ids = {
        row[0] for row in db.session.query(ProductImage.product_id)
        .filter(ProductImage.image_url.isnot(None), ProductImage.image_url != "").distinct().all()
    }
    queue = [p.id for p in products if not str(p.image_url or "").strip() and p.id not in image_product_ids]
    state = _empty_state()
    state.update({
        "running": bool(queue), "paused": False, "total": len(queue),
        "last_message": (f"Queued {len(queue):,} products with no saved photograph. "
                         "Existing product photos were left untouched."),
        "started_at": _now_iso(),
    })
    _write_json(business_id, _QUEUE_KEY, queue)
    _write_json(business_id, _STATE_KEY, state)
    return state


def pause_recovery(business_id: str) -> dict:
    state = get_state(business_id)
    state["paused"] = True
    state["running"] = False
    state["last_message"] = "Paused. Photos already saved in the shared database remain available."
    state["updated_at"] = _now_iso()
    _write_json(business_id, _STATE_KEY, state)
    return state


def resume_recovery(business_id: str) -> dict:
    state = get_state(business_id)
    queue = _read_json(business_id, _QUEUE_KEY, [])
    state["paused"] = False
    state["running"] = bool(queue)
    state["last_message"] = "Recovery resumed." if queue else "No queued products remain."
    state["updated_at"] = _now_iso()
    _write_json(business_id, _STATE_KEY, state)
    return state


def _claim_lookup_slot(business_id: str) -> float:
    """Reserve a shared DB-backed lookup slot; returns seconds to wait, or zero."""
    if not business_id:
        return 0.0
    with _LOCK:
        row = _setting(business_id, _RATE_KEY)
        try:
            next_at = float(row.value or 0)
        except (TypeError, ValueError):
            next_at = 0.0
        now = time.time()
        wait = max(0.0, next_at - now)
        if wait <= 0:
            row.value = str(now + _RATE_SECONDS)
        db.session.commit()
        return wait


def _normal(value: str) -> str:
    value = str(value or "").lower().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def _tokens(value: str) -> set[str]:
    ignored = {"the", "and", "with", "for", "of", "in", "a", "an", "fresh", "new"}
    return {t for t in _normal(value).split() if t not in ignored and len(t) > 1}


def _measure(value: str) -> str:
    raw = str(value or "").lower().replace(",", ".")
    matches = re.findall(
        r"\d+(?:\.\d+)?\s*(?:pieces|piece|packs|pack|pcs|kg|mg|ml|cl|g|l|s)\b",
        raw,
    )
    return re.sub(r"\s+", "", matches[-1]) if matches else ""


def _canonical_measure(value: str) -> str:
    measure = _measure(value)
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(kg|g|mg|ml|l|cl|pieces|piece|pcs|packs|pack|s)", measure)
    if not match:
        return measure
    amount = float(match.group(1))
    unit = match.group(2)
    if unit == "kg": return f"{amount * 1000:g}g"
    if unit == "mg": return f"{amount / 1000:g}g"
    if unit == "l": return f"{amount * 1000:g}ml"
    if unit == "cl": return f"{amount * 10:g}ml"
    if unit in {"piece", "pieces", "pcs", "s"}: return f"{amount:g}pcs"
    if unit in {"pack", "packs"}: return f"{amount:g}pack"
    return f"{amount:g}{unit}"


def _candidate_match(product: Product, candidate: dict) -> bool:
    photo = str(candidate.get("image_front_url") or candidate.get("image_url") or candidate.get("image_small_url") or "").strip()
    if not photo:
        return False
    code = re.sub(r"\D", "", str(candidate.get("code") or ""))
    expected_code = re.sub(r"\D", "", str(product.barcode or ""))
    if expected_code and len(expected_code) >= 8 and code == expected_code:
        return True

    candidate_name = str(candidate.get("product_name_en") or candidate.get("product_name") or "").strip()
    if not candidate_name:
        return False
    expected_brand = _normal(product.brand or "")
    candidate_brand = _normal(candidate.get("brands") or "")
    if expected_brand:
        brand_in_name = expected_brand in _normal(candidate_name)
        brand_in_field = expected_brand in candidate_brand
        if not (brand_in_name or brand_in_field):
            return False

    target_measure = _measure(" ".join((product.name or "", product.pack_size or "")))
    candidate_measure = _measure(" ".join((candidate_name, candidate.get("quantity") or "")))
    if target_measure and candidate_measure and _canonical_measure(" ".join((product.name or "", product.pack_size or ""))) != _canonical_measure(" ".join((candidate_name, candidate.get("quantity") or ""))):
        return False
    if target_measure and not candidate_measure:
        return False

    target_tokens = _tokens(product.name)
    candidate_tokens = _tokens(candidate_name)
    if expected_brand:
        target_tokens -= _tokens(expected_brand)
        candidate_tokens -= _tokens(expected_brand)
    if target_measure:
        target_tokens -= _tokens(target_measure)
        candidate_tokens -= _tokens(candidate_measure)
    if len(target_tokens) < 2 or not candidate_tokens:
        return False
    overlap = len(target_tokens & candidate_tokens) / max(1, len(target_tokens))
    sequence = difflib.SequenceMatcher(None, _normal(product.name), _normal(candidate_name)).ratio()
    return overlap >= 0.78 and sequence >= 0.68


def _family_domain(product: Product) -> str:
    category = _normal(" ".join((product.name or "", product.brand or "", product.description or "")))
    if any(k in category for k in ("shampoo", "lotion", "cosmetic", "deodorant", "soap", "makeup", "skin", "hair", "toothpaste", "mouthwash")):
        return "world.openbeautyfacts.org"
    if any(k in category for k in ("dog food", "cat food", "pet food", "pet treats")):
        return "world.openpetfoodfacts.org"
    return "world.openfoodfacts.org"


def _lookup_candidate(product: Product) -> tuple[dict | None, str]:
    domain = _family_domain(product)
    headers = {
        "User-Agent": "DenmartOnline/1.2 (catalogue photo recovery; https://denmart.co.ke)",
        "Accept": "application/json",
    }
    barcode = re.sub(r"\D", "", str(product.barcode or ""))
    # Denmart's 290-prefixed codes are internal catalogue identifiers, not retail
    # GTINs. Search these by exact brand/name/pack information instead of pretending
    # that the internal number is a manufacturer's barcode.
    if barcode and len(barcode) in (8, 12, 13, 14) and not barcode.startswith("290"):
        url = f"https://{domain}/api/v2/product/{barcode}.json"
        response = requests.get(url, params={"fields": _FIELDS}, headers=headers, timeout=(2.0, 4.0))
        if response.status_code == 429:
            return None, "rate_limited"
        response.raise_for_status()
        payload = response.json()
        candidate = payload.get("product") if payload.get("status") == 1 else None
        exact = re.sub(r"\D", "", str((candidate or {}).get("code") or ""))
        if candidate and exact == barcode and _candidate_match(product, candidate):
            return candidate, "matched"
        return None, "not_found"

    terms = " ".join(x for x in (product.name, product.brand, product.pack_size) if str(x or "").strip())
    url = f"https://{domain}/cgi/search.pl"
    response = requests.get(url, params={
        "search_terms": terms[:180], "search_simple": 1, "action": "process",
        "json": 1, "page_size": 10, "fields": _FIELDS,
    }, headers=headers, timeout=(2.0, 5.0))
    if response.status_code == 429:
        return None, "rate_limited"
    response.raise_for_status()
    payload = response.json()
    candidates = payload.get("products") or []
    matches = [item for item in candidates if isinstance(item, dict) and _candidate_match(product, item)]
    if not matches:
        return None, "not_found"
    matches.sort(key=lambda item: (
        bool(_normal(product.brand or "") and _normal(product.brand or "") in _normal(item.get("brands") or "")),
        bool(_measure(product.name or "") and _measure(product.name or "") == _measure(item.get("quantity") or item.get("product_name") or "")),
        str(item.get("product_name_en") or item.get("product_name") or ""),
    ), reverse=True)
    return matches[0], "matched"


def _safe_off_image_url(raw: str) -> bool:
    from urllib.parse import urlparse
    parsed = urlparse(str(raw or ""))
    host = (parsed.hostname or "").lower().rstrip(".")
    return parsed.scheme == "https" and host in {
        "images.openfoodfacts.org", "images.openbeautyfacts.org",
        "images.openpetfoodfacts.org", "images.openproductsfacts.org",
        "world.openfoodfacts.org", "world.openbeautyfacts.org",
        "world.openpetfoodfacts.org", "world.openproductsfacts.org",
    }


def _download_webp(raw_url: str) -> bytes | None:
    if not _safe_off_image_url(raw_url):
        return None
    response = requests.get(raw_url, headers={
        "User-Agent": "DenmartOnline/1.2 (product photo cache; https://denmart.co.ke)",
        "Accept": "image/avif,image/webp,image/jpeg,image/png,*/*;q=0.5",
    }, timeout=(2.0, 5.0), allow_redirects=True, stream=True)
    try:
        if not response.ok or not str(response.headers.get("Content-Type", "")).lower().startswith("image/"):
            return None
        if not _safe_off_image_url(response.url):
            return None
        raw = bytearray()
        for chunk in response.iter_content(64 * 1024):
            if chunk:
                raw.extend(chunk)
                if len(raw) > _MAX_SOURCE_BYTES:
                    return None
        if not raw:
            return None
        with Image.open(BytesIO(raw)) as verify:
            verify.verify()
        with Image.open(BytesIO(raw)) as source:
            source = ImageOps.exif_transpose(source)
            if getattr(source, "is_animated", False):
                source.seek(0)
            source = source.convert("RGBA" if "A" in source.getbands() else "RGB")
            if source.width < 120 or source.height < 120:
                return None
            source.thumbnail((800, 800), Image.Resampling.LANCZOS)
            for quality in (78, 72, 66, 60):
                output = BytesIO()
                source.save(output, format="WEBP", quality=quality, method=4, optimize=True)
                result = output.getvalue()
                if len(result) <= _MAX_STORED_BYTES:
                    return result
        return None
    except Exception:
        return None
    finally:
        response.close()


def _record_attempt(business_id: str, product_id: str, status: str, message: str = "") -> None:
    attempts = _read_json(business_id, _ATTEMPTS_KEY, {})
    if not isinstance(attempts, dict):
        attempts = {}
    attempts[str(product_id)] = {"at": time.time(), "status": status, "message": message[:160]}
    # Keep this small and bounded even after the catalogue changes.
    if len(attempts) > 2500:
        attempts = dict(sorted(attempts.items(), key=lambda pair: float((pair[1] or {}).get("at", 0)))[-2000:])
    _write_json(business_id, _ATTEMPTS_KEY, attempts)


def discover_and_cache_photo(product: Product, business_id: str | None = None, force: bool = False) -> dict:
    """Find one highly confident OFF image and persist it in shared ProductImage rows."""
    business_id = business_id or _default_business_id()
    if not product or not business_id:
        return {"status": "unavailable", "message": "Business or product record missing."}
    if _has_saved_photo(product):
        return {"status": "already_saved", "message": "Product already has a saved photo."}

    attempts = _read_json(business_id, _ATTEMPTS_KEY, {})
    previous = (attempts or {}).get(str(product.id), {}) if isinstance(attempts, dict) else {}
    if not force and previous and time.time() - float(previous.get("at", 0)) < _ATTEMPT_TTL:
        return {"status": "not_found", "message": "No verified match on the previous lookup."}

    wait = _claim_lookup_slot(business_id)
    if wait > 0:
        return {"status": "rate_limited", "wait_seconds": round(wait, 1), "message": "Photo source is being rate-limited safely."}
    try:
        candidate, lookup_status = _lookup_candidate(product)
        if lookup_status == "rate_limited":
            return {"status": "rate_limited", "wait_seconds": _RATE_SECONDS, "message": "Photo source asked Denmart to slow down."}
        if not candidate:
            _record_attempt(business_id, product.id, "not_found", "No exact brand/pack match in the public product dataset.")
            return {"status": "not_found", "message": "No sufficiently exact public product match was found."}

        image_url = str(candidate.get("image_front_url") or candidate.get("image_url") or candidate.get("image_small_url") or "").strip()
        image_bytes = _download_webp(image_url)
        if not image_bytes:
            _record_attempt(business_id, product.id, "not_found", "Matched record did not provide a usable product photograph.")
            return {"status": "not_found", "message": "The matched product record had no usable front photograph."}

        encoded = "data:image/webp;base64," + base64.b64encode(image_bytes).decode("ascii")
        code = re.sub(r"\D", "", str(candidate.get("code") or ""))
        source_domain = _family_domain(product)
        source_page = f"https://{source_domain}/product/{code}" if code else f"https://{source_domain}/"
        attribution = (
            "Open Food Facts contributor product photo; Creative Commons Attribution-ShareAlike "
            "(CC BY-SA). Source: " + source_page + "; image: " + image_url +
            ". Denmart resized the image to WEBP for local caching."
        )
        duplicate = ProductImage.query.filter_by(
            product_id=product.id, source_type="denmart-offline-cache", license_info=attribution
        ).first()
        if duplicate is None:
            db.session.add(ProductImage(
                product_id=product.id, image_url=encoded, thumbnail_url=encoded,
                alt_text=(str(product.name or "Product")[:190] + " · verified product photograph"),
                source_type="denmart-offline-cache", license_info=attribution[:2000],
                sort_order=0, is_primary=True,
            ))
            db.session.commit()
        _record_attempt(business_id, product.id, "matched", "Saved a brand/name/pack-checked product photograph.")
        return {"status": "matched", "message": "Verified product photograph saved in the shared database."}
    except requests.RequestException as exc:
        db.session.rollback()
        _record_attempt(business_id, product.id, "error", str(exc))
        return {"status": "error", "message": "Photo source temporarily unavailable."}
    except Exception:
        db.session.rollback()
        _record_attempt(business_id, product.id, "error", "Unexpected photo recovery error.")
        raise


def process_batch(business_id: str, batch_size: int = 1) -> dict:
    state = get_state(business_id)
    if state.get("paused"):
        return state
    queue = _read_json(business_id, _QUEUE_KEY, [])
    if not isinstance(queue, list):
        queue = []
    if not queue:
        state["running"] = False
        state["completed_at"] = state.get("completed_at") or _now_iso()
        state["last_message"] = "Photo recovery queue is complete."
        state["updated_at"] = _now_iso()
        _write_json(business_id, _STATE_KEY, state)
        return state

    # Keep one upstream lookup per request. The browser starts the next request only
    # after the shared rate-limit window; visitors use the same database-backed gate.
    for product_id in queue[:max(1, min(1, int(batch_size or 1)))]:
        product = db.session.get(Product, product_id)
        if not product or product.status != "ACTIVE" or _has_saved_photo(product):
            result = {"status": "already_saved"}
        else:
            state["current_product"] = product.name
            _write_json(business_id, _STATE_KEY, state)
            result = discover_and_cache_photo(product, business_id=business_id, force=True)
        if result["status"] == "rate_limited":
            state["running"] = True
            state["last_message"] = "Waiting for the public photo source's safe request window."
            state["wait_seconds"] = result.get("wait_seconds", _RATE_SECONDS)
            state["updated_at"] = _now_iso()
            _write_json(business_id, _STATE_KEY, state)
            return state
        queue.pop(0)
        state["processed"] = int(state.get("processed", 0)) + 1
        if result["status"] == "matched":
            state["matched"] = int(state.get("matched", 0)) + 1
        elif result["status"] == "not_found":
            state["not_found"] = int(state.get("not_found", 0)) + 1
        elif result["status"] == "error":
            state["errors"] = int(state.get("errors", 0)) + 1
        else:
            state["skipped"] = int(state.get("skipped", 0)) + 1
        state["last_message"] = result.get("message", "Processed one product.")
        state["wait_seconds"] = _RATE_SECONDS
        state["updated_at"] = _now_iso()
        _write_json(business_id, _QUEUE_KEY, queue)
        _write_json(business_id, _STATE_KEY, state)

    if not queue:
        state["running"] = False
        state["completed_at"] = _now_iso()
        state["last_message"] = "Photo recovery queue completed. Unmatched products remain unchanged and can be reviewed separately."
        state.pop("wait_seconds", None)
        _write_json(business_id, _STATE_KEY, state)
    return state
