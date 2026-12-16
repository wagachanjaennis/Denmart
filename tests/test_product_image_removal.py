from types import SimpleNamespace

from services import product_images


def test_explicitly_removed_photo_suppresses_all_automatic_fallbacks(monkeypatch):
    product_id = "product-with-explicitly-removed-photo"
    product = SimpleNamespace(
        id=product_id,
        name="Coca-Cola 2L",
        barcode="5449000000996",
        image_url=product_images.IMAGE_REMOVED_SENTINEL,
        _denmart_durable_image_urls=["data:image/webp;base64,AAAA"],
        _denmart_saved_image_url="https://example.com/old-photo.jpg",
        _denmart_gallery_image_urls=["https://example.com/old-gallery.jpg"],
        _denmart_online_feeder_active=True,
        _denmart_online_image_url="https://example.com/feeder-photo.jpg",
    )

    # The sentinel must override every ordinary source, including a curated
    # exact-name URL and a previously saved gallery/feeder candidate.
    monkeypatch.setattr(
        product_images,
        "real_product_image_url",
        lambda _name: "https://example.com/curated-fallback.jpg",
    )
    assert product_images.product_image_sources(product) == []
    assert product_images.product_image_source(product) == ""
    assert product_images.has_public_product_image(product) is False
