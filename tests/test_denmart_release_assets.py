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
    paths = [
        ROOT / "catalogue/products",
        ROOT / "static/catalogue/products",
        ROOT / "static/catalogue/new-arrivals",
        ROOT / "static/advertising/uploads",
    ]
    total = sum(len(list(path.glob("*.webp"))) for path in paths) + 1
    assert total == 203
    assert (ROOT / "catalogue/PLACEHOLDER.webp").is_file()
