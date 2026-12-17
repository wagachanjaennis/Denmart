"""Seed catalogue identity and keep product images aligned with the GitHub media vault.

GitHub intentionally does NOT seed prices, costs, stock, availability or transaction
history. Those belong to the restorable operational SQLite database.
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from extensions import db
from models import (Business, Store, PricingRule, Category, Product, ProductImage,
                    ProductAlias, StoreProduct, SystemSetting)

log = logging.getLogger(__name__)
TABLE_ORDER = ("categories", "products", "product_images", "product_aliases")


def _utc(value):
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _valid_vault_path(relative_url, project_root):
    raw = str(relative_url or "").strip()
    if not raw.startswith("/static/catalogue/github-vault/") or ".." in raw.split("?")[0].split("/"):
        return False
    rel = raw.split("?", 1)[0].removeprefix("/static/")
    static_root = (project_root / "static").resolve()
    path = (static_root / rel).resolve()
    try:
        path.relative_to(static_root)
    except ValueError:
        return False
    return path.is_file() and path.stat().st_size > 0


def apply_github_image_manifest():
    """Apply GitHub's image choices unless the database has a newer admin edit.

    This is intentionally an image-only overlay. It never writes any price, stock,
    availability, sale, customer, payment or user fields.
    """
    project_root = Path(__file__).resolve().parent
    manifest_path = project_root / "seed" / "catalogue_image_manifest.json"
    if not manifest_path.is_file():
        return {"applied": 0, "preserved_newer_admin_images": 0, "missing_assets": 0}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.exception("Denmart GitHub image manifest could not be read: %s", exc)
        return {"applied": 0, "preserved_newer_admin_images": 0, "missing_assets": 1}

    manifest_time = _utc(manifest.get("generated_at"))
    if not manifest_time:
        log.warning("Denmart image manifest has no valid generated_at timestamp.")
        return {"applied": 0, "preserved_newer_admin_images": 0, "missing_assets": 1}

    applied = preserved = missing = 0
    entries = manifest.get("images") or {}
    for product_id, entry in entries.items():
        image_url = str((entry or {}).get("image_url") or "").strip()
        if not image_url or not _valid_vault_path(image_url, project_root):
            missing += 1
            continue
        product = db.session.get(Product, str(product_id))
        expected_slug = str(entry.get("product_slug") or "").strip()
        if product and expected_slug and product.slug != expected_slug:
            product = None
        if not product and expected_slug:
            product = Product.query.filter_by(slug=expected_slug).first()
        if not product:
            continue
        rows = ProductImage.query.filter_by(product_id=product.id).all()
        # Compare with the source photo timestamp, not the manifest build time.
        # First-boot catalogue seeding updates Product.updated_at and creates
        # GITHUB_CATALOGUE rows, neither of which should masquerade as a newer
        # administrator image. A genuinely newer ADMIN_UPLOAD row is preserved.
        source_time = _utc(entry.get("source_created_at")) or manifest_time
        candidate_times = [
            _utc(row.created_at) for row in rows
            if _utc(row.created_at)
            and str(row.source_type or "").upper() != "GITHUB_CATALOGUE"
        ]
        latest_image_time = max(candidate_times, default=None)
        if latest_image_time and latest_image_time > source_time:
            preserved += 1
            continue
        if str(product.image_url or "").strip() == image_url and len(rows) == 1 and rows[0].source_type == "GITHUB_CATALOGUE":
            continue

        product.image_url = image_url
        for row in rows:
            db.session.delete(row)
        db.session.add(ProductImage(
            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"denmart-github-media-row:{product.id}:{entry.get('sha256','')}")),
            product_id=product.id,
            image_url=image_url,
            thumbnail_url=image_url,
            alt_text=str(entry.get("product_name") or product.name or "Denmart product")[:240],
            source_type="GITHUB_CATALOGUE",
            license_info=("Bundled from Denmart's catalogue snapshot. Original source type: "
                          + str(entry.get("source_type") or "unknown")
                          + ". Original source metadata is retained in seed/catalogue_image_manifest.json."),
            sort_order=0,
            is_primary=True,
            created_at=manifest_time.replace(tzinfo=None),
        ))
        applied += 1

    if applied:
        db.session.commit()
    return {"applied": applied, "preserved_newer_admin_images": preserved, "missing_assets": missing}


def _ensure_price_neutral_store_rows(store, pricing_rule):
    """Create zero-priced placeholders only for catalogue products missing a store row.

    This lets a fresh database know every SKU without copying stale prices from GitHub.
    A full SQLite restore supplies current prices, stock and availability afterward.
    """
    product_ids = [row[0] for row in db.session.query(Product.id).all()]
    existing = {
        row[0] for row in db.session.query(StoreProduct.product_id).filter_by(store_id=store.id).all()
    }
    missing = [pid for pid in product_ids if pid not in existing]
    for product_id in missing:
        db.session.add(StoreProduct(
            id=str(uuid.uuid4()), store_id=store.id, product_id=product_id,
            cost_price=0, selling_price=0, minimum_price=0, maximum_price=None,
            stock_quantity=0, reserved_quantity=0, reorder_level=20,
            is_available=True, available_online=False, available_pos=False,
            pricing_rule_id=pricing_rule.id if pricing_rule else None,
        ))
    if missing:
        db.session.commit()

    # Never let a zero-priced SKU accidentally be purchased for KSh 0.
    # The product remains in the catalogue; both sales channels stay off until
    # an administrator enters a real selling price.
    zero_price_rows = (StoreProduct.query.filter_by(store_id=store.id)
                       .filter(StoreProduct.selling_price <= 0).all())
    disabled = 0
    for row in zero_price_rows:
        changed = bool(row.available_online) or bool(row.available_pos)
        if changed:
            row.available_online = False
            row.available_pos = False
            disabled += 1
    if disabled:
        db.session.commit()
    return len(missing)


def _seed_datetime(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def _seed_decimal(value):
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def seed_catalogue_if_empty():
    """Merge the GitHub catalogue into the bootstrapped database without prices.

    The bootstrap code may already have created some starter products. We match
    by stable slug and remap all image/alias foreign keys instead of attempting
    raw INSERT OR IGNORE statements that could collide on unique slugs.
    """
    project_root = Path(__file__).resolve().parent
    seed_file = project_root / "seed" / "catalogue_seed.json"
    if not seed_file.is_file():
        return {"seeded": False, "reason": "catalogue_seed.json missing"}
    business = Business.query.order_by(Business.created_at).first()
    store = Store.query.filter_by(business_id=business.id).order_by(Store.created_at).first() if business else None
    if not business or not store:
        return {"seeded": False, "reason": "business/store bootstrap incomplete"}
    # The merge uses SQLAlchemy ORM operations only and is portable across the
    # SQLite development database and Render PostgreSQL production database.
    marker_key = "denmart_github_catalogue_seed_20261217_v1"
    marker = SystemSetting.query.filter_by(business_id=business.id, key=marker_key).first()
    if marker:
        media = apply_github_image_manifest()
        return {"seeded": False, "reason": "GitHub catalogue already merged",
                "image_manifest": media}

    payload = json.loads(seed_file.read_text(encoding="utf-8"))
    tables = payload.get("tables", {})
    category_rows = (tables.get("categories") or {}).get("rows") or []
    product_rows = (tables.get("products") or {}).get("rows") or []
    image_rows = (tables.get("product_images") or {}).get("rows") or []
    alias_rows = (tables.get("product_aliases") or {}).get("rows") or []
    image_manifest_path = project_root / "seed" / "catalogue_image_manifest.json"
    try:
        image_manifest = json.loads(image_manifest_path.read_text(encoding="utf-8")) if image_manifest_path.is_file() else {}
    except Exception:
        image_manifest = {}
    manifest_images = image_manifest.get("images") or {}

    # First map categories by business + slug so new products point at the
    # canonical category IDs created by the current bootstrap.
    category_by_slug = {str(row.slug): row for row in Category.query.filter_by(business_id=business.id).all()}
    category_id_map = {}
    for source in category_rows:
        old_id = str(source.get("id") or "").strip()
        slug = str(source.get("slug") or "").strip()
        if not old_id or not slug:
            continue
        existing = category_by_slug.get(slug)
        if existing:
            category_id_map[old_id] = existing.id
            continue
        occupied = db.session.get(Category, old_id)
        new_id = old_id if not occupied else str(uuid.uuid4())
        category = Category(
            id=new_id,
            business_id=business.id,
            parent_id=None,
            name=str(source.get("name") or slug)[:120],
            slug=slug[:140],
            description=source.get("description"),
            image_url=source.get("image_url"),
            sort_order=int(source.get("sort_order") or 0),
            is_active=bool(source.get("is_active", True)),
        )
        db.session.add(category)
        category_by_slug[slug] = category
        category_id_map[old_id] = new_id
    db.session.flush()

    # Resolve parent references after all category IDs have been mapped.
    for source in category_rows:
        old_id = str(source.get("id") or "").strip()
        mapped_id = category_id_map.get(old_id)
        parent_old = str(source.get("parent_id") or "").strip()
        if mapped_id and parent_old and parent_old in category_id_map:
            category = db.session.get(Category, mapped_id)
            if category and not category.parent_id:
                category.parent_id = category_id_map[parent_old]

    # Match existing starter/live products by ID first, then their unique slug.
    current_products = Product.query.all()
    product_by_slug = {str(row.slug): row for row in current_products if row.slug}
    product_by_id = {str(row.id): row for row in current_products}
    product_id_map = {}
    for source in product_rows:
        old_id = str(source.get("id") or "").strip()
        slug = str(source.get("slug") or "").strip()
        if not old_id or not slug:
            continue
        existing = product_by_id.get(old_id)
        if existing and existing.slug != slug:
            existing = None
        if not existing:
            existing = product_by_slug.get(slug)
        if existing:
            product_id_map[old_id] = existing.id
            # Never replace a live/admin-maintained product image or its details
            # with older catalogue seed data. Fill only missing references.
            if not existing.image_url and source.get("image_url"):
                existing.image_url = source.get("image_url")
            continue

        product_id = old_id if old_id not in product_by_id else str(uuid.uuid4())
        category_id = category_id_map.get(str(source.get("category_id") or ""), source.get("category_id"))
        subcategory_id = category_id_map.get(str(source.get("subcategory_id") or ""), source.get("subcategory_id"))
        product = Product(
            id=product_id,
            barcode=source.get("barcode"),
            sku=source.get("sku"),
            name=str(source.get("name") or "Unnamed product")[:240],
            slug=slug[:260],
            brand=source.get("brand"),
            description=source.get("description"),
            category_id=category_id,
            subcategory_id=subcategory_id,
            unit=source.get("unit") or "unit",
            pack_size=source.get("pack_size"),
            weight=_seed_decimal(source.get("weight")),
            volume=_seed_decimal(source.get("volume")),
            manufacturer=source.get("manufacturer"),
            country_of_origin=source.get("country_of_origin"),
            search_keywords=source.get("search_keywords"),
            image_url=source.get("image_url"),
            status=source.get("status") or "ACTIVE",
            created_at=_seed_datetime(source.get("created_at")) or datetime.now(timezone.utc),
            updated_at=_seed_datetime(source.get("updated_at")) or datetime.now(timezone.utc),
        )
        db.session.add(product)
        product_by_slug[slug] = product
        product_by_id[product_id] = product
        product_id_map[old_id] = product_id
    db.session.flush()

    # Import image rows using the resolved product IDs. If the current database
    # already has a later admin photo, do not reintroduce an older gallery image.
    image_counts = {"inserted": 0, "skipped_newer_current_photo": 0}
    for source in image_rows:
        old_product_id = str(source.get("product_id") or "").strip()
        mapped_product_id = product_id_map.get(old_product_id, old_product_id)
        product = db.session.get(Product, mapped_product_id)
        if not product:
            continue
        source_created = _seed_datetime(source.get("created_at"))
        current_rows = ProductImage.query.filter_by(product_id=mapped_product_id).all()
        manifest_entry = manifest_images.get(old_product_id) or {}
        protected_source_time = _utc(manifest_entry.get("source_created_at"))
        comparison_time = protected_source_time or _utc(source_created)
        newer_current = any(
            _utc(row.created_at) and comparison_time and _utc(row.created_at) > comparison_time
            and str(row.source_type or "").upper() != "GITHUB_CATALOGUE"
            for row in current_rows
        )
        if newer_current:
            image_counts["skipped_newer_current_photo"] += 1
            continue
        image_id = str(source.get("id") or "").strip() or str(uuid.uuid4())
        image_url = str(source.get("image_url") or "").strip()
        if not image_url or db.session.get(ProductImage, image_id):
            continue
        db.session.add(ProductImage(
            id=image_id,
            product_id=mapped_product_id,
            image_url=image_url,
            thumbnail_url=source.get("thumbnail_url"),
            alt_text=source.get("alt_text"),
            source_type=source.get("source_type"),
            license_info=source.get("license_info"),
            sort_order=int(source.get("sort_order") or 0),
            is_primary=bool(source.get("is_primary", False)),
            created_at=source_created or datetime.now(timezone.utc),
        ))
        image_counts["inserted"] += 1
    db.session.flush()

    # Aliases use product IDs too, so they must be remapped as part of the merge.
    alias_inserted = 0
    existing_alias_ids = {row[0] for row in db.session.query(ProductAlias.id).all()}
    for source in alias_rows:
        old_product_id = str(source.get("product_id") or "").strip()
        mapped_product_id = product_id_map.get(old_product_id, old_product_id)
        if not db.session.get(Product, mapped_product_id):
            continue
        alias_id = str(source.get("id") or "").strip() or str(uuid.uuid4())
        if alias_id in existing_alias_ids:
            continue
        db.session.add(ProductAlias(
            id=alias_id,
            product_id=mapped_product_id,
            alias=str(source.get("alias") or "")[:240],
            alias_type=source.get("alias_type") or "SEARCH",
        ))
        existing_alias_ids.add(alias_id)
        alias_inserted += 1

    db.session.commit()

    # Price-neutral rows only. Never import store_products from GitHub.
    pricing_rule = PricingRule.query.filter_by(business_id=business.id, store_id=store.id).order_by(PricingRule.priority.asc()).first()
    created_price_neutral_rows = _ensure_price_neutral_store_rows(store, pricing_rule)
    media = apply_github_image_manifest()
    db.session.add(SystemSetting(
        business_id=business.id, key=marker_key,
        value=(f"Imported {len(product_id_map)} catalogue identities; "
               f"{image_counts['inserted']} image records; {alias_inserted} aliases; "
               "GitHub image manifest applied. Prices and inventory remain database-owned."),
    ))
    db.session.commit()
    return {
        "seeded": True,
        "categories_mapped": len(category_id_map),
        "products_mapped": len(product_id_map),
        "product_images_inserted": image_counts["inserted"],
        "product_images_skipped_newer_current_photo": image_counts["skipped_newer_current_photo"],
        "product_aliases_inserted": alias_inserted,
        "price_neutral_store_rows_created": created_price_neutral_rows,
        "image_manifest": media,
        "prices_source": "live business database only; owner prices remain authoritative",
    }



def ensure_market_prices_after_github_seed():
    """Run the existing Kenyan retail starter-pricing pass after GitHub catalogue import.

    Existing positive selling prices and acceptable price-history values are preserved.
    Only unpriced rows are estimated, and the bootstrap routine records the estimate
    source in PriceHistory. This is a one-time, versioned migration.
    """
    businesses = Business.query.order_by(Business.created_at).all()
    if not businesses:
        return {"processed": False, "reason": "business bootstrap incomplete"}

    version_key = "denmart_github_seed_pricing_after_catalogue_20261217_v2"
    legacy_key = "denmart_active_catalogue_sellable_20261201_v2"
    pending = [business for business in businesses if not SystemSetting.query.filter_by(
        business_id=business.id, key=version_key
    ).first()]
    if not pending:
        return {"processed": False, "reason": "already applied"}

    # The previous bootstrap pass ran before the GitHub feeder on first boot.
    # Clear its one-time marker for this single post-import pass. The underlying
    # routine preserves every positive price and restores valid price history.
    for business in pending:
        legacy = SystemSetting.query.filter_by(
            business_id=business.id, key=legacy_key
        ).first()
        if legacy:
            db.session.delete(legacy)
    db.session.commit()

    from bootstrap import _ensure_denmart_active_catalogue_sellable
    _ensure_denmart_active_catalogue_sellable()

    for business in pending:
        marker = SystemSetting.query.filter_by(
            business_id=business.id, key=version_key
        ).first()
        if not marker:
            db.session.add(SystemSetting(
                business_id=business.id,
                key=version_key,
                value=("Applied once after GitHub catalogue import. Existing positive prices and "
                       "valid price history preserved; zero-price products priced using the "
                       "Kenyan retail starter-estimate rules where product identity allowed."),
            ))
    db.session.commit()
    return {"processed": True, "businesses": len(pending), "source": "existing Kenyan market starter estimator"}
