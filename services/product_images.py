"""Product image helpers: exact barcode-named files in static/catalogue/by-barcode only."""

import re
import base64
from functools import lru_cache
from collections import Counter


# Explicit administrator removal must remain distinct from an ordinary empty
# image field. It prevents automatic catalogue fallbacks from reappearing after
# an owner intentionally removes a product photograph.
IMAGE_REMOVED_SENTINEL = "__DENMART_IMAGE_REMOVED__"


REAL_PRODUCT_IMAGES = {}
_REAL_URL_COUNTS = Counter(REAL_PRODUCT_IMAGES.values())
_NORMALIZED_REAL_IMAGES = {
    " ".join(k.split()).casefold(): v
    for k, v in REAL_PRODUCT_IMAGES.items()
    if _REAL_URL_COUNTS[v] == 1
}


def normalize_product_name(value: str) -> str:
    return " ".join(str(value or "").split()).strip().casefold()


def real_product_image_url(name: str) -> str:
    """Return the curated direct photo URL for an exact known product name."""
    return _NORMALIZED_REAL_IMAGES.get(normalize_product_name(name), "")


def is_data_image_url(url: str) -> bool:
    raw = str(url or "").strip().lower()
    return raw.startswith("data:image/") and "," in raw


def _local_static_image(raw: str) -> bool:
    """Return True only for an image file that is actually bundled with the app."""
    from pathlib import Path
    from urllib.parse import unquote

    value = str(raw or "").strip()
    if not value.startswith("/static/") or ".." in value.split("?", 1)[0].split("/"):
        return False
    relative = unquote(value.split("?", 1)[0]).removeprefix("/static/")
    root = Path(__file__).resolve().parents[1] / "static"
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return False
    return candidate.is_file() and candidate.stat().st_size > 0


@lru_cache(maxsize=1)
def _read_photo_manifest() -> dict:
    """Load the bundled image manifest once per worker, not once per product card."""
    import json
    from pathlib import Path
    manifest = Path(__file__).resolve().parents[1] / "catalogue" / "catalogue-image-manifest.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return data.get("products", {}) if isinstance(data, dict) else {}
    except Exception:
        return {}




@lru_cache(maxsize=1)
def _read_static_photo_manifest() -> dict:
    """Read the deployment-time real-photo cache manifest once per worker."""
    import json
    from pathlib import Path
    manifest = Path(__file__).resolve().parents[1] / "static" / "catalogue" / "catalogue-image-manifest.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return data.get("products", {}) if isinstance(data, dict) else {}
    except Exception:
        return {}


def _static_manifest_photo_url(product) -> str:
    """Return a real, verified photo downloaded by the build-time cache, if present."""
    product_id = str(getattr(product, "id", "") or "").strip()
    if not product_id:
        return ""
    item = _read_static_photo_manifest().get(product_id, {})
    if not isinstance(item, dict) or item.get("type") != "photo":
        return ""
    candidate = str(item.get("url") or "").strip()
    if not candidate.startswith("/static/") and item.get("file"):
        relative_file = str(item.get("file") or "").lstrip("/")
        candidate = ("/static/catalogue/" + relative_file if relative_file.startswith("by-barcode/")
                     else "/static/catalogue/products/" + relative_file)
    return candidate if _local_static_image(candidate) else ""


@lru_cache(maxsize=1)
def _explicit_real_photo_ids() -> set[str]:
    """IDs of real bundled photos shipped with this patch, independent of old manifests."""
    from pathlib import Path
    import json
    explicit_file = Path(__file__).resolve().parents[1] / "static" / "catalogue" / "real-product-photos.json"
    try:
        payload = json.loads(explicit_file.read_text(encoding="utf-8"))
        return {str(value) for value in payload.get("product_ids", [])}
    except Exception:
        return set()


def _is_verified_bundled_photo_id(product_id: str) -> bool:
    product_id = str(product_id or "").strip()
    item = _read_photo_manifest().get(product_id, {})
    return (isinstance(item, dict) and item.get("type") == "photo") or product_id in _explicit_real_photo_ids()

@lru_cache(maxsize=1)
def _unambiguous_manifest_sources() -> dict[str, str]:
    """Only expose manifest source URLs attached to one catalogue SKU."""
    from collections import defaultdict
    owners = defaultdict(set)
    products = _read_photo_manifest()
    for pid, item in products.items():
        if not isinstance(item, dict):
            continue
        source = str(item.get("source_url") or "").strip()
        if source.startswith(("https://", "http://")):
            owners[source].add(str(pid))
    return {source: next(iter(ids)) for source, ids in owners.items() if len(ids) == 1}


def _manifest_source_url(product) -> str:
    """Return an exact product's verified image source from the bundled manifest.

    The photo pass records source URLs for more products than were bundled locally.
    Using those URLs here lets the existing same-origin image proxy cache the real
    source on demand instead of silently ignoring those catalogue records.
    """
    product_id = str(getattr(product, "id", "") or "").strip()
    if not product_id:
        return ""
    item = _read_photo_manifest().get(product_id, {})
    if not isinstance(item, dict) or item.get("type") not in {"photo", "pending_real_photo"}:
        return ""
    source = str(item.get("source_url") or "").strip()
    if not source.startswith(("https://", "http://")):
        return ""
    owners = _unambiguous_manifest_sources()
    return source if owners.get(source) == product_id else ""


