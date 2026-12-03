"""Production-safe first-boot database bootstrap."""
from sqlalchemy import inspect, text, or_
from sqlalchemy.exc import IntegrityError
from decimal import Decimal
from extensions import db
from seed import seed_defaults
from models import (Business, Store, SystemSetting, StoreProduct, InventoryTransaction, PaySettings,
                    Product, Category, PriceHistory, Permission)
import secrets


def _ensure_delivery_permission():
    """Expose the delivery desk as an assignable staff permission."""
    row = Permission.query.filter_by(code="deliveries.manage").first()
    if row is None:
        db.session.add(Permission(code="deliveries.manage", description="Claim, manage and complete approved online deliveries"))
        db.session.commit()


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
        "delivery_latitude": "DOUBLE PRECISION" if db.engine.url.get_backend_name() == "postgresql" else "FLOAT",
        "delivery_longitude": "DOUBLE PRECISION" if db.engine.url.get_backend_name() == "postgresql" else "FLOAT",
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


def _ensure_denmart_two_branch_setup():
    """Expose both Denmart branches and editable product rows without inventing stock."""
    businesses = Business.query.order_by(Business.created_at).all()
    if not businesses:
        return
    business = businesses[0]
    marker_key = "denmart_two_branch_setup_20261201"
    if SystemSetting.query.filter_by(business_id=business.id, key=marker_key).first():
        return

    brand = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first()
    if not brand or not str(brand.value or "").strip() or str(brand.value).strip().casefold() in {"denmart", "denmart online", "toror mart"}:
        brand = brand or SystemSetting(business_id=business.id, key="brand_name")
        brand.value = "Denmart Supermarket"
        db.session.add(brand)

    main_store = Store.query.filter_by(business_id=business.id, code="MAIN").first()
    if not main_store:
        main_store = Store.query.filter_by(business_id=business.id).order_by(Store.created_at).first()
    if main_store:
        if str(main_store.name or "").strip().casefold() in {"main branch", "denmart", "denmart supermarket"}:
            main_store.name = "Toll Branch"
        if not str(main_store.address or "").strip() or "address to be added" in str(main_store.address).casefold():
            main_store.address = "Toll area, Kimbo, Juja, Kiambu County, Kenya — from Exit 13 towards Toll, last road inside."

    kimbo = Store.query.filter_by(business_id=business.id, code="KIMBO").first()
    if not kimbo:
        kimbo = Store(business_id=business.id, name="Ebenezer Centre, Kimbo", code="KIMBO",
                      address="Ebenezer Centre, Kimbo, Juja, Kiambu County, Kenya — opposite the butchery.",
                      is_active=True)
        db.session.add(kimbo)
        db.session.flush()
    else:
        current_kimbo_name = str(kimbo.name or "").strip().casefold()
        if not current_kimbo_name or ("ebenezer" in current_kimbo_name and "kimbo" in current_kimbo_name):
            kimbo.name = "Ebenezer Centre, Kimbo"
        if (not str(kimbo.address or "").strip()
                or "opposite the butchery marked" in str(kimbo.address).casefold()):
            kimbo.address = "Ebenezer Centre, Kimbo, Juja, Kiambu County, Kenya — opposite the butchery listed on Google Maps."
        kimbo.is_active = True

    # Give the second mart the same product catalogue and starting price list, but
    # zero stock and disabled sales until that branch's physical inventory is counted.
    if main_store and kimbo:
        main_rows = StoreProduct.query.filter_by(store_id=main_store.id).all()
        existing_product_ids = {row.product_id for row in StoreProduct.query.filter_by(store_id=kimbo.id).all()}
        additions = []
        for source in main_rows:
            if source.product_id in existing_product_ids:
                continue
            additions.append(StoreProduct(
                store_id=kimbo.id, product_id=source.product_id,
                cost_price=source.cost_price or 0,
                selling_price=source.selling_price or 0,
                minimum_price=source.minimum_price or 0,
                maximum_price=source.maximum_price,
                stock_quantity=0, reserved_quantity=0, reorder_level=0,
                is_available=False, available_online=False, available_pos=False,
            ))
        if additions:
            db.session.add_all(additions)

    pay = PaySettings.query.filter_by(business_id=business.id).first()
    if pay and str(pay.display_name or "").strip().casefold() in {"denmart", "denmart online"}:
        pay.display_name = "Denmart Supermarket"

    db.session.add(SystemSetting(
        business_id=business.id, key=marker_key,
        value="Toll and Ebenezer branches configured; second-branch catalogue rows seeded with zero stock and disabled availability.",
    ))
    db.session.commit()


