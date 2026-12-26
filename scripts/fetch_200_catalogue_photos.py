"""Add up to 200 genuine product pack photos to missing-image catalogue items.

Run manually from an internet-enabled checkout after connecting it to the intended
Denmart database:
    python scripts/fetch_200_catalogue_photos.py --limit 200 --branch MAIN

This script never replaces an existing photo. It uses exact barcode lookups,
checks the product name/brand, requires a reasonably large image, and records
Open Food Facts attribution/licence metadata. It is not run during app startup.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import time
import uuid
from difflib import SequenceMatcher
from pathlib import Path

import requests
from PIL import Image, ImageOps

from app import app
from extensions import db
from models import Product, ProductImage, Store, StoreProduct
from services.product_images import public_product_image

API = "https://world.openfoodfacts.org/api/v2/product/{barcode}.json"
HEADERS = {
    "User-Agent": "DenmartCataloguePhotoImporter/1.1 (barcode-matched product imagery; contact: tororinnovations@gmail.com)",
    "Accept": "application/json,image/*,*/*;q=0.5",
}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_IMAGE_DIMENSION = 320


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def meaningful_tokens(value: str) -> set[str]:
    ignored = {"the", "and", "with", "for", "pack", "pcs", "piece", "pieces", "each", "of", "product"}
    return {token for token in norm(value).split() if len(token) > 2 and token not in ignored}


def get_image_url(product: dict) -> str:
    selected = product.get("selected_images") or {}
    front = selected.get("front") or {}
    display = front.get("display") or {}
    for language in ("en", "xx"):
        if display.get(language):
            return display[language]
    return str(product.get("image_front_url") or product.get("image_url") or "")


def read_image_response(response: requests.Response) -> Image.Image:
    content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
    if not content_type.startswith("image/"):
        raise ValueError("Source did not return an image.")
    content = response.content
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise ValueError("Image is empty or exceeds the 10 MB limit.")
    image = Image.open(io.BytesIO(content))
    image = ImageOps.exif_transpose(image).convert("RGB")
    width, height = image.size
    if min(width, height) < MIN_IMAGE_DIMENSION:
        raise ValueError("Image is too small to be a clean catalogue photo.")
    ratio = width / max(1, height)
    if ratio < 0.45 or ratio > 2.2:
        raise ValueError("Image proportions are not suitable for a product pack photo.")
    return image


def main(limit: int, branch_code: str) -> None:
    root = Path(app.root_path)
    destination = root / "static" / "catalogue" / "products"
    destination.mkdir(parents=True, exist_ok=True)

    added = skipped = errors = 0
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    session = requests.Session()
    session.headers.update(HEADERS)

    with app.app_context():
        store = Store.query.filter_by(code=branch_code.upper(), is_active=True).first()
        if not store:
            raise SystemExit(f"Active branch {branch_code!r} was not found.")

        # Only active products configured for online sales with a confirmed positive
        # price are considered. Current quantity is deliberately not rewritten or
        # used to decide whether a product deserves a photo.
        candidates = (
            Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
            .filter(
                StoreProduct.store_id == store.id,
                Product.status == "ACTIVE",
                StoreProduct.is_available.is_(True),
                StoreProduct.available_online.is_(True),
                StoreProduct.selling_price > 0,
            )
            .all()
        )
        # Use the uploaded price-list photo queue first. Rows absent from that
        # queue are still eligible afterwards, but never displace the core list.
        priority_path = root / "data" / "denmart_image_priority_queue_20261226.csv"
        priority_by_barcode = {}
        priority_by_name = {}
        if priority_path.is_file():
            with priority_path.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    code = re.sub(r"\s+", "", str(row.get("barcode") or ""))
                    try:
                        rank = int(row.get("image_priority_rank") or 999999)
                    except (TypeError, ValueError):
                        rank = 999999
                    if code:
                        priority_by_barcode[code] = min(rank, priority_by_barcode.get(code, 999999))
                    # Name fallback covers legacy catalogue products with a blank or
                    # inconsistent barcode, but barcode remains the primary identity.
                    for value in (row.get("product_name"), row.get("matched_catalogue_name")):
                        name_key = norm(value)
                        if name_key:
                            priority_by_name[name_key] = min(rank, priority_by_name.get(name_key, 999999))

        def candidate_priority(item):
            code = re.sub(r"\s+", "", str(item.barcode or ""))
            name_key = norm(item.name)
            barcode_rank = priority_by_barcode.get(code, 999999)
            name_rank = priority_by_name.get(name_key, 999999)
            rank = min(barcode_rank, name_rank)
            return (0 if rank < 999999 else 1, rank, norm(item.name))

        candidates.sort(key=candidate_priority)
        existing_image_ids = {
            str(value[0])
            for value in db.session.query(ProductImage.product_id).distinct().all()
        }

        for item in candidates:
            if added >= limit:
                break
            if str(item.id) in existing_image_ids or str(item.image_url or "").strip() or public_product_image(item):
                skipped += 1
                continue

            barcode = re.sub(r"\D", "", str(item.barcode or ""))
            if len(barcode) < 8 or (item.name or "").strip().isdigit():
                skipped += 1
                continue

            try:
                response = session.get(API.format(barcode=barcode), timeout=18)
                if response.status_code != 200:
                    errors += 1
                    continue
                payload = response.json()
                if payload.get("status") != 1:
                    skipped += 1
                    continue
                match = payload.get("product") or {}
                matched_code = re.sub(r"\D", "", str(match.get("code") or payload.get("code") or ""))
                if matched_code != barcode:
                    skipped += 1
                    continue

                source_name = match.get("product_name") or match.get("product_name_en") or ""
                source_brand = match.get("brands") or ""
                source_text = f"{source_name} {source_brand}"
                target_tokens = meaningful_tokens(item.name)
                source_tokens = meaningful_tokens(source_text)
                overlap = len(target_tokens & source_tokens) / max(1, len(target_tokens))
                brand_match = bool(norm(item.brand) and norm(item.brand) in norm(source_brand))
                similarity = SequenceMatcher(None, norm(item.name), norm(source_name)).ratio()
                if similarity < 0.48 and not (brand_match and overlap >= 0.50):
                    skipped += 1
                    continue

                image_url = get_image_url(match)
                if not image_url.startswith("https://images.openfoodfacts.org/") or image_url in seen_urls:
                    skipped += 1
                    continue

                image_response = session.get(image_url, timeout=22, headers={"Accept": "image/*"})
                image_response.raise_for_status()
                image = read_image_response(image_response)
                content_hash = hashlib.sha256(image.tobytes()).hexdigest()
                if content_hash in seen_hashes:
                    skipped += 1
                    continue

                image.thumbnail((900, 900), Image.Resampling.LANCZOS)
                filename = f"{uuid.uuid4().hex}.webp"
                target = destination / filename
                image.save(target, "WEBP", quality=88, method=6)
                public_url = f"/static/catalogue/products/{filename}"

                item.image_url = public_url
                db.session.add(ProductImage(
                    product_id=item.id,
                    image_url=public_url,
                    thumbnail_url=public_url,
                    alt_text=f"{item.name} product pack photo",
                    source_type="openfoodfacts",
                    license_info=(
                        f"Image source: Open Food Facts product record https://world.openfoodfacts.org/product/{barcode}. "
                        "Open Food Facts contributor photographs are made available under a Creative Commons "
                        "Attribution-ShareAlike (CC BY-SA) licence. Retain source attribution and comply with "
                        "the applicable ShareAlike terms."
                    ),
                    is_primary=True,
                    sort_order=0,
                ))
                db.session.commit()
                seen_urls.add(image_url)
                seen_hashes.add(content_hash)
                existing_image_ids.add(str(item.id))
                added += 1
                print(f"ADDED {added}/{limit}: {item.name} ← {source_name}")
                time.sleep(0.25)
            except Exception as exc:  # one bad upstream item should not stop the batch
                db.session.rollback()
                errors += 1
                print(f"SKIP {item.name}: {exc}")

    print(f"Finished: {added} photos added, {skipped} skipped, {errors} errors.")
    if added < limit:
        print("Fewer than requested exact matches were available from the source. No unrelated/generic image was assigned.")
    print("Price, cost, stock, availability, sales history and payment records were not modified by this photo-only script.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--branch", default="MAIN", help="Branch code, default MAIN (Toll).")
    args = parser.parse_args()
    main(max(1, min(args.limit, 200)), args.branch)
