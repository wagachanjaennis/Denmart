"""Barcode allow-list for the public online storefront only.

This deliberately does not modify POS, stock, purchasing, or product records.
"""
from functools import lru_cache
import json
import re
from pathlib import Path

from flask import current_app
from models import Product

_BARCODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


@lru_cache(maxsize=1)
def visible_storefront_barcodes():
    path = Path(current_app.root_path) / "data" / "storefront_visible_barcodes.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        values = payload.get("barcodes", []) if isinstance(payload, dict) else []
        return tuple(sorted({str(value).strip() for value in values
                             if _BARCODE_RE.fullmatch(str(value).strip())}))
    except (OSError, ValueError, TypeError):
        current_app.logger.exception("Storefront barcode allow-list could not be loaded")
        return tuple()


def apply_storefront_barcode_scope(query):
    """Restrict a Product-joined public query to the configured barcode list."""
    codes = visible_storefront_barcodes()
    if not codes:
        # Fail closed: a missing allow-list must never expose the full catalogue.
        return query.filter(False)
    return query.filter(Product.barcode.in_(codes))


def synchronize_storefront_online_availability():
    """Set the online channel from the allow-list without changing POS or stock."""
    from models import StoreProduct

    codes = set(visible_storefront_barcodes())
    if not codes:
        raise RuntimeError("Storefront barcode allow-list is missing or empty; refusing to change availability.")
    enabled = disabled = unchanged = 0
    rows = StoreProduct.query.join(Product).yield_per(500)
    for row in rows:
        barcode = str(row.product.barcode or "").strip()
        should_be_online = bool(row.product.status == "ACTIVE" and barcode in codes)
        current = bool(row.available_online)
        if current == should_be_online:
            unchanged += 1
        elif should_be_online:
            row.available_online = True
            enabled += 1
        else:
            row.available_online = False
            disabled += 1
    return {"enabled": enabled, "disabled": disabled, "unchanged": unchanged}
