"""Conservative Kenyan supermarket starter-price estimates for catalogue launch.

These are retail reference estimates, not supplier costs. Existing owner-entered
selling prices and usable price-history entries always take precedence.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal


# Current online retail observations used as anchors (KES). The code also uses
# size-scaled/category rules below where an exact item quote is unavailable.
# Exact product-and-pack market observations checked against Kenyan online
# retailer listings on 15 Dec 2026. Promotional prices are marked in the source
# notes shipped with the 1,298-row recovery map; all values remain references,
# not Denmart-verified supplier costs or fixed shelf prices.
EXACT_BENCHMARKS = {
    "blue band margarine 500g": 300,
    "brookside fresh milk 1l": 159,
    "brookside fresh milk 500ml": 85,
    "brookside fresh milk 2l": 312,
    "soko maize meal 1kg": 82,
    "soko maize meal 2kg": 157,
    "fresh fri cooking oil 2l": 625,
    "fresh fri cooking oil 3l": 799,
    "fresh fri cooking oil 5l": 1399,
    "rina cooking oil 2l": 659,
    "rina vegetable oil 2l": 659,
    "rina cooking oil 5l": 1299,
    "rina vegetable oil 5l": 1299,
    "golden drop cooking oil 5l": 1420,
    "daawat basmati rice 1kg": 335,
    "daawat basmati rice 2kg": 599,
    "sunrice basmati rice 2kg": 605,
    "sunrice basmati rice 5kg": 1299,
    "mumias sugar 1kg": 145,
    "mumias sugar 2kg": 289,
    "cadbury dream creamy white with shortcake biscuit 80g": 290,
}


def _norm(value: str) -> str:
    value = str(value or "").lower().replace("’", "'")
    value = re.sub(r"[^a-z0-9.]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _size(name: str):
    """Return (amount, unit) from product name, e.g. 500, 'g' or 1.5, 'l'."""
    text = str(name or "").lower().replace(",", "")
    matches = list(re.finditer(r"(?<!\d)(\d+(?:\.\d+)?)\s*(kg|g|ml|l|litre|liter|litres|liters)\b", text))
    if not matches:
        return None, None
    match = matches[-1]
    unit = match.group(2)
    amount = float(match.group(1))
    if unit in {"kg"}:
        return amount * 1000, "g"
    if unit in {"l", "litre", "liter", "litres", "liters"}:
        return amount * 1000, "ml"
    return amount, unit


def _count(name: str):
    text = str(name or "").lower()
    patterns = [r"\b(\d+)\s*(?:sachets?|pcs?|pieces?|tablets?|slices?|rolls?|pack|packs|buns)\b",
                r"\b(\d+)\s*s\b", r"\b(\d+)\s*pack\b"]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return int(match.group(1))
    return None


def _round5(value: float) -> int:
    return max(5, int(math.ceil(float(value) / 5.0) * 5))


def estimate_market_retail_price(product, category_name: str = ""):
    """Return (KES Decimal, method) or (None, reason) for an active named product."""
    name = str(getattr(product, "name", "") or "").strip()
    brand = str(getattr(product, "brand", "") or "").strip()
    pack = str(getattr(product, "pack_size", "") or "").strip()
    unit = str(getattr(product, "unit", "") or "").strip().lower()
    if not name or name.isdigit():
        return None, "Product identity must be checked before pricing."

    key = _norm(name)
    if key in EXACT_BENCHMARKS:
        return Decimal(EXACT_BENCHMARKS[key]), "Exact local retailer benchmark"

    combined = f"{name} {brand} {pack} {unit}".lower()
    category = str(category_name or "").strip().lower()
    amount, size_unit = _size(name)
    count = _count(name)

    def category_is(*terms):
        return any(term in category for term in terms)

    def has_measure(value, measure):
        return bool(re.search(rf"(?<!\d){re.escape(str(value))}(?:\.0)?\s*{re.escape(measure)}(?![a-z])", combined))

    def size_value(expected, measure):
        normalized = str(measure).lower()
        return amount is not None and size_unit == normalized and abs(amount - float(expected)) < 0.01

    # High-confidence named-product and pack-size overrides. These run before broad
    # department estimates to avoid assigning, for example, bread pricing to cookies
    # or a generic baby-care price to infant formula.
    if "jasiri" in key and "maize" in key and size_value(2000, "g"):
        # Mahitaji lists KES 1,459 for a 12 x 2kg bale (KES 121.58 per pack).
        # Applying Denmart's existing 20% markup and rounding upward to KES 5 gives KES 150.
        return Decimal(150), "Supplier-derived suggested retail price: KES 1,459 per 12 x 2kg bale, plus 20% markup and KES 5 upward rounding; verify actual invoice and shelf price"
    if "aptamil" in key and ("formula" in key or "infant" in key):
        price = 1985 if size_value(400, "g") else 4400 if size_value(800, "g") else 6400 if size_value(1200, "g") else 2200
        return Decimal(price), "Kenyan supermarket infant-formula benchmark estimate"
    if "cerelac" in key:
        price = 680 if size_value(300, "g") else 910 if size_value(400, "g") else 1150
        return Decimal(price), "Kenyan supermarket baby-cereal benchmark estimate"
    if "cow & gate" in key or "cow and gate" in key:
        return Decimal(1250 if size_value(400, "g") else 2200), "Baby-formula retail estimate"
    if re.search(r"\b(nido|nespray|nan)\b", key) and ("milk powder" in key or "full cream" in key or "formula" in key):
        if "nido" in key:
            price = 700 if size_value(400, "g") else 1450 if size_value(900, "g") else 1650
        elif "nan" in key:
            price = 2060 if size_value(400, "g") else 4200 if size_value(800, "g") else 2200
        else:
            price = 450 if size_value(400, "g") else 900 if size_value(900, "g") else 1100
        return Decimal(price), "Milk-powder retail estimate"
    if "baby wipes" in key or "water wipes" in key or "sensitive wipes" in key or "wipes" in key and any(x in key for x in ("hanan", "huggies", "molfix", "fay", "newborn")):
        price = 165 if count and count <= 56 else 180 if count and count <= 64 else 200 if count and count <= 80 else 230
        return Decimal(price), "Kenyan supermarket baby-wipes benchmark estimate"
    if any(term in key for term in ("diaper", "nappy", "baby pants")):
        price = 700 if count and count < 30 else 1100 if count else 1000
        return Decimal(price), "Diaper pack retail estimate; confirm pack count"
    if "weetabix" in key:
        price = 350 if size_value(215, "g") or size_value(250, "g") else 700 if size_value(430, "g") or size_value(500, "g") else 1450 if size_value(950, "g") or size_value(1000, "g") else 700
        return Decimal(price), "Kenyan supermarket cereal benchmark estimate"
    if "kellogg" in key and any(x in key for x in ("corn flakes", "frosties", "rice krispies", "special k")):
        price = 300 if size_value(250, "g") else 550 if size_value(450, "g") or size_value(500, "g") else 850 if size_value(750, "g") else 1150 if size_value(1000, "g") else 450
        return Decimal(price), "Cereal brand-and-pack retail estimate"
    if "milo" in key:
        price = 350 if size_value(200, "g") else 650 if size_value(400, "g") else 1150 if size_value(900, "g") or size_value(1000, "g") else 450
        return Decimal(price), "Malted-drink retail estimate"
    if "peanut butter" in key:
        price = 450 if size_value(400, "g") else 800 if size_value(800, "g") else 1000 if size_value(1000, "g") else 450
        return Decimal(price), "Peanut-butter retail estimate"
    if "honey" in key:
        price = 450 if size_value(500, "g") else 800 if size_value(1000, "g") else 450
        return Decimal(price), "Honey retail estimate"
    if "mala" in key:
        price = 130 if size_value(500, "ml") else 230 if size_value(1000, "ml") else 180
        return Decimal(price), "Fermented-milk retail estimate"
    if "fino" in key and any(x in key for x in ("milk", "bora", "uht")):
        price = 85 if size_value(500, "ml") else 165 if size_value(1000, "ml") else 50 if size_value(250, "ml") else 310 if size_value(2000, "ml") else 165
        return Decimal(price), "UHT milk retail estimate"
    if "milk" in key and category_is("dairy, eggs & chilled"):
        price = 45 if size_value(200, "ml") else 50 if size_value(250, "ml") else 85 if size_value(500, "ml") else 165 if size_value(1000, "ml") else 310 if size_value(2000, "ml") else 150
        return Decimal(price), "Milk retail estimate"
    if "fresh cream" in key:
        price = 180 if size_value(250, "ml") else 350 if size_value(500, "ml") else 250
        return Decimal(price), "Chilled cream retail estimate"
    if "fruit cocktail" in key:
        price = 180 if size_value(420, "g") else 350 if size_value(825, "g") else 900 if size_value(2600, "g") else 350
        return Decimal(price), "Canned-fruit retail estimate"
    if "pineapple" in key and any(x in key for x in ("slice", "slices")):
        price = 160 if size_value(234, "g") else 250 if size_value(432, "g") else 450 if size_value(820, "g") else 250
        return Decimal(price), "Canned-fruit retail estimate"
    if "baked beans" in key:
        if "heinz" in key:
            price = 180 if size_value(200, "g") else 330 if size_value(415, "g") or size_value(420, "g") else 600 if size_value(800, "g") else 330
        else:
            price = 150 if size_value(200, "g") or size_value(210, "g") else 190 if size_value(415, "g") or size_value(420, "g") else 350 if size_value(800, "g") else 190
        return Decimal(price), "Baked-beans retail estimate"
    if "tomato sauce" in key or "tomato paste" in key or "ketchup" in key:
        price = 120 if size_value(300, "g") else 180 if size_value(400, "g") or size_value(500, "g") else 300 if size_value(1000, "g") else 180
        return Decimal(price), "Sauce retail estimate"
    if "coconut cream" in key:
        price = 60 if size_value(65, "ml") else 150 if size_value(200, "ml") else 250 if size_value(400, "ml") else 150
        return Decimal(price), "Coconut-cream retail estimate"
    if "tuna" in key and size_value(185, "g"):
        return Decimal(220), "Canned-fish retail estimate"
    if "mayonnaise" in key:
        price = 330 if size_value(340, "g") else 380 if size_value(400, "g") else 750 if size_value(1000, "g") else 350
        return Decimal(price), "Mayonnaise retail estimate"
    if "cookie" in key or "biscuit" in key:
        if size_value(200, "g"): price = 100
        elif size_value(400, "g"): price = 180
        elif size_value(800, "g"): price = 350
        else: price = 150
        return Decimal(price), "Biscuit retail estimate"
    if "scone" in key:
        return Decimal(120 if count and count <= 4 else 180 if count and count <= 6 else 300), "Bakery pack retail estimate"
    if "cooking oil" in key or "vegetable oil" in key or "sunflower oil" in key or "canola oil" in key:
        price = 160 if size_value(500, "ml") else 300 if size_value(1000, "ml") else 580 if size_value(2000, "ml") else 850 if size_value(3000, "ml") else 1400 if size_value(5000, "ml") else 300
        return Decimal(price), "Cooking-oil retail estimate; compared with Kenyan supermarket listings"
    if "fabric softener" in key or "fabric conditioner" in key:
        price = 250 if size_value(500, "ml") else 450 if size_value(1000, "ml") else 750 if size_value(2000, "ml") else 450
        return Decimal(price), "Fabric-softener retail estimate"
    if "det tol" in key or "dettol antiseptic" in key or "antiseptic liquid" in key:
        price = 160 if size_value(125, "ml") else 250 if size_value(250, "ml") else 400 if size_value(500, "ml") else 700 if size_value(1000, "ml") else 250
        return Decimal(price), "Antiseptic retail estimate"
    if "dettol multipurpose cleaner" in key:
        price = 200 if size_value(500, "ml") else 300 if size_value(1000, "ml") else 550 if size_value(2000, "ml") else 250
        return Decimal(price), "Household-cleaner retail estimate"
    if "toothpaste" in key or "colgate" in key or "closeup" in key:
        price = 90 if size_value(35, "g") or size_value(50, "ml") else 140 if size_value(70, "g") else 180 if size_value(100, "ml") or size_value(100, "g") else 250 if size_value(140, "g") else 280 if size_value(150, "ml") else 180
        return Decimal(price), "Toothpaste retail estimate"
    if "soap" in key and any(term in key for term in ("bar", "geisha", "menengai", "dove", "lux", "dettol")):
        price = 55 if "geisha" in key else 80 if "menengai" in key else 200 if "dove" in key else 90 if "lux" in key else 150 if "dettol" in key else 120
        return Decimal(price), "Bath-soap retail estimate"
    if "razor" in key:
        price = 100 if count and count <= 5 else 180 if count and count <= 10 else 320 if count else 100
        return Decimal(price), "Razor-pack retail estimate"
    if "pencil" in key:
        price = 60 if count and count <= 6 else 120 if count and count <= 12 else 230 if count and count <= 24 else 100
        return Decimal(price), "Stationery pack retail estimate"
    if "pen" in key:
        price = 60 if count and count <= 3 else 100 if count and count <= 5 else 200 if count and count <= 10 else 850 if count and count >= 50 else 30
        return Decimal(price), "Stationery pack retail estimate"
    if "lollipop" in key:
        price = 75 if count and count <= 5 else 150 if count and count <= 10 else 250 if count and count <= 20 else 25
        return Decimal(price), "Confectionery pack retail estimate"
    if "pringles" in key:
        price = 250 if size_value(70, "g") else 400 if size_value(165, "g") else 350
        return Decimal(price), "Snack retail estimate"
    if "milking jelly" in key:
        price = 150 if size_value(200, "ml") else 280 if size_value(500, "ml") else 180
        return Decimal(price), "Personal-care jelly retail estimate"

    def name_fallback(*terms):
        # Only infer a department from the product name when no category is assigned.
        return not category and any(term in key for term in terms)

    # Specific named items that are present in the uploaded database but lack a
    # category assignment. Keep these ahead of broad keyword rules.
    if "gnomis" in key and "peanut" in key: return Decimal("160"), "Named snack retail estimate"
    if "mill bakers queen cake" in key: return Decimal("150"), "Named bakery retail estimate"
    if "zesta red plum jam" in key: return Decimal("300"), "Named grocery retail estimate"
    if "venus hydrating cocoa" in key: return Decimal("250"), "Named personal-care retail estimate"
    if "hanan newborn water wipes" in key: return Decimal("250"), "Named baby-care retail estimate"

    def size_price(rates, default):
        if amount is None or size_unit not in rates:
            return default
        rate = rates[size_unit]
        return rate * amount

    # Fresh produce is priced from per-kg / per-piece Kenyan supermarket benchmarks.
    if category_is("fresh produce") or name_fallback("apple", "avocado", "banana", "tomato", "onion", "potato", "cabbage", "carrot", "mango", "orange", "broccoli", "cauliflower", "cucumber", "garlic", "ginger", "spinach", "sukuma", "capsicum", "hoho"):
        per_kg = 150
        for terms, rate in [
            (("apple", "pinklady"), 320), (("avocado",), 180), (("banana", "matoke"), 130),
            (("tomato",), 100), (("onion",), 130), (("potato",), 120), (("cabbage",), 110),
            (("carrot",), 120), (("mango",), 150), (("orange", "tangerine"), 220),
            (("broccoli",), 250), (("cauliflower",), 180), (("cucumber",), 120),
            (("garlic",), 500), (("ginger",), 350), (("spinach", "sukuma"), 80),
            (("capsicum", "hoho"), 330), (("lemon",), 180), (("watermelon",), 80),
        ]:
            if any(term in key for term in terms):
                per_kg = rate
                break
        if "piece" in unit or re.search(r"\b(1pc|1 pc|per piece)\b", key):
            per_piece = {"cabbage": 110, "cauliflower": 180, "pineapple": 240, "watermelon": 250}
            for term, value in per_piece.items():
                if term in key:
                    return Decimal(_round5(value)), "Fresh-produce retail estimate"
            return Decimal(_round5(per_kg * 0.5)), "Fresh-produce retail estimate"
        grams = amount if size_unit == "g" else (amount if size_unit == "ml" else None)
        multiplier = (grams / 1000.0) if grams else 1.0
        return Decimal(_round5(max(25, per_kg * multiplier))), "Fresh-produce retail estimate"

    # Meat, poultry and fish: benchmark per kg, scaled for the stated pack weight.
    if category_is("meat, poultry & fish") or name_fallback("beef", "chicken", "pork", "lamb", "goat", "fish fillet", "tilapia", "sausages", "smokies", "bacon", "mince"):
        per_kg = 750
        for terms, rate in [
            (("mince",), 700), (("chicken", "kenchic"), 650), (("beef",), 850),
            (("pork",), 750), (("lamb",), 1100), (("goat",), 950),
            (("fish", "tilapia"), 900), (("sausage", "smokies", "vienna"), 750),
            (("bacon",), 1600),
        ]:
            if any(term in key for term in terms):
                per_kg = rate
                break
        grams = amount if size_unit == "g" else 1000
        return Decimal(_round5(max(70, per_kg * (grams / 1000.0)))), "Butchery retail estimate"

    if category_is("electronics & small appliances") or name_fallback("microwave", "kettle", "toaster", "electric iron", "led bulb", "extension cable", "charging cable", "hand blender"):
        if "microwave" in key:
            price = 14500 if "20l" in key or "20 l" in key else 18500 if "25l" in key or "25 l" in key else 26000
        elif "kettle" in key:
            price = 1800 if "1l" in key else 2500 if "1.7l" in key else 3000
        elif "toaster" in key:
            price = 2200 if "2 slice" in key else 3200 if "4 slice" in key else 4300
        elif "iron" in key:
            price = 2400 if "1000w" in key else 3200 if "1600w" in key else 4300
        elif "bulb" in key:
            price = 100 if "9w" in key else 150
        elif "extension" in key:
            price = 650
        elif "cable" in key:
            price = 450
        else:
            price = 1800
        return Decimal(_round5(price)), "Small-appliance retail estimate"

    if category_is("pet care") or name_fallback("dog chow", "cat chow", "cat food", "dog food", "cat litter", "pet shampoo", "dog biscuits", "dog lead", "pet food bowl", "pedigree"):
        price = 500
        if "litter" in key: price = 650
        elif "lead" in key: price = 450
        elif "bowl" in key: price = 250
        elif "shampoo" in key: price = 350
        elif "500g" in key: price = 450
        elif "1.5kg" in key: price = 1150
        elif "2kg" in key: price = 1450
        elif "3kg" in key: price = 2100
        elif "1kg" in key: price = 800
        elif "800g" in key: price = 650
        elif "400g" in key: price = 400
        elif "200g" in key: price = 250
        return Decimal(_round5(price)), "Pet-care retail estimate"

    if category_is("frozen foods & ice cream") or name_fallback("ice cream", "frozen") :
        if "ice cream" in key:
            price = 450 if "500ml" in key else 800 if "1l" in key else 1450 if "2l" in key else 650
        elif "chips" in key:
            price = 450
        elif "vegetable" in key or "peas" in key:
            price = 220
        elif "fish" in key:
            price = 500
        elif "chicken" in key or "nugget" in key:
            price = 500
        elif "beef" in key:
            price = 450
        else:
            price = 350
        return Decimal(_round5(price)), "Frozen-food retail estimate"

    if category_is("health & wellness") or name_fallback("dettol", "panadol", "cotton buds", "gauze", "dental floss", "thermometer", "plasters", "sanitizer"):
        if "thermometer" in key: price = 550
        elif "panadol" in key: price = 160 if "16" in key else 220
        elif "cotton buds" in key: price = 100 if "100" in key else 180 if "200" in key else 80
        elif "gauze" in key: price = 100 if "5s" in key else 180 if "10s" in key else 300
        elif "dental floss" in key: price = 250 if "25m" in key else 400 if "50m" in key else 650
        elif "sanitizer" in key: price = 100 if "50ml" in key else 250 if "200ml" in key else 450
        elif "dettol" in key: price = 160 if "125ml" in key else 250 if "250ml" in key else 400 if "500ml" in key else 700
        else: price = 150
        return Decimal(_round5(price)), "Health and personal-care retail estimate"

    if category_is("bakery & bread") or name_fallback("bread", "loaf", "buns", "cake", "muffin", "mandazi"):
        if "800g" in key: price = 145
        elif "600g" in key: price = 110
        elif "400g" in key: price = 80
        elif "1.5kg" in key: price = 230
        elif "cake" in key or "muffin" in key: price = 150 if count is None else 35 * count
        elif "buns" in key or "roll" in key: price = 100
        else: price = 100
        return Decimal(_round5(price)), "Bakery retail estimate"

    if category_is("dairy, eggs & chilled") or name_fallback("milk", "yoghurt", "yogurt", "margarine", "butter", "cheese", "eggs"):
        if "milk" in key:
            price = 45 if "200ml" in key else 50 if "250ml" in key else 85 if "500ml" in key else 165 if "1l" in key else 310 if "2l" in key else 150
        elif "yoghurt" in key or "yogurt" in key:
            price = 75 if "150ml" in key else 110 if "250ml" in key else 190 if "450ml" in key else 210 if "500ml" in key else 350
        elif "egg" in key:
            price = 120 if "6" in key else 300 if "15" in key else 600 if "30" in key else 250
        elif "butter" in key:
            price = 300 if "250g" in key else 550 if "500g" in key else 1050
        elif "cheese" in key:
            price = 300 if (amount or 0) <= 200 else 550
        else:
            price = 160 if "250g" in key else 270 if "500g" in key else 500 if "1kg" in key else 270
        return Decimal(_round5(price)), "Dairy retail estimate"

    if category_is("rice, flour, pasta & grains", "food cupboard") or name_fallback("maize meal", "unga", "flour", "rice", "pasta", "spaghetti", "macaroni", "beans", "ndengu", "lentil", "green gram", "salt", "jam", "mayonnaise", "ketchup", "noodle"):
        if "maize meal" in key or "unga" in key:
            price = 80 if "1kg" in key else 150 if "2kg" in key else 360 if "5kg" in key else 120
        elif "flour" in key:
            price = 95 if "1kg" in key else 185 if "2kg" in key else 450 if "5kg" in key else 120
        elif "rice" in key:
            price = 145 if "1kg" in key else 285 if "2kg" in key else 700 if "5kg" in key else 160
        elif "pasta" in key or "spaghetti" in key or "macaroni" in key:
            price = 100 if "400g" in key else 130 if "500g" in key else 250
        elif "beans" in key or "ndengu" in key or "lentil" in key or "green gram" in key:
            price = 220 if "1kg" in key else 120 if "500g" in key else 400
        elif "salt" in key:
            price = 100
        elif "jam" in key or "mayonnaise" in key or "ketchup" in key:
            price = 280 if "340g" in key or "400g" in key else 350
        elif "noodle" in key:
            price = 100
        else:
            price = 180
        return Decimal(_round5(price)), "Food-cupboard retail estimate"

    if category_is("sugar, tea & coffee") or name_fallback("sugar", "tea bag", "tea bags", "coffee", "hot chocolate", "cocoa"):
        if "sugar" in key: price = 150 if "1kg" in key else 290 if "2kg" in key else 80
        elif "tea" in key:
            price = 120 if "25s" in key else 220 if "50s" in key else 420 if "100s" in key else 250
        elif "coffee" in key: price = 250 if "100g" in key else 450 if "200g" in key else 1000 if "500g" in key else 450
        else: price = 250 if "200g" in key else 450 if "400g" in key else 800
        return Decimal(_round5(price)), "Tea, coffee and sugar retail estimate"

    if category_is("breakfast & cereals") or name_fallback("corn flakes", "weetabix", "porridge", "oats", "cereal", "muesli"):
        if "weetabix" in key: price = 550 if "500g" in key else 850
        elif "250g" in key: price = 250
        elif "500g" in key: price = 450
        elif "1kg" in key: price = 850
        elif "oats" in key: price = 300 if "500g" in key else 550
        else: price = 350
        return Decimal(_round5(price)), "Breakfast-food retail estimate"

    if category_is("cooking oils, sauces & spices") or name_fallback("cooking oil", "vegetable oil", "sunflower oil", "canola oil"):
        if "1l" in key: price = 320
        elif "2l" in key: price = 640
        elif "3l" in key: price = 950
        elif "5l" in key: price = 1500
        else: price = 250
        return Decimal(_round5(price)), "Cooking-oil retail estimate"

    if category_is("drinks & water") or name_fallback("soft drink", "water", "juice", "soda", "cola", "fanta", "sprite", "7 up", "pepsi", "energy drink"):
        if "water" in key or "aquafina" in key or "aquamist" in key:
            price = 35 if "500ml" in key else 50 if "1l" in key else 75 if "1.5l" in key else 200 if "5l" in key else 60
        elif "juice" in key or "afia" in key or "nectar" in key:
            price = 85 if "500ml" in key else 150 if "1l" in key else 220 if "2l" in key else 120
        else:
            price = 50 if "300ml" in key else 75 if "500ml" in key else 135 if "1.25l" in key else 185 if "2l" in key else 100
        return Decimal(_round5(price)), "Beverage retail estimate"

    if category_is("snacks, biscuits & confectionery") or name_fallback("biscuit", "crisps", "chips", "chocolate", "peanuts", "popcorn", "sweets", "lollipop", "pringles"):
        if "chocolate" in key or "cadbury" in key: price = 90 if "40g" in key or "45g" in key else 250 if "80g" in key else 320
        elif "pringles" in key: price = 350
        elif "peanut" in key or "popcorn" in key: price = 160 if "200g" in key else 250 if "400g" in key else 350
        elif "crisps" in key or "chips" in key: price = 120 if "100g" in key else 70
        else: price = 100 if "200g" in key else 150
        return Decimal(_round5(price)), "Snack retail estimate"

    if category_is("beauty & personal care") or name_fallback("toothpaste", "colgate", "closeup", "deodorant", "axe", "shampoo", "conditioner", "pads", "always", "body lotion", "vaseline", "soap", "body wash"):
        if "toothpaste" in key or "colgate" in key or "closeup" in key:
            price = 90 if "35g" in key or "50ml" in key else 160 if "70g" in key or "100ml" in key else 290
        elif "pads" in key or "always" in key: price = 150 if "8s" in key else 180 if "10s" in key else 300 if "16s" in key else 520
        elif "axe" in key or "deodorant" in key: price = 300 if "100ml" in key else 400 if "150ml" in key else 550
        elif "shampoo" in key or "conditioner" in key: price = 350 if "200ml" in key else 500 if "400ml" in key else 750
        elif "soap" in key: price = 120 if "bar" in key else 250
        else: price = 350
        return Decimal(_round5(price)), "Beauty retail estimate"

    if category_is("laundry & home care") or name_fallback("detergent", "washing powder", "ariel", "omo", "softener", "bleach", "dishwashing", "fabric conditioner"):
        if "detergent" in key or "washing powder" in key or "ariel" in key or "omo" in key:
            price = 220 if "500g" in key else 450 if "1kg" in key else 850 if "2kg" in key else 1250 if "3kg" in key else 600
        elif "softener" in key or "conditioner" in key: price = 220 if "500ml" in key else 420 if "1l" in key else 780
        elif "bleach" in key or "domestos" in key: price = 200 if "1l" in key else 120
        elif "dishwashing" in key: price = 220 if "750ml" in key else 150
        else: price = 250
        return Decimal(_round5(price)), "Laundry retail estimate"

    if category_is("household & kitchen") or name_fallback("bucket", "broom", "foil", "cling film", "sponge", "jiko", "garbage bag", "storage container", "frying pan", "kitchen knife"):
        if "bucket" in key: price = 450 if "10l" in key else 650 if "15l" in key else 850
        elif "broom" in key: price = 250
        elif "foil" in key or "cling film" in key: price = 150
        elif "sponge" in key: price = 120
        elif "jiko" in key: price = 1000
        elif "garbage bag" in key: price = 180
        elif "container" in key: price = 450 if "3pc" in key else 700 if "5pc" in key else 1200
        elif "frying pan" in key: price = 1500
        elif "knife" in key: price = 500
        else: price = 250
        return Decimal(_round5(price)), "Household retail estimate"

    if category_is("stationery & general merchandise") or name_fallback("exercise book", "printing paper", "ball pen", "pencils", "marker"):
        if "exercise book" in key: price = 50 if "96" in key else 100 if "200" in key else 150
        elif "printing paper" in key: price = 800
        elif "pen" in key: price = 200 if "10 pack" in key else 100 if "5 pack" in key else 30
        elif "pencil" in key: price = 150 if "12 pack" in key else 80
        elif "marker" in key: price = 70
        else: price = 100
        return Decimal(_round5(price)), "Stationery retail estimate"

    if category_is("baby & kids") or name_fallback("diaper", "nappy", "baby wipes", "newborn", "baby formula"):
        if "wipes" in key: price = 180 if "80" in key else 250
        elif "formula" in key: price = 1400
        elif "diaper" in key or "nappy" in key: price = 650 if count and count < 30 else 1200
        else: price = 250
        return Decimal(_round5(price)), "Baby-care retail estimate"

    # Broad category fallback, deliberately within the project's established KES bands.
    bands = {
        "food cupboard": (60, 1500), "beauty & personal care": (50, 2500),
        "laundry & home care": (40, 2500), "household & kitchen": (30, 4500),
        "drinks & water": (30, 1500), "snacks, biscuits & confectionery": (30, 850),
        "rice, flour, pasta & grains": (100, 1500), "cooking oils, sauces & spices": (60, 2200),
        "dairy, eggs & chilled": (45, 650), "bakery & bread": (55, 260),
        "stationery & general merchandise": (30, 3000), "baby & kids": (80, 3500),
        "sugar, tea & coffee": (120, 1300), "breakfast & cereals": (180, 1200),
        "fresh produce": (30, 900), "meat, poultry & fish": (120, 2500),
        "frozen foods & ice cream": (120, 2500), "electronics & small appliances": (80, 12000),
        "pet care": (100, 3000), "health & wellness": (50, 1800),
    }
    low, high = bands.get(str(category_name or "").strip().lower(), (50, 1500))
    return Decimal(_round5(low + (high - low) * 0.28)), "Category-level starter retail estimate"
