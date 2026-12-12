#!/usr/bin/env python3
"""Re-run Denmart's existing missing-price / catalogue-baseline migration safely.

The default is a read-only report. Run with --apply only after taking a fresh backup
of the CURRENT live database in Denmart's admin backup page.

Examples (run from the deployed Denmart project directory):
    python scripts/repair_catalogue_sellable.py
    python scripts/repair_catalogue_sellable.py --apply

The repair uses the project's existing 2 Dec 2026 V3 migration. It preserves positive
owner selling prices and stock above reservations, restores valid price-history values,
and uses the existing Kenyan supermarket retail estimator only where prices are absent.
For rows whose stock is zero or not above reservations, V3 applies the owner's existing
50-unit catalogue launch baseline and records an inventory ledger entry. This is a
catalogue baseline, not a physical stocktake. No product photos, advertising campaigns,
cost prices, sales, orders, customers or payment records are modified.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from decimal import Decimal

os.environ["AUTO_INIT_DB"] = "0"

from app import create_app  # noqa: E402
from extensions import db  # noqa: E402
from models import Business, Store, StoreProduct, Product, SystemSetting  # noqa: E402
from bootstrap import _ensure_denmart_catalogue_sellable_v3  # noqa: E402

MARKER_KEY = "denmart_catalogue_sellable_20261202_v3"


def catalogue_snapshot():
    summary = []
    for business in Business.query.order_by(Business.created_at).all():
        stores = Store.query.filter_by(business_id=business.id, is_active=True).order_by(Store.created_at).all()
        for store in stores:
            rows = (StoreProduct.query.join(Product)
                    .filter(StoreProduct.store_id == store.id, Product.status == "ACTIVE")
                    .all())
            counts = Counter()
            for row in rows:
                product = row.product
                if not product or not str(product.name or "").strip() or str(product.name).strip().isdigit():
                    counts["unidentified"] += 1
                    continue
                price = Decimal(str(row.selling_price or 0))
                stock = Decimal(str(row.stock_quantity or 0))
                reserved = Decimal(str(row.reserved_quantity or 0))
                if price > 0:
                    counts["positive_prices"] += 1
                else:
                    counts["missing_prices"] += 1
                if stock <= reserved:
                    counts["needs_stock_baseline"] += 1
                else:
                    counts["stock_above_reservations"] += 1
            marker = SystemSetting.query.filter_by(business_id=business.id, key=MARKER_KEY).first()
            summary.append({
                "business": business.name or business.id,
                "store": store.name or store.code or store.id,
                "counts": counts,
                "marker_present": bool(marker),
            })
    return summary


def print_snapshot(snapshot, heading):
    print(f"\n{heading}")
    if not snapshot:
        print("  No active Denmart businesses/stores were found.")
        return
    for item in snapshot:
        print(f"  {item['business']} / {item['store']}")
        for key in ("positive_prices", "missing_prices", "stock_above_reservations", "needs_stock_baseline", "unidentified"):
            value = item["counts"].get(key, 0)
            if value:
                print(f"    {key.replace('_', ' ')}: {value}")
        print(f"    V3 migration marker present: {'yes' if item['marker_present'] else 'no'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Run and commit the existing V3 repair. Without this flag, only report current values.")
    args = parser.parse_args()

    if not os.environ.get("DATABASE_URL", "").strip():
        print("DATABASE_URL is not set; refusing to use the local default database.", file=sys.stderr)
        return 2

    app = create_app()
    with app.app_context():
        before = catalogue_snapshot()
        print_snapshot(before, "CURRENT LIVE DATABASE SNAPSHOT")
        if not args.apply:
            print("\nDRY RUN ONLY: no database changes were made. Take a fresh live backup, then re-run with --apply to repair.")
            return 0

        affected_business_ids = set()
        for business in Business.query.order_by(Business.created_at).all():
            store_ids = [row.id for row in Store.query.filter_by(business_id=business.id, is_active=True).all()]
            if not store_ids:
                continue
            rows = (StoreProduct.query.join(Product)
                    .filter(StoreProduct.store_id.in_(store_ids), Product.status == "ACTIVE")
                    .all())
            needs_repair = False
            for row in rows:
                product = row.product
                if not product or not str(product.name or "").strip() or str(product.name).strip().isdigit():
                    continue
                price = Decimal(str(row.selling_price or 0))
                stock = Decimal(str(row.stock_quantity or 0))
                reserved = Decimal(str(row.reserved_quantity or 0))
                if price <= 0 or stock <= reserved:
                    needs_repair = True
                    break
            if needs_repair:
                affected_business_ids.add(str(business.id))
                # Remove only this migration's once-only guard so its existing
                # idempotent logic can repair rows that became incomplete later.
                SystemSetting.query.filter_by(business_id=business.id, key=MARKER_KEY).delete(synchronize_session=False)

        if not affected_business_ids:
            print("\nNo missing prices or zero/fully-reserved stock rows were found. Nothing was changed.")
            db.session.rollback()
            return 0

        db.session.commit()
        try:
            _ensure_denmart_catalogue_sellable_v3()
        except Exception:
            db.session.rollback()
            raise

        after = catalogue_snapshot()
        print_snapshot(after, "AFTER REPAIR")
        print("\nAPPLIED: the existing V3 catalogue repair has completed.")
        print("Positive owner prices and stock above reservations are preserved.")
        print("Missing prices use valid price history or the project's Kenyan retail estimator.")
        print("Zero/fully-reserved stock rows receive the existing owner-requested 50-unit launch baseline, ledgered for review.")
        print("No product photos or advertisement campaign settings were changed.")
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Catalogue repair failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
