from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
import json
import re
import hashlib
from flask import Blueprint, current_app, jsonify, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_, and_
from sqlalchemy.orm import contains_eager
from extensions import csrf, db
from models import Product, ProductAlias, StoreProduct, Sale, SaleItem, InventoryTransaction, now, Store, Customer, Business, SystemSetting, GatewaySmsMessage
from services.search import forgiving_rank, normalize_text
from services.product_images import public_product_image, has_public_product_image

bp = Blueprint("api", __name__, url_prefix="/api")


def safe_product_payload(r, include_stock=False):
    from services.catalogue_feeder import online_barcode
    image_url = public_product_image(r.product)
    price = float(r.selling_price or 0)
    available_quantity = max(0.0, float(r.stock_quantity or 0) - float(r.reserved_quantity or 0))
    can_purchase = bool(price > 0 and available_quantity > 0)
    data = {
        "id": str(r.id), "product_id": str(r.product_id),
        "name": r.product.name or "Product", "brand": r.product.brand or "Everyday essentials",
        "barcode": online_barcode(r.product), "sku": r.product.sku or "",
        "price": str(r.selling_price or 0), "image_url": image_url, "image": image_url,
        "slug": r.product.slug or "",
        "category_id": str(r.product.subcategory_id or r.product.category_id or ""),
        "in_stock": can_purchase, "can_purchase": can_purchase,
    }
    if include_stock:
        data["stock"] = str(r.stock_quantity or 0)
        data["available_quantity"] = available_quantity
    return data




def _gateway_business_for_secret(secret):
    """Resolve an Android gateway key without breaking legacy configured keys."""
    secret = str(secret or "").strip()
    if not secret:
        return None

    configured_values = [
        current_app.config.get("ANDROID_GATEWAY_SHARED_SECRET"),
        current_app.config.get("PAYMENT_GATEWAY_SHARED_SECRET"),
    ]
    for configured in configured_values:
        configured = str(configured or "").strip()
        if configured and secret == configured:
            businesses = Business.query.order_by(Business.created_at).limit(2).all()
            if len(businesses) == 1:
                return businesses[0]

    # New gateway secret.
    setting = SystemSetting.query.filter_by(key="android_gateway_secret", value=secret).first()
    if setting:
        return db.session.get(Business, setting.business_id)

    # Legacy gateway secret kept for compatibility with an existing APK/configuration.
    setting = SystemSetting.query.filter_by(key="payment_gateway_secret", value=secret).first()
    if setting:
        return db.session.get(Business, setting.business_id)
    return None

def _gateway_is_mpesa_message(sender, message):
    raw_sender = re.sub(r"\s+", "", str(sender or "").upper())
    upper = str(message or "").upper()
    if not (raw_sender in {"MPESA", "M-PESA", "SAFARICOM"} or "MPESA" in raw_sender or "SAFARICOM" in raw_sender):
        return False
    if re.search(r"MINI[- ]?STATEMENT|STATEMENT|AIRTIME|DATA BUNDLE|\bBUNDLE\b|WITHDRAW|SENT TO|PAID TO", upper) and "RECEIVED" not in upper:
        return False
    return bool(re.search(r"\bRECEIVED\b", upper))


def _gateway_is_bank_credit_message(sender, message):
    """Recognize incoming-credit alerts from common Kenyan bank SMS senders."""
    raw_sender = re.sub(r"[^A-Z0-9&]+", " ", str(sender or "").upper()).strip()
    upper = re.sub(r"\s+", " ", str(message or "").upper())
    known_bank = any(token in raw_sender for token in (
        "EQUITY", "KCB", "COOP", "CO OPERATIVE", "CO-OP", "ABSA", "NCBA",
        "STANBIC", "STANDARD CHARTERED", "DTB", "DIAMOND TRUST", "FAMILY BANK",
        "I&M", "IM BANK", "SIDIAN", "KINGDOM BANK", "ACCESS BANK", "UBA",
        "CITIBANK", "GULF AFRICAN", "M BANK", "BANK ALERT", "BANKSMS",
    ))
    # Never treat a debit, withdrawal, card purchase, reversal, or outgoing transfer
    # as money received by Denmart.
    if re.search(r"\b(?:DEBITED|DEBIT|WITHDRAWN|WITHDRAWAL|CASH OUT|SENT TO|PAID TO|PURCHASE|REVERS(?:ED|AL)|FAILED|DECLINED|CHARGED)\b", upper):
        return False
    inbound_credit = re.search(
        r"\b(?:CREDITED|CREDIT ALERT|RECEIVED|DEPOSIT(?:ED)?|TRANSFER RECEIVED|FUNDS RECEIVED|ACCOUNT CREDIT)\b",
        upper,
    )
    return bool(known_bank and inbound_credit)


