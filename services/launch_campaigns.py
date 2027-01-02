"""Publish distinct advertising campaigns from the dedicated advertising creative set."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from extensions import db
from models import Business, SystemSetting, now

ROOT = Path(__file__).resolve().parents[1]
IMAGE_DIR = ROOT / "static" / "advertising" / "product-ads"
IMAGE_URL_PREFIX = "/static/advertising/product-ads/"
MARKER = "barcode_catalogue_ad_creatives_v1"

# Dedicated commercial creatives live outside the public barcode catalogue.
# These are dedicated retail creatives for the independent advert-player screens.
PHOTO_NAMES = {
    "cadbury-dairy-milk-180g.webp": "Cadbury Dairy Milk Chocolate",
    "cake-hero.webp": "Freshly Baked Cake",
    "coca-cola-2l.webp": "Coca-Cola 2L",
    "daawat-basmati-rice-1kg.webp": "Daawat Basmati Rice 1kg",
    "fanta-orange-300ml.webp": "Fanta Orange 300ml",
    "golden-fry-cooking-oil-5l.webp": "Golden Fry Cooking Oil 5L",
    "nescafe-gold-100g.webp": "Nescafe Gold Coffee 100g",

}


def _businesses():
    from models import Business
    rows = [b for b in Business.query.all()
            if "denmart" in str(b.name or "").casefold()
            or "denmart" in str(b.legal_name or "").casefold()]
    if rows:
        return rows
    all_rows = Business.query.all()
    return all_rows if len(all_rows) == 1 else []


def _photo_pool():
    items = []
    for filename, name in PHOTO_NAMES.items():
        if (IMAGE_DIR / filename).is_file():
            items.append({"name": name, "url": IMAGE_URL_PREFIX + filename,
                          "keywords": name.casefold()})
    return items


def _select(pool, terms, count, used):
    matched = [p for p in pool if any(term in p["keywords"] for term in terms)]
    chosen = []
    for item in matched + pool:
        if item["url"] in used:
            continue
        used.add(item["url"])
        chosen.append(item)
        if len(chosen) == count:
            break
    return chosen


def _text(x, y, w, h, value, size, *, effect="fade", delay=0, align="left", weight=800):
    return {"type": "text", "x": x, "y": y, "w": w, "h": h,
            "text": value, "font_size": size, "weight": weight,
            "color": "#FFFFFF", "align": align, "effect": effect,
            "delay": delay, "motion_duration": 1.25}


def _image(photo, x, y, w, h, effect="immersive3d", delay=0):
    if not photo:
        return None
    return {"type": "image", "x": x, "y": y, "w": w, "h": h,
            "image_url": photo["url"], "fit": "contain", "shadow": True,
            "effect": effect, "delay": delay, "motion_duration": 1.7}


def _slide(background, elements, headline, body, cta):
    return {"headline": headline, "body": body, "cta": cta, "duration": 9,
            "show_qr": False,
            "design": {"enabled": True, "background": background,
                       "background2": background, "gradient": False,
                       "background_effect": "none", "elements": elements}}


def _campaign(zone, title, background, slides):
    return {"id": f"denmart-tv-{zone}-20261221-v3", "name": title,
            "theme": "midnight", "website": "denmart.co.ke", "ticker": "",
            "show_qr": False, "duration": 9, "schedule_enabled": False,
            "priority": 0, "darken_screen": False, "overlay_opacity": 0,
            "flow_text_enabled": False, "flow_text": "", "slides": slides,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "brand_background": background}


def _wordmark():
    return _text(110, 90, 760, 52, "DENMART SUPERMARKET", 30, effect="fade", weight=700)


def publish_launch_campaigns():
    """Compatibility entry point: publish the current text-first screen rotations."""
    from services.denmart_text_ads import publish_text_ads
    return publish_text_ads()
