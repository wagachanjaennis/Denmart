"""Developer-only advert studio and clean public campaign player.

Campaigns are stored as JSON in existing SystemSetting rows, so this feature does not
alter the Denmart schema or product/payment/stock tables. Compressed image data URLs
stay inside the database-backed campaign for reliable redeploys and backups.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from functools import wraps
from io import BytesIO
from urllib.parse import quote

import qrcode
from flask import Blueprint, current_app, jsonify, redirect, render_template, request, send_file, url_for

from extensions import db
from flask_login import current_user
from models import SystemSetting, Product, ProductImage, StoreProduct, Business, now
from services.product_images import product_image_sources, product_image_source, data_url_to_bytes, is_data_image_url, _local_static_image, real_product_image_url
from routes.dev_admin import _dev_ok, _business, _audit

bp = Blueprint("advertising", __name__)


@bp.after_request
def _no_store_advert_control(response):
    if request.path == "/advertcontrol" or request.path.startswith("/advertcontrol/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response
CAMPAIGNS_KEY = "advert_campaigns"
PUBLISHED_KEY = "advert_published_campaign"
SCHEDULED_KEY = "advert_scheduled_campaigns"
THEMES = {"emerald", "midnight", "sunrise", "christmas", "school", "ocean", "plum"}


def _default_scene_design(headline, body, cta, image_url, prefix, background, background2,
                          *, show_qr=True, brand="DENMART SUPERMARKET", ticker="DENMART SUPERMARKET  •  DENMART.CO.KE"):
    """Create an immediately editable, image-backed default scene for a screen zone."""
    elements = [
        {"id": f"{prefix}-brand", "type": "text", "text": brand, "x": 105, "y": 78, "w": 900, "h": 58,
         "font_size": 30, "weight": 900, "font_family": "Inter, system-ui, sans-serif", "color": "#ffffff",
         "stroke": "#061a2b", "stroke_width": 1, "align": "left", "opacity": 1, "effect": "fade",
         "motion_duration": 0.8, "delay": 0, "shadow": True},
        {"id": f"{prefix}-headline", "type": "text", "text": headline, "x": 105, "y": 225, "w": 880, "h": 230,
         "font_size": 76, "weight": 900, "font_family": "Inter, system-ui, sans-serif", "color": "#ffffff",
         "stroke": "#071a2c", "stroke_width": 2, "align": "left", "opacity": 1, "effect": "rise",
         "motion_duration": 1.1, "delay": 0.15, "shadow": True},
        {"id": f"{prefix}-body", "type": "text", "text": body, "x": 112, "y": 490, "w": 845, "h": 175,
         "font_size": 31, "weight": 600, "font_family": "Inter, system-ui, sans-serif", "color": "#eaf5ff",
         "stroke": "#071a2c", "stroke_width": 0, "align": "left", "opacity": 1, "effect": "fade",
         "motion_duration": 1.0, "delay": 0.3, "shadow": True},
        {"id": f"{prefix}-cta-bg", "type": "rect", "text": "", "x": 105, "y": 745, "w": 650, "h": 105,
         "font_size": 24, "weight": 800, "color": "#10243a", "fill": "#d5ff72", "stroke": "#ffffff",
         "stroke_width": 1, "radius": 32, "opacity": 1, "effect": "rise", "motion_duration": 0.9,
         "delay": 0.4, "shadow": True},
        {"id": f"{prefix}-cta", "type": "text", "text": cta, "x": 140, "y": 765, "w": 590, "h": 70,
         "font_size": 28, "weight": 900, "font_family": "Inter, system-ui, sans-serif", "color": "#10243a",
         "fill": "#d5ff72", "stroke": "#d5ff72", "stroke_width": 0, "align": "center", "opacity": 1,
         "effect": "pop", "motion_duration": 0.8, "delay": 0.55, "shadow": False},
        {"id": f"{prefix}-visual", "type": "image", "text": "", "image_url": image_url, "x": 1090, "y": 150,
         "w": 720, "h": 730, "font_size": 48, "weight": 700, "color": "#ffffff", "fill": "#ffffff",
         "stroke": "#ffffff", "stroke_width": 0, "fit": "contain", "opacity": 1, "rotation": -1.2,
         "effect": "float", "motion_duration": 3.2, "delay": 0.25, "shadow": True},
        {"id": f"{prefix}-ticker", "type": "text", "text": ticker, "x": 100, "y": 985, "w": 1680, "h": 54,
         "font_size": 22, "weight": 800, "font_family": "Inter, system-ui, sans-serif", "color": "#ffffff",
         "stroke": "#071a2c", "stroke_width": 1, "align": "left", "opacity": 0.94,
         "effect": "pulse", "motion_duration": 2.0, "delay": 0.5, "shadow": True},
    ]
    if show_qr:
        elements.append({"id": f"{prefix}-qr", "type": "qr", "text": "", "image_url": "", "x": 1660,
                         "y": 865, "w": 150, "h": 150, "font_size": 20, "weight": 800,
                         "color": "#ffffff", "fill": "#ffffff", "stroke": "#ffffff", "stroke_width": 0,
                         "fit": "contain", "opacity": 1, "effect": "fade", "motion_duration": 0.8,
                         "delay": 0.8, "shadow": True})
    return {"headline": headline, "body": body, "cta": cta, "image_url": image_url,
            "image_urls": [image_url] if image_url else [], "show_qr": bool(show_qr), "duration": 8,
            "design": {"enabled": True, "background": background, "background2": background2,
                        "gradient": True, "background_effect": "sparkles", "video_tint": background,
                        "video_tint_opacity": 0, "elements": elements}}


def _prepare_campaign_for_zone(campaign, zone="main"):
    """Return a non-mutating editable display copy with the appropriate bundled animated art."""
    if not isinstance(campaign, dict):
        campaign = default_campaign(zone)
    result = json.loads(json.dumps(campaign))
    slides = result.get("slides") if isinstance(result.get("slides"), list) else []
    if not slides:
        return default_campaign(zone)
    is_cake = zone == "left" and any(term in str(result.get("name") or "").lower()
                                      for term in ("cake", "eglah"))
    if zone == "left":
        fallback_art, bg1, bg2 = "/static/advertising/gifs/Eglahs-Cakes-Left-Screen-Yellow.gif", "#1a0c20", "#67314e"
    elif zone == "right":
        fallback_art, bg1, bg2 = "/static/advertising/gifs/Denmart-Right-Screen-Advertisement-Yellow.gif", "#07162b", "#12558b"
    else:
        fallback_art, bg1, bg2 = "/static/advertising/gifs/Denmart-Main-Advertisement-Yellow.gif", "#061b27", "#08756c"
    for index, scene in enumerate(slides):
        if not isinstance(scene, dict):
            continue
        design = scene.get("design") if isinstance(scene.get("design"), dict) else {}
        elements = design.get("elements") if isinstance(design.get("elements"), list) else []
        image_layers = [layer for layer in elements if isinstance(layer, dict) and layer.get("type") == "image"]
        has_visual = any(str(layer.get("image_url") or "").strip() for layer in image_layers)
        if not design.get("enabled") or not elements:
            image_url = str(scene.get("image_url") or "").strip() or fallback_art
            built = _default_scene_design(str(scene.get("headline") or "WELCOME TO DENMART ONLINE"),
                    str(scene.get("body") or "Everyday essentials. A simpler way to shop."),
                    str(scene.get("cta") or "VISIT DENMART.CO.KE"), image_url,
                    f"{zone}-scene-{index+1}", str(design.get("background") or bg1),
                    str(design.get("background2") or bg2),
                    show_qr=bool(scene.get("show_qr", result.get("show_qr", True))),
                    ticker=str(result.get("ticker") or "DENMART SUPERMARKET  •  DENMART.CO.KE"),
                    brand="DENMART PRESENTS  ·  EGLAH’S CAKES" if is_cake else "DENMART SUPERMARKET")
            scene["design"] = built["design"]
            if not scene.get("image_url"):
                scene["image_url"] = image_url
            scene["image_urls"] = [image_url]
            elements = scene["design"]["elements"]
            image_layers = [layer for layer in elements if layer.get("type") == "image"]
            has_visual = True
        else:
            design["enabled"] = True
            design.setdefault("background", bg1)
            design.setdefault("background2", bg2)
            design.setdefault("gradient", True)
            design.setdefault("background_effect", "sparkles")
            if is_cake and not design.get("preserve_uploaded_artwork"):
                # Keep explicitly supplied/published artwork intact; only apply the legacy fallback
                # to older cake campaigns that do not opt into preserved artwork.
                # Replace the old full-screen cake poster with a looped cake cut-out.
                # The cropped loop excludes its expired “Our Last Day / Launching Today” ribbon.
                visual = image_layers[0] if image_layers else None
                if visual is None:
                    visual = {"id": f"left-cake-art-{index+1}", "type": "image", "text": ""}
                    elements.insert(0, visual)
                visual.update({"image_url": fallback_art, "x": 980, "y": 170, "w": 850, "h": 760,
                               "fit": "contain", "opacity": 1, "rotation": -2.0, "effect": "float",
                               "motion_duration": 3.2, "delay": 0.25, "shadow": True})
                for extra in image_layers[1:]:
                    extra["opacity"] = 0
                design.update({"background": "#1a0c20", "background2": "#67314e",
                               "gradient": True, "background_effect": "sparkles"})
                scene["design"] = design
                scene["image_url"] = fallback_art
                scene["image_urls"] = [fallback_art]
            elif not has_visual:
                elements.append({"id": f"{zone}-auto-art-{index+1}", "type": "image", "text": "",
                                 "image_url": fallback_art, "x": 1090, "y": 150, "w": 720, "h": 730,
                                 "font_size": 48, "weight": 700, "color": "#ffffff", "fill": "#ffffff",
                                 "stroke": "#ffffff", "stroke_width": 0, "fit": "contain", "opacity": 1,
                                 "rotation": -1.2, "effect": "float", "motion_duration": 3.2,
                                 "delay": 0.25, "shadow": True})
                scene["design"] = design
                if not scene.get("image_url"):
                    scene["image_url"] = fallback_art
                    scene["image_urls"] = [fallback_art]
    return result


def default_campaign(zone="main"):
    """Editable GIF-backed fallback campaign for each public advert screen."""
    zone = str(zone or "main").strip().lower()
    if zone not in {"main", "left", "right"}:
        zone = "main"
    common = {"website": "denmart.co.ke", "schedule_enabled": False, "start_date": "", "end_date": "",
              "daily_start_time": "", "daily_end_time": "",
              "schedule_days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "priority": 0,
              "darken_screen": False, "overlay_opacity": 0.52, "flow_text_enabled": False, "flow_text": "",
              "media_asset_id": "", "media_name": "", "media_mime": "", "audio_asset_id": "",
              "audio_name": "", "audio_mime": "", "audio_volume": 0.28, "audio_loop": True,
              "updated_at": "built-in-editable-gif-v2"}
    if zone == "left":
        image = "/static/advertising/gifs/Eglahs-Cakes-Left-Screen-Yellow.gif"
        slides = [_default_scene_design("EGLAH’S CAKES",
                  "Custom cakes for birthdays, weddings, celebrations and every special moment.",
                  "CALL / WHATSAPP +254 794 241 177", image, "left-cake-1", "#1a0c20", "#67314e",
                  show_qr=False, brand="DENMART PRESENTS  ·  EGLAH’S CAKES",
                  ticker="EGLAH’S CAKES  •  CUSTOM CAKES FOR EVERY OCCASION  •  +254 794 241 177")]
        visual = next((item for item in slides[0]["design"]["elements"] if item.get("id") == "left-cake-1-visual"), None)
        if visual:
            visual.update({"x": 980, "y": 170, "w": 850, "h": 760, "rotation": -2.0,
                           "effect": "float", "motion_duration": 3.2, "shadow": True})
        return {**common, "id": "denmart-eglahs-cakes-fallback-2026", "name": "Eglah’s Cakes · Animated Showcase",
                "theme": "plum", "ticker": "EGLAH’S CAKES  •  +254 794 241 177  •  DENMART.CO.KE",
                "show_qr": False, "duration": 10, "slides": slides}
    if zone == "right":
        slides = [
            _default_scene_design("YOUR EVERYDAY STORE", "Groceries, home care and daily essentials in one convenient place.",
                "EXPLORE DENMART ONLINE", "/static/advertising/gifs/Denmart-Right-Screen-Advertisement-Yellow.gif",
                "right-scene-1", "#07162b", "#12558b", show_qr=True,
                ticker="SHOP SMART  •  LIVE BETTER  •  DENMART.CO.KE"),
            _default_scene_design("QUALITY PRODUCTS. GREAT PRICES.", "Make your everyday shopping list with Denmart.",
                "VISIT DENMART.CO.KE", "/static/advertising/gifs/Denmart-Main-Advertisement-Yellow.gif",
                "right-scene-2", "#07162b", "#12558b", show_qr=True,
                ticker="DENMART SUPERMARKET  •  YOUR EVERYDAY SHOPPING DESTINATION")]
        return {**common, "id": "denmart-right-screen-fallback-2026", "name": "Denmart · Right Screen Showcase",
                "theme": "midnight", "ticker": "SHOP SMART  •  LIVE BETTER  •  DENMART.CO.KE",
                "show_qr": True, "duration": 8, "slides": slides}
    slides = [
        _default_scene_design("WELCOME TO DENMART ONLINE", "Everyday essentials. A simpler way to shop.",
            "VISIT DENMART.CO.KE", "/static/advertising/gifs/Denmart-Main-Advertisement-Yellow.gif",
            "main-scene-1", "#061b27", "#08756c", show_qr=True,
            ticker="WELCOME TO DENMART  •  EVERYDAY ESSENTIALS  •  DENMART.CO.KE"),
        _default_scene_design("SHOP SMART. LIVE BETTER.", "Find the products your home and family need, all in one place.",
            "EXPLORE DENMART ONLINE", "/static/advertising/gifs/Denmart-Right-Screen-Advertisement-Yellow.gif",
            "main-scene-2", "#061b27", "#08756c", show_qr=True,
            ticker="QUALITY PRODUCTS  •  GREAT PRICES  •  DENMART.CO.KE"),
        _default_scene_design("EXPERIENCE DENMART SUPERMARKET", "A more convenient way to shop for everyday favourites.",
            "SHOP AT DENMART TODAY", "/static/advertising/gifs/Denmart-Main-Advertisement-Yellow.gif",
            "main-scene-3", "#061b27", "#08756c", show_qr=True,
            ticker="DENMART SUPERMARKET  •  SHOP SMART  •  LIVE BETTER")]
    return {**common, "id": "denmart-welcome-2026", "name": "Denmart Screen — Editable Animated Showcase",
            "theme": "emerald", "ticker": "DENMART  •  EVERYDAY ESSENTIALS  •  DENMART.CO.KE",
            "show_qr": True, "duration": 8, "slides": slides}

def _setting(business_id, key, default=""):
    row = SystemSetting.query.filter_by(business_id=business_id, key=key).first()
    return row.value if row and row.value is not None else default


def _put_setting(business_id, key, value):
    row = SystemSetting.query.filter_by(business_id=business_id, key=key).first()
    if row is None:
        row = SystemSetting(business_id=business_id, key=key, value=value)
        db.session.add(row)
    else:
        row.value = value
        row.updated_at = now()
    return row


def _zone_name(value=None):
    value = str(value or request.args.get("zone") or "main").strip().lower()
    return value if value in {"main", "left", "right"} else "main"


def _zone_keys(zone="main"):
    zone = _zone_name(zone)
    if zone == "main":
        return CAMPAIGNS_KEY, PUBLISHED_KEY, SCHEDULED_KEY
    return (f"advert_zone_{zone}_campaigns", f"advert_zone_{zone}_published_campaign",
            f"advert_zone_{zone}_scheduled_campaigns")


def _zone_link_mode(business_id, zone):
    if zone == "main":
        return "independent"
    return "main" if _setting(business_id, f"advert_zone_{zone}_link_mode", "independent") == "main" else "independent"


def _campaign_list(business_id, zone="main"):
    campaigns_key, _, _ = _zone_keys(zone)
    try:
        data = json.loads(_setting(business_id, campaigns_key, "[]"))
        campaigns = [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
        if campaigns:
            return campaigns
    except Exception:
        current_app.logger.exception("Could not read %s advertisement drafts; checking the last-saved recovery copy", zone)
    # One latest-draft recovery copy protects the editor against an empty or malformed
    # campaign-list setting. It uses the existing SystemSetting table, no migration.
    try:
        backup_raw = _setting(business_id, f"advert_zone_{zone}_last_saved_draft", "")
        backup = json.loads(backup_raw) if backup_raw else None
        if isinstance(backup, dict) and isinstance(backup.get("slides"), list) and backup["slides"]:
            return [backup]
    except Exception:
        current_app.logger.exception("Could not recover the last saved %s advertisement draft", zone)
    return []


def _published_campaign(business_id, zone="main"):
    zone = _zone_name(zone)
    if zone != "main" and _zone_link_mode(business_id, zone) == "main":
        return _published_campaign(business_id, "main")
    _, published_key, _ = _zone_keys(zone)
    try:
        raw = _setting(business_id, published_key, "")
        campaign = json.loads(raw) if raw else None
        if isinstance(campaign, dict) and isinstance(campaign.get("slides"), list) and campaign["slides"]:
            return campaign
    except Exception:
        current_app.logger.exception("Could not read published %s advertisement campaign", zone)
    try:
        backup_raw = _setting(business_id, f"advert_zone_{zone}_last_published_backup", "")
        backup = json.loads(backup_raw) if backup_raw else None
        if isinstance(backup, dict) and isinstance(backup.get("slides"), list) and backup["slides"]:
            current_app.logger.warning("Recovered %s published advert from its last-published backup setting", zone)
            return backup
    except Exception:
        current_app.logger.exception("Could not recover the last published %s advertisement", zone)
    # If a publish pointer was lost during a restore, recover the newest saved,
    # non-scheduled draft instead of unexpectedly showing the built-in green screen.
    campaigns = _campaign_list(business_id, zone)
    scheduled_ids = {str(x.get("id")) for x in _scheduled_campaigns(business_id, zone)}
    fallbacks = [x for x in campaigns if x.get("slides") and str(x.get("id")) not in scheduled_ids and not x.get("schedule_enabled")]
    if fallbacks:
        fallbacks.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        return fallbacks[0]
    return default_campaign(zone)

def _require_developer(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not _dev_ok():
            if request.path.startswith("/advertcontrol/api/"):
                return jsonify(ok=False, error="Your developer session has expired. Sign in again.", login_url=url_for("developer_admin.login", next="/advertcontrol")), 401
            return redirect(url_for("developer_admin.login", next="/advertcontrol"))
        return fn(*args, **kwargs)
    return wrapped


def _valid_campaign(raw, allow_incomplete_schedule=False):
    if not isinstance(raw, dict):
        raise ValueError("Campaign data is missing.")
    title = re.sub(r"\s+", " ", str(raw.get("name") or "Denmart advert")).strip()[:120]
    theme = str(raw.get("theme") or "emerald").lower()
    if theme not in THEMES:
        theme = "emerald"
    website = str(raw.get("website") or "denmart.co.ke").strip()[:160]
    ticker = re.sub(r"\s+", " ", str(raw.get("ticker") or "")).strip()[:260]
    slides_in = raw.get("slides")
    if not isinstance(slides_in, list) or not slides_in:
        raise ValueError("Add at least one scene to the advert.")
    if len(slides_in) > 8:
        raise ValueError("A campaign can contain up to 8 scenes.")
    slides = []
    def allowed_image(value):
        value = str(value or "").strip()
        return (not value or value.startswith(("data:image/", "https://", "http://", "/static/", "/product-photo/", "/advertisement/product-photo/", "/advertisement/media/")))
    for item in slides_in:
        if not isinstance(item, dict):
            continue
        image_url = str(item.get("image_url") or "").strip()
        image_urls_in = item.get("image_urls") if isinstance(item.get("image_urls"), list) else []
        image_urls = []
        for candidate in image_urls_in[:8]:
            candidate = str(candidate or "").strip()
            if not allowed_image(candidate):
                raise ValueError("Scene images must be real product photos, uploaded images, or HTTP(S) image URLs.")
            if candidate and candidate not in image_urls:
                image_urls.append(candidate[:620_000])
        if image_url and not allowed_image(image_url):
            raise ValueError("Scene images must be uploaded images or HTTP(S) URLs.")
        if image_url.startswith("data:image/") and len(image_url) > 600_000:
            raise ValueError("Each uploaded image must be compressed to 450 KB or smaller.")
        if image_url and image_url not in image_urls:
            image_urls.insert(0, image_url[:620_000])
        image_urls = image_urls[:8]
        slide_out = {
            "headline": re.sub(r"\s+", " ", str(item.get("headline") or "Your everyday essentials")).strip()[:120],
            "body": re.sub(r"\s+", " ", str(item.get("body") or "")).strip()[:280],
            "cta": re.sub(r"\s+", " ", str(item.get("cta") or "SHOP ONLINE")).strip()[:100],
            "image_url": image_urls[0] if image_urls else image_url[:620_000],
            "image_urls": image_urls,
            "product_id": re.sub(r"[^A-Za-z0-9_-]", "", str(item.get("product_id") or ""))[:100],
            "product_name": re.sub(r"\s+", " ", str(item.get("product_name") or "")).strip()[:180],
            "show_qr": bool(item.get("show_qr", False)),
            "duration": max(3, min(15, int(item.get("duration") or 6))),
            # A scene may have its own original MP4, independent of the campaign-wide video.
            "media_asset_id": re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("media_asset_id") or ""))[:80],
            "media_name": re.sub(r"[\\/\x00-\x1f]", "", str(item.get("media_name") or ""))[:160],
            "media_mime": "video/mp4" if item.get("media_asset_id") else "",
        }
        # The visual editor stores layers inside the existing campaign JSON setting.
        # No new database table or migration is required.
        design_in = item.get("design")
        if isinstance(design_in, dict):
            def colour(value, fallback):
                value = str(value or fallback).strip().lower()
                return value if re.fullmatch(r"#[0-9a-f]{3}(?:[0-9a-f]{3})?", value) else fallback
            elements = []
            supported_types = {"text", "number", "image", "rect", "circle", "line", "sticker", "badge", "qr"}
            supported_effects = {"none", "fade", "slide-left", "slide-right", "rise", "zoom", "bounce", "melt", "typewriter", "float", "rotate", "wipe", "blur", "pulse", "shake", "flip", "pop", "drop", "glow"}
            for layer in (design_in.get("elements") if isinstance(design_in.get("elements"), list) else [])[:32]:
                if not isinstance(layer, dict):
                    continue
                layer_type = str(layer.get("type") or "text").lower()
                if layer_type not in supported_types:
                    continue
                image_url = str(layer.get("image_url") or "").strip()
                if image_url and not allowed_image(image_url):
                    image_url = ""
                if image_url.startswith("data:image/") and len(image_url) > 460_000:
                    raise ValueError("Canvas images must be compressed before saving. Choose a smaller image or compress it first.")
                try: x = max(-500, min(1920, float(layer.get("x", 100))))
                except (TypeError, ValueError): x = 100
                try: y = max(-300, min(1080, float(layer.get("y", 100))))
                except (TypeError, ValueError): y = 100
                try: width = max(8, min(1920, float(layer.get("w", 500))))
                except (TypeError, ValueError): width = 500
                try: height = max(8, min(1080, float(layer.get("h", 100))))
                except (TypeError, ValueError): height = 100
                try: font_size = max(12, min(220, int(layer.get("font_size", 56))))
                except (TypeError, ValueError): font_size = 56
                try: opacity = max(0.0, min(1.0, float(layer.get("opacity", 1))))
                except (TypeError, ValueError): opacity = 1.0
                try: rotation = max(-360, min(360, float(layer.get("rotation", 0))))
                except (TypeError, ValueError): rotation = 0
                try: weight = max(300, min(900, int(layer.get("weight", 700))))
                except (TypeError, ValueError): weight = 700
                try: delay = max(0.0, min(8.0, float(layer.get("delay", 0))))
                except (TypeError, ValueError): delay = 0.0
                try: motion_duration = max(0.2, min(10.0, float(layer.get("motion_duration", 1.2))))
                except (TypeError, ValueError): motion_duration = 1.2
                effect = str(layer.get("effect") or "fade").lower()
                elements.append({
                    "id": re.sub(r"[^A-Za-z0-9_-]", "", str(layer.get("id") or secrets.token_hex(5)))[:48],
                    "type": layer_type, "text": str(layer.get("text") or "")[:600],
                    "image_url": image_url[:460_000], "x": x, "y": y, "w": width, "h": height,
                    "font_size": font_size, "font_family": str(layer.get("font_family") or "Inter, system-ui, sans-serif")[:100],
                    "weight": weight, "align": str(layer.get("align") or "left") if str(layer.get("align") or "left") in {"left", "center", "right"} else "left",
                    "color": colour(layer.get("color"), "#ffffff"), "fill": colour(layer.get("fill"), "#e63854"),
                    "stroke": colour(layer.get("stroke"), "#ffffff"), "stroke_width": max(0, min(18, int(layer.get("stroke_width", 0) or 0))),
                    "radius": max(0, min(120, int(layer.get("radius", 20) or 0))), "opacity": opacity,
                    "rotation": rotation, "delay": delay, "motion_duration": motion_duration,
                    "effect": effect if effect in supported_effects else "fade",
                    "shadow": bool(layer.get("shadow", False)), "fit": str(layer.get("fit") or "contain") if str(layer.get("fit") or "contain") in {"contain", "cover", "stretch"} else "contain",
                })
            try: tint_opacity = max(0.0, min(0.75, float(design_in.get("video_tint_opacity", 0))))
            except (TypeError, ValueError): tint_opacity = 0.0
            background_effect = str(design_in.get("background_effect") or "none").lower()
            if background_effect not in {"none", "particles", "sparkles", "explosion", "confetti", "rays", "embers"}:
                background_effect = "none"
            slide_out["design"] = {
                "enabled": bool(design_in.get("enabled", False)),
                "background": colour(design_in.get("background"), "#10243a"),
                "background2": colour(design_in.get("background2"), "#45264f"),
                "gradient": bool(design_in.get("gradient", True)),
                "background_effect": background_effect,
                "video_tint": colour(design_in.get("video_tint"), "#10243a"),
                "video_tint_opacity": tint_opacity,
                "preserve_uploaded_artwork": bool(design_in.get("preserve_uploaded_artwork", False)),
                "elements": elements,
            }
        slides.append(slide_out)
    if not slides:
        raise ValueError("The campaign must contain at least one valid scene.")
    campaign_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(raw.get("id") or ""))[:80] or secrets.token_urlsafe(10).replace("-", "").replace("_", "")
    daily_start_time = str(raw.get("daily_start_time") or "").strip()[:5]
    daily_end_time = str(raw.get("daily_end_time") or "").strip()[:5]
    for value in (daily_start_time, daily_end_time):
        if value:
            try:
                datetime.strptime(value, "%H:%M")
            except ValueError as exc:
                raise ValueError("Daily schedule times must use 24-hour HH:MM time.") from exc
    if bool(daily_start_time) != bool(daily_end_time):
        raise ValueError("Choose both a daily start time and end time, or leave both blank for all day.")
    valid_days = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    schedule_days = [str(day).lower()[:3] for day in raw.get("schedule_days", list(valid_days)) if str(day).lower()[:3] in valid_days] if isinstance(raw.get("schedule_days", list(valid_days)), list) else list(valid_days)
    if not schedule_days and not allow_incomplete_schedule:
        raise ValueError("Select at least one day for the campaign schedule.")
    if not schedule_days:
        schedule_days = list(valid_days)
    try:
        priority = max(-1000, min(1000, int(raw.get("priority") or 0)))
    except (TypeError, ValueError):
        priority = 0
    try:
        overlay_opacity = max(0.15, min(0.85, float(raw.get("overlay_opacity", 0.52))))
    except (TypeError, ValueError):
        overlay_opacity = 0.52
    media_asset_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(raw.get("media_asset_id") or ""))[:80]
    audio_asset_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(raw.get("audio_asset_id") or ""))[:80]
    try: audio_volume = max(0.0, min(1.0, float(raw.get("audio_volume", 0.28))))
    except (TypeError, ValueError): audio_volume = 0.28
    campaign = {
        "id": campaign_id, "name": title or "Denmart advert", "theme": theme, "ticker": ticker,
        "website": website or "denmart.co.ke", "show_qr": bool(raw.get("show_qr", True)),
        "duration": max(3, min(15, int(raw.get("duration") or 6))),
        "schedule_enabled": bool(raw.get("schedule_enabled", False)),
        "start_date": str(raw.get("start_date") or "")[:10],
        "end_date": str(raw.get("end_date") or "")[:10],
        "daily_start_time": daily_start_time, "daily_end_time": daily_end_time,
        "schedule_days": list(dict.fromkeys(schedule_days)), "priority": priority,
        "darken_screen": bool(raw.get("darken_screen", False)),
        "overlay_opacity": overlay_opacity,
        "flow_text_enabled": bool(raw.get("flow_text_enabled", False)),
        "flow_text": re.sub(r"\s+", " ", str(raw.get("flow_text") or "")).strip()[:220],
        "media_asset_id": media_asset_id,
        "media_name": re.sub(r"[\\/\x00-\x1f]", "", str(raw.get("media_name") or ""))[:160],
        "media_mime": "video/mp4" if media_asset_id else "",
        "audio_asset_id": audio_asset_id,
        "audio_name": re.sub(r"[\\/\x00-\x1f]", "", str(raw.get("audio_name") or ""))[:160],
        "audio_mime": str(raw.get("audio_mime") or "")[:80] if audio_asset_id else "",
        "audio_volume": audio_volume,
        "audio_loop": bool(raw.get("audio_loop", True)),
        "slides": slides, "updated_at": datetime.now(timezone.utc).isoformat()
    }
    for date_key in ("start_date", "end_date"):
        if campaign[date_key]:
            try:
                datetime.strptime(campaign[date_key], "%Y-%m-%d")
            except ValueError as exc:
                raise ValueError("Scheduled dates must use the date picker format.") from exc
    if campaign["schedule_enabled"] and not campaign["start_date"] and not allow_incomplete_schedule:
        raise ValueError("Choose a start date before publishing a scheduled advert.")
    if campaign["start_date"] and campaign["end_date"] and campaign["end_date"] < campaign["start_date"]:
        raise ValueError("The end date cannot be earlier than the start date.")
    if len(json.dumps(campaign, separators=(",", ":"))) > 5_500_000:
        raise ValueError("This campaign is too large to store safely. Reduce the number or size of uploaded images.")
    return campaign


@bp.get("/advertcontrol")
@_require_developer
def studio():
    business = _business()
    if not business:
        return "No Denmart business database is configured.", 503
    zone = _zone_name()
    campaigns = _campaign_list(business.id, zone)
    published = _published_campaign(business.id, zone)
    if not campaigns:
        campaigns = [published or default_campaign(zone)]
    current = next((x for x in campaigns if x.get("id") == published.get("id")), campaigns[0])
    current = _prepare_campaign_for_zone(current, zone)
    published = _prepare_campaign_for_zone(published, zone)
    scheduled_ids = [str(item.get("id")) for item in _scheduled_campaigns(business.id, zone)
                     if isinstance(item, dict) and item.get("id")]
    cache_raw = str(_setting(business.id, "advert_cache_enabled", "true") or "true").strip().lower()
    ad_cache_enabled = cache_raw not in {"0", "false", "off", "no", "disabled"}
    return render_template("advertising/studio.html", campaigns=campaigns, current_campaign=current,
                           published=published, scheduled_ids=scheduled_ids, advert_zone=zone,
                           advert_link_mode=_zone_link_mode(business.id, zone),
                           ad_cache_enabled=ad_cache_enabled)


@bp.get("/advertcontrol/api/campaign/<campaign_id>")
@_require_developer
def load_campaign(campaign_id):
    business = _business()
    campaign = next((x for x in _campaign_list(business.id, _zone_name()) if str(x.get("id")) == campaign_id), None) if business else None
    zone = _zone_name()
    if not campaign and campaign_id == default_campaign(zone).get("id"):
        campaign = default_campaign(zone)
    if not campaign:
        return jsonify(ok=False, error="Campaign not found."), 404
    return jsonify(ok=True, campaign=_prepare_campaign_for_zone(campaign, _zone_name()))


@bp.get("/advertcontrol/api/products")
@_require_developer
def search_ad_products():
    """Search the real Denmart product database for the advertising studio."""
    query_text = " ".join(str(request.args.get("q") or "").split())[:120]
    query = Product.query.filter(Product.status == "ACTIVE")
    if query_text:
        pattern = "%" + query_text.replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(db.or_(Product.name.ilike(pattern), Product.brand.ilike(pattern), Product.barcode.ilike(pattern), Product.sku.ilike(pattern)))
    products = query.order_by(Product.name.asc()).limit(60).all()
    if not products and query_text:
        # Partial-token fallback still searches saved products only; it never invents
        # product names or package artwork.
        words = [word for word in query_text.split() if len(word) > 1][:3]
        if words:
            query = Product.query.filter(Product.status == "ACTIVE")
            for word in words:
                like = "%" + word + "%"
                query = query.filter(db.or_(Product.name.ilike(like), Product.brand.ilike(like)))
            products = query.order_by(Product.name.asc()).limit(40).all()
    product_ids = [p.id for p in products]
    gallery_rows = (ProductImage.query.filter(ProductImage.product_id.in_(product_ids))
                    .order_by(ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.created_at).all()) if product_ids else []
    gallery = {}
    durable = {}
    for row in gallery_rows:
        if not row.image_url:
            continue
        target = durable if getattr(row, "source_type", "") == "denmart-offline-cache" else gallery
        target.setdefault(str(row.product_id), []).append(str(row.image_url).strip())
    # Let the saved feeder enrich selected product images when active. The saved local
    # product remains the source of names, SKUs, stock and price.
    store_rows = StoreProduct.query.filter(StoreProduct.product_id.in_(product_ids)).all() if product_ids else []
    if store_rows:
        business_id = getattr(getattr(store_rows[0], "store", None), "business_id", None)
        try:
            from services.catalogue_feeder import apply_online_feeder_overlay
            apply_online_feeder_overlay(store_rows, business_id)
        except Exception:
            current_app.logger.exception("Could not resolve product photos from the feeder for advert search")
    result = []
    for product in products:
        product._denmart_gallery_image_urls = gallery.get(str(product.id), [])
        product._denmart_durable_image_urls = durable.get(str(product.id), [])
        candidates = product_image_sources(product)
        image_urls = [f"/advertisement/product-photo/{quote(str(product.id), safe='')}/{i}.webp" for i in range(min(8, len(candidates)))]
        if not image_urls and str(product.barcode or "").strip():
            # The endpoint performs an exact-barcode image lookup on demand; do not
            # call an external API for every item on the search-results page.
            image_urls = [f"/advertisement/product-photo/{quote(str(product.id), safe='')}/0.webp"]
        result.append({"id": str(product.id), "name": product.name, "brand": product.brand or "",
                       "barcode": product.barcode or "", "sku": product.sku or "",
                       "image_urls": image_urls, "image_count": len(candidates),
                       "image_url": image_urls[0] if image_urls else ""})
    return jsonify(ok=True, items=result, count=len(result))


@bp.get("/advertisement/product-photo/<product_id>/<int:image_index>.webp")
def advertisement_product_photo(product_id, image_index):
    if image_index < 0 or image_index > 7:
        return ("", 404)
    product = _ad_product_with_gallery(product_id)
    if not product:
        return ("", 404)
    sources = product_image_sources(product)
    chosen = [sources[image_index]] if image_index < len(sources) else []
    from routes.shop import _try_product_image_sources
    response = _try_product_image_sources(product, chosen, cache_seconds=2592000)
    if not isinstance(response, tuple) and getattr(response, "status_code", 200) < 400:
        return response
    return _try_product_image_sources(product, list(getattr(product, "_denmart_durable_image_urls", []) or [])[:8], cache_seconds=2592000)


def _ad_product_with_gallery(product_id):
    product = db.session.get(Product, product_id)
    if not product or product.status != "ACTIVE":
        return None
    try:
        rows = ProductImage.query.filter_by(product_id=product.id).order_by(
            ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.created_at).all()
        product._denmart_durable_image_urls = [str(row.image_url or "").strip() for row in rows if str(row.image_url or "").strip() and getattr(row, "source_type", "") == "denmart-offline-cache"]
        gallery = [str(row.image_url or "").strip() for row in rows if str(row.image_url or "").strip() and getattr(row, "source_type", "") != "denmart-offline-cache"]
        if gallery:
            product._denmart_saved_image_url = gallery[0]
            product._denmart_gallery_image_urls = gallery
    except Exception:
        current_app.logger.exception("Could not read product gallery for advertising")
    try:
        store_rows = StoreProduct.query.filter_by(product_id=product.id).all()
        if store_rows:
            from services.catalogue_feeder import apply_online_feeder_overlay
            business_id = getattr(getattr(store_rows[0], "store", None), "business_id", None)
            apply_online_feeder_overlay(store_rows, business_id)
    except Exception:
        current_app.logger.exception("Could not add supplier image to advertising gallery")
    return product


@bp.post("/advertcontrol/api/zone-link")
@_require_developer
def set_zone_link_mode():
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    payload = request.get_json(silent=True) or {}
    zone = _zone_name(payload.get("zone"))
    if zone == "main":
        return jsonify(ok=False, error="The main advertisement is the master screen and cannot link to itself."), 400
    mode = "main" if str(payload.get("mode") or "independent").lower() == "main" else "independent"
    _put_setting(business.id, f"advert_zone_{zone}_link_mode", mode)
    db.session.commit()
    return jsonify(ok=True, zone=zone, mode=mode,
                   message=("This shop panel now mirrors the main advertisement." if mode == "main" else "This shop panel now uses its own independent campaign."))


@bp.post("/advertcontrol/api/upload-video")
@_require_developer
def upload_ad_video():
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return jsonify(ok=False, error="Choose an MP4 video file first."), 400
    filename = re.sub(r"[^A-Za-z0-9._ -]", "", Path(upload.filename).name).strip()[:150] or "denmart-ad.mp4"
    if not filename.lower().endswith(".mp4"):
        return jsonify(ok=False, error="Upload a real MP4 video. The original file is preserved without re-encoding."), 400
    binary = upload.stream.read(20 * 1024 * 1024 + 1)
    if len(binary) > 20 * 1024 * 1024:
        return jsonify(ok=False, error="Keep the uploaded MP4 at 20 MB or smaller so publishing stays lightweight."), 413
    if len(binary) < 12 or binary[4:8] != b"ftyp":
        return jsonify(ok=False, error="This file does not look like a valid MP4. Choose an exported .mp4 video."), 400
    asset_id = secrets.token_urlsafe(18).replace("-", "").replace("_", "")[:32]
    value = json.dumps({"mime": "video/mp4", "filename": filename, "data": base64.b64encode(binary).decode("ascii")}, separators=(",", ":"))
    _put_setting(business.id, "advert_asset_" + asset_id, value)
    db.session.commit()
    return jsonify(ok=True, asset_id=asset_id, media_name=filename,
                   media_mime="video/mp4", media_url=f"/advertisement/media/{asset_id}",
                   message="MP4 uploaded. Denmart will play and download the original bytes without changing the video.")


@bp.post("/advertcontrol/api/upload-image")
@_require_developer
def upload_ad_image():
    """Store original image bytes (including animated GIF frames) in persistent DB storage."""
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return jsonify(ok=False, error="Choose an image or animated GIF first."), 400
    filename = re.sub(r"[^A-Za-z0-9._ -]", "", Path(upload.filename).name).strip()[:150] or "denmart-ad-image"
    ext = Path(filename).suffix.lower()
    image_types = {
        ".gif": "image/gif", ".png": "image/png", ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg", ".webp": "image/webp", ".avif": "image/avif",
    }
    mime = image_types.get(ext)
    if not mime:
        return jsonify(ok=False, error="Choose an animated GIF, PNG, JPG, WebP or AVIF image."), 400
    binary = upload.stream.read(8 * 1024 * 1024 + 1)
    if len(binary) > 8 * 1024 * 1024:
        return jsonify(ok=False, error="Keep each uploaded image at 8 MB or smaller."), 413
    # Check signatures instead of trusting the filename or browser-supplied MIME.
    valid = False
    if mime == "image/gif":
        valid = binary[:6] in (b"GIF87a", b"GIF89a")
    elif mime == "image/png":
        valid = binary.startswith(b"\x89PNG\r\n\x1a\n")
    elif mime == "image/jpeg":
        valid = binary.startswith(b"\xff\xd8\xff")
    elif mime == "image/webp":
        valid = len(binary) >= 12 and binary[:4] == b"RIFF" and binary[8:12] == b"WEBP"
    elif mime == "image/avif":
        valid = len(binary) >= 16 and binary[4:8] == b"ftyp" and (b"avif" in binary[8:24] or b"avis" in binary[8:24])
    if not valid:
        return jsonify(ok=False, error="The uploaded file does not match a supported image format."), 400
    if len(binary) < 32:
        return jsonify(ok=False, error="The selected image is empty or incomplete."), 400
    asset_id = secrets.token_urlsafe(18).replace("-", "").replace("_", "")[:32]
    value = json.dumps({"mime": mime, "filename": filename, "data": base64.b64encode(binary).decode("ascii")}, separators=(",", ":"))
    _put_setting(business.id, "advert_asset_" + asset_id, value)
    db.session.commit()
    return jsonify(ok=True, asset_id=asset_id, media_name=filename, media_mime=mime,
                   media_url=f"/advertisement/media/{asset_id}",
                   message=("Animated GIF uploaded unchanged; every original frame is preserved." if mime == "image/gif" else "Image uploaded unchanged to persistent campaign storage."))


@bp.post("/advertcontrol/api/upload-audio")
@_require_developer
def upload_ad_audio():
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return jsonify(ok=False, error="Choose an audio file first."), 400
    filename = re.sub(r"[^A-Za-z0-9._ -]", "", Path(upload.filename).name).strip()[:150] or "denmart-background.mp3"
    ext = Path(filename).suffix.lower()
    types = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".ogg": "audio/ogg"}
    if ext not in types:
        return jsonify(ok=False, error="Choose MP3, M4A, AAC, WAV or OGG audio."), 400
    binary = upload.stream.read(10 * 1024 * 1024 + 1)
    if len(binary) > 10 * 1024 * 1024:
        return jsonify(ok=False, error="Keep the background audio at 10 MB or smaller."), 413
    if len(binary) < 512:
        return jsonify(ok=False, error="The audio file is empty or too small to be a valid track."), 400
    mime = types[ext]
    asset_id = secrets.token_urlsafe(18).replace("-", "").replace("_", "")[:32]
    value = json.dumps({"mime": mime, "filename": filename, "data": base64.b64encode(binary).decode("ascii")}, separators=(",", ":"))
    _put_setting(business.id, "advert_audio_" + asset_id, value)
    db.session.commit()
    return jsonify(ok=True, asset_id=asset_id, audio_name=filename, audio_mime=mime,
                   audio_url=f"/advertisement/audio/{asset_id}", message="Background audio saved to Denmart's persistent database storage.")


@bp.get("/advertisement/audio/<asset_id>")
def advertisement_audio(asset_id):
    business = _business()
    asset_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(asset_id or ""))[:80]
    raw = _setting(business.id, "advert_audio_" + asset_id, "") if business and asset_id else ""
    try:
        asset = json.loads(raw) if raw else {}
        binary = base64.b64decode(asset.get("data") or "", validate=True)
    except Exception:
        return ("", 404)
    mime = str(asset.get("mime") or "")
    if not binary or not mime.startswith("audio/"):
        return ("", 404)
    response = send_file(BytesIO(binary), mimetype=mime, as_attachment=False, conditional=True, max_age=31536000)
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@bp.get("/advertisement/media/<asset_id>")
def advertisement_media(asset_id):
    business = _business()
    asset_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(asset_id or ""))[:80]
    raw = _setting(business.id, "advert_asset_" + asset_id, "") if business and asset_id else ""
    try:
        asset = json.loads(raw) if raw else {}
        binary = base64.b64decode(asset.get("data") or "", validate=True)
    except Exception:
        return ("", 404)
    mime = str(asset.get("mime") or "")
    allowed_mimes = {"video/mp4", "image/gif", "image/png", "image/jpeg", "image/webp", "image/avif"}
    if not binary or mime not in allowed_mimes:
        return ("", 404)
    download = request.args.get("download") == "1"
    fallback_name = "denmart-ad.mp4" if mime == "video/mp4" else "denmart-ad-image"
    filename = re.sub(r"[^A-Za-z0-9._ -]", "", Path(str(asset.get("filename") or fallback_name)).name)[:150] or fallback_name
    response = send_file(BytesIO(binary), mimetype=mime, as_attachment=download,
                         download_name=filename if download else None, conditional=True, max_age=31536000)
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@bp.post("/advertcontrol/api/export-mp4")
@_require_developer
def export_ad_mp4():
    upload = request.files.get("file")
    if not upload:
        return jsonify(ok=False, error="The recorded animation did not reach the MP4 exporter."), 400
    data = upload.stream.read(35 * 1024 * 1024 + 1)
    if len(data) > 35 * 1024 * 1024:
        return jsonify(ok=False, error="This recording is too large. Shorten the advert or use fewer/lighter images."), 413
    if not data:
        return jsonify(ok=False, error="The browser returned an empty video recording."), 400
    temp = tempfile.TemporaryDirectory(prefix="denmart-ad-mp4-")
    try:
        source = Path(temp.name) / "recording.webm"
        output = Path(temp.name) / "denmart-advert.mp4"
        source.write_bytes(data)
        try:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            temp.cleanup()
            return jsonify(ok=False, error="The MP4 conversion component is not installed on this deployment. Redeploy the update so the MP4 exporter dependency is installed."), 503
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
               "-c:v", "libx264", "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", "-threads", "2", str(output)]
        done = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=100, check=False)
        if done.returncode != 0 or not output.exists() or output.stat().st_size < 1024:
            temp.cleanup()
            current_app.logger.warning("MP4 video export failed: %s", done.stderr.decode("utf-8", "replace")[-1000:])
            return jsonify(ok=False, error="MP4 conversion failed. The ad preview is unchanged; shorten the campaign or upload an already-exported MP4."), 422
        response = send_file(str(output), mimetype="video/mp4", as_attachment=True,
                             download_name="denmart-advert.mp4", conditional=True, max_age=0)
        response.call_on_close(temp.cleanup)
        response.headers["Cache-Control"] = "no-store"
        return response
    except subprocess.TimeoutExpired:
        temp.cleanup()
        return jsonify(ok=False, error="MP4 export exceeded the server's safe conversion limit. Shorten the ad and retry."), 408
    except Exception:
        temp.cleanup()
        current_app.logger.exception("Could not export Denmart advert as MP4")
        return jsonify(ok=False, error="The MP4 exporter could not finish. The campaign itself is still saved."), 500


@bp.post("/advertcontrol/api/save")
@_require_developer
def save_campaign():
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    payload = request.get_json(silent=True) or {}
    zone = _zone_name(payload.get("zone"))
    campaigns_key, published_key, scheduled_key = _zone_keys(zone)
    try:
        publish = bool(payload.get("publish"))
        force_publish_now = bool(payload.get("force_publish_now"))
        campaign = _valid_campaign(payload.get("campaign"), allow_incomplete_schedule=(not publish or force_publish_now))
        # An uploaded GIF/photo is stored as its original bytes in an existing
        # SystemSetting row. Reject stale references before either draft-save or
        # publish, rather than silently publishing a broken image URL.
        for scene in campaign.get("slides", []):
            scene_media_id = str(scene.get("media_asset_id") or "")
            if scene_media_id:
                stored_raw = _setting(business.id, "advert_asset_" + scene_media_id, "")
                try:
                    stored_asset = json.loads(stored_raw) if stored_raw else {}
                except Exception:
                    stored_asset = {}
                if stored_asset.get("mime") != "video/mp4":
                    raise ValueError("A video attached to one of the scenes is missing or is not a supported MP4. Upload it again before saving or publishing.")
            image_urls = list(scene.get("image_urls") or [])
            image_urls.extend([scene.get("image_url") or ""])
            design = scene.get("design") if isinstance(scene.get("design"), dict) else {}
            for layer in design.get("elements", []):
                if isinstance(layer, dict) and layer.get("type") == "image":
                    image_urls.append(layer.get("image_url") or "")
            for image_url in image_urls:
                match = re.fullmatch(r"/advertisement/media/([A-Za-z0-9_-]{1,80})", str(image_url or "").strip())
                if match and not _setting(business.id, "advert_asset_" + match.group(1), ""):
                    raise ValueError("An uploaded image or GIF referenced by this advert is missing from the database. Upload that image again before saving or publishing.")
        if campaign.get("media_asset_id") and not _setting(business.id, "advert_asset_" + campaign["media_asset_id"], ""):
            raise ValueError("The uploaded MP4 is no longer available. Upload it again before saving this campaign.")
        if campaign.get("audio_asset_id") and not _setting(business.id, "advert_audio_" + campaign["audio_asset_id"], ""):
            raise ValueError("The uploaded background audio is no longer available. Upload it again before saving this campaign.")
        if publish and force_publish_now:
            campaign["schedule_enabled"] = False
            campaign["start_date"] = ""
            campaign["end_date"] = ""
            campaign["daily_start_time"] = ""
            campaign["daily_end_time"] = ""
        live_campaign = _published_campaign(business.id, zone) if publish and campaign.get("schedule_enabled") else None
        same_as_live = bool(live_campaign and str(campaign.get("id")) == str(live_campaign.get("id")))
        if same_as_live:
            # The live ad and its future update need separate IDs so the old
            # screen can remain live before the scheduled start date.
            campaign["id"] = (str(campaign["id"])[:55] + "-scheduled-" + secrets.token_hex(3))[:80]
        raw_campaigns = _campaign_list(business.id, zone)
        if publish and campaign.get("schedule_enabled") and live_campaign:
            if same_as_live:
                # Restore the still-live snapshot in the library if a draft had
                # previously been saved with the same ID.
                found_live = False
                for index, existing in enumerate(raw_campaigns):
                    if str(existing.get("id")) == str(live_campaign.get("id")):
                        raw_campaigns[index] = live_campaign
                        found_live = True
                        break
                if not found_live:
                    raw_campaigns.append(live_campaign)
            elif not any(str(existing.get("id")) == str(live_campaign.get("id")) for existing in raw_campaigns):
                raw_campaigns.append(live_campaign)
        replaced = False
        for index, existing in enumerate(raw_campaigns):
            if str(existing.get("id")) == campaign["id"]:
                raw_campaigns[index] = campaign
                replaced = True
                break
        if not replaced:
            raw_campaigns.append(campaign)
        raw_campaigns = raw_campaigns[-25:]
        _put_setting(business.id, campaigns_key, json.dumps(raw_campaigns, separators=(",", ":")))
        _put_setting(business.id, f"advert_zone_{zone}_last_saved_draft", json.dumps(campaign, separators=(",", ":")))
        saved_ids = {str(item.get("id")) for item in raw_campaigns if isinstance(item, dict)}
        scheduled_campaigns = [item for item in _scheduled_campaigns(business.id, zone)
                               if isinstance(item, dict) and str(item.get("id")) in saved_ids]
        if publish and campaign.get("schedule_enabled"):
            # A scheduled publication must not replace the live campaign before its
            # start date. Keep a separate published schedule list in SystemSetting.
            scheduled_campaigns = [x for x in scheduled_campaigns if str(x.get("id")) != campaign["id"]]
            scheduled_campaigns.append(campaign)
            _put_setting(business.id, scheduled_key, json.dumps(scheduled_campaigns[-25:], separators=(",", ":")))
            message = "Campaign saved to the publishing schedule. The current advert stays live until this date window begins."
            audit_action = "ADVERT_CAMPAIGN_SCHEDULED"
        elif publish:
            published_json = json.dumps(campaign, separators=(",", ":"))
            _put_setting(business.id, published_key, published_json)
            _put_setting(business.id, f"advert_zone_{zone}_last_published_backup", published_json)
            # Immediate publication takes control of the screen now: cancel old
            # schedules already active today, while preserving future campaigns.
            today = _local_today()
            scheduled_campaigns = [x for x in scheduled_campaigns
                                   if str(x.get("id")) != campaign["id"] and not _within_schedule(x, today)]
            _put_setting(business.id, scheduled_key, json.dumps(scheduled_campaigns, separators=(",", ":")))
            message = "Saved and published to the public ad screen."
            audit_action = "ADVERT_CAMPAIGN_PUBLISHED"
        else:
            message = "Draft saved. The public screen changes only when you publish."
            audit_action = "ADVERT_CAMPAIGN_SAVED"
        _audit(audit_action, campaign["id"],
               {"name": campaign["name"], "scenes": len(campaign["slides"]), "theme": campaign["theme"], "zone": zone})
        db.session.commit()
        return jsonify(ok=True, campaign=campaign, publish=publish, scheduled=bool(publish and campaign.get("schedule_enabled")), message=message)
    except Exception as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)[:500]), 400


@bp.post("/advertcontrol/api/delete")
@_require_developer
def delete_campaign():
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    payload = request.get_json(silent=True) or {}
    zone = _zone_name(payload.get("zone"))
    campaigns_key, published_key, scheduled_key = _zone_keys(zone)
    campaign_id = str(payload.get("id") or "")[:80]
    campaigns = _campaign_list(business.id, zone)
    campaign = next((x for x in campaigns if str(x.get("id")) == campaign_id), None)
    if not campaign:
        return jsonify(ok=False, error="Campaign not found."), 404
    if len(campaigns) <= 1:
        return jsonify(ok=False, error="Keep at least one saved campaign."), 400
    campaigns = [x for x in campaigns if str(x.get("id")) != campaign_id]
    _put_setting(business.id, campaigns_key, json.dumps(campaigns, separators=(",", ":")))
    scheduled = [x for x in _scheduled_campaigns(business.id, zone) if str(x.get("id")) != campaign_id]
    _put_setting(business.id, scheduled_key, json.dumps(scheduled, separators=(",", ":")))
    published = _published_campaign(business.id, zone)
    if published.get("id") == campaign_id:
        scheduled_ids = {str(item.get("id")) for item in scheduled}
        fallbacks = [item for item in campaigns if str(item.get("id")) not in scheduled_ids and not item.get("schedule_enabled")]
        replacement = fallbacks[0] if fallbacks else default_campaign(zone)
        _put_setting(business.id, published_key, json.dumps(replacement, separators=(",", ":")))
    published = _published_campaign(business.id, zone)
    scheduled_ids = [str(item.get("id")) for item in scheduled if isinstance(item, dict) and item.get("id")]
    db.session.commit()
    return jsonify(ok=True, campaigns=campaigns, published=published, scheduled_ids=scheduled_ids)


def _local_now():
    try:
        from zoneinfo import ZoneInfo
        timezone_name = current_app.config.get("TIMEZONE", "Africa/Nairobi")
        return datetime.now(ZoneInfo(timezone_name))
    except Exception:
        return datetime.now(timezone.utc)


def _local_today():
    return _local_now().date().isoformat()


def _within_schedule(item, today, current_time=None, weekday=None):
    if not isinstance(item, dict) or not item.get("schedule_enabled"):
        return False
    start_date = str(item.get("start_date") or "")
    end_date = str(item.get("end_date") or "")
    if (start_date and today < start_date) or (end_date and today > end_date):
        return False
    # Legacy date-only checks used by the publish/cancel flow remain date-only.
    if current_time is None:
        return True
    day_names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    allowed_days = item.get("schedule_days")
    if isinstance(allowed_days, list) and allowed_days and weekday is not None:
        if day_names[weekday % 7] not in {str(day).lower()[:3] for day in allowed_days}:
            return False
    start_time = str(item.get("daily_start_time") or "").strip()
    end_time = str(item.get("daily_end_time") or "").strip()
    if not start_time or not end_time:
        return True
    try:
        from datetime import time as clock_time
        start = clock_time.fromisoformat(start_time)
        end = clock_time.fromisoformat(end_time)
        now_time = current_time
        if start <= end:
            return start <= now_time < end
        # Support campaigns crossing midnight, e.g. 22:00–02:00.
        return now_time >= start or now_time < end
    except ValueError:
        return False


def _scheduled_campaigns(business_id, zone="main"):
    _, _, scheduled_key = _zone_keys(zone)
    try:
        data = json.loads(_setting(business_id, scheduled_key, "[]"))
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except Exception:
        current_app.logger.exception("Could not read scheduled advertisement campaigns")
        return []


@bp.post("/advertcontrol/api/schedule/cancel")
@_require_developer
def cancel_schedule():
    business = _business()
    if not business:
        return jsonify(ok=False, error="No Denmart database is configured."), 503
    payload = request.get_json(silent=True) or {}
    zone = _zone_name(payload.get("zone"))
    _, _, scheduled_key = _zone_keys(zone)
    campaign_id = str(payload.get("id") or "")[:80]
    scheduled = _scheduled_campaigns(business.id, zone)
    filtered = [item for item in scheduled if str(item.get("id")) != campaign_id]
    if len(filtered) == len(scheduled):
        return jsonify(ok=False, error="That campaign is not in the publishing schedule."), 404
    _put_setting(business.id, scheduled_key, json.dumps(filtered, separators=(",", ":")))
    # A cancelled schedule remains available as a normal draft, rather than
    # reopening with a checked schedule box that no longer exists.
    campaigns = _campaign_list(business.id, zone)
    for item in campaigns:
        if str(item.get("id")) == campaign_id:
            item["schedule_enabled"] = False
            break
    _put_setting(business.id, _zone_keys(zone)[0], json.dumps(campaigns, separators=(",", ":")))
    _audit("ADVERT_CAMPAIGN_SCHEDULE_CANCELLED", campaign_id, {})
    db.session.commit()
    return jsonify(ok=True, scheduled_ids=[str(item.get("id")) for item in filtered])


def _campaign_for_public(zone="main"):
    zone = _zone_name(zone)
    business = _business()
    if not business:
        return default_campaign(zone)
    if zone != "main" and _zone_link_mode(business.id, zone) == "main":
        return _campaign_for_public("main")
    # The immediately published campaign is the fallback, including before/after
    # a scheduled campaign's window. A scheduled ad can never blank the screen.
    fallback = _prepare_campaign_for_zone(_published_campaign(business.id, zone), zone)
    local_now = _local_now()
    today = local_now.date().isoformat()

    active = []
    for item in _scheduled_campaigns(business.id, zone):
        if _within_schedule(item, today, local_now.time(), local_now.weekday()):
            active.append(item)
    if active:
        # Higher priority wins for overlapping time windows; recency breaks ties.
        active.sort(key=lambda item: (int(item.get("priority") or 0), str(item.get("updated_at") or "")), reverse=True)
        return _prepare_campaign_for_zone(active[0], zone)
    return fallback


@bp.get("/advertisement/current.json")
def current_public_campaign():
    zone = _zone_name()
    business = _business()
    cache_raw = str(_setting(business.id, "advert_cache_enabled", "true") or "true").strip().lower() if business else "true"
    cache_enabled = cache_raw not in {"0", "false", "off", "no", "disabled"}
    response = current_app.response_class(json.dumps({"campaign": _campaign_for_public(zone), "zone": zone,
                                                       "cache_enabled": cache_enabled}), mimetype="application/json")
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@bp.get("/advertisement")
@bp.get("/advertisement/screen")
def public_screen():
    if request.args.get("view") == "advertise":
        business = Business.query.order_by(Business.created_at).first()
        def _setting(keys):
            if not business:
                return ""
            for key in keys:
                row = SystemSetting.query.filter_by(business_id=business.id, key=key).first()
                if row and str(row.value or "").strip():
                    return str(row.value).strip()
            return ""
        phone = (business.phone if business else "") or _setting(("advertising_contact_phone", "advertisement_contact_phone", "public_contact_phone")) or current_app.config.get("PUBLIC_CONTACT_PHONE", "")
        email = (business.email if business else "") or _setting(("advertising_contact_email", "advertisement_contact_email", "public_contact_email")) or current_app.config.get("PUBLIC_CONTACT_EMAIL", "")
        phone_digits = re.sub(r"\D", "", str(phone or ""))
        if phone_digits.startswith("0") and len(phone_digits) >= 9:
            phone_digits = "254" + phone_digits[1:]
        elif phone_digits and not phone_digits.startswith("254"):
            phone_digits = "254" + phone_digits
        response = current_app.make_response(render_template("advertising/advertise_info.html", business=business, phone=phone, whatsapp_phone=phone_digits, email=email))
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return response
    zone = _zone_name()
    campaign = _campaign_for_public(zone)
    response = current_app.make_response(render_template("advertising/screen.html", campaign=campaign, advert_zone=zone))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@bp.get("/advertisement/qr.png")
def advertisement_qr():
    # Use the canonical public origin when configured; otherwise encode this request's
    # host so local/test deployments still get a useful, scannable code.
    base = (current_app.config.get("PUBLIC_BASE_URL") or request.url_root).rstrip("/")
    target = base + "/shop"
    image = qrcode.make(target)
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return send_file(output, mimetype="image/png", max_age=3600)
