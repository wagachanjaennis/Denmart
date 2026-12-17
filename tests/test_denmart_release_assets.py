import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_price_map_is_complete_unique_and_version_supported():
    payload = json.loads((ROOT / "data/denmart_recovered_prices_20261216.json").read_text())
    assert payload["version"] == "2026-12-16-denmart-market-reference-v3"
    records = payload["records"]
    assert len(records) == 1298
    assert len({row["barcode"] for row in records}) == 1298
    assert all(float(row["selling_price"]) > 0 for row in records)


def test_recovered_photo_manifest_has_46_local_images():
    payload = json.loads((ROOT / "data/recovered_product_photo_manifest.json").read_text())
    assert len(payload["photos"]) == 46
    for item in payload["photos"]:
        path = ROOT / "static/catalogue/recovered-db-cache" / Path(item["file"]).name
        assert path.is_file() and path.stat().st_size > 1000


def test_new_campaign_definitions_reference_recovered_photos():
    source = (ROOT / "services/denmart_new_ad_campaigns.py").read_text()
    manifest = json.loads((ROOT / "data/recovered_product_photo_manifest.json").read_text())
    barcodes = {item["barcode"] for item in manifest["photos"]}
    for barcode in [
        "290266796387", "290286793752", "290113426517", "290660261960", "290358234061",
        "290348480799", "290684257381", "290344328940", "290264317053", "290458997071",
        "290948052720", "290339610443", "290859359348", "290411564463", "290195945435",
        "290749829796", "290231534777", "290640937066", "290626263494", "290582158580",
    ]:
        assert barcode in barcodes and barcode in source


def test_startup_hotfix_constant_is_defined():
    source = (ROOT / "services/product_images.py").read_text()
    assert "IMAGE_REMOVED_SENTINEL =" in source


def test_original_203_image_assets_are_preserved():
    inventory = json.loads((ROOT / "data/original_image_asset_inventory_20261217.json").read_text())
    assert inventory["original_asset_count"] == 203
    assert len(inventory["assets"]) == 203
    for asset in inventory["assets"]:
        path = ROOT / asset["path"]
        assert path.is_file()
        assert path.stat().st_size == asset["bytes"]


def test_github_vault_manifest_has_no_missing_real_image_assets():
    manifest = json.loads((ROOT / "seed/catalogue_image_manifest.json").read_text())
    assert len(manifest["images"]) == 144
    for item in manifest["images"].values():
        image_url = item["image_url"]
        assert image_url.startswith("/static/catalogue/github-vault/")
        image_path = ROOT / "static" / image_url.removeprefix("/static/")
        assert image_path.is_file() and image_path.stat().st_size > 1000


def test_all_new_arrival_photos_have_names_and_are_bundled():
    source = (ROOT / "services/new_arrivals.py").read_text()
    assert "ARRIVAL_DEFAULT_NAMES = {" in source
    photos = list((ROOT / "static/catalogue/new-arrivals").glob("IMG-*.webp"))
    assert len(photos) == 53
    for photo in photos:
        assert photo.is_file() and photo.stat().st_size > 1000
        assert f"'{photo.name}':" in source


def test_storefront_uses_initials_instead_of_photo_placeholders():
    for relative in [
        "templates/shop/_card.html", "templates/shop/product.html",
        "static/js/shop-infinite.js", "static/js/app.js",
    ]:
        content = (ROOT / relative).read_text()
        assert "Photo being added" not in content
        assert "product-image-initial" in content


def test_stock_floor_and_github_import_run_after_catalogue_seed():
    bootstrap = (ROOT / "bootstrap.py").read_text()
    feeder = (ROOT / "catalogue_feeder.py").read_text()
    assert "denmart_catalogue_stock_floor_20261217_v5" in bootstrap
    assert "seed_catalogue_if_empty" in bootstrap
    assert "ensure_market_prices_after_github_seed" in bootstrap
    assert "currently supports SQLite" not in feeder
