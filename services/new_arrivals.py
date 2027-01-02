"""Helpers for turning bundled Denmart new-arrival photos into real products."""
from pathlib import Path
from decimal import Decimal
import re

from extensions import db
from models import (
    Business, Category, Product, ProductAlias, ProductImage, Store, StoreProduct,
)

ARRIVAL_ALIAS_TYPE = "NEW_ARRIVAL_ASSET"
ARRIVAL_ALIAS_PREFIX = "__DENMART_NEW_ARRIVAL__:"
ARRIVAL_STATIC_PREFIX = "/static/catalogue/by-barcode/PENDING-BARCODE-NEW-ARRIVAL-"

# Human-readable starter identities based on the supplied arrival photographs.
# Where packaging text or an exact variant is not legible, the name stays generic
# so the administrator can refine it without us inventing a brand or size.
ARRIVAL_DEFAULT_NAMES = {
    'IMG-20261013-WA0003.webp': 'Assorted Plastic Kitchen Storage Bowls',
    'IMG-20261107-WA0000.webp': 'Plastic Food Storage Container Set',
    'IMG-20261107-WA0001.webp': 'Clear Glass Serving Jugs',
    'IMG-20261107-WA0002.webp': 'Assorted Footballs',
    'IMG-20261107-WA0003.webp': 'Jasiri Grade 1 Sifted Maize Meal 2kg',
    'IMG-20261107-WA0004.webp': 'Mini Doll Toys',
    'IMG-20261107-WA0005.webp': 'Woven Plastic Storage Baskets',
    'IMG-20261107-WA0006.webp': 'Reusable Water Bottles and Flasks',
    'IMG-20261107-WA0007.webp': 'Glass Food Storage Jars with Lids',
    'IMG-20261107-WA0008.webp': 'Large Plastic Storage Tub',
    'IMG-20261107-WA0009.webp': 'Woven Household Storage Baskets',
    'IMG-20261107-WA0010.webp': 'Woven Household Storage Baskets - Assorted',
    'IMG-20261107-WA0011.webp': 'Assorted Colourful Hair Accessories',
    'IMG-20261107-WA0012.webp': 'Packaged Household Accessories',
    'IMG-20261107-WA0013.webp': 'Pink Bath Scrubbing Gloves',
    'IMG-20261107-WA0014.webp': 'Packaged Personal Care Accessories',
    'IMG-20261107-WA0015.webp': 'Packaged Kitchen and Household Utensils',
    'IMG-20261107-WA0016.webp': 'Green Plastic Storage Basket',
    'IMG-20261107-WA0017.webp': 'Plastic Buckets with Lids',
    'IMG-20261107-WA0018.webp': 'Woven Plastic Laundry Baskets',
    'IMG-20261107-WA0019.webp': 'Assorted Fashion Belts',
    'IMG-20261107-WA0020.webp': 'Household Cleaning Brushes',
    'IMG-20261107-WA0021.webp': 'Berry Bliss Packaged Snacks',
    'IMG-20261107-WA0022.webp': 'Clear Disposable Plastic Cups',
    'IMG-20261107-WA0023.webp': 'Reusable Plastic Water Bottles',
    'IMG-20261107-WA0024.webp': 'Food Storage Lunch Box Set',
    'IMG-20261107-WA0025.webp': 'Super Glue Adhesive',
    'IMG-20261107-WA0026.webp': 'White Plastic Storage Basket',
    'IMG-20261107-WA0027.webp': 'Plastic Food Containers with Coloured Lids',
    'IMG-20261107-WA0028.webp': 'Woven Plastic Storage Baskets - Assorted Colours',
    'IMG-20261107-WA0029.webp': 'Plastic Desk and Kitchen Organisers',
    'IMG-20261107-WA0030.webp': 'Assorted Small Toys',
    'IMG-20261107-WA0031.webp': 'Assorted Sweets and Lollipops',
    'IMG-20261107-WA0032.webp': 'Assorted Household Plastic Items',
    'IMG-20261107-WA0033.webp': 'White Plastic Step Stool',
    'IMG-20261107-WA0034.webp': 'White Plastic Step Stool',
    'IMG-20261107-WA0035.webp': 'Assorted Colourful Toy Sticks',
    'IMG-20261107-WA0036.webp': 'Plastic Table Mat',
    'IMG-20261107-WA0037.webp': 'Mint Chocolate Snack Bars',
    'IMG-20261107-WA0038.webp': 'Assorted Lollipops and Sweets',
    'IMG-20261107-WA0039.webp': 'Cadbury Dairy Milk Chocolate',
    'IMG-20261107-WA0040.webp': 'Packaged Hair Extensions',
    'IMG-20261107-WA0041.webp': 'Cadbury Dream Creamy White with Shortcake Biscuit 80g',
    'IMG-20261107-WA0042.webp': 'Assorted Chocolate Snack Bars',
    'IMG-20261107-WA0043.webp': 'Star Brand Biryani Rice 25kg',
    'IMG-20261107-WA0044.webp': 'Assorted Balloons',
    'IMG-20261107-WA0045.webp': 'Red Packaged Snack Bars',
    'IMG-20261107-WA0046.webp': 'Packaged Hair Extensions',
    'IMG-20261107-WA0047.webp': 'Household Cleaning Brushes',
    'IMG-20261107-WA0048.webp': 'Always Fine Long Sanitary Pads 8+1 Pack',
    'IMG-20261107-WA0049.webp': 'LED Light Bulbs',
    'IMG-20261107-WA0050.webp': 'Green Woven Plastic Laundry Basket',
    'IMG-20261107-WA0051.webp': 'Packaged Hair Extensions',
}


