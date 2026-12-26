from types import SimpleNamespace
import services.product_images as images

def test_barcode_photo_requires_the_product_own_barcode(monkeypatch):
    monkeypatch.setattr(images, "_local_static_image", lambda path: path == "/static/catalogue/products/by-barcode/1234567890123.webp")
    product = SimpleNamespace(id="different-id", barcode="1234567890123")
    assert images._verified_local_catalogue_photo(product, "/static/catalogue/products/by-barcode/1234567890123.webp")
    assert not images._verified_local_catalogue_photo(product, "/static/catalogue/products/by-barcode/9999999999999.webp")
    assert not images._verified_local_catalogue_photo(product, "/static/catalogue/products/by-barcode/../1234567890123.webp")
