from io import BytesIO
import base64
import mimetypes
import re
from functools import lru_cache
import json
from pathlib import Path
from urllib.parse import urlparse
import ipaddress
import socket
import requests

from PIL import Image, ImageDraw, ImageFont
from flask import Blueprint, render_template, request, session, send_file, Response, redirect, current_app, jsonify, url_for
from sqlalchemy import or_, case, func
from extensions import db
from models import Product, Store, StoreProduct, Category, ProductAlias, ProductImage, Business, SystemSetting
from services.search import forgiving_rank
from services.branding import brand_display_name
from services.product_images import (public_product_image, has_public_product_image, data_url_to_bytes, is_data_image_url, product_image_source, product_image_sources, REAL_PRODUCT_IMAGES, real_product_image_url)

bp = Blueprint("shop", __name__)


def active_stores():
    return Store.query.filter_by(is_active=True).order_by(Store.name).all()


def selected_store():
    stores = active_stores()
    requested = request.args.get("store", "").strip()
    store = next((s for s in stores if s.code.lower() == requested.lower() or s.id == requested), None)
    if store:
        session["store_code"] = store.code
        return store
    saved = session.get("store_code")
    if saved:
        store = next((s for s in stores if s.code.lower() == str(saved).lower()), None)
        if store:
            return store
    return stores[0] if stores else None


def _attach_saved_product_images(rows):
    """Make older ProductImage-table records visible without one query per product."""
    product_ids = {str(row.product_id) for row in rows}
    if not product_ids:
        return rows
    try:
        image_rows = (ProductImage.query.filter(ProductImage.product_id.in_(product_ids))
                      .order_by(ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.created_at).all())
    except Exception:
        current_app.logger.exception("Could not load saved catalogue images")
        return rows
    primary_by_product = {}
    gallery_by_product = {}
    durable_by_product = {}
    for image_row in image_rows:
        key = str(image_row.product_id)
        url = str(image_row.image_url or "").strip()
        if not url:
            continue
        if getattr(image_row, "source_type", "") == "denmart-offline-cache":
            durable_by_product.setdefault(key, []).append(url)
            continue
        primary_by_product.setdefault(key, url)
        gallery_by_product.setdefault(key, []).append(url)
    # Detect external image URLs shared across different SKUs in the selected page.
    # A shared supplier URL may point to a single pack size and must not be reused for
    # different flavours or weights. Local/data URLs are intentionally excluded here.
    remote_candidates = set()
    for row in rows:
        current = str(getattr(row.product, "image_url", "") or "").strip()
        if current.startswith(("https://", "http://")):
            remote_candidates.add(current)
        primary_value = str(primary_by_product.get(str(row.product_id), "") or "").strip()
        if primary_value.startswith(("https://", "http://")):
            remote_candidates.add(primary_value)
        for value in gallery_by_product.get(str(row.product_id), []):
            if str(value).startswith(("https://", "http://")):
                remote_candidates.add(str(value))
    ambiguous = set()
    if remote_candidates:
        try:
            duplicate_products = (db.session.query(Product.image_url)
                                  .filter(Product.image_url.in_(remote_candidates))
                                  .group_by(Product.image_url)
                                  .having(db.func.count(Product.id) > 1).all())
            ambiguous.update(str(value[0]) for value in duplicate_products if value and value[0])
            duplicate_images = (db.session.query(ProductImage.image_url)
                                .filter(ProductImage.image_url.in_(remote_candidates))
                                .group_by(ProductImage.image_url)
                                .having(db.func.count(ProductImage.id) > 1).all())
            ambiguous.update(str(value[0]) for value in duplicate_images if value and value[0])
        except Exception:
            current_app.logger.debug("Could not validate duplicate remote product image sources", exc_info=True)
    for row in rows:
        key = str(row.product_id)
        saved = primary_by_product.get(key, "")
        if saved:
            row.product._denmart_saved_image_url = saved
        row.product._denmart_gallery_image_urls = gallery_by_product.get(key, [])
        row.product._denmart_durable_image_urls = durable_by_product.get(key, [])
        row.product._denmart_ambiguous_image_urls = ambiguous
    return rows


def catalogue_query(store=None, q="", category="", max_rows=2000):
    query = (StoreProduct.query.join(Product)
             .filter(StoreProduct.is_available.is_(True), StoreProduct.available_online.is_(True),
                     Product.status == "ACTIVE"))
    from services.storefront_barcode_scope import apply_storefront_barcode_scope
    query = apply_storefront_barcode_scope(query)
    if store:
        query = query.filter(StoreProduct.store_id == store.id)
    if category:
        query = query.filter(or_(Product.category_id == category, Product.subcategory_id == category))
    # Keep storefront requests bounded: rendering thousands of product cards makes
    # the first page slow, especially on mobile connections and free hosting.
    rows = query.order_by(Product.name).limit(max(1, min(int(max_rows), 2000))).all()
    rows = _attach_saved_product_images(rows)
    # Only the public online catalogue consumes this overlay. POS and offline sync
    # endpoints remain tied to local database barcodes, stock and prices.
    from services.catalogue_feeder import apply_online_feeder_overlay
    rows = apply_online_feeder_overlay(rows, store.business_id if store else None)
    if not q:
        has_manual_order = _has_custom_storefront_order(store)
        priority_ranks = _catalogue_priority_ranks()
        if has_manual_order:
            # Photo availability always wins globally; saved manual order is kept
            # only within the photographed and no-photo groups.
            return sorted(rows, key=lambda row: (
                0 if has_public_product_image(row.product) else 1,
                row.storefront_sort_order is None,
                row.storefront_sort_order if row.storefront_sort_order is not None else 10**9,
                priority_ranks.get(str(row.product_id), 100000),
                (row.product.name or "").casefold(),
            ))
        return sorted(rows, key=lambda row: (
            0 if has_public_product_image(row.product) else 1,
            priority_ranks.get(str(row.product_id), 100000),
            (row.product.name or "").casefold(),
        ))
    product_ids = [row.product_id for row in rows]
    aliases_by_product = {}
    if product_ids:
        for alias in ProductAlias.query.filter(ProductAlias.product_id.in_(product_ids)).all():
            aliases_by_product.setdefault(alias.product_id, []).append(alias.alias)
    ranked = forgiving_rank(rows, q, aliases_by_product=aliases_by_product, limit=300)
    # Preserve relevance for searches. Image availability must never outrank the query.
    return ranked


