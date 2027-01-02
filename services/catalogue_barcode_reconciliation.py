"""Safely replace generated 290 placeholders where the owner file has a unique real barcode."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from extensions import db
from models import Business, Product, Store, StoreProduct, SystemSetting
from services.storefront_barcode_scope import visible_storefront_barcodes

MARKER = "denmart_real_barcode_reconciliation_20270102_v1"
_BARCODE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_PLACEHOLDER = re.compile(r"^290\d{9}$")


def _normal_name(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def reconcile_seed_placeholder_barcodes() -> dict:
    """Map exact unique seed names to exact unique allow-listed retail barcodes.

    This updates only Product.barcode (and Product.sku when it is the same old
    placeholder). Product IDs and all linked sales, stock, pricing and history
    remain unchanged. Ambiguous or conflicting records are deliberately skipped.
    """
    root = Path(__file__).resolve().parents[1]
    try:
        owner_rows = json.loads((root / "data" / "denmart-price-update.json").read_text(encoding="utf-8"))
        recovered = json.loads((root / "data" / "denmart_recovered_prices_20261216.json").read_text(encoding="utf-8")).get("records", [])
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("Barcode reconciliation source files are missing or invalid.") from exc

    if not isinstance(owner_rows, list) or not isinstance(recovered, list):
        raise RuntimeError("Barcode reconciliation sources have an unexpected format.")

    visible = set(visible_storefront_barcodes())
    if not visible:
        raise RuntimeError("Storefront barcode allow-list is empty; barcode reconciliation was not run.")

    recovered_names_by_code = defaultdict(set)
    for row in recovered:
        if not isinstance(row, dict):
            continue
        old_code = str(row.get("barcode") or "").strip()
        name_key = _normal_name(row.get("name"))
        if _PLACEHOLDER.fullmatch(old_code) and name_key:
            recovered_names_by_code[old_code].add(name_key)

    owner_by_name = defaultdict(list)
    owner_code_counts = defaultdict(int)
    for row in owner_rows:
        if not isinstance(row, dict):
            continue
        name_key = _normal_name(row.get("name"))
        code = str(row.get("barcode") or "").strip()
        if name_key and code and _BARCODE.fullmatch(code):
            owner_by_name[name_key].append(code)
            owner_code_counts[code] += 1

    # A name is trusted only when it points to exactly one owner barcode, and
    # that barcode is unique in the file and present in the public allow-list.
    target_by_name = {}
    for name_key, codes in owner_by_name.items():
        unique_codes = set(codes)
        if len(unique_codes) == 1:
            code = next(iter(unique_codes))
            if owner_code_counts[code] == 1 and code in visible:
                target_by_name[name_key] = code

    remapped = 0
    skipped = 0
    candidates = 0
    businesses = Business.query.order_by(Business.created_at).all()
    for business in businesses:
        if SystemSetting.query.filter_by(business_id=business.id, key=MARKER).first():
            continue

        # Restrict candidates to this business's existing store-linked products.
        products = (
            Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
            .join(Store, Store.id == StoreProduct.store_id)
            .filter(Store.business_id == business.id)
            .distinct().all()
        )
        for product in products:
            old_code = str(product.barcode or "").strip()
            if not _PLACEHOLDER.fullmatch(old_code):
                continue
            candidates += 1
            product_name_key = _normal_name(product.name)
            recovered_name_keys = recovered_names_by_code.get(old_code, set())
            if len(recovered_name_keys) != 1 or product_name_key not in recovered_name_keys:
                skipped += 1
                continue
            target_code = target_by_name.get(product_name_key)
            if not target_code:
                skipped += 1
                continue

            old_rows = Product.query.filter_by(barcode=old_code).all()
            if len(old_rows) != 1 or old_rows[0].id != product.id:
                skipped += 1
                continue

            conflict = Product.query.filter(
                Product.barcode == target_code,
                Product.id != product.id,
            ).first()
            if conflict:
                skipped += 1
                continue

            product.barcode = target_code
            if str(product.sku or "").strip() == old_code:
                product.sku = target_code
            remapped += 1

        db.session.add(SystemSetting(
            business_id=business.id,
            key=MARKER,
            value=f"Checked {candidates} generated placeholders; safely remapped {remapped}; skipped {skipped} ambiguous or unmatched records.",
        ))

    return {
        "candidates_checked": candidates,
        "remapped": remapped,
        "skipped": skipped,
        "allow_list_size": len(visible),
        "source_name_matches": len(target_by_name),
    }
