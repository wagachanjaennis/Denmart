from decimal import Decimal, InvalidOperation
from datetime import timezone
import json
from functools import wraps

from flask import Blueprint, flash, redirect, render_template, request, url_for, jsonify
from flask_login import current_user, login_required

from extensions import db, csrf
from models import Business, Store, StoreProduct, PayOrder, PayOrderItem, PayReceipt, PaySettings, PayEvent, User, SystemSetting, now
from services.branding import brand_display_name
from services.payment_engine import (
    create_payment_order,
    enabled_methods,
    get_pay_settings,
    manual_approve,
    set_fulfillment,
    normalize_phone,
    get_pos_sale_for_order,
)
from services.shipping import calculate_delivery_quote

bp = Blueprint("pay", __name__)


def _admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        from flask import session
        if session.get("portal") != "admin" or not current_user.is_authenticated or not current_user.role or current_user.role.name != "OWNER":
            return "Forbidden", 403
        return fn(*args, **kwargs)
    return wrapped


def _default_store_from_items(items):
    ids = []
    for raw in items or []:
        ids.append(str(raw.get("id") or raw.get("store_product_id") or "").strip())
    ids = [x for x in ids if x]
    if not ids:
        return None
    sp = StoreProduct.query.filter(StoreProduct.id.in_(ids)).first()
    return sp.store if sp else None


def _expire(order):
    expires_at = order.expires_at
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    elif expires_at:
        expires_at = expires_at.astimezone(timezone.utc)
    # Keep receipts with an exception in MANUAL_REVIEW until an administrator handles
    # them; otherwise an underpayment/ambiguous receipt could expire out from under review.
    if order.payment_status == "PENDING" and expires_at and expires_at <= now():
        order.payment_status = "EXPIRED"
        order.review_reason = "Payment request expired."
        db.session.add(PayEvent(payment_order_id=order.id, event_type="EXPIRED", source="SYSTEM", note="Payment window expired without approval."))
        db.session.commit()
        return True
    return False


@bp.get("/pay")
def pay_home():
    return redirect(url_for("shop.cart"))


@bp.post("/pay/start")
def start_payment():
    raw_cart = request.form.get("cart_json", "")
    try:
        items = json.loads(raw_cart) if raw_cart else []
    except json.JSONDecodeError:
        items = []
    if not isinstance(items, list) or not items:
        flash("Your basket is empty. Add items before paying.", "error")
        return redirect("/cart")

    store = _default_store_from_items(items)
    if not store or not store.is_active:
        flash("The selected store is not available. Please refresh your basket.", "error")
        return redirect("/cart")

    customer_name = request.form.get("customer_name", "").strip()
    phone = request.form.get("customer_phone", "").strip()
    method = request.form.get("payment_method", "").strip().upper()
    delivery_location = request.form.get("delivery_location", "").strip()[:500]
    distance_raw = request.form.get("delivery_distance_km", "").strip()
    if len(customer_name) < 2:
        flash("Enter the full name registered to the M-PESA number.", "error")
        return redirect("/cart")
    if not normalize_phone(phone):
        flash("Enter a valid Kenyan mobile number, for example 0712345678, 0112345678 or +254712345678.", "error")
        return redirect("/cart")
    if not delivery_location:
        flash("Enter the estate, road, building or pickup point so delivery can be calculated.", "error")
        return redirect("/cart")
    try:
        # The server recalculates the total from current catalogue prices; client prices are never trusted.
        total = Decimal("0")
        clean_items = []
        for raw in items:
            sp_id = str(raw.get("id") or "").strip()
            qty = Decimal(str(raw.get("qty") or 0))
            if not sp_id or qty <= 0:
                raise ValueError("Your basket contains an invalid item.")
            sp = StoreProduct.query.filter_by(id=sp_id, store_id=store.id).first()
            if not sp or not sp.is_available or not sp.available_online:
                raise ValueError("One of the basket items is no longer available online. Refresh your basket and try again.")
            unit_price = Decimal(str(sp.selling_price or 0))
            if unit_price <= 0:
                raise ValueError("One of the basket items has no confirmed price yet and cannot be checked out.")
            available_quantity = Decimal(str(sp.stock_quantity or 0)) - Decimal(str(sp.reserved_quantity or 0))
            if qty > available_quantity:
                raise ValueError("The available quantity for one of your basket items has changed. Update your basket and try again.")
            total += (unit_price * qty).quantize(Decimal("0.01"))
            clean_items.append({"store_product_id": sp_id, "quantity": str(qty)})
        # Distance is an estimate, not a checkout prerequisite. If the customer
        # cannot grant location access or the mart has no saved coordinates,
        # create a provisional quote using 0 km and let the administrator enter
        # the distance/final fee from the pickup point before payment is approved.
        quote = calculate_delivery_quote(store.business_id, store.id, clean_items, distance_raw or "0")
        total = (total + quote["delivery_fee"]).quantize(Decimal("0.01"))
        order = create_payment_order(
            business_id=store.business_id,
            store_id=store.id,
            customer_name=customer_name,
            phone=phone,
            amount=total,
            items=clean_items,
            channel="ONLINE",
            payment_method=method or None,
            delivery_location=delivery_location,
            delivery_distance_km=quote["distance_km"] if distance_raw else None,
            estimated_weight_kg=quote["estimated_weight_kg"],
            packaging_weight_kg=quote["packaging_weight_kg"],
            delivery_fee=quote["delivery_fee"],
        )
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect("/cart")
    except Exception:
        db.session.rollback()
        flash("We could not start the payment. Please refresh the basket and try again.", "error")
        return redirect("/cart")
    return redirect(url_for("pay.approval", token=order.public_token))


