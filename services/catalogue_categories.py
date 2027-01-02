"""Department classification mapped to Denmart's existing storefront category names and IDs."""
from __future__ import annotations

import re

from catalog_data import CATALOG
from extensions import db
from models import Business, Category, Product, Store, StoreProduct, SystemSetting

# This must be a name in CATALOG after its canonical storefront-name remapping.
FALLBACK_CATEGORY = "Food Cupboard"

# Each target below deliberately uses the exact, existing storefront label.
# Exact curated-catalogue product-name matches take precedence over these rules.
RULES = [
    ("Pet Care", (
        "pet food", "dog food", "cat food", "kitten", "puppy", "dog chow",
        "cat litter", "pet shampoo", "dog lead", "pet bowl", "pet treats",
    )),
    ("Baby & Kids", (
        "baby", "diaper", "nappy", "pampers", "huggies", "cerelac",
        "nan optipro", "cow & gate", "baby wipes", "infant",
    )),
    ("Stationery & General Merchandise", (
        "exercise book", "notebook", "ball pen", "pencil", "marker",
        "printing paper", "stationery", "school book", "envelope", "ruler",
        "stapler", "crayon", "glue stick",
    )),
    ("Electronics & Small Appliances", (
        "led bulb", "light bulb", "extension cable", "charging cable",
        "electric kettle", "charger", "power bank", "battery", "adapter",
        "electrical", "torch", "iron box",
    )),
    ("Health & Wellness", (
        "panadol", "paracetamol", "pain relief", "plaster", "thermometer",
        "first aid", "antiseptic", "vitamin", "cotton buds", "sanitizer",
        "hand sanitiser", "medical", "health",
    )),
    ("Frozen Foods & Ice Cream", (
        "frozen", "ice cream", "ice-cream", "chicken nuggets", "frozen chips",
        "frozen peas", "frozen fish", "frozen fries",
    )),
    ("Meat, Poultry & Fish", (
        "chicken", "beef", "goat meat", "pork", "sausage", "smokie",
        "bacon", "burger patty", "tilapia", "omena", "fish fillet", "mince",
        "meat", "poultry", "fish",
    )),
    ("Fresh Produce", (
        "potato", "onion", "tomato", "banana", "apple", "orange", "avocado",
        "mango", "pawpaw", "papaya", "lemon", "lime", "carrot", "cabbage",
        "spinach", "sukuma", "coriander", "green pepper", "garlic", "ginger",
        "broccoli", "cauliflower", "beetroot", "green beans", "cucumber",
        "watermelon", "pineapple", "vegetable", "fruit",
    )),
    ("Dairy, Eggs & Chilled", (
        "fresh milk", "long life milk", "uht milk", "milk powder", "yoghurt",
        "yogurt", "mala", "cheese", "margarine", "butter", "fresh cream",
        "egg", "eggs", "custard", "fermented milk",
    )),
    ("Bakery & Bread", (
        "bread", "loaf", "bun", "buns", "muffin", "mandazi", "croissant",
        "pastry", "doughnut", "donut", "cake", "scone", "bake",
    )),
    ("Drinks & Water", (
        "soft drink", "soda", "coca-cola", "coca cola", "fanta", "sprite",
        "stoney", "juice", "drinking water", "mineral water", "spring water",
        "bottled water", "energy drink", "lucozade", "aquafina", "keringet",
        "dasani", "beverage", "cordial", "syrup drink",
    )),
    ("Beauty & Personal Care", (
        "toothpaste", "toothbrush", "mouthwash", "shampoo", "body lotion",
        "deodorant", "roll-on", "soap", "sanitary", "always ultra", "kotex",
        "razor", "body wash", "petroleum jelly", "nivea", "vaseline",
        "hair food", "hair cream", "conditioner", "perfume", "makeup",
    )),
    ("Laundry & Home Care", (
        "detergent", "washing powder", "fabric softener", "bleach",
        "toilet cleaner", "harpic", "dishwashing", "dish soap", "hand wash",
        "scourer", "steel wool", "toilet paper", "tissue", "serviette",
        "kitchen towel", "laundry pegs", "floor cleaner", "disinfectant",
        "air freshener", "washing liquid",
    )),
    ("Household & Kitchen", (
        "aluminium foil", "cling film", "garbage bag", "broom", "mop",
        "basin", "bucket", "storage container", "lunch box", "jiko",
        "matchbox", "dish sponge", "cooking pot", "frying pan",
        "kitchen knife", "storage basket", "flask", "water bottle",
        "plate", "cup", "mug", "spoon", "fork", "serving dish",
        "food container", "dustbin", "hanger",
    )),
    ("Cooking Oils, Sauces & Spices", (
        "cooking oil", "vegetable oil", "sunflower oil", "olive oil",
        "ketchup", "tomato sauce", "sauce", "royco", "mchuzi", "spice",
        "seasoning", "salt", "vinegar", "mayonnaise", "mustard", "chilli",
        "soy sauce", "stock cube",
    )),
    ("Sugar, Tea & Coffee", (
        "sugar", "tea bag", "tea bags", "kericho gold", "ketepa", "coffee",
        "nescafe", "dormans", "instant coffee", "ground coffee", "tea leaves",
    )),
    ("Rice, Flour, Pasta & Grains", (
        "maize meal", "maize flour", "ugali flour", "baking flour",
        "all purpose flour", "rice", "pasta", "spaghetti", "macaroni",
        "penne", "green grams", "ndengu", "kamande", "beans", "lentils",
        "peas", "wheat flour", "cassava flour", "millet flour", "sorghum",
        "grain", "cereal grain",
    )),
    ("Breakfast & Cereals", (
        "weetabix", "corn flakes", "cereal", "muesli", "granola", "breakfast",
        "milo", "nesquik", "honey", "peanut butter", "porridge", "oats",
        "pancake mix", "maple syrup",
    )),
    ("Snacks, Biscuits & Confectionery", (
        "biscuit", "oreo", "chocolate", "cadbury", "kitkat", "crisps",
        "crisp", "lollipop", "sweet", "candy", "peanuts", "cashew",
        "pringles", "snack", "popcorn", "chewing gum", "wafer",
    )),
    ("Food Cupboard", (
        "canned", "tin", "baked beans", "tomato paste", "sweet corn", "tuna",
        "jam", "instant noodles", "noodles", "packaged food", "coconut milk",
        "canned fruit", "canned fish",
    )),
]


