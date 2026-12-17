"""Helpers for turning bundled Denmart new-arrival photos into real products."""
from pathlib import Path
from decimal import Decimal
import re

from extensions import db
from models import (
    Business, InventoryTransaction, PriceHistory, Product, ProductAlias,
    Store, StoreProduct,
)

ARRIVAL_ALIAS_TYPE = "NEW_ARRIVAL_ASSET"
ARRIVAL_ALIAS_PREFIX = "__DENMART_NEW_ARRIVAL__:"
ARRIVAL_STATIC_PREFIX = "/static/catalogue/new-arrivals/"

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

def default_arrival_name(filename: str, number: int | None = None) -> str:
    return ARRIVAL_DEFAULT_NAMES.get(filename, f'New Product {number or ""}'.strip())


def arrival_alias(filename: str) -> str:
    return ARRIVAL_ALIAS_PREFIX + str(filename or "").strip()


def list_arrival_photos(root_path) -> list[str]:
    folder = Path(root_path) / "static" / "catalogue" / "new-arrivals"
    if not folder.is_dir():
        return []
    return sorted(
        path.name for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() == ".webp" and path.name.startswith("IMG-")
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
            "image_url": ARRIVAL_STATIC_PREFIX + filename,
            "product": product,
            "store_product": store_products.get(product.id) if product else None,
            "price_reference": ARRIVAL_MARKET_REFERENCES.get(filename),
        })
    return cards


