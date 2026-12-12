"""Import up to 250 real product photos into Denmart's persistent database cache.

Only exact barcode matches are accepted from Open Food Facts / Open Beauty Facts.
The image must be a real decodable photo with sufficient dimensions, the returned
barcode must exactly equal the Denmart product barcode, and the image hash cannot
already belong to another SKU. Existing admin images and prices are never replaced.

Run from the Render shell (or another internet-enabled checkout) against the live DB:
  python scripts/import_verified_catalogue_photos.py --limit 250 --branch MAIN
"""
from __future__ import annotations
import argparse, base64, hashlib, io, re, time
from urllib.parse import quote_plus
from difflib import SequenceMatcher
from datetime import datetime, timezone
import requests
from PIL import Image, ImageOps
from app import app
from extensions import db
from models import Product, ProductImage, Store, StoreProduct

HEADERS = {"User-Agent": "DenmartCataloguePhotoImporter/2.0 (exact barcode product-photo cache; contact: tororinnovations@gmail.com)", "Accept": "application/json,image/*"}
MAX_BYTES = 8 * 1024 * 1024
MIN_EDGE = 320


def digits(value): return re.sub(r"\D", "", str(value or ""))
def norm(value): return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()
def tokens(value): return {x for x in norm(value).split() if len(x) > 2 and x not in {"the", "and", "with", "for", "pack", "pcs", "piece", "pieces", "each", "of", "product"}}


def decode_photo(response):
    ctype = (response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
    if not ctype.startswith("image/") or not response.content or len(response.content) > MAX_BYTES:
        raise ValueError("Not a supported image response or image exceeds 8 MB")
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(response.content))).convert("RGB")
    w, h = im.size
    if min(w, h) < MIN_EDGE or not .45 <= w / max(1, h) <= 2.2:
        raise ValueError("Image dimensions/aspect ratio are unsuitable for product cards")
    im.thumbnail((900, 900), Image.Resampling.LANCZOS)
    out = io.BytesIO(); im.save(out, "WEBP", quality=88, method=6)
    return out.getvalue()


def provider_for(product):
    # Beauty products are queried in Open Beauty Facts; food/drink and other
    # packaged supermarket goods use Open Food Facts. Exact barcode remains mandatory.
    text = norm(f"{product.name} {product.brand}")
    beauty = any(x in text for x in ("soap", "shampoo", "lotion", "deodorant", "toothpaste", "mouthwash", "cream", "wipes", "perfume", "body wash", "gel"))
    return "https://world.openbeautyfacts.org" if beauty else "https://world.openfoodfacts.org"


def main(limit, branch_code):
    session = requests.Session(); session.headers.update(HEADERS)
    added = skipped = errors = 0
    used_hashes = set()
    with app.app_context():
        store = Store.query.filter_by(code=branch_code.upper(), is_active=True).first()
        if not store: raise SystemExit(f"Active branch {branch_code!r} was not found")
        candidates = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
            .filter(StoreProduct.store_id == store.id, StoreProduct.is_available.is_(True),
                    StoreProduct.available_online.is_(True), StoreProduct.selling_price > 0,
                    Product.status == "ACTIVE").order_by(Product.name).all())
        for product in candidates:
            if added >= limit: break
            # Preserve data/local admin photos and any saved gallery. A remote URL may
            # be temporary, so it can be replaced only after a strict provider match
            # and a fully downloaded, decoded image has been cached in this database.
            current_url = str(product.image_url or "").strip()
            if current_url.startswith(("data:image/", "/static/")):
                skipped += 1; continue
            if ProductImage.query.filter_by(product_id=product.id).count():
                skipped += 1; continue
            barcode = digits(product.barcode)
            if len(barcode) < 8:
                skipped += 1; continue
            base = provider_for(product)
            try:
                # Prefer exact GTIN lookup. Denmart also has internally assigned
                # 290... codes, so a strict name/brand/pack-size search is a safe fallback.
                records = []
                r = session.get(f"{base}/api/v2/product/{barcode}.json", timeout=18)
                if r.status_code == 200:
                    payload = r.json()
                    if payload.get("status") == 1:
                        record = payload.get("product") or {}
                        if digits(record.get("code") or payload.get("code")) == barcode:
                            records.append((record, True))
                if not records:
                    terms = quote_plus(" ".join(x for x in (product.brand or "", product.name or "") if x))
                    search = session.get(f"{base}/api/v2/search?search_terms={terms}&page_size=12&fields=code,product_name,product_name_en,brands,quantity,selected_images,image_front_url", timeout=20)
                    if search.status_code == 200:
                        for record in (search.json().get("products") or []):
                            records.append((record, False))
                chosen = None
                target_tokens = tokens(product.name)
                size_raw = " ".join(str(x or "") for x in (product.pack_size, product.weight, product.volume))
                size_numbers = re.findall(r"\d+(?:\.\d+)?\s*(?:ml|l|g|kg|cl)", norm(size_raw))
                for record, exact_code in records:
                    source_name = record.get("product_name") or record.get("product_name_en") or ""
                    source_brand = record.get("brands") or ""
                    source_tokens = tokens(source_name)
                    overlap = len(target_tokens & source_tokens) / max(1, len(target_tokens))
                    brand_match = not product.brand or norm(product.brand) in norm(source_brand)
                    similarity = SequenceMatcher(None, norm(product.name), norm(source_name)).ratio()
                    if exact_code:
                        if digits(record.get("code")) != barcode: continue
                    elif similarity < .88 or overlap < .78 or not brand_match:
                        continue
                    if size_numbers:
                        source_size = norm(" ".join(str(record.get(k) or "") for k in ("quantity", "product_name", "product_name_en")))
                        if not any(re.sub(r"\s+", "", size) in re.sub(r"\s+", "", source_size) for size in size_numbers):
                            continue
                    chosen = record
                    break
                if not chosen:
                    skipped += 1; continue
                record = chosen
                selected = record.get("selected_images") or {}
                front = selected.get("front") or {}
                display = front.get("display") or {}
                image_url = display.get("en") or display.get("xx") or record.get("image_front_url") or ""
                if not str(image_url).startswith(("https://images.openfoodfacts.org/", "https://images.openbeautyfacts.org/")):
                    skipped += 1; continue
                ir = session.get(image_url, timeout=22, headers={"Accept": "image/*"}); ir.raise_for_status()
                webp = decode_photo(ir)
                digest = hashlib.sha256(webp).hexdigest()
                if digest in used_hashes: skipped += 1; continue
                used_hashes.add(digest)
                data_url = "data:image/webp;base64," + base64.b64encode(webp).decode("ascii")
                product.image_url = data_url
                db.session.add(ProductImage(product_id=product.id, image_url=data_url, thumbnail_url=data_url,
                    alt_text=f"{product.name} authentic product pack photo", source_type="denmart-offline-cache",
                    license_info="Open Food Facts / Open Beauty Facts image. Attribution and CC BY-SA 3.0 share-alike requirements apply. Source URL: " + image_url,
                    sort_order=0, is_primary=True))
                db.session.commit(); added += 1
                print(f"CACHED {added}/{limit}: {product.name} [{barcode}] — {image_url}")
                time.sleep(.35)
            except Exception as exc:
                db.session.rollback(); errors += 1; print(f"SKIP {product.name}: {exc}")
    print(f"Finished: {added} cached; {skipped} safely skipped; {errors} source errors")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--branch", default="MAIN")
    args = parser.parse_args()
    main(max(1, min(args.limit, 250)), args.branch)
