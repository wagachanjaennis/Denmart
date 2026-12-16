from types import SimpleNamespace
import sys
import types

# The matching rules are pure. Stub Flask-bound model imports so this small test file
# can run in a minimal check environment as well as in the full application's venv.
if "extensions" not in sys.modules:
    extensions_stub = types.ModuleType("extensions")
    extensions_stub.db = object()
    sys.modules["extensions"] = extensions_stub
if "models" not in sys.modules:
    models_stub = types.ModuleType("models")
    for class_name in ("Business", "Product", "ProductImage", "SystemSetting"):
        setattr(models_stub, class_name, type(class_name, (), {}))
    sys.modules["models"] = models_stub

from services.catalogue_photo_recovery import _candidate_match, _measure, _canonical_measure, _safe_off_image_url


def product(name="Superloaf White Bread 400g", brand="Superloaf", pack_size="loaf"):
    return SimpleNamespace(name=name, brand=brand, pack_size=pack_size, description="", barcode="290123456789")


def test_match_requires_same_brand_and_pack_size():
    candidate = {
        "product_name": "Superloaf White Bread 400 g",
        "brands": "Superloaf",
        "quantity": "400 g",
        "code": "9555555555555",
        "image_front_url": "https://images.openfoodfacts.org/example.jpg",
    }
    assert _candidate_match(product(), candidate)

    wrong_size = dict(candidate, product_name="Superloaf White Bread 600 g", quantity="600 g")
    assert not _candidate_match(product(), wrong_size)

    wrong_brand = dict(candidate, product_name="Broadways White Bread 400 g", brands="Broadways")
    assert not _candidate_match(product(), wrong_brand)


def test_measure_normalizes_product_pack_size():
    assert _measure("Bottle 1.25 L") == "1.25l"
    assert _measure("400 g packet") == "400g"
    assert _canonical_measure("1kg") == _canonical_measure("1000 g")
    assert _canonical_measure("1.25 L") == _canonical_measure("1250ml")


def test_external_image_hosts_are_allowlisted():
    assert _safe_off_image_url("https://images.openfoodfacts.org/products/1/front.jpg")
    assert not _safe_off_image_url("http://images.openfoodfacts.org/products/1/front.jpg")
    assert not _safe_off_image_url("https://images.openfoodfacts.org.attacker.example/front.jpg")
    assert not _safe_off_image_url("https://example.com/photo.jpg")
