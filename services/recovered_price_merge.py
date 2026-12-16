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
PRICE_MAP_PATH = Path(__file__).resolve().parents[1] / "data" / "denmart_recovered_prices_20261216.json"
PRICE_SOURCE = "DENMART_MARKET_ALIGNED_20261216"
OBSERVED_PRICE_SOURCE = "DENMART_RETAIL_OBSERVED_20261216"
# Only these known system-created price-history sources may be refreshed by a
# newer exact retailer observation. Manual/owner history is intentionally excluded.
AUTO_MANAGED_PRICE_SOURCES = {
    PRICE_SOURCE,
    OBSERVED_PRICE_SOURCE,
    "DENMART_MARKET_ESTIMATE",
    "DENMART_RETAIL_OBSERVED_20261215",
    "DENMART_MARKET_ALIGNED_20261216",
    "DENMART_MARKET_ESTIMATE",
    "MARKET_STARTER_ESTIMATE_2026-12-01",
    "MARKET_STARTER_ESTIMATE_2026-12-02_V3",
    "BRANCH_CATALOGUE_PRICE_COPY",
    "BRANCH_CATALOGUE_PRICE_COPY_V3",
}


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
    if payload.get("version") not in {"2026-12-15-denmart-market-reference-v2", "2026-12-16-denmart-market-reference-v3"}:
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
    fields (name, brand, pack size, unit) must match uniquely. Positive manual
    prices and positive prices without a known system-history source are retained.
    A newer exact retailer observation may refresh an earlier system-generated
    starter estimate for that same barcode.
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

    summary = {"updated": 0, "refreshed_estimates": 0, "preserved": 0, "unmatched": 0,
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

            # Read the latest price history for the branch rows once. This is what
            # lets a fresh observed quote replace an older *automatic* estimate
            # while leaving manual/owner-entered prices alone.
            row_ids = [row.id for _product, row in pairs]
            latest_history_by_row: dict[str, PriceHistory] = {}
            if row_ids:
                history_rows = (PriceHistory.query
                                .filter(PriceHistory.store_product_id.in_(row_ids))
                                .order_by(PriceHistory.created_at.desc())
                                .all())
                for history in history_rows:
                    latest_history_by_row.setdefault(str(history.store_product_id), history)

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
                record_source = str(record.get("price_source") or PRICE_SOURCE).strip()[:64] or PRICE_SOURCE
                basis = str(record.get("basis") or "Saved Denmart retail estimate")

                for row in rows_by_product.get(product_id, []):
                    current = Decimal(str(row.selling_price or 0))
                    latest_history = latest_history_by_row.get(str(row.id))
                    # Refresh only values that carry a system-generated price-history
                    # source. Any manually-entered/owner price history is preserved.
                    refresh_estimate = (
                        current > 0
                        and latest_history is not None
                        and str(latest_history.source or "") in AUTO_MANAGED_PRICE_SOURCES
                    )
                    if current > 0 and (not refresh_estimate or current == new_price):
                        summary["preserved"] += 1
                        continue

                    price_guard = (StoreProduct.selling_price == current) if refresh_estimate else (StoreProduct.selling_price <= 0)
                    result = db.session.execute(
                        update(StoreProduct)
                        .where(StoreProduct.id == row.id, price_guard)
                        .values(selling_price=new_price, updated_at=now())
                        .execution_options(synchronize_session="fetch")
                    )
                    if result.rowcount == 1:
                        if refresh_estimate:
                            reason = ("Refreshed an earlier system-generated estimate with the 16 December 2026 barcode-matched Kenyan market reference. "
                                      + basis)[:240]
                            summary["refreshed_estimates"] += 1
                        else:
                            reason = ("Restored missing price from the Denmart barcode-matched market reference map. "
                                      + basis)[:240]
                        db.session.add(PriceHistory(
                            store_product_id=row.id,
                            old_price=current,
                            new_price=new_price,
                            reason=reason,
                            source=record_source,
                        ))
                        summary["updated"] += 1
                    else:
                        # Another worker may have filled or changed this price first.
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
