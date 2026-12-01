#!/usr/bin/env python3
"""Rebuild the real-photo discovery queue from the CURRENT Denmart database.

Only ACTIVE products without an image source already served by the storefront are
queued. Existing product/gallery photos, local photos and exact curated fallbacks
are deliberately excluded. The top of the queue prioritises products already priced
and available for online sale. This script writes metadata only; it never mutates the
catalogue or replaces an existing photo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from models import Category, Product, ProductImage, StoreProduct  # noqa: E402
from bootstrap import bootstrap_database  # noqa: E402
from services.product_images import has_public_product_image, is_data_image_url  # noqa: E402

INDEX_PATH = ROOT / "data" / "catalogue_product_index.json"
PRIORITY_PATH = ROOT / "data" / "catalogue_image_priority.json"


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def key_for(product) -> str:
    barcode = re.sub(r"[^A-Za-z0-9_-]", "", clean(product.barcode))
    if barcode:
        return barcode
    digest = hashlib.sha256(f"{product.id}|{product.name}|{product.brand or ''}".encode("utf-8")).hexdigest()[:20]
    return f"name-{digest}"


def valid_image_value(value: str) -> bool:
    value = clean(value)
    if not value or value == "__DENMART_IMAGE_REMOVED__":
        return False
    if is_data_image_url(value):
        return True
    if value.startswith(("https://", "http://")):
        # Existing external image URLs are treated as customer-facing assets and are
        # not changed by this missing-photo pass.
        return True
    if value.startswith("/static/"):
        path_part = value.split("?", 1)[0].removeprefix("/static/")
        candidate = (ROOT / "static" / path_part).resolve()
        try:
            candidate.relative_to((ROOT / "static").resolve())
            return candidate.is_file() and candidate.stat().st_size > 0
        except ValueError:
            return False
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=500, help="Maximum missing products to put in the photo-discovery queue")
    args = parser.parse_args()
    limit = max(1, min(2000, int(args.limit)))

    with app.app_context():
        bootstrap_database()
        products = Product.query.order_by(Product.name).all()
        categories = {str(row.id): row for row in Category.query.all()}
        image_rows = ProductImage.query.all()
        rows_by_product: dict[str, list[ProductImage]] = {}
        for row in image_rows:
            rows_by_product.setdefault(str(row.product_id), []).append(row)

        store_rows = StoreProduct.query.all()
        store_by_product: dict[str, list[StoreProduct]] = {}
        for row in store_rows:
            store_by_product.setdefault(str(row.product_id), []).append(row)

        index_products = {}
        missing = []
        already_has_photo = 0
        inactive = 0
        for product in products:
            pid = str(product.id)
            category = categories.get(str(product.category_id)) if product.category_id else None
            product_stores = store_by_product.get(pid, [])
            max_price = max((float(row.selling_price or 0) for row in product_stores), default=0.0)
            online = any(bool(row.available_online) and bool(row.is_available) and float(row.selling_price or 0) > 0 for row in product_stores)
            index_products[pid] = {
                "product_id": pid,
                "barcode": clean(product.barcode),
                "sku": clean(product.sku),
                "name": clean(product.name),
                "brand": clean(product.brand),
                "pack_size": clean(product.pack_size),
                "category": clean(category.name if category else ""),
                "status": clean(product.status),
            }

            if clean(product.status).upper() != "ACTIVE":
                inactive += 1
                continue

            has_db_image = valid_image_value(product.image_url)
            if not has_db_image:
                has_db_image = any(valid_image_value(row.image_url) for row in rows_by_product.get(pid, []))
            if not has_db_image:
                # Also honour the public site's manifest, barcode fallbacks and exact
                # curated source map. If it already renders an image, leave it alone.
                try:
                    has_db_image = bool(has_public_product_image(product))
                except Exception:
                    has_db_image = False
            if has_db_image:
                already_has_photo += 1
                continue

            # Prioritise products customers can buy today; unpriced records are still
            # eligible later so images can be ready when their prices are verified.
            priority_group = 0 if online else (1 if max_price > 0 else 2)
            missing.append({
                **index_products[pid],
                "rank": 0,
                "cache_key": key_for(product),
                "selling_price": round(max_price, 2),
                "available_online": online,
                "priority_group": priority_group,
            })

        missing.sort(key=lambda item: (
            item["priority_group"],
            0 if item.get("barcode") else 1,
            item.get("category", "").casefold(),
            item.get("name", "").casefold(),
            item.get("product_id", ""),
        ))
        selected = missing[:limit]
        for i, item in enumerate(selected, 1):
            item["rank"] = i

        INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        INDEX_PATH.write_text(json.dumps({
            "version": "2026-12-01-current-db-index-v1",
            "product_count": len(index_products),
            "products": index_products,
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        PRIORITY_PATH.write_text(json.dumps({
            "version": "2026-12-01-current-db-missing-photo-queue-v1",
            "source": "current Denmart database",
            "requested_target": 200,
            "candidate_missing_count": len(missing),
            "selected_count": len(selected),
            "already_has_photo_skipped": already_has_photo,
            "inactive_skipped": inactive,
            "priority_products": selected,
        }, indent=2, ensure_ascii=False), encoding="utf-8")

        print(json.dumps({
            "database_products": len(products),
            "active_products_missing_photo": len(missing),
            "queued_for_discovery": len(selected),
            "existing_photos_left_untouched": already_has_photo,
            "inactive_products_skipped": inactive,
            "prioritises_priced_and_online_available": True,
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
