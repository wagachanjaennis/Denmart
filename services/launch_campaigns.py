"""Publish three visually distinct Denmart TV campaigns using existing repo images.

Only image URLs are stored in campaign settings. No product photos are copied,
re-uploaded, or embedded in the campaign JSON.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from extensions import db
from models import Business, SystemSetting, now

ROOT = Path(__file__).resolve().parents[1]
IMAGE_DIR = ROOT / "static" / "catalogue" / "new-arrivals"
IMAGE_URL_PREFIX = "/static/catalogue/new-arrivals/"
MARKER = "denmart_three_distinct_tv_campaigns_20261221_v3"

# These labels are already part of the repository's New Arrivals image manifest.
# They are used only to choose the correct existing photo for an advert, never to
# assign or invent a selling price for a catalogue product.
PHOTO_NAMES = {
    "IMG-20261013-WA0003.webp": "Assorted Plastic Kitchen Storage Bowls",
    "IMG-20261107-WA0000.webp": "Plastic Food Storage Container Set",
    "IMG-20261107-WA0001.webp": "Clear Glass Serving Jugs",
    "IMG-20261107-WA0002.webp": "Assorted Footballs",
    "IMG-20261107-WA0003.webp": "Jasiri Packaged Grocery Item",
    "IMG-20261107-WA0004.webp": "Mini Doll Toys",
    "IMG-20261107-WA0005.webp": "Woven Plastic Storage Baskets",
    "IMG-20261107-WA0006.webp": "Reusable Water Bottles and Flasks",
    "IMG-20261107-WA0007.webp": "Glass Food Storage Jars with Lids",
    "IMG-20261107-WA0008.webp": "Large Plastic Storage Tub",
    "IMG-20261107-WA0009.webp": "Woven Household Storage Baskets",
    "IMG-20261107-WA0010.webp": "Woven Household Storage Baskets Assorted",
    "IMG-20261107-WA0011.webp": "Assorted Colourful Hair Accessories",
    "IMG-20261107-WA0012.webp": "Packaged Household Accessories",
    "IMG-20261107-WA0013.webp": "Pink Bath Scrubbing Gloves",
    "IMG-20261107-WA0014.webp": "Packaged Personal Care Accessories",
    "IMG-20261107-WA0015.webp": "Packaged Kitchen and Household Utensils",
    "IMG-20261107-WA0016.webp": "Green Plastic Storage Basket",
    "IMG-20261107-WA0017.webp": "Plastic Buckets with Lids",
    "IMG-20261107-WA0018.webp": "Woven Plastic Laundry Baskets",
    "IMG-20261107-WA0019.webp": "Assorted Fashion Belts",
    "IMG-20261107-WA0020.webp": "Household Cleaning Brushes",
    "IMG-20261107-WA0021.webp": "Berry Bliss Packaged Snacks",
    "IMG-20261107-WA0022.webp": "Clear Disposable Plastic Cups",
    "IMG-20261107-WA0023.webp": "Reusable Plastic Water Bottles",
    "IMG-20261107-WA0024.webp": "Food Storage Lunch Box Set",
    "IMG-20261107-WA0025.webp": "Super Glue Adhesive",
    "IMG-20261107-WA0026.webp": "White Plastic Storage Basket",
    "IMG-20261107-WA0027.webp": "Plastic Food Containers with Coloured Lids",
    "IMG-20261107-WA0028.webp": "Woven Plastic Storage Baskets Assorted Colours",
    "IMG-20261107-WA0029.webp": "Plastic Desk and Kitchen Organisers",
    "IMG-20261107-WA0030.webp": "Assorted Small Toys",
    "IMG-20261107-WA0031.webp": "Assorted Sweets and Lollipops",
    "IMG-20261107-WA0032.webp": "Assorted Household Plastic Items",
    "IMG-20261107-WA0033.webp": "White Plastic Step Stool",
    "IMG-20261107-WA0034.webp": "White Plastic Step Stool",
    "IMG-20261107-WA0035.webp": "Assorted Colourful Toy Sticks",
    "IMG-20261107-WA0036.webp": "Plastic Table Mat",
    "IMG-20261107-WA0037.webp": "Mint Chocolate Snack Bars",
    "IMG-20261107-WA0038.webp": "Assorted Lollipops and Sweets",
    "IMG-20261107-WA0039.webp": "Cadbury Dairy Milk Chocolate",
    "IMG-20261107-WA0040.webp": "Packaged Hair Extensions",
    "IMG-20261107-WA0041.webp": "Cadbury Dairy Milk White Chocolate",
    "IMG-20261107-WA0042.webp": "Assorted Chocolate Snack Bars",
    "IMG-20261107-WA0043.webp": "Star Brand Biryani Rice",
    "IMG-20261107-WA0044.webp": "Assorted Balloons",
    "IMG-20261107-WA0045.webp": "Red Packaged Snack Bars",
    "IMG-20261107-WA0046.webp": "Packaged Hair Extensions",
    "IMG-20261107-WA0047.webp": "Household Cleaning Brushes",
    "IMG-20261107-WA0048.webp": "Always Sanitary Pads",
    "IMG-20261107-WA0049.webp": "LED Light Bulbs",
    "IMG-20261107-WA0050.webp": "Green Woven Plastic Laundry Basket",
    "IMG-20261107-WA0051.webp": "Packaged Hair Extensions",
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
    pool = _photo_pool()
    if not pool:
        return {"published": 0, "reason": "No existing repository arrival photographs were found."}

    used = set()
    pantry = _select(pool, ("rice", "snack", "chocolate", "sweets", "lollipops", "berry", "cadbury", "jasiri"), 9, used)
    home = _select(pool, ("kitchen", "storage", "basket", "household", "brush", "bucket", "jugs", "laundry", "bottle"), 9, used)
    everyday = _select(pool, ("toy", "football", "balloon", "hair", "sanitary", "light", "belt", "water"), 9, used)
    if len(pantry) < 3 or len(home) < 3 or len(everyday) < 3:
        return {"published": 0, "reason": "The repository does not contain enough distinct existing photos for three campaigns."}

    navy, forest, plum = "#101B36", "#123B38", "#282333"

    # SCREEN 1 — classic hero-commercial composition: large copy + one immersive hero.
    main_copy = [
        ("Good things for every day.", "Everyday groceries, treats and useful essentials for your home.", "SHOP ONLINE AT DENMART.CO.KE"),
        ("Make your next shop count.", "Find familiar favourites and something new in every aisle.", "EXPLORE DENMART ONLINE"),
        ("A better way to shop local.", "Your neighbourhood supermarket, ready whenever you are.", "VISIT DENMART.CO.KE"),
    ]
    main_slides = []
    for i, (headline, body, cta) in enumerate(main_copy):
        elements = [_wordmark(),
                    _text(110, 245, 850, 300, headline, 94, effect="rise", delay=.12),
                    _text(118, 605, 790, 160, body, 38, effect="fade", delay=.42, weight=550),
                    _text(118, 920, 820, 72, cta, 30, effect="slide-left", delay=.8, weight=800)]
        hero = _image(pantry[i], 1010, 115, 790, 830, "immersive3d", .18)
        if hero:
            elements.append(hero)
        main_slides.append(_slide(navy, elements, headline, body, cta))

    # SCREEN 2 — wide product triptych, with staggered 3D depth and a headline above.
    home_copy = [
        ("Bring order to every corner.", "Smart everyday finds for the kitchen, storage and home.", "SHOP HOME AND KITCHEN"),
        ("Small upgrades. Better everyday living.", "Discover practical essentials for the spaces you use most.", "BROWSE HOUSEHOLD FINDS"),
        ("Make more of your space.", "Useful pieces for a home that works beautifully.", "FIND YOUR NEXT ESSENTIAL"),
    ]
    home_slides = []
    for i, (headline, body, cta) in enumerate(home_copy):
        photos = home[i * 3:i * 3 + 3]
        elements = [
            _text(100, 100, 1720, 130, headline, 79, effect="rise", delay=.08, align="center"),
            _text(220, 245, 1480, 80, body, 34, effect="fade", delay=.33, align="center", weight=550),
        ]
        positions = [(125, 385, 490, 450), (715, 330, 490, 540), (1305, 385, 490, 450)]
        effects = ["depth3d", "immersive3d", "depth3d"]
        for photo, (x, y, w, h), effect in zip(photos, positions, effects):
            layer = _image(photo, x, y, w, h, effect, .45)
            if layer:
                elements.append(layer)
        elements.append(_text(130, 955, 1660, 64, cta, 29, effect="fade", delay=1.0, align="center", weight=800))
        home_slides.append(_slide(forest, elements, headline, body, cta))

    # SCREEN 3 — editorial asymmetry: product montage right, oversized copy left.
    everyday_copy = [
        ("A little something for everyone.", "Explore toys, personal care and the useful extras that make the day.", "DISCOVER EVERYDAY FINDS"),
        ("Find your next favourite.", "From playful picks to practical essentials, there is more to explore.", "SHOP DENMART ONLINE"),
        ("The everyday, made easier.", "Browse more of the things your household reaches for.", "DENMART.CO.KE"),
    ]
    everyday_slides = []
    for i, (headline, body, cta) in enumerate(everyday_copy):
        photos = everyday[i * 3:i * 3 + 3]
        elements = [
            _text(105, 105, 700, 55, "DENMART SUPERMARKET", 29, effect="fade", weight=700),
            _text(105, 260, 700, 360, headline, 86, effect="rise", delay=.13),
            _text(112, 665, 680, 175, body, 34, effect="fade", delay=.45, weight=550),
            _text(112, 930, 710, 72, cta, 28, effect="slide-left", delay=.8, weight=800),
        ]
        coords = [(870, 125, 420, 420), (1300, 315, 470, 560), (870, 590, 420, 380)]
        effects = ["depth3d", "immersive3d", "depth3d"]
        for photo, (x, y, w, h), effect in zip(photos, coords, effects):
            layer = _image(photo, x, y, w, h, effect, .35)
            if layer:
                elements.append(layer)
        everyday_slides.append(_slide(plum, elements, headline, body, cta))

    specs = [
        ("main", "Denmart · Pantry and treats", navy, main_slides),
        ("left", "Denmart · Home and kitchen", forest, home_slides),
        ("right", "Denmart · Everyday finds", plum, everyday_slides),
    ]
    published = 0
    for business in _businesses():
        if SystemSetting.query.filter_by(business_id=business.id, key=MARKER).first():
            continue
        # Force the two side displays into their own campaigns; a legacy "mirror main"
        # setting would otherwise make the screens repeat the same advertisement.
        for side_zone in ("left", "right"):
            mode_key = f"advert_zone_{side_zone}_mode"
            mode_row = SystemSetting.query.filter_by(business_id=business.id, key=mode_key).first()
            if mode_row is None:
                db.session.add(SystemSetting(business_id=business.id, key=mode_key, value="independent"))
            else:
                mode_row.value = "independent"
                mode_row.updated_at = now()
        # An old active schedule can override the newly published fallback and make
        # screens appear identical. Clear those stale schedules once; new schedules
        # can be created again from the advert studio after launch.
        for schedule_zone in ("main", "left", "right"):
            schedule_key = ("advert_scheduled_campaigns" if schedule_zone == "main" else
                            f"advert_zone_{schedule_zone}_scheduled_campaigns")
            schedule_row = SystemSetting.query.filter_by(business_id=business.id, key=schedule_key).first()
            if schedule_row is None:
                db.session.add(SystemSetting(business_id=business.id, key=schedule_key, value="[]"))
            else:
                schedule_row.value = "[]"
                schedule_row.updated_at = now()
        for zone, title, background, slides in specs:
            campaign = _campaign(zone, title, background, slides)
            serialized = json.dumps(campaign, ensure_ascii=False, separators=(",", ":"))
            published_key = "advert_published_campaign" if zone == "main" else f"advert_zone_{zone}_published_campaign"
            list_key = "advert_campaigns" if zone == "main" else f"advert_zone_{zone}_campaigns"
            for key, value in ((published_key, serialized), (list_key, json.dumps([campaign], ensure_ascii=False))):
                setting = SystemSetting.query.filter_by(business_id=business.id, key=key).first()
                if setting is None:
                    setting = SystemSetting(business_id=business.id, key=key, value=value)
                    db.session.add(setting)
                else:
                    setting.value = value
                    setting.updated_at = now()
            published += 1
        db.session.add(SystemSetting(
            business_id=business.id, key=MARKER,
            value="Three distinct solid-colour TV campaigns published using existing repository image URLs only.",
        ))
        db.session.commit()
    return {"published": published, "photos_available": len(pool)}