# Evidence attached to visually identifiable new-arrival photos. Only the Dream
# 80g exact retailer match and Jasiri supplier-derived calculation prefill a
# suggested selling price. Other close comparisons are shown as references only.
ARRIVAL_MARKET_REFERENCES = {
    'IMG-20261107-WA0003.webp': {
        'default_selling_price': '150.00',
        'kind': 'Supplier-derived suggestion',
        'text': 'KES 1,459 per bale of 12 x 2kg (KES 121.58 per 2kg pack). Applying the existing 20% markup and rounding upward to KES 5 gives a suggested KES 150 retail price. Supplier listing showed out of stock; confirm your actual invoice before publishing.',
        'source_label': 'Mahitaji / Afraha Flour Mills distributor listing',
        'source_url': 'https://mahitaji.co.ke/product/11794/',
    },
    'IMG-20261107-WA0041.webp': {
        'default_selling_price': '290.00',
        'kind': 'Exact product-and-pack online reference',
        'text': 'Naivas search listing shows Dream White Chocolate With Biscuit 80g at KES 290. Treat this as a competitor reference, not a Denmart supplier cost.',
        'source_label': 'Naivas Kenya product search',
        'source_url': 'https://uat.naivas.online/search?term=cadbury',
    },
    'IMG-20261107-WA0043.webp': {
        'default_selling_price': '',
        'kind': 'Comparable product only',
        'text': 'A Kenyan distributor lists generic Biryani Rice 25kg at KES 2,400 per bag. This is not verified as the same Star Brand SKU, so no selling price is prefilled.',
        'source_label': 'Sam West Distributors bulk-rice catalogue',
        'source_url': 'https://samwest.co.ke/catalogue/group/rice-bulk',
    },
    'IMG-20261107-WA0048.webp': {
        'default_selling_price': '',
        'kind': 'Similar variant only',
        'text': 'Naivas lists Always Soft Ultra Thin Long 8 pieces at KES 130. The photo shows an 8+1 Fine Long pack, so confirm the exact variant before using this comparison.',
        'source_label': 'Naivas Kenya sanitary-towels listing',
        'source_url': 'https://www.naivas.online/health-beauty/personal-care/feminine-sanitary-supplies/sanitary-towels',
    },
}

ARRIVAL_DEFAULT_BRANDS = {
    'IMG-20261107-WA0003.webp': 'Jasiri',
    'IMG-20261107-WA0041.webp': 'Cadbury',
    'IMG-20261107-WA0043.webp': 'Star Brand',
    'IMG-20261107-WA0048.webp': 'Always',
}


