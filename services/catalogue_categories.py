"""Deterministic classification to Denmart's existing storefront department IDs."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from catalog_data import CATALOG
from extensions import db
from models import Business, Category, Product, Store, StoreProduct, SystemSetting

FALLBACK_CATEGORY = "Food Cupboard"

# Exact curated catalogue matches are checked before these name rules.
# More specific families precede broad terms to reduce false matches.
RULES = [
    ("Pet Care", ("pet food", "dog food", "cat food", "kitten", "puppy", "cat litter", "pet shampoo", "dog lead", "pet bowl", "pet treats")),
    ("Baby & Kids", ("baby", "diaper", "nappy", "pampers", "huggies", "cerelac", "nan optipro", "cow & gate", "baby wipes", "infant", "molfix", "softcare premium", "cussons baby")),
    ("Stationery & General Merchandise", ("exercise book", "notebook", "ball pen", "pencil", "marker", "printing paper", "stationery", "school book", "envelope", "ruler", "stapler", "crayon", "glue stick", "a4 64", "a4 paper", "pencil bag", "masking tape", "balloon", "toy ", "doll ", "football", "teddy", "earring", "earings", "ladies chain", "rubber band", "student band", "socks ladies", "water colour")),
    ("Electronics & Small Appliances", ("led bulb", "light bulb", "extension cable", "charging cable", "electric kettle", "charger", "power bank", "battery", "adapter", "electrical", "torch", "iron box", "bulb", "usb cable", "earphone", "headphone", "avc led", "philips")),
    ("Health & Wellness", ("panadol", "paracetamol", "pain relief", "plaster", "thermometer", "first aid", "antiseptic", "vitamin", "eno ", "antacid", "oral rehydration", "electrolyte", "supplement", "multivitamin", "medical", "health")),
    ("Frozen Foods & Ice Cream", ("frozen", "ice cream", "ice-cream", "chicken nuggets", "frozen chips", "frozen peas", "frozen fish", "frozen fries")),
    ("Drinks & Water", ("soft drink", "soda", "coca-cola", "coca cola", "fanta", "sprite", "stoney", "juice", "drinking water", "mineral water", "spring water", "bottled water", "energy drink", "lucozade", "aquafina", "keringet", "dasani", "beverage", "cordial", "cocopine", "drink ", "drinking powder", "ribena", "minute maid", "suntop", "power play", "monster energy", "mirinda", "ras ha", "afrip op", "club", "lemonade", "fruitville", "frutyka", "afria", "afripop", "frosti", "jooz", "afia", "marche", "delmonte", "quencher")),
    ("Dairy, Eggs & Chilled", ("fresh milk", "long life milk", "uht milk", "milk powder", "yoghurt", "yogurt", "mala", "lala", "cheese", "margarine", "fresh cream", "egg", "eggs", "custard", "fermented milk", "fresha", "bogani probiotic", "tuzo milk", "mount kenya milk", "dairy fresh", "maziwa", "milk ")),
    ("Bakery & Bread", ("bread", "loaf", "bun", "buns", "muffin", "mandazi", "croissant", "pastry", "doughnut", "donut", "cake", "scone", "bake", "toast", "bakery")),
    ("Beauty & Personal Care", ("toothpaste", "toothbrush", "mouthwash", "colgate", "pepsodent", "lotion", "eye pencil", "ors olive oil", "shampoo", "body lotion", "deodorant", "roll-on", "soap", "sanitary", "always ultra", "kotex", "razor", "body wash", "petroleum jelly", "nivea", "vaseline", "hair food", "hair cream", "conditioner", "perfume", "makeup", "nice lovely", "nice & lovely", "geisha", "imperial leather", "dettol", "glycerine", "moulding", "comb", "lipgloss", "foundation", "ear buds", "cotton buds", "shower cap", "sedoso", "arimis", "versman", "rexona", "gillette", "veet", "samana", "softcare flow", "cocoa butter", "beauty", "cosmetic")),
    ("Laundry & Home Care", ("detergent", "washing powder", "fabric softener", "bleach", "toilet cleaner", "harpic", "dishwashing", "dish soap", "hand wash", "scourer", "steel wool", "toilet paper", "tissue", "serviette", "kitchen towel", "laundry pegs", "floor cleaner", "disinfectant", "air freshener", "washing liquid", "airwick", "sunlight", "ariel", "omo", "downy", "kleesoft", "doffi", "menengai", "nuru dish", "morning fresh", "mortein", "doom", "mosquito", "insect killer", "kiwi shoe polish", "shoe polish", "jumbo roll", "velvex", "velvex antibacterial wipes")),
    ("Household & Kitchen", ("aluminium foil", "cling film", "garbage bag", "broom", "mop", "basin", "bucket", "storage container", "lunch box", "jiko", "matchbox", "matchsticks", "dish sponge", "cooking pot", "frying pan", "kitchen knife", "storage basket", "flask", "water bottle", "plate", "cup", "mug", "spoon", "fork", "serving dish", "food container", "dustbin", "hanger", "candle", "lighter", "hooks", "hanging line", "incense", "superglue", "sindano", "jerry can")),
    ("Cooking Oils, Sauces & Spices", ("cooking oil", "vegetable oil", "sunflower oil", "olive oil", "ketchup", "tomato sauce", "sauce", "royco", "mchuzi", "spice", "seasoning", "salt", "vinegar", "mayonnaise", "mustard", "chilli", "chili", "soy sauce", "stock cube", "bouillon", "food colour", "food color", "cardamom", "cayenne", "clove", "cinnamon", "curry powder", "masala", "coriander powder", "nutmeg", "paprika", "pepper", "tangawizi", "biryani spice", "essence", "food coul", "colour", "color", "essence")),
    ("Sugar, Tea & Coffee", ("sugar", "tea bag", "tea bags", "kericho gold", "ketepa", "coffee", "nescafe", "dormans", "instant coffee", "ground coffee", "tea leaves", "kahawa", "chai", "tea ", " tea", "melvins", "kaisugu", "alicafe", "maccoffee")),
    ("Rice, Flour, Pasta & Grains", ("maize meal", "maize flour", "ugali flour", "baking flour", "all purpose flour", "rice", "pasta", "spaghetti", "macaroni", "penne", "green grams", "ndengu", "kamande", "beans", "lentils", "peas", "wheat flour", "cassava flour", "millet flour", "sorghum", "grain", "cereal grain", "noodle", "indomie", "ngano", "wimbi", "atta")),
    ("Breakfast & Cereals", ("weetabix", "corn flakes", "cereal", "muesli", "granola", "breakfast", "milo", "nesquik", "honey", "peanut butter", "porridge", "oats", "pancake mix", "maple syrup", "jam", "blueband spread", "blue band spread", "zesta red plum")),
    ("Snacks, Biscuits & Confectionery", ("biscuit", "biskuit", "oreo", "chocolate", "choc", "cadbury", "kitkat", "crisps", "crisp", "krackles", "lollipop", "sweet", "candy", "peanuts", "cashew", "pringles", "snack", "popcorn", "chewing gum", "wafer", "nuvita", "chevda", "nuts", "crips", "kripsii", "urban bites", "bitez", "farfar", "far far", "corn ringoz", "bubble gum", "toffee", "eclair", "choco", "glucose", "wow wow")),
    ("Meat, Poultry & Fish", ("chicken", "beef", "goat meat", "pork", "sausage", "smokie", "bacon", "burger patty", "tilapia", "omena", "fish fillet", "mince", "poultry", "nyama")),
    ("Fresh Produce", ("potatoes 1kg", "potatoes 2kg", "onions 1kg", "red onions 1kg", "tomatoes 1kg", "bananas 1kg", "apples 1kg", "oranges 1kg", "avocado 1kg", "mangoes 1kg", "pawpaw 1kg", "lemons 500g", "carrots 1kg", "cabbage 1pc", "spinach 1 bunch", "sukuma wiki", "coriander 1 bunch", "green pepper 500g", "garlic 250g", "ginger 250g")),
    ("Food Cupboard", ("canned", "tin", "baked beans", "tomato paste", "sweet corn", "tuna", "instant noodles", "packaged food", "coconut milk", "canned fruit", "canned fish")),
]

def _norm(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

_EXACT_CATALOGUE_CATEGORY = {
    _norm(name): category_name
    for category_name, items in CATALOG.items()
    for name, _brand, _unit in items
}

SOURCE_CATEGORY_MAP = {
    "DRINKS": "Drinks & Water", "DRINKS & BEVERAGES": "Drinks & Water", "BEVERAGES": "Drinks & Water",
    "DAIRY PRODUCTS": "Dairy, Eggs & Chilled",
    "CHOLATTE": "Snacks, Biscuits & Confectionery", "SNACKS & PUFFS": "Snacks, Biscuits & Confectionery",
    "SWEETS": "Snacks, Biscuits & Confectionery", "BISCUIT": "Snacks, Biscuits & Confectionery",
    "CLEANING": "Laundry & Home Care",
    "HEALTH & BEAUTY": "Beauty & Personal Care", "HYGIENE": "Beauty & Personal Care", "COSMETICS": "Beauty & Personal Care",
    "BABY": "Baby & Kids", "BABY PRODUCTS": "Baby & Kids",
    "HOUSE HOLD": "Household & Kitchen", "UTENSILS": "Household & Kitchen",
    "SPICES": "Cooking Oils, Sauces & Spices", "SPECIES": "Cooking Oils, Sauces & Spices", "COOKING OIL": "Cooking Oils, Sauces & Spices",
    "FLOUR": "Rice, Flour, Pasta & Grains", "BREAD": "Bakery & Bread",
    "FOOD CUPBOARD": "Food Cupboard", "REPACKED": "Food Cupboard",
    "SPREADS": "Breakfast & Cereals", "ELECTRONICS": "Electronics & Small Appliances",
}

@lru_cache(maxsize=1)
def _price_source_category_index():
    """Read the owner's source list once; only reliable department labels are used."""
    path = Path(__file__).resolve().parents[1] / "data" / "denmart-price-update.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    by_barcode = {}
    for row in rows if isinstance(rows, list) else []:
        code = str(row.get("barcode") or "").strip()
        category = str(row.get("category") or "").strip().upper()
        if code and category:
            by_barcode.setdefault(code, set()).add(category)
    return {code: next(iter(values)) for code, values in by_barcode.items() if len(values) == 1}