def _ensure_denmart_active_catalogue_sellable():
    """Restore the active, identifiable catalogue as online-purchasable in both marts.

    Existing owner prices are preserved. Missing prices receive traceable Kenyan
    retail starter estimates (never supplier-cost claims). Broken barcode-only
    scan artifacts remain unavailable for identity correction.
    """
    businesses = Business.query.order_by(Business.created_at).all()
    if not businesses:
        return

    from services.market_price_estimates import estimate_market_retail_price

    for business in businesses:
        marker_key = "denmart_active_catalogue_sellable_20261201_v2"
        if SystemSetting.query.filter_by(business_id=business.id, key=marker_key).first():
            continue

        stores = Store.query.filter_by(business_id=business.id, is_active=True).all()
        if not stores:
            continue
        main_store = next((store for store in stores if str(store.code or "").upper() == "MAIN"), None)
        if not main_store:
            main_store = min(stores, key=lambda store: store.created_at)
        kimbo_store = next((store for store in stores if str(store.code or "").upper() == "KIMBO"), None)
        if kimbo_store is None:
            kimbo_store = Store(
                business_id=business.id, name="Ebenezer Centre, Kimbo", code="KIMBO",
                address="Ebenezer Centre, Kimbo, Juja, Kiambu County, Kenya — opposite the butchery.",
                is_active=True,
            )
            db.session.add(kimbo_store)
            db.session.flush()

        # Keep the branch identities and default ordering stable.
        main_store.name = "Toll Branch"
        main_store.is_active = True
        if not str(main_store.address or "").strip() or "address to be added" in str(main_store.address).casefold():
            main_store.address = "Toll area, Kimbo, Juja, Kiambu County, Kenya — from Exit 13 towards Toll, last road inside."
        kimbo_store.name = "Ebenezer Centre, Kimbo"
        kimbo_store.is_active = True
        if not str(kimbo_store.address or "").strip():
            kimbo_store.address = "Ebenezer Centre, Kimbo, Juja, Kiambu County, Kenya — opposite the butchery."

        categories = {item.id: item.name for item in Category.query.filter_by(business_id=business.id).all()}
        main_rows = StoreProduct.query.filter_by(store_id=main_store.id).all()
        main_by_product = {row.product_id: row for row in main_rows}

        # Load latest non-zero recorded price history in one query. Explicitly
        # quarantined scan prices are never treated as valid retail prices.
        main_ids = [row.id for row in main_rows]
        latest_history = {}
        if main_ids:
            histories = (PriceHistory.query.filter(PriceHistory.store_product_id.in_(main_ids))
                         .order_by(PriceHistory.created_at.desc()).all())
            for history in histories:
                latest_history.setdefault(history.store_product_id, history)

        def add_stock_ledger(row, delta, note):
            if delta <= 0:
                return
            db.session.add(InventoryTransaction(
                store_id=row.store_id, product_id=row.product_id,
                transaction_type="OWNER_CATALOGUE_BASELINE", quantity=delta,
                unit_cost=row.cost_price or 0, reference_type="CATALOGUE_SELLABLE_UPGRADE",
                reference_id=row.id, notes=note,
            ))

        def valid_identity(product):
            name = str(product.name or "").strip()
            # Barcode-only names and concatenated scans are not saleable product names.
            return bool(name and not name.isdigit())

        priced_count = 0
        estimated_count = 0
        restored_count = 0
        quarantined_count = 0
        enabled_count = 0

        for row in main_rows:
            product = row.product
            if not product or str(product.status or "").upper() != "ACTIVE":
                continue
            if not valid_identity(product):
                # These five records are barcode-only or concatenated scanner captures,
                # not independently identifiable sellable products. Keep their records
                # for owner review, but archive them instead of publishing fake products.
                product.status = "ARCHIVED"
                row.is_available = False
                row.available_online = False
                row.available_pos = False
                quarantined_count += 1
                continue

            current_price = Decimal(str(row.selling_price or 0))
            if current_price > 0:
                final_price = current_price
                price_source = None
            else:
                history = latest_history.get(row.id)
                final_price = None
                if history is not None:
                    history_price = Decimal(str(history.new_price or 0))
                    history_source = str(history.source or "").upper()
                    history_reason = str(history.reason or "").casefold()
                    if (history_price > 0 and history_price < Decimal("50000")
                            and history_source != "DATA_QUALITY_QUARANTINE"
                            and "unverified" not in history_reason
                            and "quarantine" not in history_reason):
                        final_price = history_price
                        price_source = "PRICE_HISTORY_RESTORE"
                        restored_count += 1
                if final_price is None:
                    suggested, method = estimate_market_retail_price(
                        product, categories.get(product.category_id, "")
                    )
                    if suggested is None or Decimal(str(suggested)) <= 0:
                        row.is_available = False
                        row.available_online = False
                        row.available_pos = False
                        quarantined_count += 1
                        continue
                    final_price = Decimal(str(suggested))
                    price_source = "MARKET_STARTER_ESTIMATE_2026-12-01"
                    price_reason = (f"{method}; KES retail starter estimate, not supplier cost. "
                                    "Check purchase cost and shelf price before fulfilment.")[:240]
                    estimated_count += 1

                # Never put an item below its recorded cost when a real cost is present.
                recorded_cost = Decimal(str(row.cost_price or 0))
                if recorded_cost > 0 and final_price < recorded_cost * Decimal("1.15"):
                    floor = recorded_cost * Decimal("1.15")
                    final_price = (floor / Decimal("5")).to_integral_value(rounding=__import__("decimal").ROUND_UP) * Decimal("5")
                    price_source = "COST_FLOOR_ADJUSTMENT"
                    price_reason = "Adjusted to at least 15% above recorded cost; verify purchase cost and shelf price."
                if price_source in {"MARKET_STARTER_ESTIMATE_2026-12-01", "COST_FLOOR_ADJUSTMENT"}:
                    db.session.add(PriceHistory(
                        store_product_id=row.id, old_price=current_price,
                        new_price=final_price, reason=price_reason[:240],
                        source=price_source,
                    ))
                row.selling_price = final_price

            # The owner explicitly requested a 50-unit launch baseline. Preserve
            # larger values and reservations, and ledger every increase. These are
            # catalogue starting quantities, not a physical stocktake.
            old_stock = Decimal(str(row.stock_quantity or 0))
            reserved = Decimal(str(row.reserved_quantity or 0))
            target_stock = old_stock if old_stock > reserved else max(Decimal("50"), reserved + Decimal("1"))
            if old_stock < target_stock:
                row.stock_quantity = target_stock
                add_stock_ledger(
                    row, target_stock - old_stock,
                    "Owner-requested 50-unit catalogue baseline for online launch; confirm physical stock before fulfilment.",
                )

            row.is_available = True
            row.available_online = True
            row.available_pos = True
            priced_count += 1
            enabled_count += 1

        # The second mart must have the same active sellable catalogue, not a
        # blank editor or zero-online state. Apply the owner-requested baseline
        # independently to that store and ledger each stock increase.
        kimbo_rows = StoreProduct.query.filter_by(store_id=kimbo_store.id).all()
        kimbo_by_product = {row.product_id: row for row in kimbo_rows}
        all_products = Product.query.all()
        for product in all_products:
            source = main_by_product.get(product.id)
            target = kimbo_by_product.get(product.id)
            if target is None:
                target = StoreProduct(
                    store_id=kimbo_store.id, product_id=product.id,
                    cost_price=(source.cost_price if source else 0) or 0,
                    selling_price=(source.selling_price if source else 0) or 0,
                    minimum_price=(source.minimum_price if source else 0) or 0,
                    maximum_price=source.maximum_price if source else None,
                    stock_quantity=0, reserved_quantity=0, reorder_level=0,
                    is_available=False, available_online=False, available_pos=False,
                )
                db.session.add(target)
                db.session.flush()
                kimbo_by_product[product.id] = target

            if str(product.status or "").upper() != "ACTIVE" or not valid_identity(product):
                target.is_available = False
                target.available_online = False
                target.available_pos = False
                continue
            if source is None or Decimal(str(source.selling_price or 0)) <= 0:
                target.is_available = False
                target.available_online = False
                target.available_pos = False
                continue

            if Decimal(str(target.selling_price or 0)) <= 0:
                target.selling_price = source.selling_price
                target.minimum_price = source.minimum_price or 0
                target.maximum_price = source.maximum_price
                db.session.add(PriceHistory(
                    store_product_id=target.id,
                    old_price=Decimal("0"), new_price=Decimal(str(target.selling_price)),
                    reason="Copied active Toll catalogue retail price to Ebenezer branch; review branch margin.",
                    source="BRANCH_CATALOGUE_PRICE_COPY",
                ))
            if Decimal(str(target.cost_price or 0)) <= 0 and Decimal(str(source.cost_price or 0)) > 0:
                target.cost_price = source.cost_price
            old_stock = Decimal(str(target.stock_quantity or 0))
            reserved = Decimal(str(target.reserved_quantity or 0))
            target_stock = old_stock if old_stock > reserved else max(Decimal("50"), reserved + Decimal("1"))
            if old_stock < target_stock:
                target.stock_quantity = target_stock
                add_stock_ledger(
                    target, target_stock - old_stock,
                    "Owner-requested 50-unit catalogue baseline at Ebenezer branch; confirm physical stock before fulfilment.",
                )
            target.is_available = True
            target.available_online = True
            target.available_pos = True

        # Keep branding and payment display name consistent at bootstrap.
        brand = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first()
        if not brand or str(brand.value or "").strip().casefold() in {"", "denmart", "denmart online"}:
            brand = brand or SystemSetting(business_id=business.id, key="brand_name")
            brand.value = "Denmart Supermarket"
            db.session.add(brand)
        pay = PaySettings.query.filter_by(business_id=business.id).first()
        if pay and str(pay.display_name or "").strip().casefold() in {"", "denmart", "denmart online"}:
            pay.display_name = "Denmart Supermarket"

        db.session.add(SystemSetting(
            business_id=business.id, key=marker_key,
            value=(f"Toll and Ebenezer active catalogue enabled; {enabled_count} Toll records priced and enabled; "
                   f"{estimated_count} market estimates; {restored_count} historical prices restored; "
                   f"{quarantined_count} malformed barcode-only/combined scan records archived for review; "
                   "50-unit catalogue baseline applied to both branches; confirm physical quantities before fulfilment."),
        ))
        db.session.commit()



