#!/usr/bin/env python3
"""One-time post-deploy migration for the central barcode catalogue.

Run without arguments for a read-only dry run. Pass --apply only after taking a
production database backup and reviewing the dry-run report.

The migration uses unique exact product-name matches from the supplied latest
price file, never guesses a barcode, centralises existing saved photos, and
switches only the online availability flag. POS, physical stock, prices, costs,
purchases, sales, orders and payments are not changed.
"""
from __future__ import annotations

import base64
import json
import re
import sys
from io import BytesIO
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageOps
from app import app
from extensions import db
from models import Category, Product, ProductAlias, ProductImage, StoreProduct
from services.product_images import IMAGE_REMOVED_SENTINEL, data_url_to_bytes

CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalise_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def safe_file_part(value: str) -> str:
    result = re.sub(r"[^A-Za-z0-9_-]", "-", str(value or ""))[:70].strip("-")
    return result or "unknown-product"


def source_image_bytes(raw: str):
    """Read only a saved data image or a local file inside this project's static tree."""
    value = str(raw or "").strip()
    if not value or value == IMAGE_REMOVED_SENTINEL:
        return None
    if value.startswith("data:image/"):
        decoded = data_url_to_bytes(value)
        return decoded[0] if decoded else None
    if not value.startswith("/static/"):
        return None
    static_root = (ROOT / "static").resolve()
    candidate = (ROOT / value.split("?", 1)[0].lstrip("/")).resolve()
    try:
        candidate.relative_to(static_root)
    except ValueError:
        return None
    if not candidate.is_file() or candidate.stat().st_size <= 0:
        return None
    try:
        return candidate.read_bytes()
    except OSError:
        return None