def infer_category_name(product: Product) -> str:
    exact = _EXACT_CATALOGUE_CATEGORY.get(_norm(product.name))
    if exact:
        return exact

    name = str(product.name or "").casefold()
    text = " ".join(str(value or "") for value in (
        product.name, product.brand, product.description, product.search_keywords
    )).casefold()

    # Resolve product-type exceptions before overlapping brand/flavour words.
    if "water bottle" in text:
        return "Household & Kitchen"
    if "ice cream marshmallow" in text:
        return "Snacks, Biscuits & Confectionery"
    if any(term in text for term in ("frozen", "ice cream", "ice-cream")):
        return "Frozen Foods & Ice Cream"
    if any(term in text for term in ("biscuit", "biskuit", "cookie", "crips", "kripsii", "urban bites", "bitez")):
        return "Snacks, Biscuits & Confectionery"
    if any(term in text for term in ("indomie", "noodle", "noodles", "noodies", "nodies")):
        return "Rice, Flour, Pasta & Grains"
    if "sossi" in text:
        return "Food Cupboard"
    if any(term in text for term in ("chocolate drink", "drinking chocolate", "chocolate milk", "drinking powder")):
        return "Drinks & Water"
    if any(term in text for term in ("bouillon", "buillon", "stock cube", "royco beef", "royco chicken", "knorr beef", "chicken flavour", "chicken flavor")):
        return "Cooking Oils, Sauces & Spices"
    if "butter toast" in text:
        return "Bakery & Bread"
    if "peanut butter" in text:
        return "Breakfast & Cereals"
    if any(term in text for term in ("toothpaste", "toothbrush", "mouthwash", "colgate", "pepsodent", "cotton buds", "cotton bud", "eye pencil", "lipgloss", "foundation")):
        return "Beauty & Personal Care"
    if "peptang" in text and not any(term in text for term in ("sauce", "chilli", "chili")):
        return "Breakfast & Cereals"
    if any(term in text for term in ("mirinda", "frutyka", "frosti", "jooz", "afia apple", "afria pop")):
        return "Drinks & Water"
    for category_name, terms in RULES:
        if any(term in text for term in terms):
            return category_name

    # Keep plain produce names in Fresh Produce only after checking processed items.
    fresh = ("potato", "onion", "tomato", "banana", "apple", "orange", "avocado", "mango", "pawpaw", "papaya", "lemon", "lime", "carrot", "cabbage", "spinach", "sukuma", "coriander", "green pepper", "garlic", "broccoli", "cauliflower", "beetroot", "green beans", "cucumber", "watermelon", "pineapple")
    processed = ("ml", "ltr", "litre", "liter", "juice", "drink", "soda", "biscuit", "cookie", "tea", "jam", "cream", "lotion", "crisps", "chips", "cereal", "nuts", "flavour", "flavor", "sauce", "essence", "soap", "chocolate", "freshener", "candy", "sweets")
    fresh_start = re.match(
        r"^(?:fresh\s+produce\s+|fresh\s+)?(?:potatoes?|red onions?|onions?|tomatoes?|bananas?|apples?|oranges?|avocados?|mangoes?|mango|pawpaw|papaya|lemons?|limes?|carrots?|cabbage|spinach|sukuma(?:\s+wiki)?|coriander|green pepper|garlic|broccoli|cauliflower|beetroot|green beans|cucumber|watermelon|pineapple)\b",
        name,
    )
    if fresh_start and not any(term in text for term in processed):
        return "Fresh Produce"

    hint = _price_source_category_index().get(str(getattr(product, "barcode", "") or "").strip(), "")
    # "STATIONERY" and "TOYS" are deliberately not trusted source labels.
    return SOURCE_CATEGORY_MAP.get(hint, FALLBACK_CATEGORY)