def _ensure_public_catalogue_indexes():
    """Add small composite indexes used by the public storefront and search."""
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    indexes = [
        ("store_products", "ix_store_products_public_catalogue",
         "CREATE INDEX IF NOT EXISTS ix_store_products_public_catalogue "
         "ON store_products (store_id, is_available, available_online, product_id)"),
        ("products", "ix_products_status_name_id",
         "CREATE INDEX IF NOT EXISTS ix_products_status_name_id "
         "ON products (status, name, id)"),
        ("product_aliases", "ix_product_aliases_alias_product",
         "CREATE INDEX IF NOT EXISTS ix_product_aliases_alias_product "
         "ON product_aliases (alias, product_id)"),
        ("product_images", "ix_product_images_product_primary_sort",
         "CREATE INDEX IF NOT EXISTS ix_product_images_product_primary_sort "
         "ON product_images (product_id, is_primary, sort_order)"),
    ]
    try:
        for table, _name, statement in indexes:
            if table in tables:
                db.session.execute(text(statement))
        db.session.commit()
    except Exception:
        db.session.rollback()
        # If another Render worker created the same IF NOT EXISTS index first,
        # accept that exact race; otherwise surface the real migration error.
        refreshed = inspect(db.engine)
        available = {table: {idx.get("name") for idx in refreshed.get_indexes(table)}
                     for table, _name, _statement in indexes if table in refreshed.get_table_names()}
        missing = [name for table, name, _statement in indexes
                   if table in tables and name not in available.get(table, set())]
        if missing:
            raise