def _product_family(row):
    """A light display-only family key used to keep similar items apart in browse order."""
    product = row.product
    name = str(getattr(product, "name", "") or "").casefold()
    rules = (
        ("milk", ("milk",)), ("yoghurt", ("yoghurt", "yogurt")),
        ("soft-drinks", ("soft drink", "soda", "cola", "fanta", "sprite", "7 up", "pepsi", "tonic")),
        ("juice", ("juice", "nectar")), ("water", ("water", "mineral water")),
        ("bread", ("bread", "loaf", "buns", "mandazi")), ("eggs", ("egg",)),
        ("flour", ("flour",)), ("rice", ("rice",)), ("oil", ("cooking oil", "vegetable oil", "sunflower oil")),
        ("toothpaste", ("toothpaste", "tooth paste", "colgate", "closeup")),
        ("laundry", ("detergent", "washing powder", "fabric softener", "comfort", "omo", "ariel")),
        ("tissue", ("tissue", "toilet paper", "serviettes", "napkin")),
        ("snacks", ("crisps", "chips", "biscuits", "cookies", "chocolate", "sweets", "lollipop")),
        ("soap", ("soap", "body wash", "shower gel")), ("shampoo", ("shampoo", "conditioner")),
        ("sugar", ("sugar",)), ("tea-coffee", ("tea", "coffee", "milo", "cocoa")),
        ("fresh-produce", ("banana", "potato", "tomato", "onion", "avocado", "mango", "apple", "orange")),
    )
    for family, terms in rules:
        if any(term in name for term in terms):
            return family
    # Use the scalar FK rather than lazy-loading category rows per product.
    category_id = str(getattr(product, "subcategory_id", "") or getattr(product, "category_id", "") or "").strip()
    if category_id:
        return "category:" + category_id
    # A few random-UUID-ordered generic groups are better than long alphabetical brand runs.
    return "misc:" + (str(getattr(product, "brand", "") or "").casefold()[:24] or name.split(" ", 1)[0])


def _interleave_catalogue(rows):
    """Round-robin product families to avoid long runs of the same item type."""
    buckets = {}
    order = []
    for row in rows:
        family = _product_family(row)
        if family not in buckets:
            buckets[family] = []
            order.append(family)
        buckets[family].append(row)
    # Rotate group start so the same family is not always the first card on each page.
    if len(order) > 1:
        order = order[1:] + order[:1]
    mixed = []
    while order:
        next_order = []
        for family in order:
            if buckets[family]:
                mixed.append(buckets[family].pop(0))
            if buckets[family]:
                next_order.append(family)
        order = next_order
    return mixed


@lru_cache(maxsize=1)
def _core_catalogue_barcodes():
    """Barcodes from the operator-supplied price list; identity only, no price/stock data."""
    path = Path(current_app.root_path) / "data" / "denmart_core_catalogue_manifest_20261226.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return tuple(sorted({str(row.get("barcode") or "").strip()
                             for row in payload.get("products", [])
                             if str(row.get("barcode") or "").strip()
                             and str(row.get("product_name") or "").strip().casefold() != "test"}))
    except Exception:
        return tuple()


@lru_cache(maxsize=1)
def _core_catalogue_names():
    """Name fallbacks for price-list items whose barcode is absent/inconsistent in the seed."""
    path = Path(current_app.root_path) / "data" / "denmart_core_catalogue_manifest_20261226.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        names = set()
        for row in payload.get("products", []):
            if str(row.get("product_name") or "").strip().casefold() == "test":
                continue
            if row.get("matched_by_exact_name_in_catalogue_snapshot") or row.get("matched_by_barcode_in_catalogue_snapshot"):
                for value in (row.get("product_name"), row.get("matched_catalogue_name")):
                    cleaned = str(value or "").strip().casefold()
                    if cleaned:
                        names.add(cleaned)
        return tuple(sorted(names))
    except Exception:
        return tuple()