def register_bundled_arrivals(business_id: str | None = None) -> dict:
    """Persist every bundled arrival image as a named catalogue product.

    This is an additive, repeat-safe import: it never deletes products, replaces a
    non-empty owner image, changes an existing positive owner price, or lowers stock.
    The requested 100-unit launch floor is recorded in the inventory ledger.
    """
    root = Path(__file__).resolve().parent.parent
    filenames = list_arrival_photos(root)
    if not filenames:
        return {"photos": 0, "created": 0, "linked": 0, "stock_raised": 0}

    businesses = ([db.session.get(Business, business_id)] if business_id else
                  Business.query.order_by(Business.created_at).all())
    businesses = [b for b in businesses if b is not None and
                  ("denmart" in str(b.name or "").casefold()
                   or "denmart" in str(b.legal_name or "").casefold())]
    if not businesses:
        all_businesses = Business.query.order_by(Business.created_at).all()
        businesses = all_businesses if len(all_businesses) == 1 else []

    total = {"photos": len(filenames), "created": 0, "linked": 0, "stock_raised": 0}
    for business in businesses:
        stores = Store.query.filter_by(business_id=business.id, is_active=True).order_by(Store.created_at).all()
        if not stores:
            continue
        main = next((s for s in stores if str(s.code or "").upper() in {"MAIN", "TOLL"}), stores[0])
        for number, filename in enumerate(filenames, start=1):
            marker = arrival_alias(filename)
            alias_row = (ProductAlias.query.join(Product, Product.id == ProductAlias.product_id)
                         .join(StoreProduct, StoreProduct.product_id == Product.id)
                         .join(Store, Store.id == StoreProduct.store_id)
                         .filter(Store.business_id == business.id,
                                 ProductAlias.alias_type == ARRIVAL_ALIAS_TYPE,
                                 ProductAlias.alias == marker).first())
            product = db.session.get(Product, alias_row.product_id) if alias_row else None
            image_url = ARRIVAL_STATIC_PREFIX + filename
            if product is None:
                product = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                           .join(Store, Store.id == StoreProduct.store_id)
                           .filter(Store.business_id == business.id, Product.image_url == image_url).first())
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
                    name=name, slug=slug, brand=brand, image_url=image_url,
                    unit="unit", pack_size="unit", status="ACTIVE",
                    search_keywords=" ".join(x for x in (
                        name.casefold(), (brand or "").casefold(),
                        f"new product {number}", "new arrival"
                    ) if x),
                )
                db.session.add(product)
                db.session.flush()
                total["created"] += 1
            else:
                total["linked"] += 1
                if not str(product.image_url or "").strip():
                    product.image_url = image_url
                if re.fullmatch(r"New (?:Product|Arrival) \d+", str(product.name or ""), flags=re.I):
                    product.name = default_arrival_name(filename, number)
                if not product.brand and ARRIVAL_DEFAULT_BRANDS.get(filename):
                    product.brand = ARRIVAL_DEFAULT_BRANDS[filename]

            price_ref = ARRIVAL_MARKET_REFERENCES.get(filename) or {}
            suggested = Decimal(str(price_ref.get("default_selling_price") or "0"))
            for store in stores:
                row = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).first()
                if row is None:
                    row = StoreProduct(
                        store_id=store.id, product_id=product.id,
                        cost_price=Decimal("0"), selling_price=(suggested if store.id == main.id else Decimal("0")),
                        minimum_price=(suggested if store.id == main.id else Decimal("0")),
                        maximum_price=(suggested * Decimal("1.30") if store.id == main.id and suggested > 0 else None),
                        stock_quantity=Decimal("100"), reserved_quantity=Decimal("0"),
                        reorder_level=Decimal("5"), is_available=True,
                        available_online=True, available_pos=True,
                    )
                    db.session.add(row)
                    db.session.flush()
                    db.session.add(InventoryTransaction(
                        store_id=store.id, product_id=product.id,
                        transaction_type="OPENING_STOCK", quantity=Decimal("100"),
                        unit_cost=Decimal("0"), reference_type="NEW_ARRIVAL_LAUNCH_BASELINE",
                        reference_id=row.id,
                        notes="Owner-requested 100-unit catalogue baseline; reconcile to physical stock before fulfilment.",
                    ))
                    total["stock_raised"] += 1
                    if suggested > 0 and store.id == main.id:
                        db.session.add(PriceHistory(
                            store_product_id=row.id, old_price=Decimal("0"), new_price=suggested,
                            reason=(str(price_ref.get("kind") or "Market reference") + ": "
                                    + str(price_ref.get("text") or ""))[:240],
                            source="DENMART_NEW_ARRIVAL_MARKET_REFERENCE_20261217",
                        ))
                else:
                    old = Decimal(str(row.stock_quantity or 0))
                    reserved = Decimal(str(row.reserved_quantity or 0))
                    target = max(Decimal("100"), reserved + Decimal("1"))
                    if old < target:
                        delta = target - old
                        row.stock_quantity = target
                        db.session.add(InventoryTransaction(
                            store_id=store.id, product_id=product.id,
                            transaction_type="ADJUSTMENT_IN", quantity=delta,
                            unit_cost=Decimal(str(row.cost_price or 0)),
                            reference_type="NEW_ARRIVAL_LAUNCH_BASELINE", reference_id=row.id,
                            notes="Raised to the owner-requested 100-unit catalogue baseline; reconcile to physical stock.",
                        ))
                        total["stock_raised"] += 1
                    # Availability is a catalogue visibility flag; price validation
                    # remains enforced by the basket/product UI.
                    row.is_available = True
                    row.available_online = True
                    row.available_pos = True
                    if (store.id == main.id and Decimal(str(row.selling_price or 0)) <= 0
                            and suggested > Decimal(str(row.cost_price or 0))):
                        row.selling_price = suggested
                        row.minimum_price = suggested
                        row.maximum_price = suggested * Decimal("1.30")
                        db.session.add(PriceHistory(
                            store_product_id=row.id, old_price=Decimal("0"), new_price=suggested,
                            reason=(str(price_ref.get("kind") or "Market reference") + ": "
                                    + str(price_ref.get("text") or ""))[:240],
                            source="DENMART_NEW_ARRIVAL_MARKET_REFERENCE_20261217",
                        ))

            if not ProductAlias.query.filter_by(
                product_id=product.id, alias=marker, alias_type=ARRIVAL_ALIAS_TYPE
            ).first():
                db.session.add(ProductAlias(product_id=product.id, alias=marker, alias_type=ARRIVAL_ALIAS_TYPE))
            for alias in (f"New Product {number}", f"New Arrival {number}", product.name):
                if alias and not ProductAlias.query.filter_by(
                    product_id=product.id, alias=alias, alias_type="SEARCH"
                ).first():
                    db.session.add(ProductAlias(product_id=product.id, alias=alias, alias_type="SEARCH"))

    db.session.commit()
    return total
