"""Restore only missing Denmart retail prices from the saved 12 Dec 2026 map.

This is deliberately narrow and additive: it never replaces a database and never
changes costs, stock, availability, images, product names, orders, or sales.
"""
from __future__ import annotations

import json
import logging
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import update

from extensions import db
from models import Business, Store, Product, StoreProduct, PriceHistory, now

logger = logging.getLogger(__name__)
PRICE_MAP_PATH = Path(__file__).resolve().parents[1] / "data" / "denmart_recovered_prices_20261212.json"
PRICE_SOURCE = "DENMART_SAVED_ESTIMATE_20261212"


def _key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _barcode(value: object) -> str:
    return _key(value)


def _identity(record_or_product) -> tuple[str, str, str, str] | None:
    values = (
        _key(getattr(record_or_product, "name", None) if not isinstance(record_or_product, dict)
             else record_or_product.get("name")),
        _key(getattr(record_or_product, "brand", None) if not isinstance(record_or_product, dict)
             else record_or_product.get("brand")),
        _key(getattr(record_or_product, "pack_size", None) if not isinstance(record_or_product, dict)
             else record_or_product.get("pack_size")),
        _key(getattr(record_or_product, "unit", None) if not isinstance(record_or_product, dict)
             else record_or_product.get("unit")),
    )
    # A full identity is required for fallback matching; no fuzzy/name-only match.
    return values if all(values) else None


def _load_records() -> list[dict]:
    if not PRICE_MAP_PATH.is_file():
        logger.warning("Denmart saved price map is missing: %s", PRICE_MAP_PATH)
        return []
    with PRICE_MAP_PATH.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload.get("version") != "2026-12-12-denmart-starter-prices-v1":
        raise ValueError("Denmart saved price map version is not recognized.")
    records = payload.get("records")
    if not isinstance(records, list) or len(records) != 1298:
        raise ValueError("Denmart saved price map is incomplete; expected all 1,298 reviewed catalogue rows.")
    barcodes = [_barcode(row.get("barcode")) for row in records if isinstance(row, dict)]
    if len(barcodes) != len(records) or len(set(barcodes)) != len(records) or not all(barcodes):
        raise ValueError("Denmart saved price map contains missing or duplicate product barcodes.")
    return records


def recover_missing_prices() -> dict:
    """Fill only zero/missing MAIN-and-branch prices for exact Denmart matches.

    Exact barcode is preferred. If no barcode match exists, all four identity
    fields (name, brand, pack size, unit) must match uniquely. Existing positive
    branch prices are always retained.
    """
    records = _load_records()
    if not records:
        return {"updated": 0, "preserved": 0, "unmatched": 0, "message": "No saved price map available."}

    businesses = [b for b in Business.query.all()
                  if "denmart" in str(b.name or "").casefold()
                  or "denmart" in str(b.legal_name or "").casefold()]
    if not businesses:
        all_businesses = Business.query.all()
        if len(all_businesses) == 1:
            businesses = all_businesses
        else:
            return {"updated": 0, "preserved": 0, "unmatched": len(records),
                    "message": "No unique Denmart business was identified; no prices changed."}

    summary = {"updated": 0, "preserved": 0, "unmatched": 0,
               "ambiguous": 0, "matched_products": 0, "branches": 0}

    try:
        for business in businesses:
            stores = (Store.query.filter_by(business_id=business.id, is_active=True)
                      .order_by(Store.created_at.asc()).all())
            if not stores:
                continue
            # Main storefront is the source branch; update any other existing branch
            # only when its own matching StoreProduct row is currently unpriced.
            primary = next((s for s in stores if str(s.code or "").upper() == "MAIN"), None)
            if primary is None:
                primary = next((s for s in stores if str(s.code or "").upper() == "TOLL"), None)
            if primary is None:
                primary = stores[0]
            ordered_stores = [primary] + [s for s in stores if s.id != primary.id]
            store_ids = [s.id for s in ordered_stores]
            summary["branches"] += len(store_ids)

            pairs = (db.session.query(Product, StoreProduct)
                     .join(StoreProduct, StoreProduct.product_id == Product.id)
                     .filter(StoreProduct.store_id.in_(store_ids), Product.status == "ACTIVE")
                     .all())
            products_by_id: dict[str, Product] = {}
            rows_by_product: dict[str, list[StoreProduct]] = {}
            by_barcode: dict[str, dict[str, Product]] = {}
            by_identity: dict[tuple[str, str, str, str], dict[str, Product]] = {}
            for product, row in pairs:
                product_id = str(product.id)
                products_by_id[product_id] = product
                rows_by_product.setdefault(product_id, []).append(row)
                barcode = _barcode(product.barcode)
                if barcode:
                    by_barcode.setdefault(barcode, {})[product_id] = product
                identity = _identity(product)
                if identity:
                    by_identity.setdefault(identity, {})[product_id] = product

            matched_ids: set[str] = set()
            for record in records:
                if not isinstance(record, dict):
                    summary["unmatched"] += 1
                    continue
                barcode = _barcode(record.get("barcode"))
                candidates = by_barcode.get(barcode, {}) if barcode else {}
                if len(candidates) == 0:
                    identity = _identity(record)
                    candidates = by_identity.get(identity, {}) if identity else {}
                if len(candidates) != 1:
                    if len(candidates) > 1:
                        summary["ambiguous"] += 1
                    else:
                        summary["unmatched"] += 1
                    continue

                product_id, _product = next(iter(candidates.items()))
                matched_ids.add(product_id)
                try:
                    new_price = Decimal(str(record.get("selling_price", "0"))).quantize(Decimal("0.01"))
                except (InvalidOperation, ValueError, TypeError):
                    summary["unmatched"] += 1
                    continue
                if new_price <= 0 or new_price >= Decimal("50000"):
                    summary["unmatched"] += 1
                    continue

                for row in rows_by_product.get(product_id, []):
                    current = Decimal(str(row.selling_price or 0))
                    if current > 0:
                        summary["preserved"] += 1
                        continue
                    result = db.session.execute(
                        update(StoreProduct)
                        .where(StoreProduct.id == row.id, StoreProduct.selling_price <= 0)
                        .values(selling_price=new_price, updated_at=now())
                        .execution_options(synchronize_session=False)
                    )
                    if result.rowcount == 1:
                        basis = str(record.get("basis") or "Saved Denmart retail estimate")
                        reason = ("Restored missing price from the saved Denmart 12 Dec 2026 starter-price map. "
                                  + basis)[:240]
                        db.session.add(PriceHistory(
                            store_product_id=row.id,
                            old_price=current,
                            new_price=new_price,
                            reason=reason,
                            source=PRICE_SOURCE,
                        ))
                        summary["updated"] += 1
                    else:
                        # Another worker may have filled it first; count it as retained.
                        summary["preserved"] += 1
            summary["matched_products"] += len(matched_ids)

        if summary["updated"]:
            db.session.commit()
        else:
            db.session.rollback()
        logger.info("Denmart saved price recovery: %s", summary)
        return summary
    except Exception:
        db.session.rollback()
        logger.exception("Denmart saved price recovery failed; no partial price update was retained")
        raise
