"""Production-safe first-boot database bootstrap."""
from sqlalchemy import inspect, text, or_
from sqlalchemy.exc import IntegrityError
from decimal import Decimal
from extensions import db
from seed import seed_defaults
from models import (Business, Store, SystemSetting, StoreProduct, InventoryTransaction, PaySettings,
                    Product, Category, PriceHistory)
import secrets


def _ensure_denmart_yellow_orange_ad_branding():
    """Apply Denmart's requested warm ad-screen backgrounds once, preserving campaign media and effects."""
    import json
    marker = "denmart_yellow_orange_ad_branding_20261216_v1"
    campaign_keys = (
        "advert_campaigns", "advert_published_campaign", "advert_scheduled_campaigns",
        "advert_zone_left_campaigns", "advert_zone_left_published_campaign",
        "advert_zone_left_scheduled_campaigns", "advert_zone_right_campaigns",
        "advert_zone_right_published_campaign", "advert_zone_right_scheduled_campaigns",
    )
    for business in Business.query.order_by(Business.created_at).all():
        if SystemSetting.query.filter_by(business_id=business.id, key=marker).first():
            continue
        touched = False

        def warm(campaign):
            nonlocal touched
            if not isinstance(campaign, dict):
                return campaign
            campaign["theme"] = "sunrise"
            for slide in campaign.get("slides", []) or []:
                if not isinstance(slide, dict):
                    continue
                design = slide.get("design")
                if isinstance(design, dict):
                    design["background"] = "#FFD34E"
                    design["background2"] = "#F47B20"
                    design["gradient"] = True
                    design["video_tint"] = "#F47B20"
                    design.setdefault("video_tint_opacity", 0)
            touched = True
            return campaign

        for key in campaign_keys:
            row = SystemSetting.query.filter_by(business_id=business.id, key=key).first()
            if not row or not row.value:
                continue
            try:
                payload = json.loads(row.value)
            except (TypeError, ValueError):
                continue
            if isinstance(payload, list):
                payload = [warm(item) for item in payload]
            elif isinstance(payload, dict):
                payload = warm(payload)
            else:
                continue
            row.value = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

        cache_values = {
            "advert_cache_enabled": "true",
            "advert_cache_policy": "network-first; retain-last-successful-for-offline",
            "advert_storage_mode": "database-system-settings",
            "advert_cache_version": "2026-12-16-yellow-orange-ads-v4",
            "advert_offline_cache_enabled": "true",
        }
        for key, value in cache_values.items():
            row = SystemSetting.query.filter_by(business_id=business.id, key=key).first()
            if row:
                row.value = value
            else:
                db.session.add(SystemSetting(business_id=business.id, key=key, value=value))
        db.session.add(SystemSetting(
            business_id=business.id, key=marker,
            value="Campaigns warmed to Denmart yellow/orange once; existing slide media, text, timing and effects retained.",
        ))
        if touched or cache_values:
            db.session.commit()
        else:
            db.session.rollback()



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

            # The owner explicitly requested a 100-unit launch baseline. Preserve
            # larger values and reservations, and ledger every increase. These are
            # catalogue starting quantities, not a physical stocktake.
            old_stock = Decimal(str(row.stock_quantity or 0))
            reserved = Decimal(str(row.reserved_quantity or 0))
            target_stock = max(Decimal("100"), reserved + Decimal("1"))
            if old_stock < target_stock:
                row.stock_quantity = target_stock
                add_stock_ledger(
                    row, target_stock - old_stock,
                    "Owner-requested 100-unit catalogue baseline for online launch; confirm physical stock before fulfilment.",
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
            target_stock = max(Decimal("100"), reserved + Decimal("1"))
            if old_stock < target_stock:
                target.stock_quantity = target_stock
                add_stock_ledger(
                    target, target_stock - old_stock,
                    "Owner-requested 100-unit catalogue baseline at Ebenezer branch; confirm physical stock before fulfilment.",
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
                   "100-unit catalogue baseline applied to both branches; confirm physical quantities before fulfilment."),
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
    retail benchmark table. The requested 100-unit catalogue baseline is ledgered;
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
                notes=(f"Owner-requested 100-unit catalogue baseline at {branch_name}; "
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
            target_stock = max(Decimal("100"), reserved + Decimal("1"))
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
                target_stock = max(Decimal("100"), reserved + Decimal("1"))
                if old_stock < target_stock:
                    target.stock_quantity = target_stock
                    add_stock_ledger(target, target_stock - old_stock, branch_name)
                    stock_increases += 1
                target.is_available = True
                target.available_online = True
                target.available_pos = True

        db.session.add(SystemSetting(
            business_id=business.id, key=marker_key,
            value=(f"Repaired {enabled_products} identifiable active products; {estimated_prices} starter prices; "
                   f"{restored_prices} price-history restorations; {created_rows} store-product links added; "
                   f"{stock_increases} stock baselines ledgered; {skipped_products} branch rows skipped. "
                   "100-unit quantities are launch baselines, not physical stock counts."),
        ))
        db.session.commit()


def _ensure_denmart_catalogue_sellable_v4():
    """One-time 16 Dec upgrade: recover missing exact-match prices and set a 100-unit launch floor.

    Positive existing selling prices are never overwritten. Costs are never inferred.
    Stock increases are written to inventory_transactions; the 100-unit quantity is
    an owner-requested launch baseline and must be reconciled to physical stock.
    """
    businesses = [business for business in Business.query.order_by(Business.created_at).all()
                  if "denmart" in str(business.name or "").casefold()
                  or "denmart" in str(business.legal_name or "").casefold()]
    if not businesses:
        all_businesses = Business.query.order_by(Business.created_at).all()
        businesses = all_businesses if len(all_businesses) == 1 else []

    from services.market_price_estimates import estimate_market_retail_price

    for business in businesses:
        marker_key = "denmart_catalogue_sellable_20261216_v4"
        if SystemSetting.query.filter_by(business_id=business.id, key=marker_key).first():
            continue
        stores = Store.query.filter_by(business_id=business.id, is_active=True).order_by(Store.created_at).all()
        if not stores:
            continue
        main_store = next((store for store in stores if str(store.code or "").upper() == "MAIN"), None)
        if main_store is None:
            main_store = next((store for store in stores if str(store.code or "").upper() == "TOLL"), None)
        if main_store is None:
            main_store = stores[0]

        linked_ids = [value[0] for value in db.session.query(StoreProduct.product_id).join(Store)
                      .filter(Store.business_id == business.id).distinct().all()]
        category_ids = [row[0] for row in db.session.query(Category.id).filter_by(business_id=business.id).all()]
        scope = []
        if linked_ids:
            scope.append(Product.id.in_(linked_ids))
        if category_ids:
            scope.extend((Product.category_id.in_(category_ids), Product.subcategory_id.in_(category_ids)))
        products = (Product.query.filter(Product.status == "ACTIVE")
                    .filter(or_(*scope) if scope else text("1=0")).all())
        products = [product for product in products
                    if product and str(product.name or "").strip() and not str(product.name or "").strip().isdigit()]
        product_ids = {str(product.id) for product in products}
        category_map = {str(row.id): str(row.name or "") for row in Category.query.filter_by(business_id=business.id).all()}

        store_rows = {}
        for store in stores:
            rows = StoreProduct.query.filter_by(store_id=store.id).all()
            store_rows[store.id] = {str(row.product_id): row for row in rows if str(row.product_id) in product_ids}

        main_rows = store_rows.get(main_store.id, {})
        priced = enabled = stock_raised = created_rows = copied_prices = 0

        def add_stock_ledger(row, increase, branch_label):
            if increase <= 0:
                return
            db.session.add(InventoryTransaction(
                store_id=row.store_id, product_id=row.product_id,
                transaction_type="OWNER_CATALOGUE_BASELINE", quantity=increase,
                unit_cost=row.cost_price or 0,
                reference_type="CATALOGUE_SELLABLE_UPGRADE_V4", reference_id=row.id,
                notes=(f"Owner-requested 100-unit launch baseline at {branch_label}; "
                       "this is not a physical stocktake—reconcile shelf quantity before fulfilment."),
            ))

        # The saved barcode map runs immediately before this migration. This fallback
        # handles newly imported or unmatched named products without inventing costs.
        for product in products:
            row = main_rows.get(str(product.id))
            if row is None:
                row = StoreProduct(
                    store_id=main_store.id, product_id=product.id,
                    cost_price=0, selling_price=0, minimum_price=0, maximum_price=None,
                    stock_quantity=0, reserved_quantity=0, reorder_level=0,
                    is_available=False, available_online=False, available_pos=False,
                )
                db.session.add(row)
                db.session.flush()
                main_rows[str(product.id)] = row
                created_rows += 1

            current = Decimal(str(row.selling_price or 0))
            if current <= 0:
                category_id = str(product.subcategory_id or product.category_id or "")
                suggested, method = estimate_market_retail_price(product, category_map.get(category_id, ""))
                suggested = Decimal(str(suggested or 0)).quantize(Decimal("0.01"))
                if suggested > 0 and suggested < Decimal("50000"):
                    row.selling_price = suggested
                    db.session.add(PriceHistory(
                        store_product_id=row.id, old_price=current, new_price=suggested,
                        reason=(f"Fallback starter retail estimate ({method}); not supplier cost. "
                                "Confirm actual Denmart shelf price before fulfilment.")[:240],
                        source="MARKET_STARTER_ESTIMATE_2026-12-16_V4",
                    ))
                    current = suggested
            if current <= 0:
                row.is_available = row.available_online = row.available_pos = False
                continue

            if Decimal(str(row.minimum_price or 0)) <= 0:
                row.minimum_price = current
            if row.maximum_price is None or Decimal(str(row.maximum_price or 0)) <= 0:
                row.maximum_price = (current * Decimal("1.30")).quantize(Decimal("0.01"))
            old_stock = Decimal(str(row.stock_quantity or 0))
            reserved = Decimal(str(row.reserved_quantity or 0))
            target_stock = max(Decimal("100"), reserved + Decimal("1"))
            if old_stock < target_stock:
                row.stock_quantity = target_stock
                add_stock_ledger(row, target_stock - old_stock, main_store.name or main_store.code or "Main branch")
                stock_raised += 1
            row.is_available = row.available_online = row.available_pos = True
            priced += 1
            enabled += 1

        db.session.flush()
        # Keep every active branch saleable as well; preserve a branch's own positive price.
        for store in stores:
            if store.id == main_store.id:
                continue
            rows = store_rows.get(store.id, {})
            for product in products:
                source = main_rows.get(str(product.id))
                if source is None or Decimal(str(source.selling_price or 0)) <= 0:
                    continue
                row = rows.get(str(product.id))
                if row is None:
                    row = StoreProduct(
                        store_id=store.id, product_id=product.id,
                        cost_price=source.cost_price or 0, selling_price=0,
                        minimum_price=0, maximum_price=source.maximum_price,
                        stock_quantity=0, reserved_quantity=0, reorder_level=0,
                        is_available=False, available_online=False, available_pos=False,
                    )
                    db.session.add(row)
                    db.session.flush()
                    rows[str(product.id)] = row
                    created_rows += 1
                if Decimal(str(row.selling_price or 0)) <= 0:
                    row.selling_price = source.selling_price
                    row.minimum_price = source.minimum_price or source.selling_price
                    row.maximum_price = source.maximum_price
                    db.session.add(PriceHistory(
                        store_product_id=row.id, old_price=Decimal("0"),
                        new_price=Decimal(str(row.selling_price)),
                        reason="Copied the repaired Denmart catalogue selling price to this branch; verify local shelf price.",
                        source="BRANCH_CATALOGUE_PRICE_COPY_V4",
                    ))
                    copied_prices += 1
                if Decimal(str(row.minimum_price or 0)) <= 0:
                    row.minimum_price = row.selling_price
                if row.maximum_price is None or Decimal(str(row.maximum_price or 0)) <= 0:
                    row.maximum_price = (Decimal(str(row.selling_price)) * Decimal("1.30")).quantize(Decimal("0.01"))
                old_stock = Decimal(str(row.stock_quantity or 0))
                reserved = Decimal(str(row.reserved_quantity or 0))
                target_stock = max(Decimal("100"), reserved + Decimal("1"))
                if old_stock < target_stock:
                    row.stock_quantity = target_stock
                    add_stock_ledger(row, target_stock - old_stock, store.name or store.code or "Branch")
                    stock_raised += 1
                row.is_available = row.available_online = row.available_pos = True
                enabled += 1

        db.session.add(SystemSetting(
            business_id=business.id, key=marker_key,
            value=(f"v4 completed: {priced} main-branch named products priced; {enabled} branch rows enabled; "
                   f"{stock_raised} stock rows raised to at least 100; {created_rows} rows created; "
                   f"{copied_prices} branch prices copied. Price-map references are estimates/retail observations, "
                   "not supplier costs or a verified physical stocktake."),
        ))
        db.session.commit()



def _ensure_denmart_catalogue_stock_floor_v5():
    """Repair stale/restored stock-out flags and apply the requested >=100 baseline once.

    This migration is deliberately independent of selling-price availability: a named
    active catalogue product remains visible even when its price still needs review.
    The basket continues to reject zero-priced products.
    """
    businesses = [b for b in Business.query.order_by(Business.created_at).all()
                  if "denmart" in str(b.name or "").casefold()
                  or "denmart" in str(b.legal_name or "").casefold()]
    if not businesses:
        candidates = Business.query.order_by(Business.created_at).all()
        businesses = candidates if len(candidates) == 1 else []

    for business in businesses:
        marker_key = "denmart_catalogue_stock_floor_20261217_v5"
        if SystemSetting.query.filter_by(business_id=business.id, key=marker_key).first():
            continue
        stores = Store.query.filter_by(business_id=business.id, is_active=True).order_by(Store.created_at).all()
        if not stores:
            continue
        main = next((x for x in stores if str(x.code or "").upper() in {"MAIN", "TOLL"}), stores[0])
        linked_ids = [x[0] for x in db.session.query(StoreProduct.product_id).join(Store)
                      .filter(Store.business_id == business.id).distinct().all()]
        category_ids = [x[0] for x in db.session.query(Category.id).filter_by(business_id=business.id).all()]
        scope = []
        if linked_ids:
            scope.append(Product.id.in_(linked_ids))
        if category_ids:
            scope.extend((Product.category_id.in_(category_ids), Product.subcategory_id.in_(category_ids)))
        products = (Product.query.filter(Product.status == "ACTIVE")
                    .filter(or_(*scope) if scope else text("1=0")).all())
        products = [p for p in products if str(p.name or "").strip() and not str(p.name or "").strip().isdigit()]
        raised = created = visible = 0
        for product in products:
            for store in stores:
                row = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).first()
                if row is None:
                    row = StoreProduct(
                        store_id=store.id, product_id=product.id,
                        cost_price=Decimal("0"), selling_price=Decimal("0"),
                        minimum_price=Decimal("0"), maximum_price=None,
                        stock_quantity=Decimal("100"), reserved_quantity=Decimal("0"),
                        reorder_level=Decimal("5"), is_available=True,
                        available_online=True, available_pos=True,
                    )
                    db.session.add(row)
                    db.session.flush()
                    db.session.add(InventoryTransaction(
                        store_id=store.id, product_id=product.id,
                        transaction_type="OWNER_CATALOGUE_BASELINE", quantity=Decimal("100"),
                        unit_cost=Decimal("0"), reference_type="CATALOGUE_STOCK_FLOOR_V5",
                        reference_id=row.id,
                        notes="Owner-requested minimum 100-unit catalogue baseline; this is not a physical stocktake.",
                    ))
                    created += 1
                    raised += 1
                else:
                    current = Decimal(str(row.stock_quantity or 0))
                    reserved = Decimal(str(row.reserved_quantity or 0))
                    target = max(Decimal("100"), reserved + Decimal("1"))
                    if current < target:
                        delta = target - current
                        row.stock_quantity = target
                        db.session.add(InventoryTransaction(
                            store_id=store.id, product_id=product.id,
                            transaction_type="OWNER_CATALOGUE_BASELINE", quantity=delta,
                            unit_cost=Decimal(str(row.cost_price or 0)),
                            reference_type="CATALOGUE_STOCK_FLOOR_V5", reference_id=row.id,
                            notes="Raised to the owner-requested minimum 100-unit catalogue baseline; verify physical count.",
                        ))
                        raised += 1
                # These flags govern catalogue visibility. Price/stock checks in the
                # basket remain authoritative and prevent a zero-price checkout.
                row.is_available = True
                row.available_online = True
                row.available_pos = True
                visible += 1
        db.session.add(SystemSetting(
            business_id=business.id, key=marker_key,
            value=(f"v5 completed: {len(products)} named active products; {visible} branch rows visible; "
                   f"{raised} stock rows raised; {created} rows created. Quantities are launch baselines, "
                   "not verified physical stock counts."),
        ))
        db.session.commit()


def _ensure_denmart_left_immersive_campaign():
    """Seed a durable, photo-led immersive left-screen campaign without replacing owner work."""
    import json
    for business in Business.query.order_by(Business.created_at).all():
        if "denmart" not in str(business.name or "").casefold() and "denmart" not in str(business.legal_name or "").casefold():
            continue
        marker = "denmart_left_immersive_campaign_20261217_v1"
        if SystemSetting.query.filter_by(business_id=business.id, key=marker).first():
            continue
        key = "advert_zone_left_published_campaign"
        existing = SystemSetting.query.filter_by(business_id=business.id, key=key).first()
        previous = None
        try:
            previous = json.loads(existing.value) if existing and existing.value else None
        except (TypeError, ValueError):
            previous = None
        campaigns_key = "advert_zone_left_campaigns"
        campaign = {
            "id": "denmart-left-immersive-20261217",
            "name": "Denmart · Everyday Essentials in Motion",
            "theme": "sunrise",
            "ticker": "DENMART SUPERMARKET  •  EVERYDAY ESSENTIALS  •  DENMART.CO.KE",
            "website": "denmart.co.ke", "show_qr": True, "duration": 7,
            "schedule_enabled": False, "start_date": "", "end_date": "",
            "daily_start_time": "", "daily_end_time": "",
            "schedule_days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
            "priority": 10, "darken_screen": False, "overlay_opacity": 0.28,
            "flow_text_enabled": False, "flow_text": "",
            "media_asset_id": "", "media_name": "", "media_mime": "",
            "slides": [
                {"headline": "DENMART · MAKE EVERY MOMENT SWEETER",
                 "body": "Discover everyday favourites and little celebrations in one place.",
                 "cta": "EXPLORE DENMART.CO.KE", "image_url": "/static/advertising/cake-hero-3d.webp",
                 "image_urls": [], "show_qr": True, "duration": 8},
                {"headline": "YOUR EVERYDAY STORE, ONLINE",
                 "body": "Groceries, home essentials and personal care — ready to discover.",
                 "cta": "SHOP DENMART.CO.KE", "image_url": "/static/advertising/uploads/eglahs-cakes-hero-2026-12-15.webp",
                 "image_urls": [], "show_qr": True, "duration": 8},
                {"headline": "A BETTER WAY TO FIND YOUR FAVOURITES",
                 "body": "Browse the Denmart catalogue and discover more every day.",
                 "cta": "VISIT DENMART.CO.KE", "image_url": "/static/advertising/gifs/denmart-supermarket-colorful.gif",
                 "image_urls": [], "show_qr": True, "duration": 8},
            ],
            "updated_at": "denmart-left-immersive-seed-2026-12-17",
        }
        campaigns_row = SystemSetting.query.filter_by(business_id=business.id, key=campaigns_key).first()
        try:
            items = json.loads(campaigns_row.value or "[]") if campaigns_row else []
            if not isinstance(items, list):
                items = []
        except (TypeError, ValueError):
            items = []
        if isinstance(previous, dict) and previous.get("id") != campaign["id"]:
            if not any(isinstance(item, dict) and item.get("id") == previous.get("id") for item in items):
                items.append(previous)
        if not any(isinstance(item, dict) and item.get("id") == campaign["id"] for item in items):
            items.append(campaign)
        if campaigns_row is None:
            campaigns_row = SystemSetting(business_id=business.id, key=campaigns_key)
            db.session.add(campaigns_row)
        campaigns_row.value = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
        if existing is None:
            existing = SystemSetting(business_id=business.id, key=key)
            db.session.add(existing)
        existing.value = json.dumps(campaign, ensure_ascii=False, separators=(",", ":"))
        link_mode = SystemSetting.query.filter_by(business_id=business.id, key="advert_zone_left_link_mode").first()
        if link_mode is None:
            link_mode = SystemSetting(business_id=business.id, key="advert_zone_left_link_mode")
            db.session.add(link_mode)
        link_mode.value = "independent"
        db.session.add(SystemSetting(
            business_id=business.id, key=marker,
            value="Published one immersive left-screen campaign; any previous left campaign retained in campaign history.",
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
    # Refresh Denmart system-generated starter prices from the dated, barcode-matched
    # Kenyan retail reference map. Price-history sources marked as automatic may be
    # refreshed; owner/manual price-history entries are intentionally preserved.
    try:
        from services.recovered_price_merge import recover_missing_prices
        recover_missing_prices()
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Denmart saved-price recovery could not run during bootstrap"
        )
    try:
        _ensure_denmart_yellow_orange_ad_branding()
        _ensure_denmart_left_immersive_campaign()
    except Exception:
        import logging
        db.session.rollback()
        logging.getLogger(__name__).exception(
            "Denmart yellow/orange advert branding migration could not run during bootstrap"
        )
    _ensure_denmart_active_catalogue_sellable()
    _ensure_denmart_catalogue_sellable_v3()
    _ensure_denmart_catalogue_sellable_v4()
    _ensure_gateway_secret()
    try:
        seed_defaults()
    except IntegrityError:
        db.session.rollback()
    # Merge the GitHub catalogue and exact local image manifest into SQLite or
    # Render PostgreSQL. The versioned merge preserves live owner data.
    try:
        from catalogue_feeder import seed_catalogue_if_empty, ensure_market_prices_after_github_seed
        github_result = seed_catalogue_if_empty()
        import logging
        logging.getLogger(__name__).info("Denmart GitHub catalogue import: %s", github_result)
        ensure_market_prices_after_github_seed()
    except Exception:
        import logging
        db.session.rollback()
        logging.getLogger(__name__).exception("Denmart GitHub catalogue/image import could not run")
    _ensure_denmart_left_immersive_campaign()
    # Persist every bundled new-arrival photograph as a named catalogue product.
    try:
        from services.new_arrivals import register_bundled_arrivals
        result = register_bundled_arrivals()
        if result.get("photos"):
            import logging
            logging.getLogger(__name__).info("Denmart new-arrival image import: %s", result)
    except Exception:
        import logging
        db.session.rollback()
        logging.getLogger(__name__).exception("Denmart bundled new-arrival import could not run")
    # Final stock/visibility repair runs after GitHub products and arrivals exist.
    _ensure_denmart_catalogue_stock_floor_v5()
    # Re-run the dated barcode price merge after seed/default catalogue rows and
    # branch sellable rows exist. It is idempotent and preserves owner-entered prices.
    try:
        from services.recovered_price_merge import recover_missing_prices
        recover_missing_prices()
    except Exception:
        import logging
        db.session.rollback()
        logging.getLogger(__name__).exception(
            "Denmart post-seed saved-price recovery could not run"
        )
    # Run after seed/default product restoration so exact barcode + product-name
    # matches are available even on the very first database initialisation.
    try:
        from services.recovered_photo_merge import restore_recovered_product_photos
        restore_recovered_product_photos()
    except Exception:
        import logging
        db.session.rollback()
        logging.getLogger(__name__).exception(
            "Denmart recovered product-photo merge could not run during bootstrap"
        )
    # Publish the new photo-led Denmart advertising campaign once. This deliberately
    # replaces legacy ad campaigns, but never touches products, prices, stock or orders.
    try:
        from services.denmart_new_ad_campaigns import seed_new_denmart_ad_campaigns
        seed_new_denmart_ad_campaigns()
    except Exception:
        import logging
        db.session.rollback()
        logging.getLogger(__name__).exception(
            "Denmart new advertising campaign seed could not run during bootstrap"
        )


def database_summary():
    return {
        "dialect": db.engine.url.get_backend_name(),
        "database": str(db.engine.url.database or ""),
        "has_business": Business.query.first() is not None,
        "store_count": Store.query.count(),
    }