@lru_cache(maxsize=4)
def _barcode_photo_codes_for_static_folder(static_folder):
    """Return barcode stems for image files actually bundled in the barcode folder."""
    folder = Path(static_folder) / "catalogue" / "by-barcode"
    codes = set()
    try:
        for path in folder.iterdir():
            if (path.is_file() and path.suffix.lower() in {".webp", ".png", ".jpg", ".jpeg", ".avif"}
                    and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", path.stem) and path.stat().st_size > 128):
                codes.add(path.stem)
    except (FileNotFoundError, NotADirectoryError, PermissionError, OSError):
        return tuple()
    return tuple(sorted(codes))


def _catalogue_barcode_photo_codes():
    """Barcode-named GitHub photos, including new images not yet stored in Product.image_url."""
    static_folder = current_app.static_folder or str(Path(current_app.root_path) / "static")
    return _barcode_photo_codes_for_static_folder(str(Path(static_folder).resolve()))


@lru_cache(maxsize=1)
def _manifest_real_photo_product_ids():
    """Product IDs with real image files recorded in either bundled photo manifest."""
    root = Path(current_app.root_path).resolve()
    static_root = Path(current_app.static_folder or (root / "static")).resolve()
    found = set()
    for manifest in (
        root / "catalogue" / "catalogue-image-manifest.json",
        static_root / "catalogue" / "catalogue-image-manifest.json",
    ):
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            products = payload.get("products", {}) if isinstance(payload, dict) else {}
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(products, dict):
            continue
        for product_id, item in products.items():
            if not isinstance(item, dict) or item.get("type") != "photo":
                continue
            candidate = str(item.get("url") or "").strip()
            file_name = str(item.get("file") or "").strip()
            candidates = []
            if candidate.startswith("/static/"):
                candidates.append(static_root / candidate.removeprefix("/static/").split("?", 1)[0])
            if file_name:
                relative_file = file_name.lstrip("/\\")
                candidates.append(static_root / "catalogue" / relative_file)
                if not relative_file.startswith("by-barcode/"):
                    candidates.append(static_root / "catalogue" / "products" / relative_file)
            for image_path in candidates:
                try:
                    resolved = image_path.resolve()
                    resolved.relative_to(static_root)
                    if resolved.is_file() and resolved.stat().st_size > 128:
                        found.add(str(product_id))
                        break
                except (OSError, ValueError):
                    continue
    return tuple(sorted(found))


@lru_cache(maxsize=1)
def _catalogue_priority_ranks():
    """A stable order for popular everyday essentials in the first storefront rows."""
    path = Path(current_app.root_path) / "data" / "catalogue_image_priority.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        products = payload.get("priority_products", [])
        return {str(item.get("product_id")): int(item.get("rank", index + 1))
                for index, item in enumerate(products) if item.get("product_id")}
    except Exception:
        return {}


def _has_custom_storefront_order(store):
    if not store:
        return False
    return (StoreProduct.query.filter_by(store_id=store.id)
            .filter(StoreProduct.storefront_sort_order.isnot(None)).limit(1).first() is not None)


def _storefront_catalogue_order(query, store=None, q="", category=""):
    """Put every photo-backed barcode-listed product first."""
    if q:
        return query.order_by(Product.name, Product.id)

    has_manual_order = _has_custom_storefront_order(store)
    # A saved ProductImage gallery is a real photo even when Product.image_url is blank.
    gallery_image_exists = db.session.query(ProductImage.id).filter(
        ProductImage.product_id == Product.id
    ).exists()

    # Include barcode-named assets uploaded to static/catalogue/by-barcode.
    # The source helper already serves these files by barcode, but a SQL ordering
    # rule that ignores them can leave those photographed products far down the list.
    barcode_photo_codes = _catalogue_barcode_photo_codes()
    barcode_photo_exists = (Product.barcode.in_(barcode_photo_codes)
                            if barcode_photo_codes else False)

    # Also account for exact-name photos and the existing image manifest. New Arrival
    # photos are attached to Product.image_url and/or ProductImage and naturally join
    # this same photographed group rather than being placed in a separate lower band.
    curated_photo_names = tuple(name for name in REAL_PRODUCT_IMAGES if real_product_image_url(name))
    manifest_photo_ids = _manifest_real_photo_product_ids()
    photo_sources_exist = or_(
        Product.image_url.like("/static/%"), Product.image_url.like("data:image/%"),
        Product.image_url.like("http://%"), Product.image_url.like("https://%"),
        gallery_image_exists, barcode_photo_exists,
        Product.name.in_(curated_photo_names) if curated_photo_names else False,
        Product.id.in_(manifest_photo_ids) if manifest_photo_ids else False,
    )
    image_rank = case((photo_sources_exist, 0), else_=1)

    ranks = _catalogue_priority_ranks()
    priority_rank = case(ranks, value=Product.id, else_=100000) if ranks else Product.name
    order_terms = [image_rank]
    if has_manual_order:
        # Preserve operator ordering inside each group, never allowing an old manual
        # sequence to put an image gap above a product with a photo.
        order_terms.extend([StoreProduct.storefront_sort_order.is_(None),
                            StoreProduct.storefront_sort_order.asc()])
    order_terms.extend([priority_rank, Product.name, Product.id])
    return query.order_by(*order_terms)


def catalogue_page(store=None, q="", category="", page=1, page_size=60):
    """Fetch one bounded storefront batch instead of loading the full catalogue."""
    query = (StoreProduct.query.join(Product)
             .filter(StoreProduct.is_available.is_(True), StoreProduct.available_online.is_(True),
                     Product.status == "ACTIVE"))
    from services.storefront_barcode_scope import apply_storefront_barcode_scope
    query = apply_storefront_barcode_scope(query)
    if store:
        query = query.filter(StoreProduct.store_id == store.id)
    if category:
        query = query.filter(or_(Product.category_id == category, Product.subcategory_id == category))
    if q:
        needle = f"%{q[:100]}%"
        alias_ids = db.session.query(ProductAlias.product_id).filter(ProductAlias.alias.ilike(needle))
        query = query.filter(or_(Product.name.ilike(needle), Product.brand.ilike(needle),
                                 Product.barcode.ilike(needle), Product.sku.ilike(needle), Product.id.in_(alias_ids)))
    page = max(1, min(int(page or 1), 10000))
    page_size = max(12, min(int(page_size or 60), 72))
    total = query.count()
    query = _storefront_catalogue_order(query, store=store, q=q, category=category)
    rows = (query.offset((page - 1) * page_size).limit(page_size).all())
    rows = _attach_saved_product_images(rows)
    from services.catalogue_feeder import apply_online_feeder_overlay
    rows = apply_online_feeder_overlay(rows, store.business_id if store else None)
    return rows, total


@bp.get("/shop/api/products")
def shop_products_api():
    """Paginated real product records; keeps database barcodes and stock/prices authoritative."""
    store = selected_store()
    if not store:
        return jsonify(ok=True, items=[], page=1, has_more=False, total=0)
    q = request.args.get("q", "").strip()[:100]
    category = request.args.get("category", "").strip()
    page = request.args.get("page", default=1, type=int) or 1
    items, total = catalogue_page(store, q=q, category=category, page=page, page_size=50)
    results = []
    # Resolve category names in one query; never trigger one lazy SQL query per card.
    category_ids = {str(value) for row in items for value in
                    (getattr(row.product, "category_id", None), getattr(row.product, "subcategory_id", None)) if value}
    category_names = {}
    if category_ids:
        try:
            category_rows = Category.query.filter(Category.id.in_(category_ids)).all()
            category_names = {str(category.id): str(category.name or "") for category in category_rows}
        except Exception:
            current_app.logger.exception("Could not load category labels for shop pagination")
    for row in items:
        product = row.product
        # Only publish an image URL when a real source, local photo or saved upload
        # is known. This prevents the first page from launching thousands of slow
        # external lookups for catalogue entries that have never had an image.
        image = public_product_image(product)
        category_name = category_names.get(str(product.subcategory_id or product.category_id or ""), "")
        price = float(row.selling_price or 0)
        available = float(row.stock_quantity or 0) > float(row.reserved_quantity or 0)
        results.append({
            "id": str(row.id), "product_id": str(product.id), "name": product.name or "Product",
            "brand": product.brand or "Everyday essentials", "barcode": str(product.barcode or ""),
            "sku": str(product.sku or ""), "unit": str(product.unit or ""),
            "pack_size": str(product.pack_size or ""), "category_id": str(product.subcategory_id or product.category_id or ""),
            "category": category_name, "slug": str(product.slug or ""),
            "url": url_for("shop.product", slug=product.slug) + "?store=" + store.code,
            "image": image, "price": price, "in_stock": available,
        })
    return jsonify(ok=True, items=results, page=max(1, page), page_size=50,
                   total=total, has_more=max(1, page) * 50 < total)


@bp.get("/")
def home():
    store = selected_store()
    categories = (Category.query.filter_by(business_id=store.business_id, is_active=True)
                  .order_by(Category.sort_order, Category.name).all()) if store else []
    # First paint is intentionally bounded for mobile/free hosting; infinite scrolling
    # continues through the current database-backed catalogue without a giant query.
    products, total_products = catalogue_page(store, page=1, page_size=50) if store else ([], 0)
    return render_template(
        "shop/home.html",
        stores=active_stores(),
        store=store,
        products=products,
        categories=categories,
        total_products=total_products,
    )

@bp.get("/shop")
def shop():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()
    store = selected_store()
    # Search, category aisles and all-products browsing use one bounded SQL page.
    # Name/brand/barcode/SKU and saved aliases are searched in the database directly;
    # the next 50 results arrive only as the shopper scrolls.
    products, total = catalogue_page(store, q=q, category=category, page=1, page_size=50) if store else ([], 0)
    categories = (Category.query.filter_by(business_id=store.business_id, is_active=True)
                  .order_by(Category.sort_order, Category.name).all()) if store else []
    return render_template("shop/shop.html", products=products, q=q, store=store, stores=active_stores(), categories=categories, product_count=total)


@bp.get("/contact")
def contact():
    # The locations page carries the currently configured mart phone and address.
    return redirect(url_for("shop.locations"))


@bp.get("/locations")
def locations():
    stores = active_stores()
    return render_template("shop/locations.html", stores=stores, store=selected_store())


@bp.get("/locations/<store_code>")
def location_detail(store_code):
    stores = active_stores()
    store = next((item for item in stores if item.code.lower() == store_code.lower() or item.id == store_code), None)
    if not store:
        return ("", 404)
    return render_template("shop/location_detail.html", store=store, stores=stores)


@bp.get("/robots.txt")
def robots_txt():
    base = request.url_root.rstrip("/")
    body = f"User-agent: *\nAllow: /\nDisallow: /control\nDisallow: /merchant\nDisallow: /api\nDisallow: /qaz\nDisallow: /advertcontrol\nDisallow: /advertisement\nSitemap: {base}/sitemap.xml\n"
    return Response(body, mimetype="text/plain", headers={"Cache-Control":"public, max-age=3600"})


@bp.get("/sitemap.xml")
def sitemap_xml():
    base = request.url_root.rstrip("/")
    stores = active_stores()
    urls = [base + "/", base + "/shop", base + "/locations"]
    urls.extend(f"{base}/locations/{store.code}" for store in stores)
    from services.storefront_barcode_scope import apply_storefront_barcode_scope
    products_query = (StoreProduct.query.join(Product)
                      .filter(StoreProduct.is_available.is_(True), StoreProduct.available_online.is_(True), Product.status == "ACTIVE"))
    products = apply_storefront_barcode_scope(products_query).order_by(Product.updated_at.desc()).limit(1000).all()
    urls.extend(f"{base}/product/{item.product.slug}" for item in products)
    xml=['<?xml version="1.0" encoding="UTF-8"?>','<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for value in urls:
        safe=value.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
        xml.append(f"<url><loc>{safe}</loc></url>")
    xml.append("</urlset>")
    return Response("".join(xml), mimetype="application/xml", headers={"Cache-Control":"public, max-age=1800"})


@bp.get("/product/<slug>")
def product(slug):
    store = selected_store()
    if not store:
        return ("", 404)
    base_query = (StoreProduct.query.join(Product)
                  .filter(Product.slug == slug, StoreProduct.store_id == store.id, Product.status == "ACTIVE",
                          StoreProduct.is_available.is_(True), StoreProduct.available_online.is_(True)))
    from services.storefront_barcode_scope import apply_storefront_barcode_scope
    item = apply_storefront_barcode_scope(base_query).first()
    if not item:
        return ("", 404)
    _attach_saved_product_images([item])
    if item.is_available and item.available_online and item.selling_price and item.selling_price > 0:
        from services.catalogue_feeder import apply_online_feeder_overlay
        apply_online_feeder_overlay([item], store.business_id)
    return render_template("shop/product.html", item=item, store=store)


@bp.get("/cart")
def cart():
    store = selected_store()
    methods = []
    settings = None
    if store:
        from services.payment_engine import get_pay_settings, enabled_methods
        settings = get_pay_settings(store.business_id)
        methods = enabled_methods(settings)
    # The checkout button must not depend on a separately toggled launch flag.
    # Payment destination defaults are established by get_pay_settings above.
    return render_template("shop/cart.html", store=store, payment_methods=methods, pay_settings=settings, orders_enabled=True)


@bp.get("/favicon.ico")
def favicon():
    # Reuse the installed app icon so browsers stop generating a noisy 404.
    from pathlib import Path
    icon = Path(current_app.root_path) / "static" / "pwa" / "icon.svg"
    if icon.exists():
        return send_file(icon, mimetype="image/svg+xml", max_age=86400)
    return ("", 404)

@bp.get("/app-qr.png")
def app_qr():
    import qrcode
    # The QR represents the customer-facing shop path, never a hard-coded domain.
    target = request.url_root.rstrip("/") + "/shop"
    img = qrcode.make(target)
    buf = BytesIO(); img.save(buf, format="PNG", optimize=True); buf.seek(0)
    return send_file(buf, mimetype="image/png", max_age=86400)



def _public_image_url(raw: str) -> bool:
    """Reject local, credential-bearing and private-address image URLs before proxying."""
    try:
        parsed = urlparse(str(raw or "").strip())
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
            return False
        host = parsed.hostname.rstrip(".").lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".test")):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global:
                return False
        except ValueError:
            # Resolve hostnames to reject private/local DNS targets too. If DNS is
            # temporarily unavailable, the subsequent bounded fetch will fail closed.
            try:
                for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM):
                    resolved = ipaddress.ip_address(item[4][0])
                    if not resolved.is_global:
                        return False
            except OSError:
                return False
        return True
    except Exception:
        return False