@bp.get("/pay/approval/<token>")
def approval(token):
    order = PayOrder.query.filter_by(public_token=token).first_or_404()
    _expire(order)
    items = PayOrderItem.query.filter_by(payment_order_id=order.id).order_by(PayOrderItem.product_name_snapshot).all()
    return render_template("pay/approval.html", order=order, items=items)


@bp.get("/pay/api/<token>")
def approval_api(token):
    order = PayOrder.query.filter_by(public_token=token).first_or_404()
    _expire(order)
    return jsonify(
        ok=True,
        reference=order.reference,
        payment_status=order.payment_status,
        fulfillment_status=order.fulfillment_status,
        expected_amount=str(order.expected_amount),
        delivery_location=order.delivery_location or "",
        delivery_distance_km=str(order.delivery_distance_km) if order.delivery_distance_km is not None else None,
        estimated_weight_kg=str(order.estimated_weight_kg or 0),
        delivery_fee=str(order.delivery_fee or 0),
        paid_amount=str(order.paid_amount) if order.paid_amount is not None else None,
        paid_at=order.paid_at.isoformat() if order.paid_at else None,
        transaction_code=order.mpesa_transaction_code,
        reason=order.review_reason,
        updated_at=(order.paid_at or order.created_at).isoformat() if (order.paid_at or order.created_at) else None,
    )


@bp.get("/control/pay")
@_admin_required
def admin_pay():
    business_id = current_user.business_id
    statuses = ["PENDING", "MANUAL_REVIEW", "PAID", "EXPIRED"]
    rows = (PayOrder.query.filter(PayOrder.business_id == business_id, PayOrder.payment_status.in_(statuses))
            .order_by(PayOrder.created_at.desc()).limit(300).all())
    for row in rows:
        _expire(row)
    # Re-query after expiry changes for the clean current list.
    rows = (PayOrder.query.filter(PayOrder.business_id == business_id)
            .order_by(PayOrder.created_at.desc()).limit(300).all())
    settings = get_pay_settings(business_id)
    saved = {row.key: row.value for row in SystemSetting.query.filter_by(business_id=business_id).all()
             if row.key in {"bank_account_name", "bank_account_number", "bank_payment_instructions"}}
    from services.shipping import shipping_settings
    ship = shipping_settings(business_id)
    recent_receipts = PayReceipt.query.filter_by(business_id=business_id).order_by(PayReceipt.created_at.desc()).limit(80).all()
    return render_template("admin/pay.html", rows=rows, settings=settings, methods=enabled_methods(settings),
                           recent_receipts=recent_receipts, bank_settings=saved, shipping=ship)