def _verified_local_catalogue_photo(product, raw_url: str) -> bool:
    """Allow a local catalogue-folder image only when this SKU marks that exact file as a photo.

    This protects both flat UUID assets and nested barcode-cache paths from being
    surfaced just because a file happens to exist. Owner uploads stored as data URLs
    or outside the curated catalogue folder are handled separately and remain valid.
    """
    from urllib.parse import urlsplit

    value = str(raw_url or "").strip()
    if value.startswith("/static/catalogue/by-barcode/"):
        barcode = str(getattr(product, "barcode", "") or "").strip()
        allowed = {f"/static/catalogue/by-barcode/{barcode}{ext}"
                   for ext in (".webp", ".png", ".jpg", ".jpeg", ".avif")}
        candidate = value.split("?", 1)[0]
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,80}", barcode)
                    and candidate in allowed and _local_static_image(candidate))
    if not value.startswith("/static/catalogue/products/"):
        return True
    product_id = str(getattr(product, "id", "") or "").strip()
    if not product_id:
        return False
    candidates = []
    for manifest in (_read_static_photo_manifest(), _read_photo_manifest()):
        item = manifest.get(product_id, {})
        if not isinstance(item, dict) or item.get("type") != "photo":
            continue
        candidate = str(item.get("url") or "").strip()
        if not candidate.startswith("/static/") and item.get("file"):
            relative_file = str(item.get("file") or "").lstrip("/")
            candidate = ("/static/catalogue/" + relative_file if relative_file.startswith("by-barcode/")
                         else "/static/catalogue/products/" + relative_file)
        if candidate.startswith("/static/catalogue/products/"):
            candidates.append(urlsplit(candidate).path)
    return urlsplit(value).path in set(candidates)


def _manifest_photo_url(product) -> str:
    """Use a bundled product image only when the source manifest marks it as a photo.

    Older catalogue builds bundled real WEBP files outside Flask's static directory,
    while the manifest still said that the corresponding product was a placeholder.
    Never promote those neutral illustration placeholders into product advertising.
    """
    from pathlib import Path
    product_id = str(getattr(product, "id", "") or "").strip()
    if not product_id:
        return ""
    # Prefer the stable path recorded by the latest build. Older flat UUID files are
    # only accepted if their manifest explicitly verifies them and they still exist.
    item = _read_photo_manifest().get(product_id, {})
    if not isinstance(item, dict) or item.get("type") != "photo":
        return ""
    candidate = str(item.get("url") or "").strip()
    if not candidate.startswith("/static/") and item.get("file"):
        relative_file = str(item.get("file") or "").lstrip("/")
        candidate = ("/static/catalogue/" + relative_file if relative_file.startswith("by-barcode/")
                     else "/static/catalogue/products/" + relative_file)
    if candidate and _local_static_image(candidate):
        return candidate
    candidate = f"/static/catalogue/products/{product_id}.webp"
    return candidate if _is_verified_bundled_photo_id(product_id) and _local_static_image(candidate) else ""


def product_image_sources(product) -> list[str]:
    """Return the single central photo belonging to this exact product barcode.

    Every storefront product image now lives in static/catalogue/by-barcode.
    Pending files and legacy UUID/vault/cache paths are deliberately not public images.
    """
    if str(getattr(product, "image_url", "") or "").strip() == IMAGE_REMOVED_SENTINEL:
        return []
    barcode = str(getattr(product, "barcode", "") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", barcode):
        return []
    for extension in (".webp", ".png", ".jpg", ".jpeg", ".avif"):
        candidate = f"/static/catalogue/by-barcode/{barcode}{extension}"
        if _local_static_image(candidate):
            return [candidate]
    return []


def product_image_source(product, index: int = 0) -> str:
    """Pick a raw source URL (or a validated local/data URL) for the requested gallery index."""
    values = product_image_sources(product)
    try:
        return values[max(0, int(index))]
    except (IndexError, TypeError, ValueError):
        return ""


def public_product_image(product) -> str:
    """Return only a bundled/local or database-embedded photograph.

    Denmart's storefront must not guess a product image from a remote catalogue.
    Products without a verified local/database photo use the initial-letter treatment.
    """
    for source in product_image_sources(product):
        if source.startswith("/static/") and _local_static_image(source):
            return source
        if is_data_image_url(source):
            product_id = str(getattr(product, "id", "") or "").strip()
            if product_id:
                return f"/product-photo/{product_id}.jpg"
    return ""


def has_public_product_image(product) -> bool:
    return bool(public_product_image(product))

def image_is_real(product) -> bool:
    return has_public_product_image(product)


def data_url_to_bytes(url: str):
    raw = str(url or "").strip()
    if not is_data_image_url(raw):
        return None
    header, encoded = raw.split(",", 1)
    try:
        binary = base64.b64decode(encoded, validate=True)
    except Exception:
        return None
    mime = header.split(";", 1)[0].replace("data:", "").strip().lower() or "image/png"
    if not mime.startswith("image/") or not binary:
        return None
    return binary, mime
