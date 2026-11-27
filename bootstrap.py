"""Production-safe first-boot database bootstrap."""
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from extensions import db
from seed import seed_defaults
from models import Business, Store, SystemSetting
import secrets


def _ensure_gateway_secret():
    """Ensure the existing Android app can keep using its server secret."""
    configured = str(__import__("os").getenv("ANDROID_GATEWAY_SHARED_SECRET") or __import__("os").getenv("PAYMENT_GATEWAY_SHARED_SECRET") or "").strip()
    businesses = Business.query.order_by(Business.created_at).limit(2).all()
    if len(businesses) != 1:
        return
    business=businesses[0]
    row=SystemSetting.query.filter_by(business_id=business.id,key="android_gateway_secret").first()
    legacy=SystemSetting.query.filter_by(business_id=business.id,key="payment_gateway_secret").first()
    if configured:
        if not row:
            row=SystemSetting(business_id=business.id,key="android_gateway_secret",value=configured);db.session.add(row)
        elif row.value != configured:
            row.value=configured
        if legacy and legacy.id != row.id:
            db.session.delete(legacy)
    elif not row or not row.value:
        if legacy and legacy.value:
            row=row or SystemSetting(business_id=business.id,key="android_gateway_secret",value=legacy.value)
            row.value=legacy.value
            db.session.add(row)
            if legacy.id != row.id:
                db.session.delete(legacy)
        else:
            row=row or SystemSetting(business_id=business.id,key="android_gateway_secret")
        row.value=secrets.token_urlsafe(32)
        db.session.add(row)
    db.session.commit()




def _ensure_payment_columns():
    """Add columns to existing deployments without replacing their live database."""
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    if "pay_orders" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("pay_orders")}
    additions = {
        "pos_cashier_id": "VARCHAR(36)",
        "delivery_location": "VARCHAR(500)",
        "delivery_distance_km": "NUMERIC(10,2)",
        "estimated_weight_kg": "NUMERIC(14,3)",
        "packaging_weight_kg": "NUMERIC(14,3) DEFAULT 0",
        "delivery_fee": "NUMERIC(14,2) NOT NULL DEFAULT 0",
    }
    dialect = db.engine.url.get_backend_name()
    for column, sql_type in additions.items():
        if column not in columns:
            # The values are fixed developer-authored column names/types above.
            if dialect == "postgresql":
                db.session.execute(text(f'ALTER TABLE pay_orders ADD COLUMN IF NOT EXISTS "{column}" {sql_type}'))
            else:
                db.session.execute(text(f'ALTER TABLE pay_orders ADD COLUMN "{column}" {sql_type}'))
    db.session.commit()


def _ensure_sale_customer_columns():
    """Add optional buyer contact fields to existing sales tables without replacing data."""
    inspector = inspect(db.engine)
    if "sales" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("sales")}
    additions = {"customer_name": "VARCHAR(160)", "customer_phone": "VARCHAR(40)"}
    dialect = db.engine.url.get_backend_name()
    try:
        for column, sql_type in additions.items():
            if column in columns:
                continue
            if dialect == "postgresql":
                db.session.execute(text(f'ALTER TABLE sales ADD COLUMN IF NOT EXISTS "{column}" {sql_type}'))
            else:
                db.session.execute(text(f'ALTER TABLE sales ADD COLUMN "{column}" {sql_type}'))
        db.session.commit()
    except Exception:
        # Multiple Render workers may run bootstrap together; accept only the exact
        # race where another worker has added both expected columns.
        db.session.rollback()
        refreshed = inspect(db.engine)
        refreshed_columns = {column["name"] for column in refreshed.get_columns("sales")}
        if not set(additions).issubset(refreshed_columns):
            raise


def _ensure_storefront_order_column():
    """Add the per-mart storefront order to existing databases safely."""
    inspector = inspect(db.engine)
    if "store_products" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("store_products")}
    if "storefront_sort_order" in columns:
        return
    dialect = db.engine.url.get_backend_name()
    try:
        if dialect == "postgresql":
            db.session.execute(text('ALTER TABLE store_products ADD COLUMN IF NOT EXISTS storefront_sort_order INTEGER'))
        else:
            db.session.execute(text('ALTER TABLE store_products ADD COLUMN storefront_sort_order INTEGER'))
        db.session.commit()
    except Exception:
        # Multiple web workers may run first-boot checks at the same time. If a
        # different worker completed this exact additive migration first, accept
        # the now-present column; otherwise re-raise the real schema failure.
        db.session.rollback()
        refreshed = inspect(db.engine)
        refreshed_columns = {column["name"] for column in refreshed.get_columns("store_products")}
        if "storefront_sort_order" not in refreshed_columns:
            raise


def bootstrap_database():
    db.create_all()
    _ensure_payment_columns()
    _ensure_sale_customer_columns()
    _ensure_storefront_order_column()
    _ensure_gateway_secret()
    try:
        seed_defaults()
    except IntegrityError:
        db.session.rollback()


def database_summary():
    return {
        "dialect": db.engine.url.get_backend_name(),
        "database": str(db.engine.url.database or ""),
        "has_business": Business.query.first() is not None,
        "store_count": Store.query.count(),
    }