@bp.post("/control/pay/settings")
@_admin_required
def save_pay_settings():
    settings = get_pay_settings(current_user.business_id)
    mode = request.form.get("mode", "PAYBILL").upper()
    if mode not in {"PAYBILL", "BUY_GOODS", "BOTH"}:
        flash("Choose PayBill, Buy Goods, or both.", "error")
        return redirect(url_for("pay.admin_pay"))
    settings.mode = mode
    settings.paybill_number = request.form.get("paybill_number", "").strip()[:40] or None
    settings.paybill_account_name = request.form.get("paybill_account_name", "").strip()[:160] or None
    settings.buy_goods_till = request.form.get("buy_goods_till", "").strip()[:40] or None
    settings.display_name = request.form.get("display_name", "Denmart").strip()[:160] or "Denmart"
    settings.instructions = request.form.get("instructions", "").strip()[:500] or "Pay using the payment option shown, then wait for approval."
    settings.updated_at = now()
    db.session.add(settings)
    bank_values = {
        "bank_account_name": request.form.get("bank_account_name", "").strip()[:160],
        "bank_account_number": request.form.get("bank_account_number", "").strip()[:80],
        "bank_payment_instructions": request.form.get("bank_payment_instructions", "").strip()[:1500],
    }
    for key, value in bank_values.items():
        row = SystemSetting.query.filter_by(business_id=current_user.business_id, key=key).first()
        if row:
            row.value = value
            row.updated_at = now()
        else:
            db.session.add(SystemSetting(business_id=current_user.business_id, key=key, value=value, updated_at=now()))
    shipping_values = {
        "shipping_delivery_enabled": "1" if request.form.get("shipping_delivery_enabled") == "1" else "0",
        "shipping_base_fee": request.form.get("shipping_base_fee", "50").strip()[:30],
        "shipping_per_km_fee": request.form.get("shipping_per_km_fee", "20").strip()[:30],
        "shipping_weight_limit_kg": request.form.get("shipping_weight_limit_kg", "10").strip()[:30],
        "shipping_overweight_fee": request.form.get("shipping_overweight_fee", "100").strip()[:30],
        "shipping_packaging_weight_kg": request.form.get("shipping_packaging_weight_kg", "0.25").strip()[:30],
        "shipping_include_packaging_weight": "1" if request.form.get("shipping_include_packaging_weight") == "1" else "0",
        "shipping_charge_overweight": "1" if request.form.get("shipping_charge_overweight") == "1" else "0",
    }
    from decimal import InvalidOperation
    for key, value in shipping_values.items():
        if key.endswith(("base_fee", "per_km_fee", "weight_limit_kg", "overweight_fee", "packaging_weight_kg")):
            try:
                numeric = Decimal(value)
                if not numeric.is_finite() or numeric < 0:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                db.session.rollback()
                flash("Shipping fees and weights must be valid non-negative numbers.", "error")
                return redirect(url_for("pay.admin_pay"))
        row = SystemSetting.query.filter_by(business_id=current_user.business_id, key=key).first()
        if row:
            row.value = value; row.updated_at = now()
        else:
            db.session.add(SystemSetting(business_id=current_user.business_id, key=key, value=value, updated_at=now()))
    db.session.commit()
    flash("PAY, bank-transfer and delivery-pricing settings saved.", "success")
    return redirect(url_for("pay.admin_pay"))


@bp.post("/control/pay/<order_id>/approve")
@bp.post("/control/orders/<order_id>/payment/approve")
@_admin_required
def manual_approve_order(order_id):
    order = PayOrder.query.filter_by(id=order_id, business_id=current_user.business_id).first_or_404()
    reason = request.form.get("reason", "Manual approval by administrator").strip()[:1000] or "Manual approval by administrator"
    try:
        ok, message = manual_approve(order, current_user.id, reason)
        if ok:
            flash(f"{order.reference} approved. It is now in packaging.", "success")
        else:
            flash(message, "error")
    except Exception:
        db.session.rollback()
        flash("Manual approval could not be completed safely. No payment state was changed.", "error")
    return redirect(url_for("pay.admin_pay"))


