from types import SimpleNamespace

from services import product_images


def _product(product_id, image_url=""):
    return SimpleNamespace(
        id=product_id,
        name="Brookside Fresh Milk 1L",
        barcode="290434988735",
        image_url=image_url,
        _denmart_durable_image_urls=[],
        _denmart_saved_image_url="",
        _denmart_gallery_image_urls=[],
        _denmart_online_feeder_active=False,
        _denmart_online_image_url="",
    )


def test_pending_flat_catalogue_asset_is_not_exposed_as_product_photo(monkeypatch):
    product_id = "1e6be269-6e6a-414d-acf6-bd7ca904b289"
    fake_path = f"/static/catalogue/products/{product_id}.webp"
    monkeypatch.setattr(product_images, "_local_static_image", lambda _value: True)
    monkeypatch.setattr(product_images, "_read_static_photo_manifest", lambda: {
        product_id: {"type": "pending_real_photo", "url": fake_path, "file": ""}
    })
    monkeypatch.setattr(product_images, "_read_photo_manifest", lambda: {
        product_id: {"type": "pending_real_photo", "url": fake_path, "file": ""}
    })
    monkeypatch.setattr(product_images, "_unambiguous_manifest_sources", lambda: {})

    assert fake_path not in product_images.product_image_sources(_product(product_id, fake_path))


def test_pending_barcode_asset_is_not_exposed_as_product_photo(monkeypatch):
    product_id = "1e6be269-6e6a-414d-acf6-bd7ca904b289"
    fake_path = "/static/catalogue/by-barcode/290434988735.webp"
    monkeypatch.setattr(product_images, "_local_static_image", lambda _value: True)
    monkeypatch.setattr(product_images, "_read_static_photo_manifest", lambda: {
        product_id: {"type": "pending_real_photo", "url": fake_path, "file": ""}
    })
    monkeypatch.setattr(product_images, "_read_photo_manifest", lambda: {
        product_id: {"type": "pending_real_photo", "url": fake_path, "file": ""}
    })
    monkeypatch.setattr(product_images, "_unambiguous_manifest_sources", lambda: {})

    assert fake_path not in product_images.product_image_sources(_product(product_id, fake_path))


def test_verified_manifest_photo_path_is_allowed(monkeypatch):
    product_id = "verified-product-123"
    photo_path = "/static/catalogue/by-barcode/290123456789.webp"
    monkeypatch.setattr(product_images, "_local_static_image", lambda _value: True)
    monkeypatch.setattr(product_images, "_read_static_photo_manifest", lambda: {
        product_id: {"type": "photo", "url": photo_path, "file": "by-barcode/290123456789.webp"}
    })
    monkeypatch.setattr(product_images, "_read_photo_manifest", lambda: {})
    product = _product(product_id)
    product.barcode = "290123456789"
    assert product_images._verified_local_catalogue_photo(product, photo_path)


def test_owner_uploaded_data_photo_remains_supported(monkeypatch):
    monkeypatch.setattr(product_images, "_read_static_photo_manifest", lambda: {})
    monkeypatch.setattr(product_images, "_read_photo_manifest", lambda: {})
    monkeypatch.setattr(product_images, "_unambiguous_manifest_sources", lambda: {})
    upload = "data:image/webp;base64,AAAA"
    assert upload in product_images.product_image_sources(_product("owner-upload-1", upload))


def test_manifest_pending_entries_do_not_claim_image_assets():
    products = product_images._read_static_photo_manifest()
    assert len(products) == 1298
    assert all(item.get("type") == "pending_real_photo" for item in products.values())
    assert all(not item.get("url") and not item.get("file") for item in products.values())