def _gateway_bank_target_matches(business_id, message):
    """Require the bank alert to identify Denmart's configured receiving account.

    General bank credit alerts must never auto-complete an unrelated POS ticket just
    because the amount happens to be the same. Configure the real account number in
    PAY settings; match either the full number or its last four digits next to an
    account identifier in the SMS.
    """
    setting = SystemSetting.query.filter_by(business_id=business_id, key="bank_account_number").first()
    configured = re.sub(r"\D", "", str(setting.value if setting else ""))
    if len(configured) < 6:
        return False
    text = str(message or "")
    account_pattern = r"(?<!\d)" + r"[\s,./-]*".join(re.escape(char) for char in configured) + r"(?!\d)"
    if re.search(account_pattern, text):
        return True
    tail = configured[-4:]
    has_account_context = bool(re.search(r"\b(?:ACCOUNT|A/C|ACCT|ACCOUNTS|TO A/C|TO ACCOUNT|CREDIT ACCOUNT)\b", text, re.I))
    tail_in_message = bool(re.search(rf"(?<!\d){re.escape(tail)}(?!\d)", text))
    return has_account_context and tail_in_message


def _gateway_parse_amount(message):
    text = str(message or "")
    patterns = [
        r"\b(?:received|credited|deposited|deposit)\s+(?:an?\s+)?(?:amount\s+of\s+)?(?:ksh|kshs|kes)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\b",
        r"\b(?:ksh|kshs|kes)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s+(?:has\s+been\s+)?(?:credited|received|deposited)\b",
        r"\b(?:received|credited)\s+(?:a\s+)?(?:ksh|kshs|kes)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\b",
        r"\b(?:ksh|kshs|kes)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s+(?:was\s+)?(?:received|credited)\b",
        r"\b(?:received|credited)\s+([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:ksh|kshs|kes)\b",
        r"\b([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:ksh|kshs|kes)\s+(?:was\s+)?(?:received|credited)\b",
        r"\b(?:ksh|kshs|kes)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.I)
        if m:
            try:
                value = Decimal(m.group(1).replace(",", ""))
                if value > 0:
                    return value
            except InvalidOperation:
                pass
    return None


def _gateway_parse_transaction(message):
    text = str(message or "").upper()
    for pattern in [
        r"(?:^|\s)([A-Z0-9]{8,20})\s+CONFIRMED(?:\.|\s|$)",
        r"\bCONFIRMED[.\s:-]+([A-Z0-9]{8,20})\b",
        r"\bTRANSACTION(?:\s+CODE)?[:\s]+([A-Z0-9]{8,20})\b",
        r"\b(?:RECEIPT|CONFIRMATION)[:\s-]+([A-Z0-9]{8,20})\b",
        r"\b(?:BANK\s+REF(?:ERENCE)?|REFERENCE(?:\s+(?:NO|NUMBER))?|REF(?:\s+(?:NO|NUMBER))?|TRANSACTION\s+(?:ID|NO|NUMBER)|TRX\s*(?:ID|NO)?|UTR|RRN)\s*[:#\- ]+([A-Z0-9]{6,24})\b",
    ]:
        m=re.search(pattern,text)
        if m:
            return m.group(1).strip().upper()
    return None


def _gateway_parse_customer(message):
    """Extract the payer name from common merchant-receipt SMS formats."""
    text = re.sub(r"\s+", " ", str(message or "")).strip()
    m = re.search(r"\b(?:received|credited)\b.*?\b(?:from|by)\s+(.+?)(?=\s+(?:on behalf|for account|account|at\s+\d|on\s+\d|new balance|account balance|balance)\b|$)", text, re.I)
    if not m:
        return ""
    value = m.group(1).strip(" .,-")
    # Strip common customer-provider labels that are not part of the person's name.
    value = re.sub(r"^(?:AIRTEL\s+MONEY|AIRTEL|MPESA|M-PESA|SAFARICOM)\s*[-:–—]?\s*", "", value, flags=re.I)
    # Remove the customer's phone regardless of whether the SMS uses 07..., 01...,
    # +254..., 254..., or the nine-digit Kenyan form.
    value = re.sub(r"(?:\+?254[-\s]?|0)?[17]\d{8}\b.*$", "", value, flags=re.I)
    return re.sub(r"\s+", " ", value).strip(" .,-")[:240]


def _gateway_parse_phone(message):
    """Normalize Kenyan mobile numbers from 0XXXXXXXXX, 254XXXXXXXXX, +254... or 9 digits."""
    text = str(message or "")
    patterns = [
        r"(?<!\d)\+?254[\s-]?([17]\d{8})(?!\d)",
        r"(?<!\d)0([17]\d{8})(?!\d)",
        r"(?<!\d)([17]\d{8})(?!\d)",
    ]
    for pattern in patterns:
        m = re.search(pattern, text)
        if m:
            return "254" + re.sub(r"\D", "", m.group(1))
    return ""


@bp.get("/products/search")
def product_search():
    # Public type-ahead search: use an indexed, token-aware SQL candidate scan,
    # then apply Denmart's field-aware relevance score. Do not load the entire
    # 1,298+ product catalogue into Python on every keystroke.
    q = request.args.get("q", "").strip()[:100]
    store_id = request.args.get("store_id")
    if not store_id:
        store_code = request.args.get("store", "").strip()
        if store_code:
            selected = Store.query.filter_by(code=store_code, is_active=True).first()
            store_id = selected.id if selected else None

    query = (StoreProduct.query.join(Product)
             .options(contains_eager(StoreProduct.product))
             .filter(StoreProduct.is_available.is_(True), StoreProduct.available_online.is_(True),
                     Product.status == "ACTIVE"))
    if store_id:
        query = query.filter(StoreProduct.store_id == store_id)
    category_id = request.args.get("category_id", "").strip()
    if category_id:
        query = query.filter(or_(Product.category_id == category_id, Product.subcategory_id == category_id))

    if q and len(q) >= 2:
        from services.search_indexes import ensure_catalogue_search_indexes
        trigram_available = ensure_catalogue_search_indexes()
        tokens = [word for word in normalize_text(q).split() if len(word) > 1]
        if not tokens:
            tokens = [q]
        token_conditions = []
        for token in tokens[:8]:
            pattern = f"%{token}%"
            alias_ids = db.session.query(ProductAlias.product_id).filter(ProductAlias.alias.ilike(pattern))
            token_conditions.append(or_(
                Product.name.ilike(pattern), Product.brand.ilike(pattern),
                Product.barcode.ilike(pattern), Product.sku.ilike(pattern),
                Product.search_keywords.ilike(pattern), Product.id.in_(alias_ids),
            ))
        narrowed = query.filter(and_(*token_conditions))
        rows = narrowed.order_by(Product.name, Product.id).limit(1200).all()

        # A PostgreSQL trigram fallback catches minor spelling errors without
        # scanning/returning the entire catalogue. SQLite keeps the exact-token path.
        if not rows and db.engine.dialect.name == "postgresql" and trigram_available and len(q) >= 3:
            from sqlalchemy import func as sql_func
            alias_candidate_ids = db.session.query(ProductAlias.product_id).filter(sql_func.similarity(ProductAlias.alias, q) >= 0.20)
            fuzzy = or_(
                sql_func.similarity(Product.name, q) >= 0.16,
                sql_func.similarity(Product.brand, q) >= 0.20,
                sql_func.similarity(Product.search_keywords, q) >= 0.15,
                Product.id.in_(alias_candidate_ids),
            )
            rows = query.filter(fuzzy).order_by(Product.name, Product.id).limit(1200).all()
        if not rows and db.engine.dialect.name != "postgresql":
            # Typo-tolerant ranking is intentionally bounded on SQLite/dev hosts.
            any_token = or_(*token_conditions)
            rows = query.filter(any_token).order_by(Product.name, Product.id).limit(1200).all()
    else:
        rows = query.order_by(Product.name, Product.id).limit(300).all()

    from services.catalogue_feeder import apply_online_feeder_overlay
    business_id = next((r.store.business_id for r in rows if getattr(r, "store", None)), None)
    if not business_id and store_id:
        chosen_store = Store.query.filter_by(id=store_id).first()
        business_id = chosen_store.business_id if chosen_store else None
    apply_online_feeder_overlay(rows, business_id)

    if q:
        aliases_by_product = {}
        ids = [r.product_id for r in rows]
        if ids:
            for alias in ProductAlias.query.filter(ProductAlias.product_id.in_(ids)).all():
                aliases_by_product.setdefault(alias.product_id, []).append(alias.alias)
        rows = forgiving_rank(rows, q, aliases_by_product=aliases_by_product, limit=60)
    else:
        rows = sorted(rows, key=lambda row: (0 if has_public_product_image(row.product) else 1, row.product.name.lower()))[:60]
    return jsonify(items=[safe_product_payload(r) for r in rows])


def cashier_api(fn):
    from functools import wraps
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        from flask import session
        if session.get("portal") != "pos" or not current_user.has_permission("sales.create") or not current_user.store_id:
            return jsonify(error="forbidden"), 403
        return fn(*args, **kwargs)
    return wrapped


@bp.get("/pos/products/search")
@cashier_api
def pos_product_search():
    q = request.args.get("q", "").strip()
    query = StoreProduct.query.join(Product).filter(StoreProduct.is_available.is_(True), StoreProduct.store_id == current_user.store_id, StoreProduct.available_pos.is_(True), Product.status == "ACTIVE")
    rows = query.order_by(Product.name).limit(2000).all()
    if q:
        aliases_by_product = {}
        ids = [r.product_id for r in rows]
        if ids:
            for alias in ProductAlias.query.filter(ProductAlias.product_id.in_(ids)).all():
                aliases_by_product.setdefault(alias.product_id, []).append(alias.alias)
        ranked = forgiving_rank(rows, q, aliases_by_product=aliases_by_product, limit=50)
        # Search relevance comes first; missing/available images do not change matches.
        rows = ranked
    else:
        rows = sorted(rows, key=lambda row: (0 if has_public_product_image(row.product) else 1, row.product.name.lower()))[:50]
    return jsonify(items=[safe_product_payload(r, include_stock=True) for r in rows])


@bp.get("/pos/products/offline-catalogue")
@cashier_api
def pos_offline_catalogue():
    """Paginated, cashier-scoped catalogue sync for offline scan/search. No cost data is exposed."""
    try:
        offset = max(0, min(50000, int(request.args.get("offset", "0"))))
        limit = max(1, min(500, int(request.args.get("limit", "500"))))
    except ValueError:
        return jsonify(error="invalid_page"), 400
    query = StoreProduct.query.join(Product).filter(
        StoreProduct.store_id == current_user.store_id,
        StoreProduct.is_available.is_(True), StoreProduct.available_pos.is_(True), Product.status == "ACTIVE")
    total = query.count()
    rows = query.order_by(Product.name, Product.id).offset(offset).limit(limit).all()
    return jsonify(ok=True, total=total, offset=offset, limit=limit, items=[{
        "id": row.id, "name": row.product.name, "barcode": row.product.barcode or "",
        "price": str(row.selling_price), "stock": str(row.stock_quantity),
        "available": str(max(Decimal("0"), Decimal(str(row.stock_quantity or 0)) - Decimal(str(row.reserved_quantity or 0))))
    } for row in rows])


@csrf.exempt
@bp.route("/payment-gateway/ping", methods=["GET", "POST"])
def android_gateway_ping():
    """Compatibility health endpoint used by the existing Android gateway app."""
    supplied_key = (
        request.args.get("key")
        or request.headers.get("X-Denmart-Gateway-Key")
        or request.headers.get("X-RealMart-Gateway-Key")
        or ""
    ).strip()
    business = _gateway_business_for_secret(supplied_key)
    if not business:
        return jsonify(error="gateway_not_authorized"), 401
    return jsonify(
        ok=True,
        business_id=business.id,
        server_time=now().isoformat(),
        sms_endpoint=url_for("api.android_gateway_sms", _external=True),
    ), 200


@csrf.exempt
@bp.post("/payment-gateway/sms")
@bp.post("/payment-gateway/telemetry")
@bp.post("/mpesa-listener/event")
def android_gateway_sms():
    """Passive Android SMS ingestion. It stores telemetry only; it never changes application records beyond the telemetry mirror."""
    supplied_key = (
        request.args.get("key")
        or request.headers.get("X-Denmart-Gateway-Key")
        or request.headers.get("X-RealMart-Gateway-Key")
        or ""
    ).strip()
    business = _gateway_business_for_secret(supplied_key)
    if not business:
        return jsonify(error="gateway_not_authorized"), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form.to_dict(flat=True)
    if not payload and request.data:
        payload = {"raw_message": request.get_data(as_text=True)}

    event_id = (
        request.headers.get("X-Denmart-Event-Id")
        or request.headers.get("X-RealMart-Event-Id")
        or payload.get("event_id") or payload.get("message_id") or payload.get("sms_id") or payload.get("id") or ""
    ).strip()[:160]
    device_id = (
        request.headers.get("X-Denmart-Gateway-Id")
        or request.headers.get("X-RealMart-Gateway-Id")
        or payload.get("gateway_device_id") or payload.get("device_id") or payload.get("deviceId")
        or payload.get("android_id") or payload.get("imei") or "android-gateway"
    ).strip()[:120]
    raw_message = str(payload.get("raw_message") or payload.get("sms_body") or payload.get("body") or payload.get("receipt") or payload.get("message") or "").strip()
    sender = str(payload.get("sender") or payload.get("originating_address") or payload.get("address") or payload.get("from") or "").strip()[:120]
    source = str(payload.get("source") or "android_sms_telemetry").strip()[:40]
    if not event_id and raw_message:
        fingerprint="|".join([device_id,str(payload.get("sim_slot") or payload.get("sim") or "0"),sender,raw_message,str(payload.get("received_at") or payload.get("timestamp") or payload.get("date") or "")])
        event_id="legacy-"+hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:48]
    if not event_id or not raw_message:
        return jsonify(error="event_id_raw_message_required"), 400

    try:
        sim_slot=int(payload.get("sim_slot") if payload.get("sim_slot") is not None else (payload.get("sim") or 0))
    except (TypeError,ValueError):
        sim_slot=0
    sim_slot=max(0,min(sim_slot,1))
    try:
        raw_received=payload.get("received_at") or payload.get("timestamp") or payload.get("date")
        if raw_received:
            if isinstance(raw_received,(int,float)) or str(raw_received).isdigit():
                value=int(raw_received); value=value/1000 if value>10_000_000_000 else value
                received_at=datetime.fromtimestamp(value,tz=timezone.utc)
            else:
                received_at=datetime.fromisoformat(str(raw_received).strip().replace("Z","+00:00"))
                if received_at.tzinfo is None: received_at=received_at.replace(tzinfo=timezone.utc)
                received_at=received_at.astimezone(timezone.utc)
        else:
            received_at=now()
    except Exception:
        received_at=now()

    existing=GatewaySmsMessage.query.filter_by(business_id=business.id,gateway_device_id=device_id,event_id=event_id).first()
    if existing:
        existing.last_seen_at=now()
        db.session.commit()
        return jsonify(ok=True,duplicate=True,event_id=event_id,telemetry_id=existing.id),200

    mpesa = _gateway_is_mpesa_message(sender, raw_message)
    bank_credit = _gateway_is_bank_credit_message(sender, raw_message)
    bank_target_verified = _gateway_bank_target_matches(business.id, raw_message) if bank_credit else False
    parsed={
        "transaction_code": _gateway_parse_transaction(raw_message),
        "amount": str(_gateway_parse_amount(raw_message) or ""),
        "payer_name": _gateway_parse_customer(raw_message),
        "normalized_phone": _gateway_parse_phone(raw_message),
        "payment_source": "BANK_TRANSFER" if bank_credit else "MPESA" if mpesa else "OTHER",
        "bank_target_verified": bank_target_verified,
    }
    # Some bank SMS templates have no short transaction code. Give such a credit
    # a stable, idempotent receipt key tied to the gateway event rather than dropping it.
    if bank_credit and not parsed["transaction_code"]:
        fingerprint = "|".join([business.id, device_id, event_id, sender, raw_message])
        parsed["transaction_code"] = "BNK" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:20].upper()
    telemetry=GatewaySmsMessage(
        business_id=business.id,
        gateway_device_id=device_id,
        event_id=event_id,
        sim_slot=sim_slot,
        subscription_id=int(payload.get("subscription_id")) if str(payload.get("subscription_id") or "").isdigit() else None,
        source=source,
        sender=sender,
        message=raw_message[:12000],
        received_at=received_at,
        is_mpesa_candidate=mpesa,
        delivery_status="RECEIVED",
        last_seen_at=now(),
        raw_payload={**payload,"raw_message":raw_message,"parsed":parsed},
    )
    db.session.add(telemetry)
    db.session.commit()

    payment_result = None
    if (mpesa or bank_credit) and parsed.get("transaction_code") and parsed.get("amount"):
        try:
            from services.payment_engine import process_gateway_receipt
            payment_result = process_gateway_receipt(
                business_id=business.id,
                transaction_code=parsed.get("transaction_code"),
                amount=parsed.get("amount"),
                payer_name=parsed.get("payer_name"),
                phone=parsed.get("normalized_phone"),
                received_at=received_at,
                device_id=device_id,
                sim_slot=sim_slot,
                sender=sender,
                message=raw_message,
                telemetry_id=telemetry.id,
                is_bank_receipt=bank_credit,
                bank_target_verified=bank_target_verified,
            )
            telemetry.raw_payload = {**(telemetry.raw_payload or {}), "payment": payment_result}
            telemetry.last_seen_at = now()
            db.session.commit()
        except Exception:
            current_app.logger.exception("Gateway payment comparison failed; telemetry was preserved.")
            payment_result = {"classification": "PAYMENT_PROCESSING_ERROR", "matched": False}
    return jsonify(ok=True,telemetry=True,event_id=event_id,telemetry_id=telemetry.id,
                   mpesa_candidate=mpesa,bank_credit_candidate=bank_credit,
                   bank_target_verified=bank_target_verified, parsed=parsed, payment=payment_result),200


@bp.get("/pos/catalogue/cache")
@cashier_api
def pos_catalogue_cache():
    rows = (StoreProduct.query.join(Product)
            .filter(StoreProduct.is_available.is_(True), StoreProduct.store_id == current_user.store_id,
                    StoreProduct.available_pos.is_(True), Product.status == "ACTIVE")
            .order_by(Product.name).limit(min(int(request.args.get("limit", 500)), 1000)).all())
    return jsonify(items=[safe_product_payload(r, include_stock=True) for r in rows])


@bp.get("/pos/products/barcode/<barcode>")
@cashier_api
def pos_barcode(barcode):
    row = StoreProduct.query.join(Product).filter(Product.barcode == barcode, StoreProduct.is_available.is_(True), StoreProduct.store_id == current_user.store_id, StoreProduct.available_pos.is_(True), Product.status == "ACTIVE").first()
    if not row: return jsonify(error="product_not_found"), 404
    return jsonify(safe_product_payload(row, include_stock=True))