def _product_for_image(product_id):
    product = db.session.get(Product, product_id)
    if not product or product.status != "ACTIVE":
        return None
    from services.storefront_barcode_scope import visible_storefront_barcodes
    if str(product.barcode or "").strip() not in set(visible_storefront_barcodes()):
        return None
    try:
        image_rows = (ProductImage.query.filter_by(product_id=product.id)
                      .order_by(ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.created_at).all())
        durable = [str(row.image_url or "").strip() for row in image_rows if str(row.image_url or "").strip() and getattr(row, "source_type", "") == "denmart-offline-cache"]
        gallery = [str(row.image_url or "").strip() for row in image_rows if str(row.image_url or "").strip() and getattr(row, "source_type", "") != "denmart-offline-cache"]
        product._denmart_durable_image_urls = durable
        if gallery:
            product._denmart_saved_image_url = gallery[0]
            product._denmart_gallery_image_urls = gallery
    except Exception:
        current_app.logger.exception("Could not load product image gallery")
    # API images may enrich the photo choices, but an empty/unavailable API image
    # never suppresses the saved local image or the curated exact-product source.
    try:
        rows = StoreProduct.query.filter_by(product_id=product.id).all()
        if rows:
            business_id = getattr(getattr(rows[0], "store", None), "business_id", None)
            from services.catalogue_feeder import apply_online_feeder_overlay
            apply_online_feeder_overlay(rows, business_id)
    except Exception:
        current_app.logger.exception("Could not apply product image feeder overlay")
    return product