@bp.post("/control/pay/<order_id>/fulfillment")
@bp.post("/control/orders/<order_id>/fulfillment")
@_admin_required
def fulfillment(order_id):
    order = PayOrder.query.filter_by(id=order_id, business_id=current_user.business_id).first_or_404()
    status = (request.form.get("status") or request.form.get("fulfillment_status") or "").upper()
    try:
        set_fulfillment(order, status, current_user.id)
        flash(f"{order.reference} moved to {status}.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        db.session.rollback()
        flash("Fulfillment update failed safely; no change was saved.", "error")
    return redirect(url_for("pay.admin_pay"))


@bp.post("/control/pay/<order_id>/packaging")
@_admin_required
def save_packaging_quote(order_id):
    """Let staff record the actual packed weight and final delivery price before payment."""
    order = PayOrder.query.filter_by(id=order_id, business_id=current_user.business_id).with_for_update().first_or_404()
    _expire(order)
    if (order.channel or "").upper() != "ONLINE":
        flash("Packing adjustments are only available for online orders.", "error")
        return redirect(url_for("pay.pay_detail", order_id=order.id))
    if order.payment_status != "PENDING" or order.fulfillment_status != "AWAITING_PAYMENT":
        flash("The packing quote is locked once payment is under review or approved. Do not change a customer's amount after payment.", "error")
        return redirect(url_for("pay.pay_detail", order_id=order.id))
    try:
        packed_weight = Decimal(str(request.form.get("packed_weight_kg", "")).strip())
        delivery_fee = Decimal(str(request.form.get("delivery_fee", "")).strip())
        distance_raw = str(request.form.get("delivery_distance_km", "")).strip()
        distance = Decimal(distance_raw) if distance_raw else None
        if (not packed_weight.is_finite() or packed_weight < 0 or
                not delivery_fee.is_finite() or delivery_fee < 0 or
                (distance is not None and (not distance.is_finite() or distance < 0 or distance > Decimal("200")))):
            raise ValueError
    except (InvalidOperation, ValueError, TypeError):
        flash("Packed weight and delivery charge must be valid non-negative numbers; distance must be between 0 and 200 km when entered.", "error")
        return redirect(url_for("pay.pay_detail", order_id=order.id))
    if packed_weight > Decimal("10000") or delivery_fee > Decimal("10000000"):
        flash("The packed weight or delivery charge is too high to save.", "error")
        return redirect(url_for("pay.pay_detail", order_id=order.id))
    items = PayOrderItem.query.filter_by(payment_order_id=order.id).all()
    goods_subtotal = sum((Decimal(str(item.line_total or 0)) for item in items), Decimal("0.00"))
    old = {"weight_kg": str(order.estimated_weight_kg or 0), "delivery_fee": str(order.delivery_fee or 0),
           "delivery_distance_km": str(order.delivery_distance_km) if order.delivery_distance_km is not None else None,
           "expected_amount": str(order.expected_amount)}
    order.estimated_weight_kg = packed_weight.quantize(Decimal("0.001"))
    if distance is not None:
        order.delivery_distance_km = distance.quantize(Decimal("0.01"))
    order.delivery_fee = delivery_fee.quantize(Decimal("0.01"))
    order.expected_amount = (goods_subtotal + order.delivery_fee).quantize(Decimal("0.01"))
    distance_note = f"distance {order.delivery_distance_km} km; " if order.delivery_distance_km is not None else "distance not recorded; "
    note = f"Packing quote updated: packed weight {order.estimated_weight_kg} kg; {distance_note}delivery KES {order.delivery_fee}; total KES {order.expected_amount}."
    order.last_match_note = note
    db.session.add(PayEvent(payment_order_id=order.id, event_type="PACKING_QUOTE_UPDATED", source="ADMIN", actor_user_id=current_user.id, note=note))
    from models import AuditLog
    db.session.add(AuditLog(business_id=order.business_id, user_id=current_user.id, action="ONLINE_PACKING_QUOTE_UPDATED",
        entity_type="PayOrder", entity_id=order.id, old_values=old,
        new_values={"weight_kg": str(order.estimated_weight_kg),
                    "delivery_distance_km": str(order.delivery_distance_km) if order.delivery_distance_km is not None else None,
                    "delivery_fee": str(order.delivery_fee), "expected_amount": str(order.expected_amount)},
        ip_address=(request.headers.get("X-Forwarded-For", request.remote_addr) or "")[:80],
        user_agent=(request.user_agent.string or "")[:1000]))
    db.session.commit()
    flash("Packed weight and final delivery charge saved. The payment page now shows the revised amount.", "success")
    return redirect(url_for("pay.pay_detail", order_id=order.id))


@bp.get("/control/pay/<order_id>")
@_admin_required
def pay_detail(order_id):
    order = PayOrder.query.filter_by(id=order_id, business_id=current_user.business_id).first_or_404()
    _expire(order)
    items = PayOrderItem.query.filter_by(payment_order_id=order.id).all()
    receipt = PayReceipt.query.filter_by(matched_payment_order_id=order.id).order_by(PayReceipt.created_at.desc()).first()
    events = PayEvent.query.filter_by(payment_order_id=order.id).order_by(PayEvent.created_at.desc()).limit(100).all()
    return render_template("admin/pay_detail.html", order=order, items=items, receipt=receipt, events=events)


@csrf.exempt
@bp.post("/api/pos/pay")
@login_required
def pos_create_payment():
    from flask import session
    if session.get("portal") != "pos" or not current_user.is_active or not current_user.business_id or not current_user.store_id or not current_user.has_permission("sales.create"):
        return jsonify(error="forbidden"), 403
    data = request.get_json(silent=True) or {}
    # Prevent repeated clicks/reloads creating duplicate same-amount POS tickets that
    # could make an otherwise legitimate incoming receipt ambiguous.
    active_order = (PayOrder.query.filter_by(business_id=current_user.business_id, store_id=current_user.store_id,
                                              channel="POS", pos_cashier_id=current_user.id)
                    .filter(PayOrder.payment_status.in_(["PENDING", "MANUAL_REVIEW"]))
                    .order_by(PayOrder.created_at.desc()).first())
    if active_order:
        _expire(active_order)
        if active_order.payment_status in {"PENDING", "MANUAL_REVIEW"}:
            return jsonify(error=f"Payment {active_order.reference} is already awaiting a receipt or administrator review. Resolve it before starting another PAY request."), 409
    name = str(data.get("customer_name") or "").strip()[:160]
    phone = str(data.get("customer_phone") or "").strip()[:40]
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        return jsonify(error="cart_empty"), 400
    try:
        total = Decimal("0")
        clean = []
        for raw in items:
            sp_id = str(raw.get("store_product_id") or raw.get("id") or "").strip()
            qty = Decimal(str(raw.get("quantity") or raw.get("qty") or 0))
            if not sp_id or qty <= 0:
                raise ValueError("Invalid basket item.")
            sp = StoreProduct.query.filter_by(id=sp_id, store_id=current_user.store_id).first()
            if not sp or not sp.available_pos or not sp.is_available:
                raise ValueError("One of the selected items is no longer available.")
            available = Decimal(str(sp.stock_quantity or 0)) - Decimal(str(sp.reserved_quantity or 0))
            if available < qty:
                raise ValueError(f"Not enough stock for {sp.product.name}.")
            total += (Decimal(str(sp.selling_price)) * qty).quantize(Decimal("0.01"))
            clean.append({"store_product_id": sp.id, "quantity": str(qty)})
        method = str(data.get("payment_method") or "MPESA").strip().upper()
        order = create_payment_order(
            business_id=current_user.business_id,
            store_id=current_user.store_id,
            customer_name=name,
            phone=phone,
            amount=total,
            items=clean,
            channel="POS",
            payment_method=method,
            pos_cashier_id=current_user.id,
        )
        return jsonify(ok=True, payment_id=order.id, reference=order.reference,
                       amount=str(order.expected_amount), payment_method=order.payment_method,
                       payment_instructions=order.payment_instructions or {},
                       confirmation_message=f"Waiting for a matching receipt of KES {order.expected_amount}.")
    except ValueError as exc:
        db.session.rollback()
        return jsonify(error=str(exc)), 400
    except Exception:
        db.session.rollback()
        return jsonify(error="payment_request_failed"), 500

@bp.get("/api/pos/pay/<payment_id>")
@login_required
def pos_payment_status(payment_id):
    from flask import session
    if session.get("portal") != "pos" or not current_user.is_active or not current_user.business_id or not current_user.store_id or not current_user.has_permission("sales.create"):
        return jsonify(error="forbidden"), 403
    order = PayOrder.query.filter_by(id=payment_id, business_id=current_user.business_id, store_id=current_user.store_id, channel="POS").first_or_404()
    _expire(order)
    sale = get_pos_sale_for_order(order)
    receipts = (PayReceipt.query.filter_by(business_id=order.business_id)
                .order_by(PayReceipt.created_at.desc()).limit(100).all())
    receipt = next((r for r in receipts if r.matched_payment_order_id == order.id
                    or order.id in (r.candidate_payment_order_ids or [])), None)
    payer_name = order.paid_name or (receipt.payer_name if receipt else None)
    if receipt and (receipt.payer_name_normalized or "").upper() in {"MPESA PAYER", "BANK PAYER"} and not order.paid_name:
        payer_name = None
    receipt_amount = receipt.amount if receipt else None
    paid_amount = order.paid_amount if order.paid_amount is not None else receipt_amount
    pay_settings = get_pay_settings(order.business_id, create=False)
    display_name = brand_display_name(pay_settings.display_name if pay_settings else "")
    expected = Decimal(str(order.expected_amount or 0))
    confirmation = ""
    if order.payment_status == "PAID":
        display_payer = payer_name or "Customer"
        confirmation = f"Confirmed: {display_payer} paid KES {Decimal(str(paid_amount or expected)):.2f} to {display_name}. POS sale completed automatically."
    elif order.payment_status == "MANUAL_REVIEW":
        if receipt and receipt.classification == "BANK_ACCOUNT_UNVERIFIED":
            confirmation = (f"A bank credit of KES {Decimal(str(receipt.amount)):.2f} was received, but the destination account could not be confirmed. "
                            "An administrator must verify the account before this sale can complete.")
        elif receipt:
            who = receipt.payer_name or "The payer"
            if (receipt.payer_name_normalized or "").upper() in {"MPESA PAYER", "BANK PAYER"}:
                who = "The payer"
            confirmation = f"{who} sent KES {Decimal(str(receipt.amount)):.2f}; this POS total is KES {expected:.2f}. Administrator review is required before the sale completes."
        else:
            confirmation = "This payment needs administrator review. The basket has not been completed."
    elif order.payment_status == "EXPIRED":
        confirmation = "This payment request expired without a safe matching receipt. Start a new request or ask the administrator to review."
    else:
        route = "bank" if order.payment_method == "BANK_TRANSFER" else "M-PESA"
        confirmation = f"Waiting for an incoming {route} receipt matching KES {expected:.2f}. Matching happens automatically."
    return jsonify(
        ok=True,
        payment_id=order.id,
        reference=order.reference,
        payment_status=order.payment_status,
        fulfillment_status=order.fulfillment_status,
        expected_amount=str(order.expected_amount),
        paid_amount=str(order.paid_amount) if order.paid_amount is not None else None,
        receipt_amount=str(receipt_amount) if receipt_amount is not None else None,
        payer_name=payer_name,
        receipt_sender=receipt.sender if receipt else None,
        transaction_code=order.mpesa_transaction_code or (receipt.transaction_code if receipt else None),
        receipt_number=sale.receipt_number if sale else None,
        confirmation_message=confirmation,
        reason=order.review_reason,
    )