def to_webp_bytes(raw: bytes) -> bytes:
    source = Image.open(BytesIO(raw))
    source = ImageOps.exif_transpose(source).convert("RGBA")
    source.thumbnail((760, 760), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (800, 800), "white")
    canvas.paste(source, ((800-source.width)//2, (800-source.height)//2), source)
    output = BytesIO()
    canvas.save(output, format="WEBP", quality=82, method=6, optimize=True)
    return output.getvalue()


def main() -> int:
    apply_changes = "--apply" in sys.argv[1:]
    allowlist_payload = read_json(ROOT / "data" / "storefront_visible_barcodes.json")
    assignment_payload = read_json(ROOT / "data" / "arrival_barcode_assignments.json")
    price_rows = read_json(ROOT / "data" / "denmart-price-update.json")
    allowlist = {str(code).strip() for code in allowlist_payload.get("barcodes", [])
                 if CODE_RE.fullmatch(str(code).strip())}
    arrival_assignments = assignment_payload.get("confirmed_assignments", {})
    if not allowlist:
        raise SystemExit("Refusing to continue: barcode allow-list is empty or missing.")

    # Accept a source product name only when it maps to one barcode and that barcode
    # maps back to one source product name. Duplicate/ambiguous rows stay unresolved.
    source_codes_by_name = defaultdict(set)
    source_names_by_code = defaultdict(set)
    for row in price_rows:
        code = str(row.get("barcode") or "").strip()
        name = str(row.get("name") or "").strip()
        key = normalise_name(name)
        if key and CODE_RE.fullmatch(code) and code in allowlist:
            source_codes_by_name[key].add(code)
            source_names_by_code[code].add(key)
    unique_source = {
        name: next(iter(codes))
        for name, codes in source_codes_by_name.items()
        if len(codes) == 1 and len(source_names_by_code[next(iter(codes))]) == 1
    }

    counts = {
        "allowlisted_barcodes": len(allowlist),
        "source_price_rows": len(price_rows),
        "unique_source_name_barcode_pairs": len(unique_source),
        "products_barcode_assigned": 0,
        "products_barcode_already_correct": 0,
        "products_barcode_conflicts": 0,
        "source_rows_without_unique_product": 0,
        "arrival_products_linked": 0,
        "arrival_barcode_conflicts": 0,
        "arrival_image_rows_added_or_updated": 0,
        "arrival_aliases_removed": 0,
        "obsolete_categories_disabled": 0,
        "existing_images_centralised": 0,
        "existing_images_already_central": 0,
        "existing_images_without_local_source": 0,
        "storefront_rows_enabled": 0,
        "storefront_rows_disabled": 0,
        "storefront_rows_unchanged": 0,
    }
    conflicts = []
    missing_products = []
    root_images = ROOT / "static" / "catalogue" / "products" / "by-barcode"

    with app.app_context():
        products = Product.query.order_by(Product.name.asc()).all()
        products_by_name = defaultdict(list)
        code_owners = defaultdict(list)
        for product in products:
            key = normalise_name(product.name)
            if key:
                products_by_name[key].append(product)
            existing_code = str(product.barcode or "").strip()
            if existing_code:
                code_owners[existing_code].append(product)

        # Resolve all unique exact-name product records in the latest supplied list.
        # Replace a stale code only when it is not itself in the current allow-list.
        for name_key, barcode in unique_source.items():
            candidates = products_by_name.get(name_key, [])
            if len(candidates) != 1:
                # An exact code already owned by one product is still valid evidence.
                by_code = code_owners.get(barcode, [])
                if len(candidates) == 0 and len(by_code) == 1:
                    counts["products_barcode_already_correct"] += 1
                else:
                    counts["source_rows_without_unique_product"] += 1
                    if len(missing_products) < 250:
                        missing_products.append({"product_name_key": name_key,
                                                 "barcode": barcode,
                                                 "reason": "No unique exact-name product record."})
                continue

            product = candidates[0]
            old_code = str(product.barcode or "").strip()
            if old_code == barcode:
                counts["products_barcode_already_correct"] += 1
                continue
            owner_rows = [row for row in code_owners.get(barcode, []) if row.id != product.id]
            if owner_rows or (old_code and old_code in allowlist):
                counts["products_barcode_conflicts"] += 1
                if len(conflicts) < 500:
                    conflicts.append({"product": product.name, "current_barcode": old_code,
                                      "requested_barcode": barcode,
                                      "reason": ("Requested barcode already belongs to another product."
                                                 if owner_rows else
                                                 "Current barcode is also in the supplied allow-list; kept unchanged.")})
                continue
            product.barcode = barcode
            if old_code:
                code_owners[old_code] = [row for row in code_owners.get(old_code, []) if row.id != product.id]
            code_owners[barcode].append(product)
            counts["products_barcode_assigned"] += 1

        # Link only the five former-arrival photos with unique saved aliases and exact
        # product-list evidence. The other photos remain unlinked pending confirmation.
        for filename, info in arrival_assignments.items():
            barcode = str(info.get("barcode") or "").strip()
            if not CODE_RE.fullmatch(barcode) or barcode not in allowlist:
                counts["arrival_barcode_conflicts"] += 1
                conflicts.append({"file": filename, "barcode": barcode,
                                  "reason": "Arrival barcode is not in the supplied allow-list."})
                continue
            marker = f"__DENMART_NEW_ARRIVAL__:{filename}"
            aliases = ProductAlias.query.filter_by(alias=marker, alias_type="NEW_ARRIVAL_ASSET").all()
            product_ids = {row.product_id for row in aliases}
            if len(product_ids) != 1:
                counts["arrival_barcode_conflicts"] += 1
                conflicts.append({"file": filename, "barcode": barcode,
                                  "reason": f"Expected one exact photo-alias product; found {len(product_ids)}."})
                continue
            product = db.session.get(Product, next(iter(product_ids)))
            if not product:
                counts["arrival_barcode_conflicts"] += 1
                conflicts.append({"file": filename, "barcode": barcode, "reason": "Alias product no longer exists."})
                continue
            owner_rows = Product.query.filter(Product.barcode == barcode, Product.id != product.id).all()
            if owner_rows:
                counts["arrival_barcode_conflicts"] += 1
                conflicts.append({"file": filename, "barcode": barcode,
                                  "reason": f"Barcode already belongs to product {owner_rows[0].id}."})
                continue
            product.barcode = barcode
            image_url = f"/static/catalogue/products/by-barcode/{barcode}.webp"
            product.image_url = image_url
            image_row = ProductImage.query.filter_by(product_id=product.id, image_url=image_url).first()
            if image_row is None:
                image_row = ProductImage(product_id=product.id, image_url=image_url,
                                         thumbnail_url=image_url, alt_text=product.name,
                                         source_type="BARCODE_CATALOGUE", sort_order=0, is_primary=True)
                db.session.add(image_row)
            else:
                image_row.alt_text = product.name
                image_row.source_type = "BARCODE_CATALOGUE"
                image_row.is_primary = True
            counts["arrival_image_rows_added_or_updated"] += 1
            counts["arrival_products_linked"] += 1

        # Remove only implementation marker aliases; normal search aliases remain.
        arrival_aliases = ProductAlias.query.filter_by(alias_type="NEW_ARRIVAL_ASSET").all()
        counts["arrival_aliases_removed"] = len(arrival_aliases)
        for row in arrival_aliases:
            db.session.delete(row)

        # Centralise existing database-backed product images. A current barcode photo
        # in the central directory wins; otherwise copy the saved local/data image to
        # a barcode filename, or to a pending filename when the product lacks a code.
        products = Product.query.all()
        for product in products:
            if str(product.image_url or "").strip() == IMAGE_REMOVED_SENTINEL:
                continue
            barcode = str(product.barcode or "").strip()
            published_code = barcode if barcode in allowlist and CODE_RE.fullmatch(barcode) else ""
            if published_code:
                filename = f"{published_code}.webp"
                source_type = "BARCODE_CATALOGUE"
            else:
                filename = f"PENDING-BARCODE-DB-{safe_file_part(product.id)}.webp"
                source_type = "PENDING_BARCODE"
            destination = root_images / filename
            image_url = f"/static/catalogue/products/by-barcode/{filename}"

            image_rows = (ProductImage.query.filter_by(product_id=product.id)
                          .order_by(ProductImage.is_primary.desc(), ProductImage.sort_order.asc()).all())
            if destination.is_file() and destination.stat().st_size > 0:
                counts["existing_images_already_central"] += 1
                image_bytes = None
            else:
                candidates = [str(product.image_url or "").strip()]
                candidates.extend(str(row.image_url or "").strip() for row in image_rows)
                image_bytes = next((content for content in (source_image_bytes(value) for value in candidates)
                                    if content), None)
                if image_bytes:
                    counts["existing_images_centralised"] += 1
                    if apply_changes:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(to_webp_bytes(image_bytes))
                else:
                    counts["existing_images_without_local_source"] += 1
                    continue

            # Point the persistent product/gallery records at the central file.
            product.image_url = image_url
            if image_rows:
                primary = image_rows[0]
                primary.image_url = image_url
                primary.thumbnail_url = image_url
                primary.alt_text = product.name
                primary.source_type = source_type
                primary.is_primary = True
                primary.sort_order = 0
                for extra in image_rows[1:]:
                    db.session.delete(extra)
            else:
                db.session.add(ProductImage(product_id=product.id, image_url=image_url,
                                            thumbnail_url=image_url, alt_text=product.name,
                                            source_type=source_type, sort_order=0, is_primary=True))

        # Deactivate a legacy category if one exists; no new arrival category is seeded.
        obsolete_categories = Category.query.filter(db.func.lower(Category.name) == "new arrivals").all()
        counts["obsolete_categories_disabled"] = len([row for row in obsolete_categories if row.is_active])
        for row in obsolete_categories:
            row.is_active = False

        # Only storefront online availability changes. is_available, POS and stock
        # are deliberately untouched; the existing public query still checks them.
        for row in StoreProduct.query.join(Product).yield_per(500):
            barcode = str(row.product.barcode or "").strip()
            should_be_online = bool(row.product.status == "ACTIVE" and barcode in allowlist)
            previous = bool(row.available_online)
            if previous == should_be_online:
                counts["storefront_rows_unchanged"] += 1
            elif should_be_online:
                row.available_online = True
                counts["storefront_rows_enabled"] += 1
            else:
                row.available_online = False
                counts["storefront_rows_disabled"] += 1

        report = {"mode": "APPLY" if apply_changes else "DRY RUN", **counts,
                  "barcode_conflicts": conflicts, "unresolved_product_rows": missing_products}
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if apply_changes:
            db.session.commit()
            print("Committed. POS availability, physical stock, selling prices and costs were not modified.")
        else:
            db.session.rollback()
            print("Dry run only. No database/file changes were committed; take a backup before --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
