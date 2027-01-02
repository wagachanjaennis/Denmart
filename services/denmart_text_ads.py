"""Small, text-first advertising playlists for Denmart's three public screens."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from models import Business, SystemSetting
from extensions import db

MARKER = "denmart_editorial_text_ads_20270102_v1"

CREATIVES = {
    "main": [
        ("THE EVERYDAY EDIT", "A good shop.\nA better everyday.", "Groceries, home essentials and familiar favourites — all in one easy place.", "BROWSE THE SHELVES", "#111D30", "#D9B66F"),
        ("YOUR DAILY ROUTINE", "Start with what\nyou need.", "From breakfast basics to the little things that keep a home moving.", "SHOP ONLINE", "#F2EFE8", "#315E58"),
        ("GOOD THINGS, CLOSE BY", "Make room for\nsomething good.", "Find everyday essentials for your kitchen, table and home.", "EXPLORE DENMART", "#E9EFEC", "#213D3A"),
        ("A MORE CONSIDERED SHOP", "Everyday choices.\nSimply sorted.", "Browse the categories and build a basket at your own pace.", "FIND YOUR FAVOURITES", "#18263A", "#D9B66F"),
        ("THE DENMART DIFFERENCE", "A little easier.\nEvery single day.", "Your neighbourhood supermarket, ready when you are.", "VISIT DENMART.CO.KE", "#F4F0E8", "#2D5262"),
    ],
    "left": [
        ("FOR THE HOME", "The little things\nmake a home.", "Useful everyday essentials for the spaces you live in.", "EXPLORE HOUSEHOLD", "#20352F", "#D6B879"),
        ("FRESH THINKING", "Keep the kitchen\nwell stocked.", "Browse cupboard staples, cooking essentials and table favourites.", "SHOP THE KITCHEN", "#F1EFE6", "#385D54"),
        ("EVERYDAY CARE", "Care for your\ndaily routine.", "Discover personal care, laundry and home-care essentials.", "BROWSE HOME CARE", "#263448", "#C9D8D0"),
        ("ROOM TO ORGANISE", "A place for\neverything.", "Explore practical storage and useful household finds.", "EXPLORE THE HOME", "#E9EFEC", "#355D55"),
        ("THE EVERYDAY LIST", "Small essentials.\nBig difference.", "Find the everyday products your home reaches for.", "SHOP ONLINE", "#172333", "#D7B66E"),
    ],
    "right": [
        ("A FRESH START", "Make mornings\nyour own.", "Breakfast favourites, warm drinks and pantry essentials.", "BROWSE BREAKFAST", "#182A40", "#D9B66F"),
        ("SOMETHING TO SHARE", "Good moments\nstart at the table.", "Find treats, snacks and the little extras for sharing.", "EXPLORE TREATS", "#F2EEE5", "#986A42"),
        ("THE PANTRY EDIT", "Good food starts\nwith the basics.", "Browse rice, flour, grains, sauces and everyday cupboard staples.", "SHOP THE PANTRY", "#2D413B", "#D8C08D"),
        ("A LITTLE REFRESH", "Take a moment.\nRefresh your day.", "Explore chilled drinks, water and everyday refreshments.", "BROWSE DRINKS", "#E8F0EF", "#32616A"),
        ("MADE FOR EVERYDAY", "Your next shop,\nmade simple.", "Explore the shelves and find what fits your day.", "SHOP DENMART", "#17263A", "#DAB978"),
    ],
}

def _put(business_id, key, value):
    row = SystemSetting.query.filter_by(business_id=business_id, key=key).first()
    if row is None:
        db.session.add(SystemSetting(business_id=business_id, key=key, value=value))
    else:
        row.value = value

def _campaign(zone, brand):
    slides = []
    for index, (kicker, headline, body, cta, background, accent) in enumerate(CREATIVES[zone]):
        elements = [
            {"type": "rect", "x": 112, "y": 126, "w": 12, "h": 820, "fill": accent, "radius": 6, "effect": "fade", "delay": 0.05},
            {"type": "text", "x": 168, "y": 118, "w": 1500, "h": 70, "text": brand.upper(), "font_size": 33, "weight": 800, "color": accent, "effect": "fade", "delay": 0.10},
            {"type": "text", "x": 168, "y": 230, "w": 1560, "h": 72, "text": kicker, "font_size": 25, "weight": 700, "color": accent, "effect": "fade", "delay": 0.20},
            {"type": "text", "x": 168, "y": 340, "w": 1540, "h": 330, "text": headline, "font_size": 104, "weight": 800, "color": "#FFFFFF" if background in ("#111D30", "#18263A", "#20352F", "#263448", "#172333", "#182A40", "#2D413B", "#17263A") else "#1B2936", "effect": "rise", "delay": 0.28, "motion_duration": 1.4},
            {"type": "text", "x": 172, "y": 730, "w": 1380, "h": 150, "text": body, "font_size": 36, "weight": 500, "color": "#E9EDEB" if background in ("#111D30", "#18263A", "#20352F", "#263448", "#172333", "#182A40", "#2D413B", "#17263A") else "#46535A", "effect": "fade", "delay": 0.55},
            {"type": "text", "x": 172, "y": 925, "w": 1420, "h": 70, "text": cta, "font_size": 27, "weight": 800, "color": accent, "effect": "slide-left", "delay": 0.85},
        ]
        slides.append({
            "headline": kicker, "body": body, "cta": cta, "image_url": "", "image_urls": [],
            "show_qr": False, "duration": 9,
            "design": {"enabled": True, "background": background, "background2": background,
                       "gradient": False, "background_effect": "none", "elements": elements},
        })
    return {
        "id": "denmart-editorial-20270102-" + zone,
        "name": brand + " · " + zone.title() + " editorial playlist",
        "theme": "midnight", "ticker": "", "website": "denmart.co.ke",
        "show_qr": False, "duration": 9, "schedule_enabled": False,
        "priority": 100, "darken_screen": False, "overlay_opacity": 0,
        "flow_text_enabled": False, "flow_text": "", "media_asset_id": "",
        "media_name": "", "media_mime": "", "slides": slides,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

def publish_text_ads():
    businesses = Business.query.order_by(Business.created_at.asc()).all()
    if not businesses:
        return {"published": 0, "reason": "No business record."}
    published = 0
    for business in businesses:
        if SystemSetting.query.filter_by(business_id=business.id, key=MARKER).first():
            continue
        brand_row = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first()
        brand = str(brand_row.value if brand_row and brand_row.value else business.name or "Denmart").strip()
        for zone in ("main", "left", "right"):
            campaign = _campaign(zone, brand)
            prefix = "advert_" if zone == "main" else "advert_zone_" + zone + "_"
            _put(business.id, prefix + "published_campaign", json.dumps(campaign, ensure_ascii=False, separators=(",", ":")))
            _put(business.id, prefix + "campaigns", json.dumps([campaign], ensure_ascii=False, separators=(",", ":")))
            _put(business.id, prefix + "scheduled_campaigns", "[]")
            if zone != "main":
                _put(business.id, "advert_zone_" + zone + "_mode", "independent")
            published += 1
        # Old uploaded image/video blobs are no longer required by the text-first rotation.
        for row in SystemSetting.query.filter_by(business_id=business.id).all():
            if str(row.key or "").startswith(("advert_asset_", "advert_image_asset_")):
                db.session.delete(row)
        _put(business.id, MARKER, "Three text-first editorial screen rotations; previous photo/GIF uploads and schedules retired.")
        db.session.commit()
    return {"published": published, "screens": ["main", "left", "right"]}