def _category_slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:140]


def categorize_business_products(business_id: str) -> dict:
    """Use the existing category rows/IDs; never create duplicate department names."""
    business = db.session.get(Business, business_id)
    if not business:
        return {"products": 0, "assigned": 0, "categories": 0, "by_category": {}}

    # Match seed.py's slug lookup first. This preserves the established category IDs
    # used by the storefront menu, even if older duplicate rows share the same label.
    all_rows = Category.query.filter_by(business_id=business_id).all()
    by_name = {}
    chosen_ids = set()
    created = 0
    for position, name in enumerate(CATALOG):
        key = name.casefold()
        canonical_slug = _category_slug(name)
        candidates = [row for row in all_rows
                      if str(row.name or "").casefold() == key]
        row = next((candidate for candidate in candidates
                    if str(candidate.slug or "") == canonical_slug), None)
        if row is None and candidates:
            row = candidates[0]
        if row is None:
            row = Category(
                business_id=business_id, name=name, slug=canonical_slug,
                sort_order=position, is_active=True,
            )
            db.session.add(row)
            db.session.flush()
            all_rows.append(row)
            created += 1
        else:
            row.name = name
            row.slug = canonical_slug
            row.is_active = True
            row.sort_order = position
        by_name[key] = row
        chosen_ids.add(row.id)

    # Retire only duplicate/legacy aliases; the canonical row selected above is
    # the same slug record seed.py resolves and the public category URLs use.
    for row in all_rows:
        if row.id not in chosen_ids:
            row.is_active = False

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
    slug = _category_slug(target_name)
    category = Category.query.filter_by(
        business_id=business_id, slug=slug, is_active=True
    ).first()
    if category is None:
        category = Category.query.filter_by(
            business_id=business_id, slug=_category_slug(FALLBACK_CATEGORY), is_active=True
        ).first()
    if category:
        product.category_id = category.id
        product.subcategory_id = None
    return category