def _ensure_denmart_catalogue_sellable_v3():
    """Repair active products imported/restored after the 1 Dec sellable-catalogue migration.

    Existing positive selling prices are kept. Missing values are restored from a
    valid recent price history or estimated using the project's established Kenyan
    retail benchmark table. The requested 50-unit catalogue baseline is ledgered;
    it is not represented as a physical stocktake.
    """
    businesses = Business.query.order_by(Business.created_at).all()
    if not businesses:
        return

    from services.market_price_estimates import estimate_market_retail_price

    for business in businesses:
        marker_key = "denmart_catalogue_sellable_20261202_v3"
        if SystemSetting.query.filter_by(business_id=business.id, key=marker_key).first():
            continue

        stores = Store.query.filter_by(business_id=business.id, is_active=True).all()
        if not stores:
            continue
        main_store = next((store for store in stores if str(store.code or "").upper() == "MAIN"), None)
        if main_store is None:
            main_store = next((store for store in stores if str(store.code or "").upper() == "TOLL"), None)
        if main_store is None:
            main_store = min(stores, key=lambda store: store.created_at)

        category_rows = Category.query.filter_by(business_id=business.id).all()
        category_ids = [str(row.id) for row in category_rows]
        categories = {str(row.id): str(row.name or "") for row in category_rows}
        # Product is a shared catalogue entity, while its category and StoreProduct
        # links establish the business boundary. Do not attach another business's
        # unrelated global products to this business during the repair migration.
        linked_product_ids = [value[0] for value in
                              db.session.query(StoreProduct.product_id).join(Store)
                              .filter(Store.business_id == business.id).distinct().all()]
        product_scope = []
        if category_ids:
            product_scope.extend((Product.category_id.in_(category_ids),
                                  Product.subcategory_id.in_(category_ids)))
        if linked_product_ids:
            product_scope.append(Product.id.in_(linked_product_ids))
        products = (Product.query.filter(Product.status == "ACTIVE")
                    .filter(or_(*product_scope) if product_scope else text("1=0"))
                    .all())
        products = [row for row in products
                    if row and str(row.name or "").strip() and not str(row.name or "").strip().isdigit()]
        main_rows = StoreProduct.query.filter_by(store_id=main_store.id).all()
        main_by_product = {str(row.product_id): row for row in main_rows}

        latest_history = {}
        if main_rows:
            history_rows = (PriceHistory.query
                            .filter(PriceHistory.store_product_id.in_([row.id for row in main_rows]))
                            .order_by(PriceHistory.created_at.desc()).all())
            for history in history_rows:
                latest_history.setdefault(str(history.store_product_id), history)

        created_rows = 0
        estimated_prices = 0
        restored_prices = 0
        stock_increases = 0
        enabled_products = 0
        skipped_products = 0

        def add_stock_ledger(row, delta, branch_name):
            if delta <= 0:
                return
            db.session.add(InventoryTransaction(
                store_id=row.store_id, product_id=row.product_id,
                transaction_type="OWNER_CATALOGUE_BASELINE", quantity=delta,
                unit_cost=row.cost_price or 0, reference_type="CATALOGUE_SELLABLE_UPGRADE_V3",
                reference_id=row.id,
                notes=(f"Owner-requested 50-unit catalogue baseline at {branch_name}; "
                       "verify physical shelf quantity before fulfilment."),
            ))

        def resolve_price(product, row):
            nonlocal estimated_prices, restored_prices
            current = Decimal(str(row.selling_price or 0))
            if current > 0:
                return current
            history = latest_history.get(str(row.id))
            if history is not None:
                previous = Decimal(str(history.new_price or 0))
                source = str(history.source or "").upper()
                reason = str(history.reason or "").casefold()
                if (previous > 0 and previous < Decimal("50000")
                        and source != "DATA_QUALITY_QUARANTINE"
                        and "unverified" not in reason and "quarantine" not in reason):
                    restored_prices += 1
                    return previous
            category_id = str(product.subcategory_id or product.category_id or "")
            suggested, method = estimate_market_retail_price(product, categories.get(category_id, ""))
            price = Decimal(str(suggested or 0))
            if price <= 0:
                # The estimator normally has a category-level fallback. This final
                # guard keeps an identifiable item from being left with KES 0.00.
                price = Decimal("100")
                method = "Generic Kenyan supermarket starter estimate; owner review required"
            cost = Decimal(str(row.cost_price or 0))
            reason = (f"{method}; KES starter retail estimate, not supplier cost. "
                      "Verify against purchase cost and shelf price before fulfilment.")[:240]
            if cost > 0 and price < cost * Decimal("1.15"):
                floor = cost * Decimal("1.15")
                price = (floor / Decimal("5")).to_integral_value(rounding=__import__("decimal").ROUND_UP) * Decimal("5")
                reason = "Adjusted to at least 15% above recorded cost; verify actual purchase and shelf price."
            db.session.add(PriceHistory(
                store_product_id=row.id, old_price=current, new_price=price,
                reason=reason[:240], source="MARKET_STARTER_ESTIMATE_2026-12-02_V3",
            ))
            estimated_prices += 1
            return price

        # Re-create missing store-product links for new active catalogue records,
        # then price and make the main branch sellable without overwriting owner prices.
        for product in products:
            row = main_by_product.get(str(product.id))
            if row is None:
                row = StoreProduct(
                    store_id=main_store.id, product_id=product.id,
                    cost_price=0, selling_price=0, minimum_price=0,
                    stock_quantity=0, reserved_quantity=0, reorder_level=0,
                    is_available=False, available_online=False, available_pos=False,
                )
                db.session.add(row)
                db.session.flush()
                main_by_product[str(product.id)] = row
                created_rows += 1

            price = resolve_price(product, row)
            row.selling_price = price
            if Decimal(str(row.minimum_price or 0)) <= 0:
                row.minimum_price = price
            if row.maximum_price is None and price > 0:
                row.maximum_price = (price * Decimal("1.30")).quantize(Decimal("0.01"))

            old_stock = Decimal(str(row.stock_quantity or 0))
            reserved = Decimal(str(row.reserved_quantity or 0))
            target_stock = old_stock if old_stock > reserved else max(Decimal("50"), reserved + Decimal("1"))
            if old_stock < target_stock:
                row.stock_quantity = target_stock
                add_stock_ledger(row, target_stock - old_stock, main_store.name or "Toll Branch")
                stock_increases += 1
            row.is_available = True
            row.available_online = True
            row.available_pos = True
            enabled_products += 1

        db.session.flush()

        # Keep every existing active Denmart branch on the same complete catalogue.
        # Positive branch-specific owner prices are preserved; only missing prices
        # inherit the repaired main-branch price. Each stock increase is ledgered.
        for store in stores:
            if store.id == main_store.id:
                continue
            branch_rows = StoreProduct.query.filter_by(store_id=store.id).all()
            by_product = {str(row.product_id): row for row in branch_rows}
            branch_name = store.name or store.code or "Branch"
            for product in products:
                source = main_by_product.get(str(product.id))
                if source is None or Decimal(str(source.selling_price or 0)) <= 0:
                    skipped_products += 1
                    continue
                target = by_product.get(str(product.id))
                if target is None:
                    target = StoreProduct(
                        store_id=store.id, product_id=product.id,
                        cost_price=source.cost_price or 0, selling_price=0,
                        minimum_price=0, maximum_price=source.maximum_price,
                        stock_quantity=0, reserved_quantity=0, reorder_level=0,
                        is_available=False, available_online=False, available_pos=False,
                    )
                    db.session.add(target)
                    db.session.flush()
                    by_product[str(product.id)] = target
                    created_rows += 1
                if Decimal(str(target.selling_price or 0)) <= 0:
                    target.selling_price = source.selling_price
                    target.minimum_price = source.minimum_price or source.selling_price
                    target.maximum_price = source.maximum_price
                    db.session.add(PriceHistory(
                        store_product_id=target.id, old_price=Decimal("0"),
                        new_price=Decimal(str(target.selling_price)),
                        reason="Copied repaired Denmart catalogue price to this branch; confirm local shelf price.",
                        source="BRANCH_CATALOGUE_PRICE_COPY_V3",
                    ))
                if Decimal(str(target.cost_price or 0)) <= 0 and Decimal(str(source.cost_price or 0)) > 0:
                    target.cost_price = source.cost_price
                old_stock = Decimal(str(target.stock_quantity or 0))
                reserved = Decimal(str(target.reserved_quantity or 0))
                target_stock = old_stock if old_stock > reserved else max(Decimal("50"), reserved + Decimal("1"))
                if old_stock < target_stock:
                    target.stock_quantity = target_stock
                    add_stock_ledger(target, target_stock - old_stock, branch_name)
                    stock_increases += 1
                target.is_available = True
                target.available_online = True
                target.available_pos = True

        # The owner requested that the catalogue database contain no zero-price
        # rows. Inactive/archived catalogue records receive a clearly recorded
        # starter estimate for internal completeness, but remain unavailable for sale.
        all_business_rows = (StoreProduct.query.join(Store)
                             .filter(Store.business_id == business.id).all())
        for row in all_business_rows:
            if Decimal(str(row.selling_price or 0)) > 0:
                continue
            product = row.product
            if not product:
                continue
            category_id = str(product.subcategory_id or product.category_id or "")
            suggested, method = estimate_market_retail_price(product, categories.get(category_id, ""))
            price = Decimal(str(suggested or 0))
            if price <= 0:
                price = Decimal("100")
                method = "Archived catalogue placeholder estimate; product is not available for sale"
            cost = Decimal(str(row.cost_price or 0))
            if cost > 0 and price < cost * Decimal("1.15"):
                price = ((cost * Decimal("1.15") / Decimal("5")).to_integral_value(
                    rounding=__import__("decimal").ROUND_UP) * Decimal("5"))
                method = "Adjusted to at least 15% above recorded cost; verify actual purchase and shelf price"
            row.selling_price = price
            if Decimal(str(row.minimum_price or 0)) <= 0:
                row.minimum_price = price
            if row.maximum_price is None:
                row.maximum_price = (price * Decimal("1.30")).quantize(Decimal("0.01"))
            db.session.add(PriceHistory(
                store_product_id=row.id, old_price=Decimal("0"), new_price=price,
                reason=(f"{method}; internal KES starter estimate, not a supplier invoice. "
                        "Inactive catalogue records remain unavailable for sale.")[:240],
                source="INACTIVE_CATALOGUE_STARTER_ESTIMATE_V3",
            ))

        db.session.add(SystemSetting(
            business_id=business.id, key=marker_key,
            value=(f"Repaired {enabled_products} identifiable active products; {estimated_prices} starter prices; "
                   f"{restored_prices} price-history restorations; {created_rows} store-product links added; "
                   f"{stock_increases} stock baselines ledgered; {skipped_products} branch rows skipped. "
                   "50-unit quantities are launch baselines, not physical stock counts."),
        ))
        db.session.commit()


def bootstrap_database():
    db.create_all()
    _ensure_payment_columns()
    _ensure_sale_customer_columns()
    _ensure_storefront_order_column()
    _ensure_public_catalogue_indexes()
    _ensure_denmart_storefront_upgrade()
    _ensure_denmart_two_branch_setup()
    _ensure_denmart_active_catalogue_sellable()
    _ensure_denmart_catalogue_sellable_v3()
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
