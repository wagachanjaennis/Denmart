#!/usr/bin/env python3
"""Static contract checks for Denmart's current cart -> PayOrder -> approval flow.

Run from the repository root with: python scripts/check_pay_flow.py
The check does not need Flask or a live database.
"""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "app.py", "routes/shop.py", "routes/pay.py", "services/payment_engine.py",
    "templates/shop/cart.html", "templates/pay/approval.html", "templates/pay/checkout.html",
)
for rel in FILES:
    path = ROOT / rel
    assert path.is_file(), f"missing required flow file: {rel}"
    if rel.endswith(".py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=rel)

pay = (ROOT / "routes/pay.py").read_text(encoding="utf-8")
assert '@bp.post("/pay/start")' in pay
assert '@bp.get("/pay/approval/<token>")' in pay
assert '@bp.get("/pay/api/<token>")' in pay
assert 'url_for("pay.approval", token=order.public_token)' in pay
assert 'create_payment_order(' in pay
assert 'delivery_location=delivery_location' in pay
assert 'delivery_latitude=delivery_latitude or None' in pay
assert 'delivery_longitude=delivery_longitude or None' in pay
assert 'delivery_distance_km=quote["distance_km"] if distance_raw else None' in pay
assert '@bp.get("/checkout")' in pay and '@bp.get("/pay/checkout")' in pay

cart = (ROOT / "templates/shop/cart.html").read_text(encoding="utf-8")
assert 'action="/pay/start"' in cart
assert 'name="cart_json"' in cart
assert 'name="customer_name"' in cart
assert 'name="customer_phone"' in cart
assert 'name="delivery_location"' in cart
assert 'function preparePayForm(event)' in cart
assert "localStorage.getItem('denmart-cart-v14')" in cart
assert 'Submit order & continue to payment' in cart
assert 'GPS is optional' in cart
assert 'return true;' in cart
# The GPS permission button is not a submit control; the separate submit action is explicit.
assert 'id="estimateDistanceButton"' in cart and 'type="button"' in cart
assert 'type="submit"' in cart and 'pay-continue-button' in cart
assert "fetch('/api/orders')" not in (ROOT / "templates/pay/checkout.html").read_text(encoding="utf-8")

# Verify the cart page's data handoff matches the site's real add-to-cart format.
app_js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
base = (ROOT / "templates/base.html").read_text(encoding="utf-8")
assert "const KEY='denmart-cart-v14'" in app_js
assert "window.addToCart=function(id,name,price)" in app_js
assert "c.push({id,name,price:unitPrice,qty:1})" in app_js
assert "filename='js/app.js'" in base
assert "document.getElementById('cartJson').value=JSON.stringify(cart)" in cart

# The separate arrivals shelf follows the same sellable-state checks as normal cards.
home = (ROOT / "templates/shop/home.html").read_text(encoding="utf-8")
assert "arrival_can_buy" in home and "arrival_has_stock" in home and "arrival_has_price" in home
assert "addToCart(this.dataset.productId,this.dataset.productName,Number(this.dataset.productPrice))" in home
assert "Currently unavailable" in home and "Price being confirmed" in home

# All bundled arrivals should have a real asset and a department mapping.
import re
arrivals_source = (ROOT / "services/new_arrivals.py").read_text(encoding="utf-8")
category_block = re.search(r"ARRIVAL_DEFAULT_CATEGORIES\s*=\s*\{(.*?)\n\}", arrivals_source, re.S)
assert category_block, "New-arrival category map is missing"
category_map = dict(re.findall(r"'([^']+\.webp)'\s*:\s*'([^']+)'", category_block.group(1)))
arrival_files = {path.name for path in (ROOT / "static/catalogue/new-arrivals").glob("IMG-*.webp")}
assert len(arrival_files) == 53, f"Expected 53 bundled arrival photos, found {len(arrival_files)}"
assert set(category_map) == arrival_files, "Every bundled arrival must have exactly one category mapping"
assert len(set(category_map.values())) >= 5, "Arrival categories should be integrated into normal departments"

admin_source = (ROOT / "routes/admin.py").read_text(encoding="utf-8")
register_block = re.search(
    r"def register_all_new_arrivals\(\):(.*?)(?=\n@bp\.(?:get|post)|\n\ndef )",
    admin_source, re.S,
)
assert register_block, "Bulk New Arrivals registration route is missing"
register_text = register_block.group(1)
assert "_arrival_search_terms" in register_text and "_attach_arrival_photo" in register_text
assert "selling_price=Decimal(\"0\")" in register_text
assert "stock_quantity=Decimal(\"0\")" in register_text
assert "store_product.selling_price =" not in register_text
assert "store_product.stock_quantity =" not in register_text
assert "InventoryTransaction" not in register_text and "PriceHistory" not in register_text

# Verify all core data artifacts are present and have the expected scope.
import csv
with (ROOT / "data/denmart_image_priority_queue_20261226.csv").open(encoding="utf-8-sig", newline="") as handle:
    image_targets = list(csv.DictReader(handle))
with (ROOT / "data/denmart_first_200_image_targets_20261226.csv").open(encoding="utf-8-sig", newline="") as handle:
    first_batch = list(csv.DictReader(handle))
with (ROOT / "data/denmart_category_review_20261226.csv").open(encoding="utf-8-sig", newline="") as handle:
    category_rows = list(csv.DictReader(handle))
assert len(image_targets) == 3479, f"Expected 3,479 deduplicated photo targets, found {len(image_targets)}"
assert len(first_batch) == 200, f"Expected 200 first-batch targets, found {len(first_batch)}"
assert len(category_rows) == 3517, f"Expected category review for all 3,517 source rows, found {len(category_rows)}"
assert all(row["image_priority_tier"] == "1" for row in first_batch), "The first photo batch must stay in the everyday-essentials tier"
assert all(len(re.sub(r"\D", "", row["barcode"])) >= 8 for row in first_batch), "The first batch must use barcode-addressable items"
for forbidden in ("selling_price", "cost_price", "stock_quantity", "reserved_quantity", "PriceHistory", "InventoryTransaction"):
    assert all(forbidden not in row for row in image_targets), f"Photo queue must not include trading field: {forbidden}"
photo_importer = (ROOT / "scripts/fetch_200_catalogue_photos.py").read_text(encoding="utf-8")
assert "item.image_url = public_url" in photo_importer
assert "item.selling_price =" not in photo_importer and "item.stock_quantity =" not in photo_importer
assert "CC BY-SA" in photo_importer

shop_source = (ROOT / "routes/shop.py").read_text(encoding="utf-8")
assert 'ProductImage.source_type.in_(["denmart-offline-cache", "openfoodfacts"])' in shop_source
credits_page = (ROOT / "templates/shop/photo_credits.html").read_text(encoding="utf-8")
assert "Creative Commons Attribution-ShareAlike" in credits_page

approval = (ROOT / "templates/pay/approval.html").read_text(encoding="utf-8")
assert "fetch('/pay/api/'" in approval
assert "setInterval(poll,2500)" in approval
assert "Waiting for payment" in approval

engine = (ROOT / "services/payment_engine.py").read_text(encoding="utf-8")
assert 'payment_status="PENDING"' in engine or "payment_status=\'PENDING\'" in engine
assert 'fulfillment_status="AWAITING_PAYMENT"' in engine or "fulfillment_status=\'AWAITING_PAYMENT\'" in engine

print("DENMART CART -> PAYMENT START -> APPROVAL POLLING CONTRACT: PASS")