# The 53 bundled arrival photos are real products, not a separate department.
# Keep each one inside the existing retail department that shoppers expect.
ARRIVAL_DEFAULT_CATEGORIES = {
    'IMG-20261013-WA0003.webp': 'Household & Kitchen',
    'IMG-20261107-WA0000.webp': 'Household & Kitchen',
    'IMG-20261107-WA0001.webp': 'Household & Kitchen',
    'IMG-20261107-WA0002.webp': 'Stationery & General Merchandise',
    'IMG-20261107-WA0003.webp': 'Rice, Flour, Pasta & Grains',
    'IMG-20261107-WA0004.webp': 'Baby & Kids',
    'IMG-20261107-WA0005.webp': 'Household & Kitchen',
    'IMG-20261107-WA0006.webp': 'Household & Kitchen',
    'IMG-20261107-WA0007.webp': 'Household & Kitchen',
    'IMG-20261107-WA0008.webp': 'Household & Kitchen',
    'IMG-20261107-WA0009.webp': 'Household & Kitchen',
    'IMG-20261107-WA0010.webp': 'Household & Kitchen',
    'IMG-20261107-WA0011.webp': 'Beauty & Personal Care',
    'IMG-20261107-WA0012.webp': 'Household & Kitchen',
    'IMG-20261107-WA0013.webp': 'Beauty & Personal Care',
    'IMG-20261107-WA0014.webp': 'Beauty & Personal Care',
    'IMG-20261107-WA0015.webp': 'Household & Kitchen',
    'IMG-20261107-WA0016.webp': 'Household & Kitchen',
    'IMG-20261107-WA0017.webp': 'Household & Kitchen',
    'IMG-20261107-WA0018.webp': 'Laundry & Home Care',
    'IMG-20261107-WA0019.webp': 'Stationery & General Merchandise',
    'IMG-20261107-WA0020.webp': 'Laundry & Home Care',
    'IMG-20261107-WA0021.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0022.webp': 'Household & Kitchen',
    'IMG-20261107-WA0023.webp': 'Household & Kitchen',
    'IMG-20261107-WA0024.webp': 'Household & Kitchen',
    'IMG-20261107-WA0025.webp': 'Stationery & General Merchandise',
    'IMG-20261107-WA0026.webp': 'Household & Kitchen',
    'IMG-20261107-WA0027.webp': 'Household & Kitchen',
    'IMG-20261107-WA0028.webp': 'Household & Kitchen',
    'IMG-20261107-WA0029.webp': 'Household & Kitchen',
    'IMG-20261107-WA0030.webp': 'Baby & Kids',
    'IMG-20261107-WA0031.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0032.webp': 'Household & Kitchen',
    'IMG-20261107-WA0033.webp': 'Household & Kitchen',
    'IMG-20261107-WA0034.webp': 'Household & Kitchen',
    'IMG-20261107-WA0035.webp': 'Baby & Kids',
    'IMG-20261107-WA0036.webp': 'Household & Kitchen',
    'IMG-20261107-WA0037.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0038.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0039.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0040.webp': 'Beauty & Personal Care',
    'IMG-20261107-WA0041.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0042.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0043.webp': 'Rice, Flour, Pasta & Grains',
    'IMG-20261107-WA0044.webp': 'Stationery & General Merchandise',
    'IMG-20261107-WA0045.webp': 'Snacks, Biscuits & Confectionery',
    'IMG-20261107-WA0046.webp': 'Beauty & Personal Care',
    'IMG-20261107-WA0047.webp': 'Laundry & Home Care',
    'IMG-20261107-WA0048.webp': 'Health & Wellness',
    'IMG-20261107-WA0049.webp': 'Electronics & Small Appliances',
    'IMG-20261107-WA0050.webp': 'Laundry & Home Care',
    'IMG-20261107-WA0051.webp': 'Beauty & Personal Care',
}

def arrival_category_name(filename: str) -> str:
    return ARRIVAL_DEFAULT_CATEGORIES.get(filename, 'Stationery & General Merchandise')

def _arrival_category(business_id: str, filename: str):
    return Category.query.filter_by(
        business_id=business_id, name=arrival_category_name(filename), is_active=True
    ).first()

def _attach_arrival_photo(product: Product, filename: str) -> None:
    image_url = ARRIVAL_STATIC_PREFIX + filename
    existing = ProductImage.query.filter_by(product_id=product.id, image_url=image_url).first()
    primary_exists = ProductImage.query.filter_by(product_id=product.id, is_primary=True).first()
    if not str(product.image_url or '').strip() and not primary_exists:
        product.image_url = image_url
    if existing:
        return
    max_order = db.session.query(db.func.max(ProductImage.sort_order)).filter_by(product_id=product.id).scalar()
    db.session.add(ProductImage(
        product_id=product.id, image_url=image_url, thumbnail_url=image_url,
        alt_text=f'{product.name} — Denmart arrival photo',
        source_type='DENMART_NEW_ARRIVAL_BUNDLE',
        license_info='Photo supplied in the Denmart project bundle for Denmart storefront use.',
        sort_order=(int(max_order or 0) + 1) if primary_exists or str(product.image_url or '').strip() not in ('', image_url) else 0,
        is_primary=not bool(primary_exists or (str(product.image_url or '').strip() not in ('', image_url))),
    ))

def _arrival_search_terms(product: Product, number: int, category_name: str) -> None:
    terms = [str(product.search_keywords or ''), str(product.name or ''), str(product.brand or ''),
             category_name, 'new arrival', f'new arrival {number}', f'new product {number}']
    product.search_keywords = ' '.join(dict.fromkeys(
        token.strip() for term in terms for token in [term] if token and token.strip()
    ))[:4000]

