#!/usr/bin/env python3
"""Repair zero-priced Denmart catalogue rows in the CURRENT Render database.

Run from the deployed project root / Render Shell:
    python scripts/repair_live_catalogue_prices.py          # dry run only
    python scripts/repair_live_catalogue_prices.py --apply  # backup, then repair

The script does not restore a database. It reuses the repository's established
V3 Denmart/Kenyan retail price-recovery routine. Existing positive selling
prices and valid recent price-history values take precedence. Costs, images,
advertisements, customers, orders, sales and payments are not edited.

The existing V3 routine also applies the owner's previously requested
50-unit launch baseline to rows whose stock does not exceed reservations.
That quantity is a launch baseline, NOT a physical stocktake; verify stock
before accepting and fulfilling real customer orders.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

# Running a file inside scripts/ does not reliably put the repository root on
# sys.path. Add it explicitly so `from app import app` works in Render Shell.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Do not let importing app.py invoke the full application bootstrap. This
# command calls only the explicitly requested catalogue-recovery helper.
os.environ["AUTO_INIT_DB"] = "0"
if not os.environ.get("DATABASE_URL", "").strip():
    print("DATABASE_URL is not set. Stop: run this inside the Render Shell for the service hosting denmart.co.ke.", file=sys.stderr)
    raise SystemExit(2)

from sqlalchemy import select, or_  # noqa: E402
from app import app as flask_app  # noqa: E402
from extensions import db  # noqa: E402
from models import (  # noqa: E402
    Business, Category, Product, ProductImage, PriceHistory, Store, StoreProduct, SystemSetting,
)
from services.market_price_estimates import estimate_market_retail_price  # noqa: E402
from bootstrap import _ensure_denmart_catalogue_sellable_v3  # noqa: E402

MARKER_KEY = "denmart_catalogue_sellable_20261202_v3"


def money(value) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal("0")


def snapshot():
    report = []
    for business in Business.query.order_by(Business.created_at).all():
        stores = (Store.query.filter_by(business_id=business.id, is_active=True)
                  .order_by(Store.created_at).all())
        category_rows = Category.query.filter_by(business_id=business.id).all()
        categories = {str(row.id): str(row.name or "") for row in category_rows}
        category_ids = [str(row.id) for row in category_rows]
        linked_ids = [value[0] for value in
                      db.session.query(StoreProduct.product_id).join(Store)
                      .filter(Store.business_id == business.id).distinct().all()]
        product_scope = []
        if category_ids:
            product_scope.extend((Product.category_id.in_(category_ids),
                                  Product.subcategory_id.in_(category_ids)))
        if linked_ids:
            product_scope.append(Product.id.in_(linked_ids))
        eligible_products = (Product.query.filter(Product.status == "ACTIVE")
                             .filter(or_(*product_scope) if product_scope else False).all())
        eligible_ids = {str(product.id) for product in eligible_products
                        if product and str(product.name or "").strip()
                        and not str(product.name or "").strip().isdigit()}

        for store in stores:
            rows = (StoreProduct.query.join(Product)
                    .filter(StoreProduct.store_id == store.id, Product.status == "ACTIVE")
                    .all())
            counts = Counter()
            estimates = []
            history_restorable = 0
            unidentified = []
            row_product_ids = {str(row.product_id) for row in rows}
            counts["unlinked_products"] = len(eligible_ids - row_product_ids)
            row_ids = [row.id for row in rows]
            history_by_row = {}
            if row_ids:
                history_rows = (PriceHistory.query
                                .filter(PriceHistory.store_product_id.in_(row_ids))
                                .order_by(PriceHistory.created_at.desc()).all())
                for history in history_rows:
                    history_by_row.setdefault(str(history.store_product_id), history)
            for row in rows:
                product = row.product
                if not product or not str(product.name or "").strip() or str(product.name).strip().isdigit():
                    counts["unidentified"] += 1
                    unidentified.append(str(getattr(product, "name", "(missing product)")))
                    continue
                price = money(row.selling_price)
                stock = money(row.stock_quantity)
                reserved = money(row.reserved_quantity)
                if price > 0:
                    counts["positive_prices"] += 1
                else:
                    counts["missing_prices"] += 1
                    history = history_by_row.get(str(row.id))
                    history_price = money(history.new_price) if history is not None else Decimal("0")
                    history_source = str(history.source or "").upper() if history is not None else ""
                    history_reason = str(history.reason or "").casefold() if history is not None else ""
                    can_restore = (history_price > 0 and history_price < Decimal("50000")
                                   and history_source != "DATA_QUALITY_QUARANTINE"
                                   and "unverified" not in history_reason
                                   and "quarantine" not in history_reason)
                    if can_restore:
                        history_restorable += 1
                    else:
                        category_id = str(product.subcategory_id or product.category_id or "")
                        suggested, _method = estimate_market_retail_price(
                            product, categories.get(category_id, "")
                        )
                        if suggested and money(suggested) > 0:
                            estimates.append(money(suggested))
                        else:
                            counts["unpriced_identity"] += 1
                if stock > reserved:
                    counts["stock_above_reservations"] += 1
                else:
                    counts["needs_stock_baseline"] += 1
                if not row.is_available:
                    counts["disabled"] += 1
                if not row.available_online:
                    counts["online_disabled"] += 1
                if not row.available_pos:
                    counts["pos_disabled"] += 1

            marker = SystemSetting.query.filter_by(
                business_id=business.id, key=MARKER_KEY
            ).first()
            image_count = (ProductImage.query.join(Product)
                           .join(StoreProduct, StoreProduct.product_id == Product.id)
                           .filter(StoreProduct.store_id == store.id).count())
            advert_count = SystemSetting.query.filter(
                SystemSetting.business_id == business.id,
                or_(SystemSetting.key.ilike("%advert%"),
                    SystemSetting.key.ilike("%campaign%"))
            ).count()
            report.append({
                "business": business.name or business.id,
                "business_id": str(business.id),
                "store": store.name or store.code or store.id,
                "store_id": str(store.id),
                "counts": counts,
                "marker_present": bool(marker),
                "estimate_count": len(estimates),
                "history_restorable_count": history_restorable,
                "estimate_min": min(estimates) if estimates else None,
                "estimate_max": max(estimates) if estimates else None,
                "image_count": image_count,
                "advert_setting_count": advert_count,
                "unidentified": unidentified[:8],
            })
    return report


def print_report(items, heading):
    print(f"\n{heading}")
    if not items:
        print("  No active businesses/stores were found.")
        return
    for item in items:
        c = item["counts"]
        print(f"  {item['business']} / {item['store']}")
        print(f"    positive selling prices: {c.get('positive_prices', 0)}")
        print(f"    missing selling prices: {c.get('missing_prices', 0)}")
        print(f"    stock at/below reservations: {c.get('needs_stock_baseline', 0)}")
        print(f"    disabled / online-disabled / POS-disabled: "
              f"{c.get('disabled', 0)} / {c.get('online_disabled', 0)} / {c.get('pos_disabled', 0)}")
        print(f"    unidentified active products: {c.get('unidentified', 0)}")
        print(f"    active products missing store links: {c.get('unlinked_products', 0)}")
        print(f"    valid price-history restorations: {item['history_restorable_count']}")
        print(f"    starter estimates available: {item['estimate_count']}", end="")
        if item["estimate_count"]:
            print(f" (KES {item['estimate_min']:,.0f}–{item['estimate_max']:,.0f})")
        else:
            print()
        print(f"    saved product-image rows: {item['image_count']}")
        print(f"    existing advert/campaign settings: {item['advert_setting_count']} (read-only)")
        print(f"    V3 repair marker present: {'yes' if item['marker_present'] else 'no'}")
        if item["unidentified"]:
            print("    unidentified names left untouched: " + "; ".join(item["unidentified"]))


def needs_repair(item):
    c = item["counts"]
    return bool(
        c.get("missing_prices", 0)
        or c.get("needs_stock_baseline", 0)
        or c.get("disabled", 0)
        or c.get("online_disabled", 0)
        or c.get("pos_disabled", 0)
        or c.get("unlinked_products", 0)
    )


def _json_default(value):
    if isinstance(value, (Decimal, datetime, date)):
        return str(value)
    return str(value)


def create_safety_backup(items):
    """Create a pre-change backup before --apply; abort if it cannot be written."""
    backup_dir = PROJECT_ROOT / "instance" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    engine = db.engine

    if engine.dialect.name == "sqlite":
        db_path = engine.url.database
        if not db_path or db_path == ":memory:" or not Path(db_path).exists():
            raise RuntimeError("SQLite database file could not be located; no changes were made.")
        output = backup_dir / f"denmart-before-price-recovery-{stamp}.sqlite"
        raw = engine.raw_connection()
        try:
            source = getattr(raw, "driver_connection", None) or raw.connection
            target = sqlite3.connect(str(output))
            try:
                source.backup(target)
                target.commit()
            finally:
                target.close()
        finally:
            raw.close()
        if not output.exists() or output.stat().st_size < 1024:
            raise RuntimeError("Automatic SQLite safety backup failed; no changes were made.")
        return output

    # PostgreSQL/other SQL backends: snapshot every row the existing V3 routine
    # may update or append. This is a scoped recovery snapshot, not a full dump.
    business_ids = sorted({item["business_id"] for item in items})
    store_ids = sorted({item["store_id"] for item in items})
    meta = db.metadata
    sp = meta.tables["store_products"]
    ph = meta.tables["price_history"]
    inv = meta.tables["inventory_transactions"]
    settings = meta.tables["system_settings"]
    with db.engine.connect() as conn:
        sp_rows = [dict(r) for r in conn.execute(select(sp).where(sp.c.store_id.in_(store_ids))).mappings()]
        sp_ids = [r["id"] for r in sp_rows]
        ph_rows = ([dict(r) for r in conn.execute(select(ph).where(ph.c.store_product_id.in_(sp_ids))).mappings()]
                   if sp_ids else [])
        inv_rows = [dict(r) for r in conn.execute(select(inv).where(inv.c.store_id.in_(store_ids))).mappings()]
        setting_rows = [dict(r) for r in conn.execute(select(settings).where(settings.c.business_id.in_(business_ids))).mappings()]
    payload = {
        "format": "denmart-pre-price-recovery-scoped-backup-v1",
        "created_at_utc": datetime.utcnow().isoformat() + "Z",
        "note": "Pre-change rows for store_products, price_history, inventory_transactions and system_settings. Does not include unrelated operational tables.",
        "tables": {
            "store_products": sp_rows,
            "price_history": ph_rows,
            "inventory_transactions": inv_rows,
            "system_settings": setting_rows,
        },
    }
    output = backup_dir / f"denmart-before-price-recovery-{stamp}.json.gz"
    with gzip.open(output, "wt", encoding="utf-8") as stream:
        json.dump(payload, stream, default=_json_default, separators=(",", ":"))
    if not output.exists() or output.stat().st_size < 100:
        raise RuntimeError("Automatic scoped database safety backup failed; no changes were made.")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="Create a pre-change backup, then apply the targeted live catalogue repair.")
    args = parser.parse_args()

    with flask_app.app_context():
        before = snapshot()
        print_report(before, "LIVE DATABASE — BEFORE REPAIR")
        if not args.apply:
            print("\nDRY RUN ONLY: no database values were changed.")
            print("Confirm this is the Render service that serves https://denmart.co.ke/.")
            print("If the counts identify the zero-priced Denmart catalogue, run:")
            print("  python scripts/repair_live_catalogue_prices.py --apply")
            return 0

        all_businesses = Business.query.order_by(Business.created_at).all()
        businesses = {item["business_id"] for item in before}
        if (len(all_businesses) != 1 or len(businesses) != 1
                or "denmart" not in str(all_businesses[0].name or "").casefold()):
            print("\nSTOP: expected exactly one Denmart business in this live database. No changes were made.", file=sys.stderr)
            return 4
        affected = [item for item in before if needs_repair(item)]
        if not affected:
            print("\nNo missing prices, stock baselines or availability flags detected. Nothing changed.")
            db.session.rollback()
            return 0
        if any(item["counts"].get("unpriced_identity", 0) for item in affected):
            print("\nSTOP: at least one product has no safe positive estimate. No changes were made.", file=sys.stderr)
            return 5

        # Make the safety copy before touching the live database. If the copy
        # cannot be completed, this command aborts without changing any rows.
        backup_path = create_safety_backup(before)
        print(f"\nPre-change safety backup created: {backup_path}")

        # Re-open the existing migration guard only for this business because
        # the original helper deliberately runs once. Its repair logic preserves
        # positive owner prices and valid history, and records stock baselines.
        for business_id in businesses:
            SystemSetting.query.filter_by(
                business_id=business_id, key=MARKER_KEY
            ).delete(synchronize_session=False)
        db.session.commit()

        try:
            _ensure_denmart_catalogue_sellable_v3()
            db.session.expire_all()
            after = snapshot()
        except Exception:
            db.session.rollback()
            raise

        print_report(after, "LIVE DATABASE — AFTER REPAIR")
        remaining = []
        for item in after:
            c = item["counts"]
            if (c.get("missing_prices", 0) or c.get("needs_stock_baseline", 0)
                    or c.get("disabled", 0) or c.get("online_disabled", 0)
                    or c.get("pos_disabled", 0) or c.get("unlinked_products", 0)):
                remaining.append(
                    f"{item['business']} / {item['store']}: "
                    f"{c.get('missing_prices', 0)} unpriced; "
                    f"{c.get('needs_stock_baseline', 0)} stock rows unavailable; "
                    f"{c.get('online_disabled', 0)} online-disabled; "
                    f"{c.get('unlinked_products', 0)} missing store links"
                )
        if remaining:
            print("\nREPAIR INCOMPLETE:")
            for line in remaining:
                print("  " + line)
            print(f"Keep the safety backup at {backup_path}")
            return 3

        print("\nREPAIR COMPLETE.")
        print("Positive existing selling prices and valid price-history values were preserved.")
        print("Only missing prices were restored from valid price history or generated as KES starter retail estimates.")
        print("Product costs, product images, advertising settings, customers, orders, sales and payment records were not edited.")
        print("The existing 50-unit launch baseline is recorded in inventory_transactions; verify actual shelf quantities before fulfilment.")
        print(f"Safety backup: {backup_path}")
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Price recovery failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
