"""Production-safe first-boot database bootstrap."""
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from extensions import db
from seed import seed_defaults
from models import Business, Store, SystemSetting, StoreProduct, InventoryTransaction, PaySettings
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



def _ensure_denmart_storefront_upgrade():
    """Apply the owner-requested catalogue stock floor and public storefront defaults once."""
    businesses = Business.query.order_by(Business.created_at).all()
    if not businesses:
        return
    business = businesses[0]
    marker = SystemSetting.query.filter_by(business_id=business.id, key="denmart_storefront_stock_floor_20261201").first()
    if marker:
        return

    # Brand and editable announcement defaults. Existing owner-entered values win.
    brand = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first()
    if not brand or not str(brand.value or "").strip() or str(brand.value).strip().casefold() == "denmart":
        brand = brand or SystemSetting(business_id=business.id, key="brand_name")
        brand.value = "Denmart Supermarket"
        db.session.add(brand)
    announcement = SystemSetting.query.filter_by(business_id=business.id, key="storefront_announcement").first()
    if not announcement or not str(announcement.value or "").strip():
        announcement = announcement or SystemSetting(business_id=business.id, key="storefront_announcement")
        announcement.value = "DENMART SUPERMARKET  •  EVERYDAY ESSENTIALS  •  SHOP ONLINE AT DENMART.CO.KE"
        db.session.add(announcement)

    # The main branch address is descriptive until the owner supplies a verified map pin.
    main_store = Store.query.filter_by(business_id=business.id).order_by(Store.created_at).first()
    if main_store and not str(main_store.address or "").strip():
        main_store.address = "Toll area, Kimbo, Juja, Kiambu County, Kenya — from Exit 13 towards Toll, last road inside."

    # Add the requested Kimbo/Ebenezer location as a branch record. Do not clone stock:
    # a new branch must receive its own counted inventory before online branch fulfilment.
    kimbo = Store.query.filter_by(business_id=business.id, code="KIMBO").first()
    if not kimbo:
        kimbo = Store(business_id=business.id, name="Kimbo — Ebenezer Centre", code="KIMBO",
                      address="Ebenezer Centre, Kimbo, Juja, Kiambu County, Kenya — opposite the butchery marked on Google Maps.",
                      is_active=True)
        db.session.add(kimbo)

    # Ensure every catalogue record has at least 50 units recorded. Existing quantities
    # above 50 are preserved; reserved units are never undercut. Every increase is ledgered.
    rows = StoreProduct.query.join(Store).filter(Store.business_id == business.id).all()
    for row in rows:
        old = row.stock_quantity or 0
        reserved = row.reserved_quantity or 0
        target = max(50, int(reserved) + 1 if reserved >= 50 else 50)
        if old < target:
            delta = target - old
            row.stock_quantity = target
            db.session.add(InventoryTransaction(
                store_id=row.store_id, product_id=row.product_id,
                transaction_type="OWNER_STOCK_FLOOR", quantity=delta,
                unit_cost=row.cost_price or 0, reference_type="STOREFRONT_UPGRADE",
                reference_id=row.id,
                notes="Owner-requested catalogue stock baseline set to at least 50 units on 1 Dec 2026. Verify physical stock before fulfilment."))
        # Only products with an actual selling price are made purchasable online.
        if row.selling_price and row.selling_price > 0:
            row.is_available = True
            row.available_online = True

    # Keep the customer-facing M-PESA merchant label consistent with the new display brand.
    pay = PaySettings.query.filter_by(business_id=business.id).first()
    if pay and (not pay.display_name or pay.display_name.strip().casefold() == "denmart"):
        pay.display_name = "Denmart Supermarket"

    marker = SystemSetting(business_id=business.id, key="denmart_storefront_stock_floor_20261201",
                           value="applied; quantities increased to >=50 where needed; prices unchanged; physical counts must be verified")
    db.session.add(marker)
    db.session.commit()



def _ensure_denmart_zero_price_guard():
    """Keep zero-priced products off the online storefront until prices are verified."""
    businesses = Business.query.order_by(Business.created_at).all()
    for business in businesses:
        marker = SystemSetting.query.filter_by(
            business_id=business.id, key="denmart_zero_price_guard_20261201"
        ).first()
        if marker:
            continue
        disabled = 0
        rows = StoreProduct.query.join(Store).filter(Store.business_id == business.id).all()
        for row in rows:
            if float(row.selling_price or 0) <= 0 and row.available_online:
                row.available_online = False
                disabled += 1
        db.session.add(SystemSetting(
            business_id=business.id,
            key="denmart_zero_price_guard_20261201",
            value=f"disabled online sale for {disabled} zero-priced store products; POS availability unchanged",
        ))
    db.session.commit()

def bootstrap_database():
    db.create_all()
    _ensure_payment_columns()
    _ensure_sale_customer_columns()
    _ensure_storefront_order_column()
    _ensure_denmart_storefront_upgrade()
    _ensure_denmart_zero_price_guard()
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