def _norm(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


# Product names in the curated catalogue already have an explicit department.
_EXACT_CATALOGUE_CATEGORY = {
    _norm(name): category_name
    for category_name, items in CATALOG.items()
    for name, _brand, _unit in items
}


def infer_category_name(product: Product) -> str:
    exact = _EXACT_CATALOGUE_CATEGORY.get(_norm(product.name))
    if exact:
        return exact

    text = " ".join(str(value or "") for value in (
        product.name, product.brand, product.description, product.search_keywords
    )).casefold()

    # More specific checks (e.g. frozen food and water bottles) appear before
    # broad family terms to avoid false assignments.
    if "water bottle" in text:
        return "Household & Kitchen"
    if "frozen" in text or "ice cream" in text or "ice-cream" in text:
        return "Frozen Foods & Ice Cream"

    for category_name, terms in RULES:
        if any(term in text for term in terms):
            return category_name
    return FALLBACK_CATEGORY


def _category_slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:140]


def categorize_business_products(business_id: str) -> dict:
    """Use the existing category rows/IDs; never create duplicate department names."""
    business = db.session.get(Business, business_id)
    if not business:
        return {"products": 0, "assigned": 0, "categories": 0, "by_category": {}}

    canonical_names = {name.casefold() for name in CATALOG}
    all_rows = Category.query.filter_by(business_id=business_id).all()
    by_name = {}
    for row in all_rows:
        key = str(row.name or "").casefold()
        if key in canonical_names and key not in by_name:
            by_name[key] = row
            row.is_active = True
        else:
            # Old helper-created aliases (for example "Canned & Packaged Foods")
            # and duplicate rows must not become duplicate public aisles.
            row.is_active = False

    created = 0
    for position, name in enumerate(CATALOG):
        key = name.casefold()
        row = by_name.get(key)
        if row is None:
            row = Category(
                business_id=business_id, name=name, slug=_category_slug(name),
                sort_order=position, is_active=True,
            )
            db.session.add(row)
            db.session.flush()
            by_name[key] = row
            created += 1

    fallback = by_name.get(FALLBACK_CATEGORY.casefold())
    if fallback is None:
        raise RuntimeError(
            f"Denmart's fallback department '{FALLBACK_CATEGORY}' is missing from CATALOG."
        )

    # Bump the marker to force a corrected, one-time reassignment using canonical
    # labels even if an earlier incomplete release created the old marker.
    marker_key = "denmart_catalogue_categories_20270102_v2"
    full_pass = SystemSetting.query.filter_by(
        business_id=business_id, key=marker_key
    ).first() is None

    products = (
        Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
        .join(Store, Store.id == StoreProduct.store_id)
        .filter(Store.business_id == business_id)
        .distinct().all()
    )

    valid_ids = {row.id for row in by_name.values()}
    changed = 0
    by_category = {name: 0 for name in CATALOG}
    for product in products:
        if not full_pass and product.category_id in valid_ids and product.subcategory_id is None:
            current = next((name for name, row in by_name.items() if row.id == product.category_id), None)
            if current:
                by_category[by_name[current].name] += 1
            continue

        target_name = infer_category_name(product)
        target = by_name.get(target_name.casefold(), fallback)
        if product.category_id != target.id or product.subcategory_id is not None:
            changed += 1
        product.category_id = target.id
        product.subcategory_id = None
        by_category[target.name] += 1

    if full_pass:
        db.session.add(SystemSetting(
            business_id=business_id, key=marker_key,
            value="Full catalogue reassigned to canonical existing Denmart departments.",
        ))

    return {
        "products": len(products), "assigned": changed if full_pass else 0,
        "categories": len(by_name), "created_categories": created,
        "initial_full_pass": full_pass, "by_category": by_category,
    }


def categorize_product(product: Product, business_id: str):
    target_name = infer_category_name(product)
    category = Category.query.filter_by(
        business_id=business_id, name=target_name, is_active=True
    ).first()
    if category is None:
        category = Category.query.filter_by(
            business_id=business_id, name=FALLBACK_CATEGORY, is_active=True
        ).first()
    if category:
        product.category_id = category.id
        product.subcategory_id = None
    return category