def _serve_product_image_source(source: str, cache_seconds=604800, product=None, gallery_index=0):
    """Serve a local/data image or proxy a bounded public image URL as compressed WEBP."""
    source = str(source or "").strip()
    if not source:
        return ("", 404)
    if source.startswith("/static/"):
        from services.product_images import _local_static_image
        if not _local_static_image(source):
            return ("", 404)
        file_path = (Path(current_app.root_path) / source.lstrip("/")).resolve()
        response = send_file(file_path, conditional=True, max_age=31536000)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        response.headers["X-Denmart-Image"] = "bundled-product-photo"
        return response
    parsed_data = data_url_to_bytes(source)
    if parsed_data:
        binary, mime = parsed_data
        if len(binary) > 5_000_000:
            return ("", 413)
        response = send_file(BytesIO(binary), mimetype=mime, max_age=cache_seconds)
        response.headers["Cache-Control"] = f"public, max-age={cache_seconds}, stale-while-revalidate=604800"
        response.headers["X-Denmart-Image"] = "saved-product-upload"
        return response
    if not _public_image_url(source):
        return ("", 404)
    try:
        upstream = requests.get(source, headers={"User-Agent": "DenmartProductImage/1.0 (+https://denmart.co.ke)"},
                                timeout=(1.5, 3.5), allow_redirects=True, stream=True)
        if not upstream.ok or not str(upstream.headers.get("Content-Type", "")).lower().startswith("image/"):
            upstream.close()
            return ("", 404)
        if not _public_image_url(upstream.url):
            upstream.close()
            return ("", 404)
        chunks, length = [], 0
        for chunk in upstream.iter_content(64 * 1024):
            if not chunk:
                continue
            length += len(chunk)
            if length > 5_000_000:
                upstream.close()
                return ("", 413)
            chunks.append(chunk)
        upstream.close()
        raw = b"".join(chunks)
        if not raw:
            return ("", 404)
        # Normalize big supplier files to a light, same-origin WEBP. Same-origin
        # images can be cached offline and safely rendered into the MP4 canvas.
        try:
            from PIL import Image, ImageOps
            im = Image.open(BytesIO(raw))
            im = ImageOps.exif_transpose(im)
            if getattr(im, "is_animated", False):
                im.seek(0)
            if im.mode not in {"RGB", "RGBA"}:
                im = im.convert("RGBA" if "transparency" in im.info else "RGB")
            im.thumbnail((800, 800), Image.Resampling.LANCZOS)
            out = BytesIO()
            im.save(out, format="WEBP", quality=76, method=4, optimize=True)
            webp_bytes = out.getvalue()
            if product is not None and webp_bytes and len(webp_bytes) <= 450_000:
                try:
                    existing = ProductImage.query.filter_by(product_id=product.id, source_type="denmart-offline-cache", license_info=source).first()
                    if existing is None:
                        # PostgreSQL is durable across Render redeploys. Keep a compact
                        # WEBP data URL in the product_images table so a later visit can
                        # serve the saved photo even when the source CDN is offline.
                        cached_url = "data:image/webp;base64," + base64.b64encode(webp_bytes).decode("ascii")
                        db.session.add(ProductImage(product_id=product.id, image_url=cached_url, thumbnail_url=cached_url, alt_text=(str(product.name or "Product")[:180] + " · saved product photo"), source_type="denmart-offline-cache", license_info=source[:2000], sort_order=1000 + max(0, min(7, int(gallery_index or 0))), is_primary=False))
                        db.session.commit()
                except Exception:
                    db.session.rollback()
                    current_app.logger.info("Could not persist a product photo for offline use", exc_info=True)
            out.seek(0)
            response = send_file(out, mimetype="image/webp", max_age=cache_seconds)
        except Exception:
            # Fall back to the validated original bytes if this image decoder does
            # not support the provider's format; still expose only image MIME types.
            mime = str(upstream.headers.get("Content-Type", "image/jpeg")).split(";", 1)[0]
            response = send_file(BytesIO(raw), mimetype=mime, max_age=cache_seconds)
        response.headers["Cache-Control"] = "public, max-age=2592000, stale-while-revalidate=604800"
        response.headers["X-Denmart-Image"] = "proxied-real-product-photo"
        return response
    except requests.RequestException:
        current_app.logger.info("A product image source is currently unavailable", exc_info=True)
        return ("", 504)
    except Exception:
        current_app.logger.exception("Could not serve a product image")
        return ("", 404)


@lru_cache(maxsize=512)
def _lookup_open_food_facts_image(barcode):
    barcode = re.sub(r"\D", "", str(barcode or ""))
    if not 8 <= len(barcode) <= 14:
        return ""
    try:
        headers = {"User-Agent": "DenmartOnline/1.1 (exact barcode product-photo lookup)"}
        for domain in ("world.openfoodfacts.org", "world.openbeautyfacts.org"):
            endpoint = f"https://{domain}/api/v2/product/{barcode}.json"
            response = requests.get(endpoint, params={"fields": "code,product_name,image_front_url,image_url"}, headers=headers, timeout=(1.2, 2.6))
            if not response.ok:
                continue
            payload = response.json()
            item = payload.get("product") if payload.get("status") == 1 else None
            actual_code = re.sub(r"\D", "", str((item or {}).get("code") or ""))
            if not item or actual_code != barcode:
                continue
            photo = str(item.get("image_front_url") or item.get("image_url") or "").strip()
            if _public_image_url(photo):
                return photo
        return ""
    except Exception:
        current_app.logger.debug("Exact-barcode public image lookup unavailable", exc_info=True)
        return ""


def _try_product_image_sources(product, sources, cache_seconds=604800):
    for index, source in enumerate(sources):
        response = _serve_product_image_source(source, cache_seconds=cache_seconds, product=product, gallery_index=index)
        if isinstance(response, tuple):
            continue
        if getattr(response, "status_code", 200) >= 400:
            continue
        return response
    return ("", 404)


@bp.get("/product-photo/<product_id>.jpg")
def product_photo(product_id):
    product = _product_for_image(product_id)
    if not product:
        return ("", 404)
    # Serve only images already stored in Denmart or bundled in this repository.
    # No visitor-triggered external search or guessed product photography.
    sources = [
        source for source in product_image_sources(product)
        if source.startswith("/static/") or source.startswith("data:image/")
    ][:8]
    result = _try_product_image_sources(product, sources, cache_seconds=31536000)
    if not isinstance(result, tuple) and getattr(result, "status_code", 200) < 400:
        return result
    return ("", 404)


@bp.get("/product-photo-credits")
def product_photo_credits():
    """Public attribution page for photographed products visible in the barcode list."""
    from services.storefront_barcode_scope import visible_storefront_barcodes
    codes = visible_storefront_barcodes()
    rows = (db.session.query(ProductImage, Product)
            .join(Product, Product.id == ProductImage.product_id)
            .filter(Product.barcode.in_(codes) if codes else False,
                    ProductImage.source_type.in_(["denmart-offline-cache", "openfoodfacts"]))
            .order_by(Product.name.asc(), ProductImage.created_at.asc()).all())
    return render_template("shop/photo_credits.html", photo_rows=rows)


