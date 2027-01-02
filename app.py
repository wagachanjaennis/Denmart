import os
import json
import re
import uuid
from urllib.parse import urlsplit
from datetime import datetime, timezone
from flask import Flask, Blueprint, jsonify, redirect, url_for, request, render_template, current_app, session, send_from_directory
from flask_login import current_user
from config import Config
from extensions import db, migrate, login_manager, csrf
from models import User, Business, SystemError, SystemSetting, Sale, PayOrder, VisitorSession
from services.branding import brand_display_name, brand_display_copy
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_wtf.csrf import CSRFError


def create_app():
    app = Flask(__name__)
    # Render terminates TLS before forwarding requests to Gunicorn. Trust the
    # forwarded proto/host so externally generated URLs stay HTTPS and point at
    # the public service rather than the internal HTTP hop.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config.from_object(Config)
    os.makedirs(os.path.join(app.root_path, "instance"), exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    login_manager.login_view = None
    csrf.init_app(app)

    from routes.auth import bp as auth_bp
    from routes.shop import bp as shop_bp
    from routes.pos import bp as pos_bp
    from routes.admin import bp as admin_bp
    from routes.api import bp as api_bp
    from routes.scan import bp as scan_bp
    from routes.pay import bp as pay_bp
    from routes.control2 import bp as control2_bp
    from routes.dev_admin import bp as developer_admin_bp
    from routes.feeder import bp as feeder_bp
    from routes.advertising import bp as advertising_bp
    from routes.find_images import bp as find_images_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(shop_bp)
    app.register_blueprint(pos_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(scan_bp)
    app.register_blueprint(pay_bp)
    app.register_blueprint(control2_bp)
    app.register_blueprint(developer_admin_bp)
    app.register_blueprint(feeder_bp)
    app.register_blueprint(advertising_bp)
    app.register_blueprint(find_images_bp)

    @app.get("/static/catalogue/<path:catalogue_path>")
    def catalogue_legacy_asset(catalogue_path):
        """Only expose barcode-named product photos from the approved folder."""
        from pathlib import Path
        if not catalogue_path.startswith("by-barcode/"):
            return ("", 404)
        filename = Path(catalogue_path).name
        if filename.upper().startswith("PENDING-") or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.(?:webp|png|jpe?g|avif)", filename, re.IGNORECASE):
            return ("", 404)
        catalogue_root = (Path(app.static_folder or (Path(app.root_path) / "static")) / "catalogue").resolve()
        approved_root = (catalogue_root / "by-barcode").resolve()
        target_path = (catalogue_root / catalogue_path).resolve()
        try:
            target_path.relative_to(approved_root)
        except ValueError:
            return ("", 404)
        if not target_path.is_file() or target_path.stat().st_size <= 0:
            return ("", 404)
        response = send_from_directory(str(catalogue_root), catalogue_path, conditional=True, max_age=604800)
        response.headers["Cache-Control"] = "public, max-age=604800, stale-while-revalidate=2592000"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def configured_public_brand():
        business = Business.query.order_by(Business.created_at).first()
        if not business:
            return "Store"
        setting = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first()
        return brand_display_name(setting.value if setting else "", business.name or "Store")

    @app.get("/llms.txt")
    def llms_txt():
        brand = configured_public_brand()
        body = (f"# {brand}\n\n{brand} is an online retail catalogue and ordering service.\n\n"
                "Public pages: /, /shop, /locations, /sitemap.xml, /robots.txt.\n\n"
                "Private administration, customer and payment pages are not public documentation.\n")
        return (body, 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=300"})

    @app.get("/ai.txt")
    def ai_txt():
        brand = configured_public_brand()
        body = (f"{brand} is an online retail catalogue and ordering service.\n"
                "Public pages: /, /shop, /locations, /sitemap.xml, /robots.txt.\n"
                "Do not crawl private administration, customer or payment pages.\n")
        return (body, 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=300"})

    @app.get("/robots.txt")
    def robots_txt():
        # Discourage indexing of private control routes; this is not a substitute for auth.
        return "User-agent: *\nDisallow: /qaz\nDisallow: /advertcontrol\nDisallow: /advertisement\nDisallow: /control/catalogue-feeder\n", 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=3600"}

    # Service gates are owner-controlled and deliberately leave /qaz available.
    @app.before_request
    def enforce_service_controls():
        # Keep the restricted operator workspace available during storefront or
        # subscription maintenance so the owner can still maintain advertisements.
        if (request.path.startswith(("/qaz", "/advertcontrol")) or request.path.startswith("/static/")
                or request.path in {"/healthz", "/favicon.ico", "/pulse_receiver", "/robots.txt"}):
            return None
        try:
            business = Business.query.order_by(Business.created_at).first()
            if not business:
                return None
            flags = {row.key: row.value for row in SystemSetting.query.filter_by(business_id=business.id).all()
                     if row.key in {"dev_site_mode", "dev_storefront_enabled", "dev_admin_enabled", "dev_pos_enabled"}}
            path = request.path
            site_off = flags.get("dev_site_mode", "0") == "1"
            admin_off = flags.get("dev_admin_enabled", "1") != "1"
            pos_off = flags.get("dev_pos_enabled", "1") != "1"
            storefront_off = flags.get("dev_storefront_enabled", "1") != "1"
            if site_off:
                # Allow sign-in itself. Authenticated owner will land on the reminder
                # page in place of the dashboard; all customer/operations requests pause.
                if path == "/control" and request.method in {"GET", "POST"} and not current_user.is_authenticated:
                    return None
                if path in {"/merchant", "/control2"} and request.method in {"GET", "POST"} and not current_user.is_authenticated:
                    return None
                if current_user.is_authenticated and session.get("portal") == "admin" and path in {"/control", "/control/"}:
                    return render_template("dev_admin/maintenance.html", reason="Subscription reminder: this Denmart service is paused. Please renew the monthly subscription to restore operations."), 503
                # A quiet maintenance page is safer than letting cached data-changing requests run.
                return render_template("dev_admin/maintenance.html", reason="Sorry for the inconvenience. This service is temporarily unavailable. Please contact support."), 503
            if admin_off and (path == "/control" or path.startswith("/control/")):
                # Leave the login form reachable while the dashboard is paused;
                # after a successful sign-in the owner sees the subscription reminder.
                if path == "/control" and request.method in {"GET", "POST"} and not current_user.is_authenticated:
                    return None
                return render_template("dev_admin/maintenance.html", reason="Admin dashboard is temporarily unavailable. Please contact the service provider."), 503
            if pos_off and (path == "/merchant" or path.startswith("/merchant/") or path.startswith("/api/pos/")):
                return render_template("dev_admin/maintenance.html", reason="The till is temporarily unavailable. Sorry for the inconvenience; please try again later."), 503
            if storefront_off and (path in {"/", "/shop", "/cart", "/pay"} or path.startswith("/product/") or path.startswith("/locations") or path.startswith("/pay/")):
                return render_template("dev_admin/maintenance.html", reason="Online shopping is temporarily unavailable. Sorry for the inconvenience; please try again later."), 503
        except Exception:
            current_app.logger.exception("Service availability gate could not read its settings")
        return None

    # Render services sometimes start with `gunicorn app:app` and skip
    # the explicit init_db.py command. Ensure a fresh database cannot
    # crash the public storefront with "no such table" errors.
    if os.getenv("AUTO_INIT_DB", "1") != "0":
        from bootstrap import bootstrap_database
        with app.app_context():
            bootstrap_database()

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, user_id)

    @login_manager.unauthorized_handler
    def unauthorized():
        # The application has two authenticated portals. Route anonymous
        # visitors to the correct login screen instead of relying on a
        # single Flask-Login endpoint that does not exist.
        target = request.args.get("next", "")
        if request.path.startswith("/control2"):
            return redirect(f"/control2?next={request.path}")
        if request.path.startswith("/control") or request.path.startswith("/scan"):
            return redirect(f"/control?next={request.path}")
        return redirect(f"/merchant?next={request.path}")

    @app.before_request
    def record_public_visitor():
        """Count anonymous HTML visits without storing IP addresses or full user agents."""
        if request.method != "GET" or not request.accept_mimetypes.accept_html:
            return None
        path = request.path or "/"
        excluded = (
            "/static/", "/control", "/control2", "/merchant", "/advertcontrol",
            "/advertisement", "/api/", "/scan", "/pay", "/healthz",
            "/pulse_receiver", "/robots.txt", "/sitemap.xml", "/favicon.ico",
        )
        if path.startswith(excluded) or path.startswith("/product-photo/"):
            return None
        try:
            agent = (request.headers.get("User-Agent") or "").lower()
            if any(token in agent for token in ("bot", "crawler", "spider", "preview")):
                return None
            business = Business.query.order_by(Business.created_at).first()
            if not business:
                return None
            visitor_key = session.get("_denmart_visitor_key")
            if not isinstance(visitor_key, str) or not re.fullmatch(r"[a-f0-9]{32}", visitor_key):
                visitor_key = uuid.uuid4().hex
                session["_denmart_visitor_key"] = visitor_key
            device = "tablet" if any(x in agent for x in ("ipad", "tablet")) else (
                "mobile" if any(x in agent for x in ("mobile", "android", "iphone")) else "desktop"
            )
            referrer = request.headers.get("Referer", "")
            source_host = (urlsplit(referrer).hostname or "")[:180] if referrer else ""
            visit = VisitorSession.query.filter_by(
                business_id=business.id, visitor_key=visitor_key
            ).first()
            from datetime import datetime, timezone
            current_time = datetime.now(timezone.utc)
            if visit is None:
                visit = VisitorSession(
                    business_id=business.id, visitor_key=visitor_key,
                    first_path=path[:500], last_path=path[:500],
                    source_host=source_host, device_type=device,
                    first_seen=current_time, last_seen=current_time, pageviews=1,
                )
                db.session.add(visit)
            else:
                visit.last_seen = current_time
                visit.last_path = path[:500]
                visit.pageviews = int(visit.pageviews or 0) + 1
                if source_host and not visit.source_host:
                    visit.source_host = source_host
                visit.device_type = device
            db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.debug("Anonymous visitor tracking was skipped", exc_info=True)
        return None

    @app.context_processor
    def inject_globals():
        business = (current_user.business if current_user.is_authenticated and getattr(current_user, "business", None)
                    else Business.query.first())
        # Fetch all storefront branding settings in one query instead of six
        # separate database round trips on every rendered page.
        setting_keys = {"footer_text", "brand_name", "storefront_announcement",
                        "storefront_sidebar_ad_title", "storefront_sidebar_ad_body",
                        "storefront_sidebar_ad_link", "storefront_gateway_links",
                        "storefront_public_visitors", "storefront_rating_score", "storefront_rating_count",
                        "storefront_review_quote_1", "storefront_review_author_1", "storefront_review_area_1",
                        "storefront_review_quote_2", "storefront_review_author_2", "storefront_review_area_2",
                        "storefront_review_quote_3", "storefront_review_author_3", "storefront_review_area_3"}
        setting_rows = (SystemSetting.query.filter(
            SystemSetting.business_id == business.id, SystemSetting.key.in_(setting_keys)
        ).all() if business else [])
        settings = {row.key: row for row in setting_rows}
        footer_setting = settings.get("footer_text")
        brand_setting = settings.get("brand_name")
        announcement_setting = settings.get("storefront_announcement")
        sidebar_ad_title_setting = settings.get("storefront_sidebar_ad_title")
        sidebar_ad_body_setting = settings.get("storefront_sidebar_ad_body")
        sidebar_ad_link_setting = settings.get("storefront_sidebar_ad_link")
        gateway_setting = settings.get("storefront_gateway_links")
        proof_values = {key: (settings.get(key).value if settings.get(key) else "") for key in setting_keys
                        if key.startswith("storefront_public_visitors") or key.startswith("storefront_rating_") or key.startswith("storefront_review_")}
        try:
            visitors_value = max(0, int(str(proof_values.get("storefront_public_visitors") or "").replace(",", "")))
        except (TypeError, ValueError):
            visitors_value = None
        try:
            rating_value = float(proof_values.get("storefront_rating_score") or 0)
            rating_value = rating_value if 0 < rating_value <= 5 else None
        except (TypeError, ValueError):
            rating_value = None
        try:
            rating_count_value = max(0, int(str(proof_values.get("storefront_rating_count") or "").replace(",", "")))
        except (TypeError, ValueError):
            rating_count_value = None
        storefront_reviews = []
        for index in range(1, 4):
            quote = str(proof_values.get(f"storefront_review_quote_{index}") or "").strip()
            if quote:
                storefront_reviews.append({
                    "quote": quote,
                    "author": str(proof_values.get(f"storefront_review_author_{index}") or "").strip(),
                    "area": str(proof_values.get(f"storefront_review_area_{index}") or "").strip(),
                })
        display_name = brand_display_name(brand_setting.value if brand_setting else "", business.name if business else "Store")
        footer = brand_display_copy(footer_setting.value, display_name) if footer_setting else f"All rights reserved · {display_name} Merchants"
        pending_pos_approvals = pending_pay_approvals = 0
        if request.path.startswith("/control") and current_user.is_authenticated and getattr(current_user, "business_id", None):
            pending_pos_approvals = Sale.query.filter_by(business_id=current_user.business_id, status="PENDING_APPROVAL").count()
            pending_pay_approvals = PayOrder.query.filter(PayOrder.business_id==current_user.business_id,
                PayOrder.payment_status.in_(["PENDING", "MANUAL_REVIEW"])).count()
        from services.product_images import public_product_image, has_public_product_image
        default_gateways = [
            {"name":"Property Finder","description":"Homes, rentals & land","url":"https://trorinovationstech.co.ke/","symbol":"P"},
            {"name":"Schools Finder","description":"Schools & institutions","url":"https://kenyanschools.co.ke/","symbol":"S"},
            {"name":"Travel Finder","description":"Travel, tickets & events","url":"https://travel.trorinovationstech.co.ke/","symbol":"T"},
            {"name":"Cakes & Bakery","description":"Sell cakes and baked goods","url":"mailto:tororinnovations@gmail.com?subject=Sell%20cakes%20with%20us","symbol":"B"},
            {"name":"Sell with us","description":"Become a Denmart partner","url":"mailto:tororinnovations@gmail.com?subject=Become%20a%20partner","symbol":"+"},
        ]
        if gateway_setting is None:
            gateway_links = default_gateways
        else:
            try:
                parsed = json.loads(gateway_setting.value or "[]")
                gateway_links = [item for item in parsed if isinstance(item, dict) and item.get("name") and item.get("url")
                                 and str(item.get("name", "")).strip().casefold() != "denmart furniture"][:12]
            except Exception:
                gateway_links = default_gateways
        announcement_text = (brand_display_copy(announcement_setting.value, display_name)
                             if announcement_setting else "")
        old_announcement = "DENMART SUPERMARKET  •  EVERYDAY ESSENTIALS  •  SHOP ONLINE AT DENMART.CO.KE"
        if not announcement_text or announcement_text.strip().upper() == old_announcement.upper():
            announcement_text = f"{display_name}  •  EVERYDAY ESSENTIALS  •  SHOP ONLINE"
        return {
            "business_name": display_name,
            "business_logo": business.logo_url if business else "",
            "currency": app.config["CURRENCY"],
            "footer_text": footer,
            "storefront_announcement": announcement_text,
            "sidebar_ad_title": brand_display_copy(sidebar_ad_title_setting.value, display_name) if sidebar_ad_title_setting and sidebar_ad_title_setting.value else "",
            "sidebar_ad_body": brand_display_copy(sidebar_ad_body_setting.value, display_name) if sidebar_ad_body_setting and sidebar_ad_body_setting.value else "",
            "sidebar_ad_link": sidebar_ad_link_setting.value if sidebar_ad_link_setting and sidebar_ad_link_setting.value else "/shop",
            "pending_pos_approvals": pending_pos_approvals,
            "pending_pay_approvals": pending_pay_approvals,
            "title": None,
            "product_image_url": public_product_image,
            "has_product_image": has_public_product_image,
            "gateway_links": gateway_links,
            "storefront_public_visitors": visitors_value,
            "storefront_rating_score": rating_value,
            "storefront_rating_count": rating_count_value,
            "storefront_reviews": storefront_reviews,
            "meta_description": f"{display_name} — your neighbourhood supermarket in Toll and Ebenezer Centre, Kimbo, Juja. Shop everyday essentials, fresh food, household care and personal care online in Kenya.",
        }

    @app.after_request
    def apply_single_display_brand(response):
        """Keep rendered visible labels in step with the one configured app name."""
        if response.mimetype not in {"text/html", "text/javascript", "application/javascript", "text/css", "application/json", "application/manifest+json", "application/xml", "text/xml", "text/plain"}:
            return response
        try:
            # Flask serves static JS/CSS with direct passthrough enabled. Turn it
            # off so user-facing text in those assets follows the same Settings name.
            response.direct_passthrough = False
            business = (current_user.business if current_user.is_authenticated and getattr(current_user, "business", None)
                        else Business.query.order_by(Business.created_at).first())
            if not business:
                return response
            brand_row = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first()
            display_name = brand_display_name(brand_row.value if brand_row else "", business.name or "Store")
            alias_row = SystemSetting.query.filter_by(business_id=business.id, key="brand_name_aliases").first()
            aliases = ["Denmart Supermarket", "Denmart", "Toror Mart"]
            if alias_row and alias_row.value:
                try:
                    saved_aliases = json.loads(alias_row.value)
                    if isinstance(saved_aliases, list): aliases.extend(str(value) for value in saved_aliases)
                except (TypeError, ValueError):
                    app.logger.warning("Configured brand alias history is not valid JSON")
            unique_aliases = []
            seen_aliases = set()
            for value in sorted(aliases, key=len, reverse=True):
                value = str(value or "").strip()[:100]
                folded = value.casefold()
                # Do not rewrite an alias contained inside the current configured
                # name itself (for example, a new name that deliberately includes
                # the old brand word).
                if value and folded not in display_name.casefold() and folded not in seen_aliases:
                    seen_aliases.add(folded); unique_aliases.append(re.escape(value))
            body = response.get_data(as_text=True)
            if unique_aliases:
                pattern = re.compile(r"(?<![A-Za-z0-9_.-])(?:" + "|".join(unique_aliases) + r")(?![A-Za-z0-9_.-])", re.IGNORECASE)
                rewritten = pattern.sub(lambda _match: display_name, body)
            else:
                rewritten = body
            if rewritten != body:
                response.set_data(rewritten)
                response.headers.pop("ETag", None)
                response.headers.pop("Last-Modified", None)
                if not response.headers.get("Cache-Control"):
                    response.headers["Cache-Control"] = "public, max-age=300"
        except Exception:
            app.logger.exception("Could not apply configured display name to rendered page")
        return response

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "service": "denmart", "time": datetime.now(timezone.utc).isoformat()}

    # External pulse endpoint is deliberately isolated from CSRF.
    pulse_bp = Blueprint("pulse", __name__)
    @pulse_bp.post("/pulse_receiver")
    @csrf.exempt
    def pulse_receiver():
        return ("", 204)
    app.register_blueprint(pulse_bp)

    def _record_system_error(exc, *, level="ERROR", code=None):
        """Persist an actionable error without ever letting logging break the request."""
        try:
            business_id = current_user.business_id if current_user.is_authenticated else None
            if not business_id:
                row = db.session.query(Business.id).order_by(Business.created_at).first()
                business_id = row[0] if row else None
            message = str(getattr(exc, "description", exc) or "Unexpected application error")[:1000]
            err = SystemError(
                business_id=business_id,
                level=level,
                code=(code or exc.__class__.__name__)[:120],
                message=message,
                path=request.path[:500],
                method=request.method[:20],
                user_id=current_user.id if current_user.is_authenticated else None,
                ip_address=request.headers.get("X-Forwarded-For", request.remote_addr),
                user_agent=request.user_agent.string[:1000],
            )
            db.session.add(err)
            db.session.commit()
        except Exception:
            db.session.rollback()

    @app.errorhandler(404)
    def not_found(exc):
        # Common internet-wide vulnerability scans should receive the same 404 but
        # not drown actionable application failures in the owner health dashboard.
        path = request.path.casefold()
        scan_exact = {"/.env", "/.git", "/.git/head", "/.git/config", "/.ds_store",
                      "/wp-admin/install.php", "/wp-login.php", "/xmlrpc.php",
                      "/server-status", "/server", "/info.php", "/trace.axd",
                      "/actuator/env", "/telescope/requests", "/@vite/env",
                      "/api/gql", "/api/graphql", "/graphql", "/graphql/api",
                      "/v2/_catalog", "/.vscode/sftp.json", "/.well-known/security.txt",
                      "/config.json", "/login.action", "/console", "/console/",
                      "/debug/default/view", "/___proxy_subdomain_cpanel", "/___proxy_subdomain_whm/login"}
        scan_prefixes = ("/wp-content/", "/wp-includes/", "/cms/wp-includes/",
                         "/site/wp-includes/", "/sito/wp-includes/", "/wp2/wp-includes/",
                         "/ecp/current/exporttool/")
        scan_markers = ("/.env", "/.git", "/.vscode/", "/wp-", "/wp/", "/actuator", "/debug", "/__debug__",
                        "/_debugbar", "/_profiler", "/_ignition", "/telescope", "/graphql", "/api/config",
                        "/api/v1/keys", "/api/v1/models", "/phpinfo", "/server-status", "/.well-known/security.txt",
                        "/openapi", "/swagger", "/api/session/properties", "/playground", "/api-keys",
                        "/webhooks", "/settings/developer", "/settings/integrations", "/settings/billing",
                        "/settings/security", "/settings/team", "/billing", "/pricing", "/onboarding",
                        "/organization", "/invite", "/checkout", "/integrations", "/docs", "/admin/")
        is_scan = (path in scan_exact or any(path.startswith(prefix) for prefix in scan_prefixes)
                   or any(marker in path for marker in scan_markers)
                   or path.endswith((".env", ".php", ".axd")))
        if request.path != "/favicon.ico" and not is_scan:
            _record_system_error(exc, level="WARN", code="NOT_FOUND")
        return render_template("errors/not_found.html"), 404

    @app.errorhandler(CSRFError)
    def handle_csrf_error(exc):
        _record_system_error(exc, level="SECURITY", code="CSRF_ERROR")
        if request.path.startswith("/advertcontrol/api/"):
            return jsonify(ok=False, error="Your editor security check expired. Reload the advert control page and submit again."), 400
        if request.path == "/advertcontrol/zone-mode" and request.method == "POST":
            return ("Your advert-control security check expired. Reload the page and try again.", 400)
        if request.path.startswith("/control") and request.method == "POST":
            from flask import flash
            flash("Your admin security token expired. The action was not submitted; refresh the page and try again.", "warning")
            if request.path.startswith("/control/restore"):
                return redirect(url_for("admin.backups"))
            return redirect(url_for("admin.dashboard"))
        return render_template("errors/server_error.html"), 400

    @app.errorhandler(HTTPException)
    def handle_http_error(exc):
        # Public crawlers sometimes POST to the homepage; return 405 but do not
        # treat that unsupported verb as an application-health incident.
        ignored_probe = exc.code == 405 and request.path == "/" and request.method not in {"GET", "HEAD"}
        if exc.code and exc.code >= 400 and request.path not in {"/healthz", "/pulse_receiver", "/favicon.ico"} and not ignored_probe:
            _record_system_error(exc, level="WARN" if exc.code < 500 else "ERROR", code=f"HTTP_{exc.code}")
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc):
        current_app.logger.exception("Unhandled application exception")
        _record_system_error(exc, level="ERROR", code=exc.__class__.__name__)
        return render_template("errors/server_error.html"), 500

    @app.post("/api/client-errors")
    @csrf.exempt
    def client_errors():
        """Accept lightweight browser errors so the health screen also catches JS failures."""
        payload = request.get_json(silent=True) or {}
        message = str(payload.get("message") or "Browser error")[:1000]
        source = str(payload.get("source") or "")[:300]
        line = payload.get("line")
        column = payload.get("column")
        details = message
        if source:
            details += f" · {source}"
        if line is not None:
            details += f" · line {line}:{column or 0}"
        _record_system_error(RuntimeError(details), level="CLIENT", code=str(payload.get("code") or "CLIENT_ERROR"))
        return ("", 204)

    @app.get("/api")
    def api_root():
        return jsonify(error="not_found"), 404

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=app.config["FLASK_ENV"] != "production")
