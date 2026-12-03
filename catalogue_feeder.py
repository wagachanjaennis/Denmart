"""Idempotently seed Denmart's public catalogue into a fresh operational database.
Only catalogue tables are imported. Never imports customers, users, credentials,
sales, orders, M-PESA records, audit logs or private operational history.
"""
import json
from pathlib import Path
from sqlalchemy import text
from extensions import db
from models import Business, Store, PricingRule

TABLE_ORDER = ("categories", "products", "product_images", "product_aliases", "store_products")

def seed_catalogue_if_empty():
    seed_file = Path(__file__).resolve().parent / "seed" / "catalogue_seed.json"
    if not seed_file.is_file():
        return {"seeded": False, "reason": "catalogue_seed.json missing"}
    business = Business.query.order_by(Business.created_at).first()
    store = Store.query.filter_by(business_id=business.id).order_by(Store.created_at).first() if business else None
    if not business or not store:
        return {"seeded": False, "reason": "business/store bootstrap incomplete"}
    pricing_rule = PricingRule.query.filter_by(business_id=business.id, store_id=store.id).first()
    payload = json.loads(seed_file.read_text(encoding="utf-8"))
    tables = payload.get("tables", {})
    conn = db.engine.raw_connection()
    try:
        cur = conn.cursor()
        # Import stable category/product identities, remapping business/store ownership.
        inserted = {}
        for table in TABLE_ORDER:
            block = tables.get(table) or {}
            cols = list(block.get("columns") or [])
            rows = block.get("rows") or []
            if not cols or not rows:
                inserted[table] = 0
                continue
            marks = ",".join(["?"] * len(cols))
            quoted = ",".join('"' + col.replace('"','""') + '"' for col in cols)
            sql = f'INSERT OR IGNORE INTO "{table}" ({quoted}) VALUES ({marks})'
            count = 0
            for row in rows:
                row = dict(row)
                if table == "categories":
                    row["business_id"] = business.id
                elif table == "store_products":
                    row["store_id"] = store.id
                    # The seed's pricing-rule ID belongs to the old DB. Link to
                    # the freshly bootstrapped default rule, or leave it unset.
                    row["pricing_rule_id"] = pricing_rule.id if pricing_rule else None
                values = [row.get(col) for col in cols]
                cur.execute(sql, values)
                count += max(cur.rowcount, 0)
            inserted[table] = count
        conn.commit()
        return {"seeded": True, "inserted": inserted}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
