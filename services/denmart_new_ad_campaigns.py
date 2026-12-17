"""Seed fresh, photo-led Denmart campaigns once into shared SystemSetting storage.

This intentionally replaces the old campaign set on first run of this version.
It uses real recovered product photos and current branch selling prices. It does
not create synthetic product artwork or alter product, stock, order or payment rows.
"""
from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime, timezone

from extensions import db
from models import Business, Store, Product, StoreProduct, SystemSetting

MARKER = "denmart_new_photo_led_ads_20261217_v1"
CAMPAIGNS_KEY = "advert_campaigns"
PUBLISHED_KEY = "advert_published_campaign"
SCHEDULED_KEY = "advert_scheduled_campaigns"
PHOTO_MANIFEST = Path(__file__).resolve().parents[1] / "data" / "recovered_product_photo_manifest.json"

# Four distinct, newly authored campaigns. Each slide is anchored to a recovered
# product photograph. The product barcode is the lookup key; no filename guessing.
GROUPS = [
    ("Denmart Pantry Favourites", "PANTRY PICKS", [
        "290266796387", "290286793752", "290113426517", "290660261960", "290358234061"
    ]),
    ("Denmart Fresh & Chilled", "FRESH EVERYDAY", [
        "290348480799", "290684257381", "290344328940", "290264317053", "290458997071"
    ]),
    ("Denmart Home & Personal Care", "CARE FOR EVERYDAY", [
        "290948052720", "290339610443", "290859359348", "290411564463", "290195945435"
    ]),
    ("Denmart Drinks & Treats", "LITTLE EVERYDAY JOYS", [
        "290749829796", "290231534777", "290640937066", "290626263494", "290582158580"
    ]),
]


def _put(business_id: str, key: str, value: str) -> None:
    row = SystemSetting.query.filter_by(business_id=business_id, key=key).first()
    if row is None:
        db.session.add(SystemSetting(business_id=business_id, key=key, value=value))
    else:
        row.value = value


def _money(business_id: str, product_id: str) -> str:
    stores = Store.query.filter_by(business_id=business_id, is_active=True).all()
    if not stores:
        return ""
    store = next((s for s in stores if str(s.code or "").upper() in {"MAIN", "TOLL"}), stores[0])
    row = StoreProduct.query.filter_by(store_id=store.id, product_id=product_id).first()
    try:
        amount = float(row.selling_price) if row and row.selling_price is not None else 0
    except (TypeError, ValueError):
        amount = 0
    return f"KES {amount:,.0f}" if amount > 0 else ""


def seed_new_denmart_ad_campaigns() -> dict:
    businesses = Business.query.order_by(Business.created_at.asc()).all()
    if not businesses:
        return {"seeded": False, "reason": "No Denmart business record."}
    try:
        manifest = json.loads(PHOTO_MANIFEST.read_text(encoding="utf-8"))
        photos = {str(x.get("barcode")): x for x in manifest.get("photos", []) if isinstance(x, dict)}
    except Exception:
        return {"seeded": False, "reason": "Recovered product-photo manifest is unavailable."}

    # This release explicitly replaces the previous campaigns with new creative.
    # A marker prevents the first-boot action from overwriting subsequent admin edits.
    seeded = 0
    campaign_themes = ["emerald", "ocean", "midnight", "plum"]
    for business in businesses:
        if SystemSetting.query.filter_by(business_id=business.id, key=MARKER).first():
            continue
        all_campaigns = []
        combined_slides = []
        for group_index, (campaign_name, kicker, barcodes) in enumerate(GROUPS):
            slides = []
            for barcode in barcodes:
                item = photos.get(barcode)
                if not item:
                    continue
                filename = Path(str(item.get("file") or "")).name
                if not filename:
                    continue
                product = Product.query.filter_by(barcode=barcode, status="ACTIVE").first()
                if not product:
                    continue
                expected = " ".join(str(item.get("name") or "").casefold().split())
                actual = " ".join(str(product.name or "").casefold().split())
                if not expected or expected != actual:
                    continue
                image_url = f"/static/catalogue/recovered-db-cache/{filename}"
                image_path = Path(__file__).resolve().parents[1] / "static" / "catalogue" / "recovered-db-cache" / filename
                if not image_path.is_file():
                    continue
                price = _money(str(business.id), str(product.id))
                body = product.name + (f"  •  {price}" if price else "")
                slide = {
                    "headline": kicker,
                    "body": body,
                    "cta": "SHOP ONLINE  •  DENMART.CO.KE",
                    "image_url": image_url,
                    "image_urls": [image_url],
                    "product_id": str(product.id),
                    "product_name": product.name,
                    "show_qr": False,
                    "duration": 6,
                }
                slides.append(slide)
            if slides:
                campaign = {
                    "id": f"denmart-dec17-{group_index+1}",
                    "name": campaign_name,
                    "theme": campaign_themes[group_index % len(campaign_themes)],
                    "ticker": "DENMART SUPERMARKET  •  DENMART.CO.KE",
                    "website": "denmart.co.ke",
                    "show_qr": False,
                    "duration": 6,
                    "schedule_enabled": False,
                    "schedule_days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                    "priority": 10 - group_index,
                    "darken_screen": False,
                    "overlay_opacity": 0.35,
                    "flow_text_enabled": False,
                    "flow_text": "",
                    "slides": slides,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                all_campaigns.append(campaign)
                combined_slides.extend(slides)
        if not combined_slides:
            continue
        published = {
            "id": "denmart-dec17-live-photo-led",
            "name": "Denmart | The Everyday Edit",
            "theme": "sunrise",
            "ticker": "DENMART SUPERMARKET  •  EVERYDAY ESSENTIALS  •  SHOP ONLINE",
            "website": "denmart.co.ke",
            "show_qr": False,
            "duration": 6,
            "schedule_enabled": False,
            "schedule_days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
            "priority": 20,
            "darken_screen": False,
            "overlay_opacity": 0.35,
            "flow_text_enabled": False,
            "flow_text": "",
            "slides": combined_slides,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _put(str(business.id), CAMPAIGNS_KEY, json.dumps(all_campaigns, ensure_ascii=False, separators=(",", ":")))
        _put(str(business.id), PUBLISHED_KEY, json.dumps(published, ensure_ascii=False, separators=(",", ":")))
        _put(str(business.id), SCHEDULED_KEY, "[]")
        _put(str(business.id), "advert_cache_enabled", "true")
        _put(str(business.id), "advert_cache_policy", "network-first; retain-last-successful-for-offline")
        _put(str(business.id), "advert_offline_cache_enabled", "true")
        _put(str(business.id), MARKER, json.dumps({"campaigns": len(all_campaigns), "slides": len(combined_slides), "seeded_at": datetime.now(timezone.utc).isoformat()}))
        seeded += 1
    if seeded:
        db.session.commit()
    else:
        db.session.rollback()
    return {"seeded": bool(seeded), "businesses": seeded, "campaigns": len(all_campaigns) if seeded else 0,
            "slides": len(combined_slides) if seeded else 0}