def default_arrival_name(filename: str, number: int | None = None) -> str:
    return ARRIVAL_DEFAULT_NAMES.get(filename, f'New Product {number or ""}'.strip())


def arrival_alias(filename: str) -> str:
    return ARRIVAL_ALIAS_PREFIX + str(filename or "").strip()


def list_arrival_photos(root_path) -> list[str]:
    folder = Path(root_path) / "static" / "catalogue" / "by-barcode"
    if not folder.is_dir():
        return []
    return sorted(
        path.name.removeprefix("PENDING-BARCODE-NEW-ARRIVAL-") for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() == ".webp" and path.name.startswith("PENDING-BARCODE-NEW-ARRIVAL-")
    )


def arrival_product_map(filenames: list[str], business_id: str | None):
    """Return {filename: Product} for assets already connected to this business."""
    if not filenames or not business_id:
        return {}

    markers = [arrival_alias(name) for name in filenames]
    alias_rows = (ProductAlias.query.join(Product, Product.id == ProductAlias.product_id)
                  .join(StoreProduct, StoreProduct.product_id == Product.id)
                  .join(Store, Store.id == StoreProduct.store_id)
                  .filter(Store.business_id == business_id,
                          ProductAlias.alias_type == ARRIVAL_ALIAS_TYPE,
                          ProductAlias.alias.in_(markers))
                  .distinct().all())
    marker_to_product_id = {row.alias: row.product_id for row in alias_rows}
    product_ids = set(marker_to_product_id.values())

    # Also recognize photos connected by the image URL, including products created
    # by an earlier build before the persistent source-asset alias was added.
    image_urls = [ARRIVAL_STATIC_PREFIX + name for name in filenames]
    image_rows = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                  .join(Store, Store.id == StoreProduct.store_id)
                  .filter(Store.business_id == business_id, Product.image_url.in_(image_urls))
                  .distinct().all())
    image_to_product_id = {
        str(product.image_url or "").strip().removeprefix(ARRIVAL_STATIC_PREFIX): product.id
        for product in image_rows
    }
    product_ids.update(image_to_product_id.values())
    if not product_ids:
        return {}

    products = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                .join(Store, Store.id == StoreProduct.store_id)
                .filter(Store.business_id == business_id, Product.id.in_(product_ids))
                .distinct().all())
    by_id = {product.id: product for product in products}
    result = {}
    for filename in filenames:
        product_id = marker_to_product_id.get(arrival_alias(filename)) or image_to_product_id.get(filename)
        if product_id in by_id:
            result[filename] = by_id[product_id]
    return result


def arrival_store_product_map(product_ids: set[str], business_id: str, store_id: str | None = None):
    """Return a preferred store-product row for each mapped arrival product."""
    if not product_ids or not business_id:
        return {}
    query = (StoreProduct.query.join(Store, Store.id == StoreProduct.store_id)
             .filter(Store.business_id == business_id, StoreProduct.product_id.in_(product_ids)))
    if store_id:
        query = query.filter(StoreProduct.store_id == store_id)
    rows = query.order_by(Store.name).all()
    result = {}
    for row in rows:
        if row.product_id not in result or (store_id and row.store_id == store_id):
            result[row.product_id] = row
    return result


def build_arrival_cards(root_path, business_id: str | None, store_id: str | None = None):
    filenames = list_arrival_photos(root_path)
    products = arrival_product_map(filenames, business_id)
    store_products = arrival_store_product_map({p.id for p in products.values()}, business_id, store_id)
    cards = []
    for index, filename in enumerate(filenames, start=1):
        product = products.get(filename)
        cards.append({
            "filename": filename,
            "number": index,
            "default_name": default_arrival_name(filename, index),
            "default_brand": ARRIVAL_DEFAULT_BRANDS.get(filename, ""),
            "default_category": arrival_category_name(filename),
            "image_url": ARRIVAL_STATIC_PREFIX + filename,
            "product": product,
            "store_product": store_products.get(product.id) if product else None,
            "price_reference": ARRIVAL_MARKET_REFERENCES.get(filename),
        })
    return cards