@bp.get("/shop/manifest.webmanifest")
def shop_manifest():
    base = request.host_url.rstrip("/")
    business = Business.query.order_by(Business.created_at).first()
    brand = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first() if business else None
    name = brand_display_name(brand.value if brand else "")
    return jsonify({
        "id": "/",
        "name": name,
        "short_name": name[:12] or "Denmart",
        "start_url": f"{base}/",
        "scope": f"{base}/",
        "display": "standalone",
        "display_override": ["standalone", "browser"],
        "background_color": "#f7fafb",
        "theme_color": "#28c76f",
        "description": f"{name} online supermarket",
        "orientation": "any",
        "categories": ["shopping", "food", "business"],
        "lang": "en-KE",
        "dir": "ltr",
        "prefer_related_applications": False,
        "icons": [
            {"src": f"{base}/shop/app-icon/192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": f"{base}/shop/app-icon/512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
        "shortcuts": [
            {"name": "Shop", "short_name": "Shop", "url": f"{base}/shop", "icons": [{"src": f"{base}/shop/app-icon/192.png", "sizes": "192x192", "type": "image/png"}]},
            {"name": "Basket", "short_name": "Basket", "url": f"{base}/cart", "icons": [{"src": f"{base}/shop/app-icon/192.png", "sizes": "192x192", "type": "image/png"}]},
        ],
    })


def _icon_bytes(size):
    business = Business.query.order_by(Business.created_at).first()
    logo_url = (business.logo_url or "").strip() if business else ""
    brand_setting = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first() if business else None
    brand_name = brand_display_name(brand_setting.value if brand_setting else "")
    canvas = Image.new("RGBA", (size, size), (39, 200, 120, 255))
    if logo_url.startswith("data:image/") and "," in logo_url:
        try:
            raw = base64.b64decode(logo_url.split(",", 1)[1])
            src = Image.open(BytesIO(raw)).convert("RGBA")
            src.thumbnail((int(size * 0.72), int(size * 0.72)), Image.Resampling.LANCZOS)
            canvas.alpha_composite(src, ((size - src.width) // 2, (size - src.height) // 2))
        except Exception:
            pass
    else:
        pad = int(size * 0.14)
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=int(size * .18), fill=(255,255,255,255))
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(size * .30))
        except Exception:
            font = ImageFont.load_default()
        words = [part for part in brand_name.split() if part]
        text = "".join(part[0] for part in words[:2]).upper() if len(words) > 1 else brand_name[:2].upper()
        bbox = draw.textbbox((0,0), text, font=font)
        draw.text(((size-(bbox[2]-bbox[0]))/2, (size-(bbox[3]-bbox[1]))/2-int(size*.03)), text, fill=(39,200,120,255), font=font)
    out = BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
    out.seek(0)
    return out


@bp.get("/shop/app-icon/<int:size>.png")
def shop_app_icon(size):
    if size not in {192, 512}:
        return ("", 404)
    return send_file(_icon_bytes(size), mimetype="image/png", max_age=300)


@bp.get("/shop/sw.js")
def shop_service_worker():
    js = r'''const CACHE_VERSION = "denmart-public-v32-published-ad-snapshot-media-and-zone-pages";
const CACHE_PREFIX = "denmart-public-";
const STATIC_CACHE = `${CACHE_VERSION}-static`;
const IMAGE_CACHE = `${CACHE_VERSION}-images`;
const PAGE_CACHE = `${CACHE_VERSION}-pages`;
const AD_JSON_CACHE = `${CACHE_VERSION}-ad-json`;
const AD_MEDIA_CACHE = `${CACHE_VERSION}-ad-media`;
const STATIC_ASSETS = [
  "/static/css/app.css",
  "/static/js/app.js",
  "/static/js/offline-core.js",
  "/static/css/advert-player.css?v=20261219-advert-playback-v2",
  "/static/js/advert-player.js?v=20261219-advert-playback-v2",
  "/shop/manifest.webmanifest",
  "/shop/app-icon/192.png",
  "/shop/app-icon/512.png"
];

self.addEventListener("install", event => event.waitUntil((async () => {
  const cache = await caches.open(STATIC_CACHE);
  await Promise.all(STATIC_ASSETS.map(async url => {
    try {
      const response = await fetch(url, { cache: "no-store" });
      if (response.ok) await cache.put(url, response);
    } catch (_) {}
  }));
  await self.skipWaiting();
})()));

// Keep the shop's previously saved product photos and pages when this worker upgrades.
self.addEventListener("activate", event => event.waitUntil((async () => {
  const keys = await caches.keys();
  const destinations = [STATIC_CACHE, IMAGE_CACHE, PAGE_CACHE, AD_JSON_CACHE, AD_MEDIA_CACHE];
  for (const oldKey of keys) {
    if (!oldKey.startsWith(CACHE_PREFIX) || oldKey.startsWith(CACHE_VERSION)) continue;
    const suffix = ["-static", "-images", "-pages", "-ad-json", "-ad-media"].find(item => oldKey.endsWith(item));
    if (!suffix) continue;
    const destination = destinations.find(item => item.endsWith(suffix));
    if (!destination) continue;
    try {
      const oldCache = await caches.open(oldKey);
      const newCache = await caches.open(destination);
      for (const request of await oldCache.keys()) {
        if (await newCache.match(request)) continue;
        const response = await oldCache.match(request);
        if (response) {
          try { await newCache.put(request, response); } catch (_) {}
        }
      }
    } catch (_) {}
  }
  for (const key of keys) {
    if (key.startsWith(CACHE_PREFIX) && !key.startsWith(CACHE_VERSION)) await caches.delete(key);
  }
  await self.clients.claim();
})()));

async function cacheImage(request, response) {
  if (!(response && (response.ok || response.type === "opaque"))) return;
  try {
    const cache = await caches.open(IMAGE_CACHE);
    await cache.put(request, response.clone());
    const keys = await cache.keys();
    if (keys.length > 1800) {
      for (const key of keys.slice(0, keys.length - 1800)) await cache.delete(key);
    }
  } catch (_) {}
}

async function imageCacheFirst(request) {
  const cache = await caches.open(IMAGE_CACHE);
  const saved = await cache.match(request);
  if (saved) return saved;
  try {
    const response = await fetch(request);
    await cacheImage(request, response);
    return response;
  } catch (_) {
    return new Response("", { status: 504 });
  }
}

function isPrivatePortal(path) {
  return path === "/control" || path.startsWith("/control/") || path === "/control/offline-login" ||
    path === "/control2" || path.startsWith("/control2/") || path === "/control2/offline-login" ||
    path === "/merchant" || path.startsWith("/merchant/") || path === "/merchant/offline-login";
}

function shouldCachePage(path) {
  if (path === "/" || path === "/shop" || path.startsWith("/shop?") || path.startsWith("/product/") ||
      path === "/cart" || path === "/locations" || path.startsWith("/locations/")) return true;
  if (path === "/advertisement" || path === "/advertisement/screen") return true;
  if (["/control/offline-login", "/control2/offline-login", "/merchant/offline-login"].includes(path)) return true;
  return false;
}

function forbiddenPublicCache(path) {
  return path.startsWith("/api/") || path.startsWith("/pay/order/") || path.startsWith("/pay/approval/") ||
    path.startsWith("/pay/api/") || path.startsWith("/control/pay/") || path.startsWith("/logout");
}

function advertZoneFromUrl(url) {
  const zone = String(url.searchParams.get("zone") || "main").toLowerCase();
  return ["main", "left", "right"].includes(zone) ? zone : "main";
}

// Screen URLs are stored separately by zone; otherwise a left/right screen can
// overwrite the main screen's offline HTML snapshot.
function pageCacheKey(url) {
  if (url.pathname === "/advertisement" || url.pathname === "/advertisement/screen") {
    const zone = advertZoneFromUrl(url);
    const query = new URLSearchParams({ zone });
    if (url.pathname === "/advertisement/screen" && url.searchParams.get("embed") === "1") query.set("embed", "1");
    return new Request(url.origin + url.pathname + "?" + query.toString());
  }
  return new Request(url.origin + url.pathname);
}

async function savePage(request, response, url) {
  if (!response || !response.ok || response.redirected) return;
  try {
    const cache = await caches.open(PAGE_CACHE);
    await cache.put(request, response.clone());
    await cache.put(pageCacheKey(url), response.clone());
  } catch (_) {}
}

async function offlinePage(request, url) {
  const pages = await caches.open(PAGE_CACHE);
  // Prefer the freshest zone-specific snapshot over any legacy no-query page
  // retained during cache migration.
  return await pages.match(pageCacheKey(url)) || await pages.match(request) || null;
}

async function cacheAdvertImage(source) {
  const raw = String(source || "").trim();
  if (!raw || raw.startsWith("data:") || raw.startsWith("blob:")) return;
  try {
    const url = new URL(raw, self.location.origin);
    if (!["http:", "https:"].includes(url.protocol)) return;
    const key = new Request(url.href, url.origin === self.location.origin ? { credentials: "same-origin" } : { mode: "no-cors" });
    const cache = await caches.open(IMAGE_CACHE);
    if (await cache.match(key)) return;
    const response = await fetch(key);
    await cacheImage(key, response);
  } catch (_) {}
}

async function cacheAdvertVideo(assetId) {
  const id = String(assetId || "").replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 80);
  if (!id) return;
  const url = new URL("/advertisement/media/" + encodeURIComponent(id), self.location.origin);
  const key = new Request(url.href);
  const cache = await caches.open(AD_MEDIA_CACHE);
  if (await cache.match(key)) return;
  try {
    const response = await fetch(new Request(key, { credentials: "same-origin", cache: "no-store" }));
    if (response.status !== 200 || !response.ok) return;
    const length = Number(response.headers.get("Content-Length") || 0);
    if (length && length > 250 * 1024 * 1024) return;
    await cache.put(key, response.clone());
    const keys = await cache.keys();
    if (keys.length > 12) for (const old of keys.slice(0, keys.length - 12)) await cache.delete(old);
  } catch (_) {}
}

async function cacheAdvertCampaign(campaign) {
  if (!campaign || typeof campaign !== "object") return;
  const videos = new Set();
  const images = new Set();
  if (campaign.media_asset_id) videos.add(String(campaign.media_asset_id));
  if (Array.isArray(campaign.slides)) {
    for (const slide of campaign.slides.slice(0, 8)) {
      if (!slide || typeof slide !== "object") continue;
      if (slide.media_asset_id) videos.add(String(slide.media_asset_id));
      if (slide.image_url) images.add(String(slide.image_url));
      for (const src of (Array.isArray(slide.image_urls) ? slide.image_urls : []).slice(0, 8)) if (src) images.add(String(src));
      const elements = slide.design && Array.isArray(slide.design.elements) ? slide.design.elements : [];
      for (const element of elements.slice(0, 32)) if (element && element.image_url) images.add(String(element.image_url));
    }
  }
  const videoList = [...videos].slice(0, 9);
  for (let index = 0; index < videoList.length; index += 2) {
    await Promise.all(videoList.slice(index, index + 2).map(cacheAdvertVideo));
  }
  const imageList = [...images].slice(0, 80);
  for (let index = 0; index < imageList.length; index += 8) {
    await Promise.all(imageList.slice(index, index + 8).map(cacheAdvertImage));
  }
}

async function cacheAdvertSnapshot(zone) {
  const selectedZone = ["main", "left", "right"].includes(String(zone || "").toLowerCase()) ? String(zone).toLowerCase() : "main";
  const jsonUrl = new URL("/advertisement/current.json?zone=" + encodeURIComponent(selectedZone), self.location.origin);
  const jsonKey = new Request(jsonUrl.href);
  const jsonCache = await caches.open(AD_JSON_CACHE);
  const response = await fetch(new Request(jsonKey, { credentials: "same-origin", cache: "no-store" }));
  if (!response.ok) throw new Error("Latest advert JSON could not be fetched.");
  await jsonCache.put(jsonKey, response.clone());
  const payload = await response.clone().json();
  await cacheAdvertCampaign(payload && payload.campaign);

  const screenPath = selectedZone === "main"
    ? "/advertisement?zone=main"
    : "/advertisement/screen?zone=" + encodeURIComponent(selectedZone) + "&embed=1";
  const screenUrl = new URL(screenPath, self.location.origin);
  const pageResponse = await fetch(new Request(screenUrl.href, { credentials: "same-origin", cache: "no-store" }));
  if (pageResponse.ok) await savePage(new Request(screenUrl.href), pageResponse, screenUrl);
  return { ok: true, zone: selectedZone, videos: true, images: true, page: pageResponse.ok };
}

// Save the most recently successful public rotation JSON. No private/admin data is cached.
async function advertisementJson(request, url, event) {
  const cache = await caches.open(AD_JSON_CACHE);
  const zone = advertZoneFromUrl(url);
  const key = new Request(url.origin + "/advertisement/current.json?zone=" + encodeURIComponent(zone));
  try {
    const response = await fetch(request);
    if (response.ok) {
      try { await cache.put(key, response.clone()); } catch (_) {}
      // Let the display continue rendering while the service worker stores every
      // media asset needed by this rotation for later offline playback.
      event.waitUntil(response.clone().json().then(data => cacheAdvertCampaign(data && data.campaign)).catch(() => {}));
    }
    return response;
  } catch (_) {
    return await cache.match(key) || await cache.match(request) ||
      new Response(JSON.stringify({ campaign: null, offline: true }), {
        status: 200, headers: { "Content-Type": "application/json; charset=utf-8" }
      });
  }
}

self.addEventListener("message", event => {
  const data = event.data || {};
  if (data.type !== "DENMART_CACHE_ADVERT") return;
  const zone = data.zone || "main";
  event.waitUntil(cacheAdvertSnapshot(zone).then(result => {
    try { event.ports && event.ports[0] && event.ports[0].postMessage(result); } catch (_) {}
  }).catch(error => {
    try { event.ports && event.ports[0] && event.ports[0].postMessage({ ok: false, error: String(error && error.message || "Could not cache the new advert.") }); } catch (_) {}
  }));
});

function makeRangeResponse(fullResponse, rangeHeader) {
  return fullResponse.blob().then(blob => {
    const size = blob.size;
    const match = /^bytes=(\d*)-(\d*)$/i.exec(String(rangeHeader || "").trim());
    if (!match || !size) return new Response("", { status: 416, headers: { "Content-Range": `bytes */${size}` } });
    let start, end;
    if (match[1] === "") {
      const suffix = Number(match[2]);
      if (!Number.isFinite(suffix) || suffix <= 0) return new Response("", { status: 416, headers: { "Content-Range": `bytes */${size}` } });
      start = Math.max(0, size - suffix); end = size - 1;
    } else {
      start = Number(match[1]); end = match[2] === "" ? size - 1 : Math.min(Number(match[2]), size - 1);
    }
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || start >= size || end < start) {
      return new Response("", { status: 416, headers: { "Content-Range": `bytes */${size}` } });
    }
    const headers = new Headers();
    headers.set("Content-Type", fullResponse.headers.get("Content-Type") || "video/mp4");
    headers.set("Accept-Ranges", "bytes");
    headers.set("Content-Length", String(end - start + 1));
    headers.set("Content-Range", `bytes ${start}-${end}/${size}`);
    return new Response(blob.slice(start, end + 1), { status: 206, headers });
  });
}

// Store one complete MP4 response; replay browser byte-range requests from that saved file.
async function advertisementMedia(request, url) {
  const cache = await caches.open(AD_MEDIA_CACHE);
  const key = new Request(url.origin + url.pathname);
  let full = await cache.match(key);
  if (!full) {
    try {
      const headers = new Headers(request.headers);
      headers.delete("Range");
      const fullRequest = new Request(key, { method: "GET", headers, credentials: "same-origin", cache: "no-store" });
      const response = await fetch(fullRequest);
      if (response.status === 200 && response.ok) {
        const length = Number(response.headers.get("Content-Length") || 0);
        // Respect common browser cache limits; image/JSON/page playback remains available if a clip is too large.
        if (!length || length <= 250 * 1024 * 1024) {
          try {
            await cache.put(key, response.clone());
            const keys = await cache.keys();
            if (keys.length > 12) for (const old of keys.slice(0, keys.length - 12)) await cache.delete(old);
          } catch (_) {}
        }
        full = response;
      } else {
        return response;
      }
    } catch (_) {
      return new Response("This advertisement video has not been saved on this device yet.", { status: 503 });
    }
  }
  const range = request.headers.get("Range");
  if (range) return makeRangeResponse(full, range);
  return full.clone();
}

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET") return;
  if (url.origin !== location.origin) {
    if (request.destination === "image") event.respondWith(imageCacheFirst(request));
    return;
  }

  const path = url.pathname;
  if (path.startsWith("/api/")) return;

  if (path === "/advertisement/current.json") {
    event.respondWith(advertisementJson(request, url, event));
    return;
  }
  if (path.startsWith("/advertisement/media/")) {
    event.respondWith(advertisementMedia(request, url));
    return;
  }
  if (path.startsWith("/advertisement/image/")) {
    event.respondWith(imageCacheFirst(request));
    return;
  }

  if (request.destination === "style" || request.destination === "script" || request.destination === "font" ||
      path.endsWith("manifest.webmanifest") || path.includes("/shop/app-icon/")) {
    event.respondWith((async () => {
      const cache = await caches.open(STATIC_CACHE);
      try {
        const response = await fetch(request);
        if (response.ok) { try { await cache.put(request, response.clone()); } catch (_) {} }
        return response;
      } catch (_) {
        return await cache.match(request, { ignoreSearch: true }) || new Response("Offline asset unavailable", { status: 503 });
      }
    })());
    return;
  }

  if (request.destination === "image" && !forbiddenPublicCache(path)) {
    event.respondWith(imageCacheFirst(request));
    return;
  }

  if (request.mode === "navigate") {
    if (isPrivatePortal(path) && !["/control/offline-login", "/control2/offline-login", "/merchant/offline-login"].includes(path)) return;
    if (!shouldCachePage(path) || forbiddenPublicCache(path)) return;
    event.respondWith((async () => {
      try {
        const response = await fetch(request);
        await savePage(request, response, url);
        return response;
      } catch (_) {
        const saved = await offlinePage(request, url);
        if (saved) return saved;
        if (path === "/advertisement" || path === "/advertisement/screen") {
          return new Response("< !doctype html><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Denmart advert not cached</title><main style=\"font:16px system-ui;max-width:34rem;margin:3rem auto;padding:1rem\"><h1>Advertisement not saved yet</h1><p>Open the advertisement screen once while connected to cache its current rotation, photos and player files for offline playback.</p></main>".replace("< !doctype", "<!doctype"), {
            status: 503, headers: { "Content-Type": "text/html; charset=utf-8" }
          });
        }
        if (path.startsWith("/product/")) return new Response("<!doctype html><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Product not saved offline</title><main style=\"font:16px system-ui;max-width:32rem;margin:3rem auto;padding:1rem\"><h1>This product page is not saved on this device yet.</h1><p>Your basket is saved locally. Reconnect once to open this product and make it available offline.</p><a href=\"/shop\">Return to the catalogue</a></main>", { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
        if (path === "/shop" || path === "/cart") return await (await caches.open(PAGE_CACHE)).match(url.origin + path) || await (await caches.open(PAGE_CACHE)).match("/") || new Response("This page has not been saved on this device yet. Connect once to cache it for offline browsing.", { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } });
        return await (await caches.open(PAGE_CACHE)).match("/") || new Response("This page has not been saved on this device yet. Connect once to cache it for offline browsing.", { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } });
      }
    })());
  }
});'''
    return Response(js, mimetype="application/javascript", headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})