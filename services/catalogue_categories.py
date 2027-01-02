"""Deterministic department assignment for every Denmart store-linked product."""
from __future__ import annotations
import re
from catalog_data import CATALOG
from extensions import db
from models import Business, Category, Product, Store, StoreProduct, SystemSetting

FALLBACK_CATEGORY = "Canned & Packaged Foods"
RULES = [
    ("Pet Supplies", ("pet food", "dog food", "cat food", "kitten", "dog chow", "cat litter", "pet shampoo", "dog lead", "pet bowl")),
    ("Baby Care", ("baby", "diaper", "nappy", "pampers", "huggies", "cerelac", "nan optipro", "cow & gate", "baby wipes")),
    ("Stationery & General Merchandise", ("exercise book", "notebook", "ball pen", "pencil", "marker", "printing paper", "stationery", "school book")),
    ("Electronics & Small Appliances", ("led bulb", "extension cable", "charging cable", "electric kettle", "small appliance", "charger", "power bank")),
    ("Health & Wellness", ("panadol", "paracetamol", "pain relief", "plaster", "thermometer", "first aid", "antiseptic", "vitamin", "cotton buds")),
    ("Meat & Poultry", ("chicken", "beef", "goat meat", "pork", "sausage", "smokie", "bacon", "burger patty", "tilapia", "omena", "fish fillet", "mince")),
    ("Fresh Produce", ("potato", "onion", "tomato", "banana", "apple", "orange", "avocado", "mango", "pawpaw", "lemon", "lime", "carrot", "cabbage", "spinach", "sukuma", "coriander", "green pepper", "garlic", "ginger", "broccoli", "cauliflower", "beetroot", "green beans")),
    ("Frozen Foods", ("frozen", "ice cream", "ice-cream", "chicken nuggets", "frozen chips", "frozen peas")),
    ("Milk & Dairy", ("fresh milk", "long life milk", "uht milk", "milk powder", "yoghurt", "yogurt", "mala", "cheese", "margarine", "butter", "fresh cream", "egg", "eggs")),
    ("Bread & Bakery", ("bread", "loaf", "bun", "buns", "muffin", "mandazi", "croissant", "pastry", "doughnut", "donut", "cake")),
    ("Beverages", ("soft drink", "soda", "coca-cola", "coca cola", "fanta", "sprite", "stoney", "juice", "water", "energy drink", "lucozade", "aquafina", "keringet", "dasani")),
    ("Personal Care", ("toothpaste", "toothbrush", "mouthwash", "shampoo", "body lotion", "deodorant", "roll-on", "soap", "sanitary", "always ultra", "kotex", "razor", "body wash", "petroleum jelly", "nivea", "vaseline")),
    ("Laundry & Cleaning", ("detergent", "washing powder", "fabric softener", "bar soap", "bleach", "toilet cleaner", "harpic", "dishwashing", "hand wash", "scourer", "steel wool", "toilet paper", "tissue", "serviette", "kitchen towel", "laundry pegs")),
    ("Household", ("aluminium foil", "cling film", "garbage bag", "broom", "mop", "basin", "bucket", "storage container", "lunch box", "jiko", "matchbox", "dish sponge", "cooking pot", "frying pan", "kitchen knife", "storage basket", "flask", "water bottle")),
    ("Cooking Oil & Sauces", ("cooking oil", "vegetable oil", "sunflower oil", "ketchup", "tomato sauce", "sauce", "royco", "mchuzi", "spice", "seasoning", "salt", "vinegar")),
    ("Sugar, Tea & Coffee", ("sugar", "tea bag", "tea bags", "kericho gold", "ketepa", "coffee", "nescafe", "dormans")),
    ("Flour, Rice & Grains", ("maize meal", "maize flour", "ugali flour", "baking flour", "all purpose flour", "rice", "pasta", "spaghetti", "macaroni", "penne", "green grams", "ndengu", "kamande", "beans", "porridge oats", "oats")),
    ("Breakfast & Cereals", ("weetabix", "corn flakes", "cereal", "muesli", "granola", "breakfast", "milo", "nesquik", "honey", "peanut butter")),
    ("Snacks & Biscuits", ("biscuit", "oreo", "chocolate", "cadbury", "kitkat", "crisps", "crisp", "lollipop", "sweet", "candy", "peanuts", "cashew", "pringles", "snack")),
    ("Canned & Packaged Foods", ("canned", "tin", "baked beans", "tomato paste", "sweet corn", "tuna", "jam", "instant noodles", "noodles", "packaged food")),
]

def _norm(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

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
    for category_name, terms in RULES:
        if any(term in text for term in terms):
            return category_name
    return FALLBACK_CATEGORY

def _category_slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:140]

def categorize_business_products(business_id: str) -> dict:
    business = db.session.get(Business, business_id)
    if not business:
        return {"products": 0, "assigned": 0, "categories": 0}
    categories = Category.query.filter_by(business_id=business_id).all()
    by_name = {str(row.name).casefold(): row for row in categories}
    created = 0
    for position, name in enumerate(CATALOG):
        row = by_name.get(name.casefold())
        if row is None:
            row = Category(business_id=business_id, name=name, slug=_category_slug(name),
                           sort_order=position, is_active=True)
            db.session.add(row)
            db.session.flush()
            by_name[name.casefold()] = row
            created += 1
        else:
            row.is_active = True
    fallback = by_name.get(FALLBACK_CATEGORY.casefold())
    if fallback is None:
        fallback = Category(business_id=business_id, name=FALLBACK_CATEGORY,
                            slug=_category_slug(FALLBACK_CATEGORY), sort_order=999, is_active=True)
        db.session.add(fallback)
        db.session.flush()
        by_name[FALLBACK_CATEGORY.casefold()] = fallback
        created += 1
    marker_key = "denmart_catalogue_categories_20270102_v1"
    full_pass = SystemSetting.query.filter_by(business_id=business_id, key=marker_key).first() is None
    products = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                .join(Store, Store.id == StoreProduct.store_id)
                .filter(Store.business_id == business_id).distinct().all())
    valid_ids = {row.id for row in by_name.values()}
    changed = 0
    for product in products:
        if not full_pass and product.category_id in valid_ids and product.subcategory_id is None:
            continue
        target = by_name.get(infer_category_name(product).casefold(), fallback)
        if product.category_id != target.id or product.subcategory_id is not None:
            product.category_id = target.id
            product.subcategory_id = None
            changed += 1
    if full_pass:
        db.session.add(SystemSetting(business_id=business_id, key=marker_key,
            value="Initial full-catalogue department assignment completed; future additions are classified on creation."))
    return {"products": len(products), "assigned": changed, "categories": len(by_name), "initial_full_pass": full_pass}

def categorize_product(product: Product, business_id: str):
    target_name = infer_category_name(product)
    category = Category.query.filter_by(business_id=business_id, name=target_name, is_active=True).first()
    if category is None:
        category = Category.query.filter_by(business_id=business_id, name=FALLBACK_CATEGORY, is_active=True).first()
    if category:
        product.category_id = category.id
        product.subcategory_id = None
    return category