def register_bundled_arrivals(business_id: str | None = None) -> dict:
    """Safely link bundled arrival photos to the standard catalogue.

    This is deliberately additive and media-only: existing StoreProduct price,
    cost, stock, reservation, availability and ordering fields are never changed.
    Missing StoreProduct links are created at zero price and zero stock so the
    listing can be discovered but cannot be purchased until an owner enters real
    figures through the ordinary product editor.
    """
    root = Path(__file__).resolve().parent.parent
    filenames = list_arrival_photos(root)
    if not filenames:
        return {"photos": 0, "created": 0, "linked": 0, "store_links_created": 0}

    businesses = ([db.session.get(Business, business_id)] if business_id else
                  Business.query.order_by(Business.created_at).all())
    businesses = [b for b in businesses if b is not None and
                  ("denmart" in str(b.name or "").casefold()
                   or "denmart" in str(b.legal_name or "").casefold())]
    if not businesses:
        all_businesses = Business.query.order_by(Business.created_at).all()
        businesses = all_businesses if len(all_businesses) == 1 else []

    total = {"photos": len(filenames), "created": 0, "linked": 0, "store_links_created": 0}
    for business in businesses:
        stores = Store.query.filter_by(business_id=business.id, is_active=True).order_by(Store.created_at).all()
        if not stores:
            continue
        for number, filename in enumerate(filenames, start=1):
            marker = arrival_alias(filename)
            alias_row = (ProductAlias.query.join(Product, Product.id == ProductAlias.product_id)
                         .join(StoreProduct, StoreProduct.product_id == Product.id)
                         .join(Store, Store.id == StoreProduct.store_id)
                         .filter(Store.business_id == business.id,
                                 ProductAlias.alias_type == ARRIVAL_ALIAS_TYPE,
                                 ProductAlias.alias == marker).first())
            product = db.session.get(Product, alias_row.product_id) if alias_row else None
            if product is None:
                image_url = ARRIVAL_STATIC_PREFIX + filename
                product = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                           .join(Store, Store.id == StoreProduct.store_id)
                           .filter(Store.business_id == business.id, Product.image_url == image_url).first())
            category = _arrival_category(business.id, filename)
            if product is None:
                name = default_arrival_name(filename, number)
                brand = ARRIVAL_DEFAULT_BRANDS.get(filename) or None
                slug_base = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or f"new-arrival-{number}"
                slug = f"{slug_base}-arrival-{number}"
                suffix = 2
                while Product.query.filter_by(slug=slug).first():
                    slug = f"{slug_base}-arrival-{number}-{suffix}"
                    suffix += 1
                product = Product(
                    name=name, slug=slug, brand=brand,
                    category_id=category.id if category else None,
                    image_url=ARRIVAL_STATIC_PREFIX + filename,
                    unit="unit", pack_size="unit", status="ACTIVE",
                    search_keywords=" ".join(x for x in (
                        name.casefold(), (brand or "").casefold(),
                        arrival_category_name(filename).casefold(),
                        f"new product {number}", "new arrival"
                    ) if x),
                )
                db.session.add(product)
                db.session.flush()
                total["created"] += 1
            else:
                total["linked"] += 1
                if not product.category_id and category:
                    product.category_id = category.id
                if not product.image_url:
                    product.image_url = ARRIVAL_STATIC_PREFIX + filename
                if re.fullmatch(r"New (?:Product|Arrival) \d+", str(product.name or ""), flags=re.I):
                    product.name = default_arrival_name(filename, number)
                if not product.brand and ARRIVAL_DEFAULT_BRANDS.get(filename):
                    product.brand = ARRIVAL_DEFAULT_BRANDS[filename]

            category_name = arrival_category_name(filename)
            _arrival_search_terms(product, number, category_name)
            _attach_arrival_photo(product, filename)

            for store in stores:
                row = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).first()
                if row is None:
                    db.session.add(StoreProduct(
                        store_id=store.id, product_id=product.id,
                        cost_price=Decimal("0"), selling_price=Decimal("0"),
                        minimum_price=Decimal("0"), maximum_price=None,
                        stock_quantity=Decimal("0"), reserved_quantity=Decimal("0"),
                        reorder_level=Decimal("0"), is_available=True,
                        available_online=True, available_pos=True,
                    ))
                    total["store_links_created"] += 1

            if not ProductAlias.query.filter_by(product_id=product.id, alias=marker, alias_type=ARRIVAL_ALIAS_TYPE).first():
                db.session.add(ProductAlias(product_id=product.id, alias=marker, alias_type=ARRIVAL_ALIAS_TYPE))
            aliases = (product.name, "New Arrival", f"New Arrival {number}", f"New Product {number}", category_name)
            for alias in aliases:
                if alias and not ProductAlias.query.filter_by(product_id=product.id, alias=alias, alias_type="SEARCH").first():
                    db.session.add(ProductAlias(product_id=product.id, alias=alias, alias_type="SEARCH"))

    db.session.commit()
    return total

