from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone
import secrets
import json
import base64
import csv
import io
import re
from io import BytesIO
from PIL import Image, ImageOps
from pathlib import Path
from functools import wraps, lru_cache
import requests
from flask import Blueprint, flash, redirect, render_template, request, url_for, Response, current_app, session, send_file, jsonify, after_this_request
from flask_login import current_user, login_required
from sqlalchemy import or_, tuple_, case
from extensions import db
from services.branding import brand_display_name, brand_display_copy
from models import (Product, StoreProduct, PricingRule, PriceHistory, InventoryTransaction, User,
                    AuditLog, Sale, SaleItem, Store, Business, Category, SystemError,
                    Expense, Role, SystemSetting, Permission, Customer, ProductAlias, ProductImage,
                    Supplier, PurchaseOrder, PurchaseOrderItem, GatewaySmsMessage, LoyaltyAccount, LoyaltyTransaction, Shift, PayOrder, ContactMessage, now)
from services.audit import audit
from services.backup_restore import export_database_json, create_sqlite_snapshot, restore_database_json, restore_sqlite_snapshot
from services.search import forgiving_rank
from services.product_images import is_data_image_url, IMAGE_REMOVED_SENTINEL

bp = Blueprint("admin", __name__)
ADMIN_BASE = "/control"


def admin_required(permission=None):
    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapped(*args, **kwargs):
            if session.get("portal") != "admin" or not current_user.is_authenticated or not current_user.role or current_user.role.name != "OWNER":
                return "Forbidden", 403
            if permission and not current_user.has_permission(permission):
                return "Forbidden", 403
            return fn(*args, **kwargs)
        return wrapped
    return decorator



def _uploaded_product_image(file_storage, product_name="Product"):
    """Return a compact square WebP data URL so uploaded photos travel with backups."""
    if not file_storage or not getattr(file_storage, "filename", ""):
        return None
    if not (getattr(file_storage, "mimetype", "") or "").lower().startswith("image/"):
        raise ValueError("Choose a valid image file.")
    raw = file_storage.read()
    if not raw:
        raise ValueError("The image file is empty.")
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Product images must be 8 MB or smaller.")
    try:
        source = Image.open(BytesIO(raw))
        source = ImageOps.exif_transpose(source).convert("RGBA")
        source.thumbnail((760, 760), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (800, 800), "white")
        x = (800 - source.width) // 2
        y = (800 - source.height) // 2
        canvas.paste(source, (x, y), source)
        out = BytesIO()
        canvas.save(out, format="WEBP", quality=82, method=6, optimize=True)
        encoded = base64.b64encode(out.getvalue()).decode("ascii")
        return f"data:image/webp;base64,{encoded}"
    except Exception as exc:
        raise ValueError("The uploaded file is not a readable image.") from exc


def _remote_product_image_data_url(image_url):
    """Cache an administrator-supplied remote photo into the database once."""
    raw = str(image_url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return raw
    try:
        response = requests.get(
            raw, timeout=12, allow_redirects=True,
            headers={"User-Agent": "DenmartAdminImageCache/2026.09", "Accept": "image/*,*/*;q=0.8"},
            stream=True,
        )
        response.raise_for_status()
        content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if not content_type.startswith("image/"):
            raise ValueError("The image URL did not return an image.")
        chunks = []; total = 0
        for chunk in response.iter_content(chunk_size=128 * 1024):
            if not chunk: continue
            total += len(chunk)
            if total > 8 * 1024 * 1024: raise ValueError("The image is larger than 8 MB.")
            chunks.append(chunk)
        source = Image.open(BytesIO(b"".join(chunks)))
        source = ImageOps.exif_transpose(source).convert("RGBA")
        source.thumbnail((760, 760), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (800, 800), "white")
        canvas.paste(source, ((800-source.width)//2, (800-source.height)//2), source)
        out = BytesIO(); canvas.save(out, format="WEBP", quality=82, method=6, optimize=True)
        return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Denmart could not cache that image URL. Upload the exact product photo instead.") from exc


def _set_product_image(product, data_url, source_type="ADMIN_UPLOAD"):
    if not data_url:
        return
    # Uploaded photos are already normalized into a data URL; remote URLs are
    # fetched once so administrator-supplied images remain available with the
    # product record.
    cached = data_url if is_data_image_url(data_url) else _remote_product_image_data_url(data_url)
    product.image_url = cached
    ProductImage.query.filter_by(product_id=product.id).delete(synchronize_session=False)
    db.session.add(ProductImage(
        product_id=product.id, image_url=cached, thumbnail_url=cached,
        alt_text=product.name, source_type=source_type,
        license_info="Cached into the Denmart database by an administrator.", sort_order=0, is_primary=True,
    ))




@bp.get(f"{ADMIN_BASE}/manifest.webmanifest")
def admin_manifest():
    base = request.host_url.rstrip("/")
    business = Business.query.filter_by(id=(current_user.business_id if current_user.is_authenticated else None)).first() if current_user.is_authenticated else Business.query.order_by(Business.created_at).first()
    brand = SystemSetting.query.filter_by(business_id=business.id, key="brand_name").first() if business else None
    label = brand_display_name(brand.value if brand else "")
    return jsonify({"name": f"{label} Control Centre", "short_name": f"{label[:12]} Admin", "start_url": f"{base}/control/",
                    "scope": f"{base}/control/", "display": "standalone", "background_color": "#f5faf7",
                    "theme_color": "#10a37f", "description": f"Installable {label} administration workspace.",
                    "icons": [{"src": f"{base}/static/pwa/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]})


@bp.get(f"{ADMIN_BASE}/sw.js")
def admin_service_worker():
    js = r"""const CACHE='denmart-admin-offline-v3';
const STATIC=CACHE+'-static', PAGES=CACHE+'-pages', IMAGES=CACHE+'-images', DB='denmart-device-v2', STORE='records';
const ASSETS=['/static/css/app.css','/static/js/app.js','/static/js/offline-core.js','/static/pwa/icon.svg','/control/manifest.webmanifest','/control/offline-login'];
async function openDB(){return new Promise((resolve,reject)=>{const r=indexedDB.open(DB,1);r.onupgradeneeded=()=>{if(!r.result.objectStoreNames.contains(STORE))r.result.createObjectStore(STORE,{keyPath:'key'});};r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});}
async function readLocal(key){try{const db=await openDB();return await new Promise((resolve,reject)=>{const r=db.transaction(STORE,'readonly').objectStore(STORE).get(key);r.onsuccess=()=>resolve(r.result?.value);r.onerror=()=>reject(r.error);});}catch(_){return null;}}
async function writeLocal(key,value){try{const db=await openDB();await new Promise((resolve,reject)=>{const tx=db.transaction(STORE,'readwrite');tx.objectStore(STORE).put({key,value,updatedAt:new Date().toISOString()});tx.oncomplete=resolve;tx.onerror=tx.onabort=()=>reject(tx.error);});}catch(_){}}
async function allowedOffline(){const session=await readLocal('offline:session:admin');if(!session||!session.username||Date.now()-Number(session.lastActive||0)>30*60*1000)return false;const owner=await readLocal('offline:cache-owner:admin');const cred=await readLocal('offline:credential:admin:'+session.username);if(!owner||owner.username!==session.username||!cred||!cred.verified||Date.now()-Number(cred.activatedAt||0)>30*24*60*60*1000)return false;await writeLocal('offline:session:admin',{...session,lastActive:Date.now()});return true;}
async function cachePage(request,response){try{if(!response.ok||response.redirected||new URL(response.url).pathname!==new URL(request.url).pathname)return;const body=await response.clone().text();if(!body.includes('<html')&&!body.includes('<!doctype'))return;if(!body.includes('name="offline-access-portal" content="admin"'))return;const match=body.match(/<meta name="offline-access-user" content="([^"]+)"/);if(!match||!match[1])return;const username=match[1].trim().toLocaleLowerCase();const cred=await readLocal('offline:credential:admin:'+username);const pending=await readLocal('offline:pending-credential:admin:'+username);if(!(cred&&cred.verified)&&!(pending&&pending.createdAt&&Date.now()-Number(pending.createdAt)<10*60*1000))return;const owner=await readLocal('offline:cache-owner:admin');const pageCache=await caches.open(PAGES);if(owner&&owner.username&&owner.username!==username){for(const key of await pageCache.keys())await pageCache.delete(key);}await pageCache.put(request,response.clone());}catch(_){}}
async function offlinePage(request){const url=new URL(request.url);const path=url.pathname;if(path==='/control/offline-login')return (await caches.match('/control/offline-login'))||new Response('Offline. Open Denmart online once and sign in to enable this device.',{status:503});if(await allowedOffline()){const cache=await caches.open(PAGES);const hit=await cache.match(request)||await cache.match(url.origin+path);if(hit)return hit;const home=await cache.match('/control')||await cache.match('/control/');if(home)return home;}return (await caches.match('/control/offline-login'))||new Response('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><h1>Denmart Admin offline</h1><p>Connect and sign in once to enable offline access on this device.</p>',{status:503,headers:{'Content-Type':'text/html; charset=utf-8'}});}
self.addEventListener('install',e=>e.waitUntil((async()=>{const c=await caches.open(STATIC);await Promise.all(ASSETS.map(async u=>{try{const r=await fetch(u,{cache:'no-store'});if(r.ok)await c.put(u,r);}catch(_){}}));await self.skipWaiting();})()));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('denmart-admin-')&&k!==STATIC&&k!==PAGES&&k!==IMAGES).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{const req=e.request,u=new URL(req.url);if(req.method!=='GET')return;if(req.destination==='image'){e.respondWith((async()=>{const c=await caches.open(IMAGES);const old=await c.match(req);const refresh=fetch(req).then(async r=>{if(r.ok||r.type==='opaque'){try{await c.put(req,r.clone());}catch(_){}}return r;}).catch(()=>null);if(old){e.waitUntil(refresh);return old;}return await refresh||new Response('',{status:504});})());return;}if(u.origin!==location.origin)return;const asset=req.destination==='style'||req.destination==='script'||req.destination==='font'||['/static/css/app.css','/static/js/app.js','/static/js/offline-core.js','/static/pwa/icon.svg','/control/manifest.webmanifest'].includes(u.pathname);if(asset){e.respondWith((async()=>{const c=await caches.open(STATIC);try{const r=await fetch(req);if(r.ok)c.put(req,r.clone());return r;}catch(_){return await c.match(req,{ignoreSearch:true})||new Response('',{status:503});}})());return;}if(u.pathname==='/control/offline-login'||u.pathname==='/control'||u.pathname.startsWith('/control/')){if(u.pathname==='/control/sw.js')return;e.respondWith((async()=>{try{const r=await fetch(req);if(req.mode==='navigate')await cachePage(req,r);return r;}catch(_){if(req.mode==='navigate')return offlinePage(req);return new Response('Offline. This action needs a connection; entered form data is saved locally as a draft.',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}});}})());}});
"""
    return Response(js, mimetype="application/javascript", headers={"Service-Worker-Allowed": "/control", "Cache-Control": "no-cache"})
@bp.get(f"{ADMIN_BASE}/api/notifications")
@admin_required()
def admin_notifications_api():
    business_id = current_user.business_id
    payments = PayOrder.query.filter(PayOrder.business_id == business_id,
        PayOrder.payment_status.in_(["PENDING", "MANUAL_REVIEW"])).count()
    cash = Sale.query.filter_by(business_id=business_id, status="PENDING_APPROVAL").count()
    return jsonify(ok=True, payments=payments, cash_sales=cash, total=payments + cash)


@bp.get(f"{ADMIN_BASE}/pos-approvals")
@admin_required()
def pos_approvals():
    sales = Sale.query.filter_by(business_id=current_user.business_id, status="PENDING_APPROVAL").order_by(Sale.created_at.desc()).limit(250).all()
    items_by_sale = {sale.id: SaleItem.query.filter_by(sale_id=sale.id).all() for sale in sales}
    cashier_ids = {sale.cashier_id for sale in sales}
    cashiers = {u.id: u.name for u in User.query.filter(User.id.in_(cashier_ids)).all()} if cashier_ids else {}
    stores = {s.id: s.name for s in Store.query.filter(Store.business_id == current_user.business_id).all()}
    return render_template("admin/pos_approvals.html", sales=sales, items_by_sale=items_by_sale, cashiers=cashiers, stores=stores)


@bp.post(f"{ADMIN_BASE}/pos-approvals/<sale_id>/approve")
@admin_required()
def approve_pos_cash_sale(sale_id):
    sale = Sale.query.filter_by(id=sale_id, business_id=current_user.business_id).with_for_update().first_or_404()
    if sale.status != "PENDING_APPROVAL":
        flash("This sale is no longer awaiting approval.", "error"); return redirect(url_for("admin.pos_approvals"))
    items = SaleItem.query.filter_by(sale_id=sale.id).all()
    prepared = []
    for item in items:
        sp = StoreProduct.query.filter_by(store_id=sale.store_id, product_id=item.product_id).with_for_update().first()
        qty = Decimal(str(item.quantity or 0))
        if not sp or Decimal(str(sp.stock_quantity or 0)) < qty or Decimal(str(sp.reserved_quantity or 0)) < qty:
            db.session.rollback(); flash(f"Approval stopped: stock reservation is no longer valid for {item.product_name_snapshot}. No stock was deducted.", "error")
            return redirect(url_for("admin.pos_approvals"))
        prepared.append((item, sp, qty))
    for item, sp, qty in prepared:
        sp.reserved_quantity = Decimal(str(sp.reserved_quantity or 0)) - qty
        sp.stock_quantity = Decimal(str(sp.stock_quantity or 0)) - qty
        db.session.add(InventoryTransaction(store_id=sp.store_id, product_id=sp.product_id, transaction_type="SALE", quantity=-qty,
            unit_cost=sp.cost_price, reference_type="SALE", reference_id=sale.id, notes="Cash sale stock deducted after administrator approval", created_by=current_user.id))
    sale.status = "COMPLETED"; sale.completed_at = now()
    db.session.commit(); audit("POS_CASH_SALE_APPROVED", "Sale", sale.id, new_values={"total": str(sale.total), "approved_by": current_user.name})
    flash(f"Cash sale {sale.receipt_number} approved. Stock deducted and receipt enabled.", "success")
    return redirect(url_for("admin.pos_approvals"))


@bp.post(f"{ADMIN_BASE}/pos-approvals/<sale_id>/reject")
@admin_required()
def reject_pos_cash_sale(sale_id):
    sale = Sale.query.filter_by(id=sale_id, business_id=current_user.business_id).with_for_update().first_or_404()
    if sale.status != "PENDING_APPROVAL":
        flash("This sale is no longer awaiting approval.", "error"); return redirect(url_for("admin.pos_approvals"))
    for item in SaleItem.query.filter_by(sale_id=sale.id).all():
        sp = StoreProduct.query.filter_by(store_id=sale.store_id, product_id=item.product_id).with_for_update().first()
        if sp:
            sp.reserved_quantity = max(Decimal("0"), Decimal(str(sp.reserved_quantity or 0)) - Decimal(str(item.quantity or 0)))
    sale.status = "REJECTED"; sale.completed_at = None
    db.session.commit(); audit("POS_CASH_SALE_REJECTED", "Sale", sale.id, new_values={"total": str(sale.total), "rejected_by": current_user.name})
    flash(f"Cash sale {sale.receipt_number} rejected. Its stock reservation was released.", "success")
    return redirect(url_for("admin.pos_approvals"))


@bp.get(f"{ADMIN_BASE}/daily-report")
@admin_required("reports.view")
def daily_report():
    business_id=current_user.business_id
    brand_row=SystemSetting.query.filter_by(business_id=business_id,key="brand_name").first()
    business_name=brand_display_name(brand_row.value if brand_row else "")
    today_sale=db.func.date(Sale.created_at)==db.func.current_date()
    today_expense=db.func.date(Expense.incurred_at)==db.func.current_date()
    today_inventory=db.func.date(InventoryTransaction.created_at)==db.func.current_date()
    sales=db.session.query(db.func.coalesce(db.func.sum(Sale.total),0)).filter(Sale.business_id==business_id,Sale.status=="COMPLETED",today_sale).scalar() or 0
    expenses=db.session.query(db.func.coalesce(db.func.sum(Expense.amount),0)).filter(Expense.business_id==business_id,today_expense).scalar() or 0
    cogs=db.session.query(db.func.coalesce(db.func.sum((-InventoryTransaction.quantity)*InventoryTransaction.unit_cost),0)).join(Store,Store.id==InventoryTransaction.store_id).filter(Store.business_id==business_id,InventoryTransaction.transaction_type=="SALE",InventoryTransaction.quantity<0,today_inventory).scalar() or 0
    items=db.session.query(db.func.coalesce(db.func.sum(SaleItem.quantity),0)).join(Sale,Sale.id==SaleItem.sale_id).filter(Sale.business_id==business_id,Sale.status=="COMPLETED",today_sale).scalar() or 0
    sales=Decimal(str(sales)); expenses=Decimal(str(expenses)); cogs=Decimal(str(cogs)); items=Decimal(str(items))
    gross=sales-cogs; net=gross-expenses
    return render_template("admin/daily_report.html",business_name=business_name,
                           total_sales=sales,expenses=expenses,cogs=cogs,gross_profit=gross,net_result=net,items=items,report_date=now())


@bp.get(ADMIN_BASE, strict_slashes=False)
@admin_required()
def dashboard():
    business_id=current_user.business_id
    today=db.func.date(Sale.created_at)==db.func.current_date()
    sales_today=db.session.query(db.func.coalesce(db.func.sum(Sale.total),0)).filter(Sale.business_id==business_id,Sale.status=="COMPLETED",today).scalar() or 0
    sales_total=db.session.query(db.func.coalesce(db.func.sum(Sale.total),0)).filter(Sale.business_id==business_id,Sale.status=="COMPLETED").scalar() or 0
    expenses_today=db.session.query(db.func.coalesce(db.func.sum(Expense.amount),0)).filter(Expense.business_id==business_id,db.func.date(Expense.incurred_at)==db.func.current_date()).scalar() or 0
    cogs_today=db.session.query(db.func.coalesce(db.func.sum((-InventoryTransaction.quantity)*InventoryTransaction.unit_cost),0)).join(Store,Store.id==InventoryTransaction.store_id).filter(Store.business_id==business_id,InventoryTransaction.transaction_type=="SALE",InventoryTransaction.quantity<0,today).scalar() or 0
    low_stock=(StoreProduct.query.filter(StoreProduct.stock_quantity<=db.func.coalesce(StoreProduct.reorder_level, 0)).join(Product).join(Store).filter(Store.business_id==business_id).count())
    products_online=(StoreProduct.query.join(Store).filter(Store.business_id==business_id,StoreProduct.is_available.is_(True),StoreProduct.available_online.is_(True)).count())
    unresolved_errors=SystemError.query.filter_by(business_id=business_id,resolved=False).count()
    customers_count=Customer.query.filter_by(business_id=business_id,is_active=True).count()
    staff_count=User.query.filter_by(business_id=business_id,is_active=True).count()
    supplier_count=Supplier.query.filter_by(business_id=business_id,is_active=True).count()
    purchase_open=PurchaseOrder.query.filter(PurchaseOrder.business_id==business_id,PurchaseOrder.status.in_(["DRAFT","ORDERED","PARTIALLY_RECEIVED"])).count()
    reserved_units=db.session.query(db.func.coalesce(db.func.sum(StoreProduct.reserved_quantity),0)).join(Store,Store.id==StoreProduct.store_id).filter(Store.business_id==business_id).scalar() or 0
    inventory_cost_value=db.session.query(db.func.coalesce(db.func.sum(StoreProduct.stock_quantity*StoreProduct.cost_price),0)).join(Store,Store.id==StoreProduct.store_id).filter(Store.business_id==business_id).scalar() or 0
    recent=Sale.query.filter_by(business_id=business_id).order_by(Sale.created_at.desc()).limit(10).all()
    gross_profit_today=Decimal(str(sales_today))-Decimal(str(cogs_today))
    return render_template("admin/dashboard.html",sales_total=Decimal(str(sales_total)),today_sales=Decimal(str(sales_today)),expenses_today=Decimal(str(expenses_today)),gross_profit_today=gross_profit_today,net_result_today=gross_profit_today-Decimal(str(expenses_today)),low_stock=low_stock,products_online=products_online,unresolved_errors=unresolved_errors,customers_count=customers_count,staff_count=staff_count,supplier_count=supplier_count,purchase_open=purchase_open,reserved_units=reserved_units,inventory_cost_value=inventory_cost_value,recent=recent)

@bp.get(f"{ADMIN_BASE}/android-gateway")
@bp.get(f"{ADMIN_BASE}/payment-monitoring")
@admin_required()
def android_gateway_settings():
    """Admin-only connection page for the existing Android SMS gateway.

    This page only exposes the server endpoint/key used by the Android gateway
    to send its live SMS telemetry. It does not alter payment matching logic.
    """
    business_id = current_user.business_id
    setting = SystemSetting.query.filter_by(
        business_id=business_id, key="android_gateway_secret"
    ).first()
    configured = str(
        current_app.config.get("ANDROID_GATEWAY_SHARED_SECRET")
        or current_app.config.get("PAYMENT_GATEWAY_SHARED_SECRET")
        or ""
    ).strip()
    secret = str((setting.value if setting and setting.value else configured) or "").strip()
    if not secret:
        secret = secrets.token_urlsafe(32)
        setting = setting or SystemSetting(business_id=business_id, key="android_gateway_secret")
        setting.value = secret
        db.session.add(setting)
        db.session.commit()

    public_base = str(current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if public_base:
        sms_endpoint = f"{public_base}{url_for('api.android_gateway_sms')}"
        ping_endpoint = f"{public_base}{url_for('api.android_gateway_ping')}"
    else:
        sms_endpoint = url_for("api.android_gateway_sms", _external=True)
        ping_endpoint = url_for("api.android_gateway_ping", _external=True)
    separator = "&" if "?" in sms_endpoint else "?"
    setup_link = f"{sms_endpoint}{separator}key={secret}"
    ping_separator = "&" if "?" in ping_endpoint else "?"
    ping_link = f"{ping_endpoint}{ping_separator}key={secret}"
    return render_template(
        "admin/android_gateway.html",
        setup_link=setup_link,
        ping_link=ping_link,
        secret=secret,
    )


@bp.get(f"{ADMIN_BASE}/live-messages")
@admin_required()
def live_messages():
    since=now()-timedelta(minutes=5)
    messages=GatewaySmsMessage.query.filter_by(business_id=current_user.business_id).order_by(GatewaySmsMessage.received_at.desc()).limit(100).all()
    recent_count=GatewaySmsMessage.query.filter(GatewaySmsMessage.business_id==current_user.business_id,GatewaySmsMessage.received_at>=since).count()
    last_received=messages[0].received_at if messages else None
    return render_template("admin/live_messages.html",messages=messages,recent_count=recent_count,last_received=last_received)

@bp.get(f"{ADMIN_BASE}/api/live-messages")
@admin_required()
def live_messages_api():
    since=now()-timedelta(minutes=5)
    messages=GatewaySmsMessage.query.filter_by(business_id=current_user.business_id).order_by(GatewaySmsMessage.received_at.desc()).limit(100).all()
    rows=[]
    for m in messages:
        parsed=(m.raw_payload or {}).get("parsed") if isinstance(m.raw_payload,dict) else {}
        rows.append({"time":m.received_at.isoformat() if m.received_at else None,"event_id":m.event_id,"device":m.gateway_device_id,"sim":(m.sim_slot or 0)+1,"sender":m.sender or "Unknown sender","message":m.message,"mpesa":bool(m.is_mpesa_candidate),"bank":bool((parsed or {}).get("payment_source") == "BANK_TRANSFER"),"bank_target_verified":bool((parsed or {}).get("bank_target_verified")),"transaction_code":(parsed or {}).get("transaction_code") or "","amount":(parsed or {}).get("amount") or "","payer_name":(parsed or {}).get("payer_name") or "","phone":(parsed or {}).get("normalized_phone") or ""})
    return jsonify(ok=True,recent_count=GatewaySmsMessage.query.filter(GatewaySmsMessage.business_id==current_user.business_id,GatewaySmsMessage.received_at>=since).count(),last_received=(messages[0].received_at.isoformat() if messages and messages[0].received_at else None),messages=rows)

@bp.get(f"{ADMIN_BASE}/products")
@admin_required("products.view")
def products():
    q = request.args.get("q", "").strip()[:160]
    store_id = request.args.get("store_id", "").strip()
    category_id = request.args.get("category_id", "").strip()
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    page_size = 100
    query = StoreProduct.query.join(Product).join(Store).filter(Store.business_id == current_user.business_id)
    if store_id:
        query = query.filter(StoreProduct.store_id == store_id)
    if category_id:
        query = query.filter(Product.category_id == category_id)
    if q:
        pattern = f"%{q}%"
        alias_ids = [x[0] for x in db.session.query(ProductAlias.product_id).filter(ProductAlias.alias.ilike(pattern)).limit(300).all()]
        match_terms = [Product.name.ilike(pattern), Product.brand.ilike(pattern), Product.sku.ilike(pattern), Product.barcode.ilike(pattern), Product.search_keywords.ilike(pattern)]
        if alias_ids:
            match_terms.append(Product.id.in_(alias_ids))
        query = query.filter(or_(*match_terms))
    total_rows = query.count()
    items = query.order_by(Product.name, Store.name).offset((page - 1) * page_size).limit(page_size).all()
    return render_template(
        "admin/products.html", items=items,
        stores=Store.query.filter_by(business_id=current_user.business_id, is_active=True).order_by(Store.name).all(),
        categories=Category.query.filter_by(business_id=current_user.business_id, is_active=True).order_by(Category.sort_order, Category.name).all(),
        q=q, store_id=store_id, category_id=category_id, page=page, page_size=page_size,
        total_rows=total_rows, total_pages=max(1, (total_rows + page_size - 1) // page_size),
    )


@bp.route(f"{ADMIN_BASE}/storefront-order", methods=["GET", "POST"])
@bp.route(f"{ADMIN_BASE}/storefront-editor", methods=["GET", "POST"])
@admin_required("products.edit")
def storefront_order():
    """Preview the live online catalogue and save its per-mart drag/drop order."""
    stores = (Store.query.filter_by(business_id=current_user.business_id, is_active=True)
              .order_by(case((Store.code == "MAIN", 0), (Store.code == "KIMBO", 1), else_=2), Store.name).all())
    store_id = (request.form.get("store_id") if request.method == "POST" else request.args.get("store_id")) or ""
    store = next((item for item in stores if item.id == store_id), None) or (stores[0] if stores else None)
    if not store:
        flash("Create an active mart before arranging the online catalogue.", "error")
        return redirect(url_for("admin.products"))

    from routes.shop import (_storefront_catalogue_order, _has_custom_storefront_order,
                             _attach_saved_product_images, _interleave_catalogue)
    # Include drafts, inactive products and unpriced records so the owner can edit them.
    base_query = StoreProduct.query.join(Product).filter(StoreProduct.store_id == store.id)

    if request.method == "POST":
        try:
            submitted = json.loads(request.form.get("ordered_ids", "[]"))
            if not isinstance(submitted, list) or len(submitted) > 6000 or any(not isinstance(value, str) for value in submitted):
                raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError):
            flash("The new catalogue order could not be read. Please arrange the cards again.", "error")
            return redirect(url_for("admin.storefront_order", store_id=store.id))
        current_rows = base_query.all()
        row_by_id = {row.id: row for row in current_rows}
        clean_ids = []
        seen = set()
        for value in submitted:
            if value in row_by_id and value not in seen:
                clean_ids.append(value); seen.add(value)
        # New products created in another tab are retained at the end, never lost.
        missing_rows = [row for row in current_rows if row.id not in seen]
        missing_rows.sort(key=lambda row: (row.product.name or "").casefold())
        clean_ids.extend(row.id for row in missing_rows)
        for position, row_id in enumerate(clean_ids, start=1):
            row_by_id[row_id].storefront_sort_order = position
        edited = 0
        if request.form.get("universal_edit_save") == "1":
            try:
                for row in current_rows:
                    suffix = row.id
                    product = row.product
                    old_price = Decimal(str(row.selling_price or 0))
                    old_min = Decimal(str(row.minimum_price or 0))
                    old_stock = Decimal(str(row.stock_quantity or 0))
                    def read_decimal(field, current_value, allow_blank=True):
                        raw = request.form.get(field)
                        if raw is None or (allow_blank and not raw.strip()):
                            return current_value, False
                        value = Decimal(raw.strip())
                        if not value.is_finite() or value < 0 or value > Decimal("999999999"):
                            raise ValueError(f"Invalid value in {field.replace('__', ' ')}.")
                        return value, True
                    new_price, price_changed_field = read_decimal(f"selling_price__{suffix}", old_price)
                    new_min, min_field = read_decimal(f"minimum_price__{suffix}", old_min)
                    old_max = Decimal(str(row.maximum_price)) if row.maximum_price is not None else None
                    new_max, max_field = read_decimal(f"maximum_price__{suffix}", old_max)
                    new_stock, stock_field = read_decimal(f"stock_quantity__{suffix}", old_stock)
                    if new_price > 0:
                        if new_min <= 0: new_min = new_price
                        if new_max is None or new_max <= 0: new_max = new_price
                        if not (new_min <= new_price <= new_max):
                            raise ValueError(f"{product.name}: selling price must sit between its minimum and maximum.")
                    row.selling_price = new_price
                    row.minimum_price = new_min
                    row.maximum_price = new_max
                    if stock_field and new_stock != Decimal(str(row.stock_quantity or 0)):
                        delta = new_stock - Decimal(str(row.stock_quantity or 0))
                        row.stock_quantity = new_stock
                        db.session.add(InventoryTransaction(
                            store_id=store.id, product_id=product.id,
                            transaction_type="ADJUSTMENT_IN" if delta > 0 else "ADJUSTMENT_OUT",
                            quantity=abs(delta), unit_cost=Decimal(str(row.cost_price or 0)),
                            reference_type="UNIVERSAL_CATALOGUE_EDIT", reference_id=row.id,
                            notes="Stock quantity changed in Visual Shop Editor universal mode.",
                            created_by=current_user.id,
                        ))
                    elif not stock_field:
                        row.stock_quantity = new_stock
                    if price_changed_field and new_price != old_price:
                        db.session.add(PriceHistory(store_product_id=row.id, old_price=old_price,
                            new_price=new_price, reason="Universal visual shop editor", source="MANUAL",
                            changed_by=current_user.id))
                    upload = request.files.get(f"photo__{suffix}")
                    photo_url = request.form.get(f"photo_url__{suffix}", "").strip()
                    if upload and upload.filename:
                        image_data = _uploaded_product_image(upload, product.name)
                        if image_data: _set_product_image(product, image_data, source_type="ADMIN_UPLOAD")
                    elif photo_url:
                        if not photo_url.startswith("/static/catalogue/new-arrivals/") or ".." in photo_url.split("?")[0].split("/"):
                            raise ValueError(f"{product.name}: select a photo from Denmart's verified photo library or upload one from your device.")
                        image_path = Path(current_app.static_folder or "static") / photo_url.removeprefix("/static/")
                        if not image_path.is_file():
                            raise ValueError(f"The selected photo for {product.name} is no longer available.")
                        _set_product_image(product, photo_url, source_type="ADMIN_GALLERY")
                    # Online selling requires an active product, positive price and
                    # counted stock above reservations. Leave POS availability untouched.
                    product_is_active = str(product.status or "").upper() == "ACTIVE"
                    can_sell_online = (product_is_active and new_price > 0
                                       and new_stock > Decimal(str(row.reserved_quantity or 0)))
                    # Keep the general active flag separate from the online channel:
                    # this edit must not silently switch off an otherwise enabled POS item.
                    row.is_available = bool(product_is_active)
                    row.available_online = bool(can_sell_online)
                    has_change = (new_price != old_price or new_min != old_min or new_max != old_max
                                  or new_stock != old_stock or bool((upload and upload.filename) or photo_url))
                    edited += int(has_change)
                db.session.flush()
            except (ValueError, InvalidOperation) as exc:
                db.session.rollback()
                flash(str(exc), "error")
                return redirect(url_for("admin.storefront_order", store_id=store.id))
        db.session.commit()
        audit("STOREFRONT_PRODUCT_ORDER_UPDATED", "Store", store.id,
              new_values={"ordered_products": len(clean_ids), "universal_products_edited": edited})
        message = f"Saved display order for {store.name}: {len(clean_ids)} products."
        if request.form.get("universal_edit_save") == "1": message += f" Universal edit mode saved changes across {edited} product records."
        flash(message, "success")
        return redirect(url_for("admin.storefront_order", store_id=store.id))

    rows = _storefront_catalogue_order(base_query, store=store).limit(6000).all()
    # Resolve the same saved gallery images and feeder image overrides used by the
    # public catalogue even when a custom order already exists. The visual editor's
    # photo-first automation must not classify a product as imageless merely because
    # its primary photo lives in ProductImage or the active feeder cache.
    rows = _attach_saved_product_images(rows)
    from services.catalogue_feeder import apply_online_feeder_overlay
    rows = apply_online_feeder_overlay(rows, store.business_id)
    if not _has_custom_storefront_order(store):
        # Before the first manual save, match the same family mix used on each
        # 60-item storefront page and the infinite-scroll endpoint.
        storefront_sequence = []
        for offset in range(0, len(rows), 60):
            storefront_sequence.extend(_interleave_catalogue(rows[offset:offset + 60]))
        rows = storefront_sequence
    from services.new_arrivals import list_arrival_photos
    arrival_photos = list_arrival_photos(current_app.root_path)
    return render_template("admin/storefront_order.html", stores=stores, store=store, rows=rows, arrival_photos=arrival_photos)


@bp.post(f"{ADMIN_BASE}/new-arrivals/register-all")
@admin_required("products.create")
def register_all_new_arrivals():
    """Create searchable, disabled Product + StoreProduct drafts for all bundled arrival photos."""
    from services.new_arrivals import (
        ARRIVAL_ALIAS_TYPE, ARRIVAL_STATIC_PREFIX, arrival_alias,
        default_arrival_name, list_arrival_photos,
    )

    store_id = request.form.get("store_id", "").strip()
    store = Store.query.filter_by(id=store_id, business_id=current_user.business_id, is_active=True).first()
    if not store:
        flash("Choose an active mart before registering the arrival products.", "error")
        return redirect(url_for("admin.new_arrivals"))

    created = 0
    linked = 0
    photos = list_arrival_photos(current_app.root_path)
    try:
        for number, filename in enumerate(photos, start=1):
            marker = arrival_alias(filename)
            asset_link = (ProductAlias.query.join(Product, Product.id == ProductAlias.product_id)
                          .join(StoreProduct, StoreProduct.product_id == Product.id)
                          .join(Store, Store.id == StoreProduct.store_id)
                          .filter(Store.business_id == current_user.business_id,
                                  ProductAlias.alias == marker,
                                  ProductAlias.alias_type == ARRIVAL_ALIAS_TYPE).first())
            product = db.session.get(Product, asset_link.product_id) if asset_link else None

            # Recognise a product already linked by its exact bundled photo.
            if not product:
                product = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                           .join(Store, Store.id == StoreProduct.store_id)
                           .filter(Store.business_id == current_user.business_id,
                                   Product.image_url == ARRIVAL_STATIC_PREFIX + filename).first())

            if not product:
                name = default_arrival_name(filename, number)
                base = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or f"new-arrival-{number}"
                slug = f"{base}-arrival-{number}"
                suffix = 2
                while Product.query.filter_by(slug=slug).first():
                    slug = f"{base}-arrival-{number}-{suffix}"
                    suffix += 1
                product = Product(
                    name=name, slug=slug, image_url=ARRIVAL_STATIC_PREFIX + filename,
                    unit="unit", pack_size="unit", status="ACTIVE",
                    search_keywords=f"{name.casefold()} new product {number} new arrival",
                )
                db.session.add(product)
                db.session.flush()
                created += 1
            else:
                linked += 1
                if not product.image_url:
                    product.image_url = ARRIVAL_STATIC_PREFIX + filename

            store_product = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).first()
            if not store_product:
                store_product = StoreProduct(
                    store_id=store.id, product_id=product.id,
                    cost_price=Decimal("0"), selling_price=Decimal("0"),
                    minimum_price=Decimal("0"), maximum_price=None,
                    stock_quantity=Decimal("0"), reserved_quantity=Decimal("0"),
                    reorder_level=Decimal("0"), is_available=False,
                    available_online=False, available_pos=False,
                )
                db.session.add(store_product)

            # A permanent asset marker links this exact image to its DB product.
            if not ProductAlias.query.filter_by(product_id=product.id, alias=marker, alias_type=ARRIVAL_ALIAS_TYPE).first():
                db.session.add(ProductAlias(product_id=product.id, alias=marker, alias_type=ARRIVAL_ALIAS_TYPE))
            # Preserve the former generic identifiers as searchable aliases, too.
            generic_aliases = (f"New Product {number}", f"New Arrival {number}")
            for generic_alias in generic_aliases:
                if not ProductAlias.query.filter_by(product_id=product.id, alias=generic_alias, alias_type="SEARCH").first():
                    db.session.add(ProductAlias(product_id=product.id, alias=generic_alias, alias_type="SEARCH"))
            if product.name and not ProductAlias.query.filter_by(product_id=product.id, alias=product.name, alias_type="SEARCH").first():
                db.session.add(ProductAlias(product_id=product.id, alias=product.name, alias_type="SEARCH"))

        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Could not register all new-arrival products")
        flash("The arrival import could not be completed. No partial changes were saved; check the application log.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))

    audit("NEW_ARRIVALS_REGISTERED", "Store", store.id, new_values={
        "photos": len(photos), "created_products": created, "already_linked": linked,
    })
    flash(f"Registered {len(photos)} arrival photos: {created} new product records created and {linked} already linked. All are drafts with no invented price or stock. Search by the product name or ‘New Product 1’ in Products.", "success")
    return redirect(url_for("admin.products", q="New arrival", store_id=store.id))


@bp.get(f"{ADMIN_BASE}/new-arrivals")
@admin_required("products.view")
def new_arrivals():
    """Review each bundled arrival photo and connect it to a searchable product."""
    from services.new_arrivals import build_arrival_cards

    q = request.args.get("q", "").strip()[:160].casefold()
    store_id = request.args.get("store_id", "").strip()
    stores = Store.query.filter_by(business_id=current_user.business_id, is_active=True).order_by(Store.name).all()
    if not any(store.id == store_id for store in stores):
        store_id = stores[0].id if stores else ""
    all_cards = build_arrival_cards(current_app.root_path, current_user.business_id, store_id)
    linked_count = sum(1 for card in all_cards if card["product"])
    pending_count = sum(1 for card in all_cards if not card["product"])
    cards = all_cards
    if q:
        cards = [card for card in all_cards if q in card["filename"].casefold()
                 or q in f"new product {card['number']}"
                 or (card["product"] and any(q in str(value or "").casefold() for value in
                     (card["product"].name, card["product"].brand, card["product"].barcode, card["product"].sku)))]
    return render_template(
        "admin/new_arrivals.html", items=cards, stores=stores, categories=Category.query.filter_by(
            business_id=current_user.business_id, is_active=True).order_by(Category.sort_order, Category.name).all(),
        q=request.args.get("q", "").strip()[:160], store_id=store_id,
        total_count=len(all_cards), linked_count=linked_count, pending_count=pending_count,
    )


@bp.post(f"{ADMIN_BASE}/new-arrivals/<filename>/create")
@admin_required("products.create")
def create_product_from_arrival(filename):
    """Create or connect a real Product/StoreProduct record from a bundled photo."""
    from services.new_arrivals import (
        ARRIVAL_ALIAS_TYPE, ARRIVAL_STATIC_PREFIX, arrival_alias, list_arrival_photos,
    )

    if filename not in list_arrival_photos(current_app.root_path):
        return "Not found", 404
    name = request.form.get("name", "").strip()[:240]
    brand = request.form.get("brand", "").strip()[:160] or None
    barcode = re.sub(r"\s+", "", request.form.get("barcode", "")).strip()[:80] or None
    sku = request.form.get("sku", "").strip()[:80] or None
    category_id = request.form.get("category_id", "").strip() or None
    store_id = request.form.get("store_id", "").strip()
    raw_price = request.form.get("selling_price", "").strip()
    raw_cost = request.form.get("cost_price", "").strip()
    raw_stock = request.form.get("stock_quantity", "").strip()
    if not name:
        flash("Enter a product name before saving this arrival.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store_id))

    store = Store.query.filter_by(id=store_id, business_id=current_user.business_id, is_active=True).first()
    if not store:
        flash("Choose an active mart before saving the product.", "error")
        return redirect(url_for("admin.new_arrivals"))
    if category_id and not Category.query.filter_by(
        id=category_id, business_id=current_user.business_id, is_active=True
    ).first():
        flash("Choose a valid category.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    try:
        price = Decimal(raw_price) if raw_price else Decimal("0")
        cost = Decimal(raw_cost) if raw_cost else Decimal("0")
        quantity = Decimal(raw_stock) if raw_stock else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        flash("Enter valid numbers for selling price, cost and quantity.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    if not all(value.is_finite() for value in (price, cost, quantity)) or price < 0 or cost < 0 or quantity < 0:
        flash("Prices and opening stock must be finite, non-negative numbers.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    if price > 0 and cost > 0 and price <= cost:
        flash("Selling price must be above cost price.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    if price == 0 and cost > 0:
        flash("Enter a selling price before saving a cost price. Leave both blank for an unpriced draft.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    asset_alias = arrival_alias(filename)
    asset_link = ProductAlias.query.filter_by(alias=asset_alias, alias_type=ARRIVAL_ALIAS_TYPE).first()
    product = db.session.get(Product, asset_link.product_id) if asset_link else None
    barcode_product = Product.query.filter_by(barcode=barcode).first() if barcode else None
    if product and barcode_product and product.id != barcode_product.id:
        flash("That barcode already belongs to a different product. Check the code before continuing.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    if not product:
        product = barcode_product
    if product and barcode_product and re.fullmatch(r"New Product \d+", name, flags=re.IGNORECASE):
        name = product.name

    if sku:
        sku_product = Product.query.filter_by(sku=sku).first()
        if sku_product and (product is None or sku_product.id != product.id):
            flash("That SKU is already assigned to another product.", "error")
            return redirect(url_for("admin.new_arrivals", store_id=store.id))

    if product:
        foreign_link = (StoreProduct.query.join(Store, Store.id == StoreProduct.store_id)
                        .filter(StoreProduct.product_id == product.id, Store.business_id != current_user.business_id).first())
        if foreign_link:
            flash("That barcode is attached to another business catalogue and cannot be changed here.", "error")
            return redirect(url_for("admin.new_arrivals", store_id=store.id))
        # The administrator has explicitly supplied the correct name for this photo.
        product.name = name
        product.brand = brand or product.brand
        if category_id:
            product.category_id = category_id
        if barcode:
            conflict = Product.query.filter(Product.barcode == barcode, Product.id != product.id).first()
            if conflict:
                flash("That barcode already belongs to another product.", "error")
                return redirect(url_for("admin.new_arrivals", store_id=store.id))
            product.barcode = barcode
        if sku:
            product.sku = sku
        if not product.image_url:
            product.image_url = ARRIVAL_STATIC_PREFIX + filename
        product.search_keywords = " ".join(x for x in [name.lower(), (product.brand or "").lower()] if x)
    else:
        from seed import slugify
        base_slug = slugify(name) or "product"
        slug, number = base_slug, 2
        while Product.query.filter_by(slug=slug).first():
            slug = f"{base_slug}-{number}"
            number += 1
        product = Product(
            name=name, slug=slug, brand=brand, category_id=category_id, barcode=barcode, sku=sku,
            unit="unit", pack_size="unit", image_url=ARRIVAL_STATIC_PREFIX + filename,
            status="ACTIVE", search_keywords=" ".join(x for x in [name.lower(), (brand or "").lower()] if x),
        )
        db.session.add(product)
        db.session.flush()

    store_product = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).with_for_update().first()
    effective_cost = cost if raw_cost else (Decimal(str(store_product.cost_price or 0)) if store_product else cost)
    effective_price = price if price > 0 else (Decimal(str(store_product.selling_price or 0)) if store_product else Decimal("0"))
    if (effective_price > 0 and effective_cost > 0 and effective_price <= effective_cost) or (effective_price == 0 and effective_cost > 0):
        db.session.rollback()
        flash("Selling price must be above this mart's cost price. Leave both price fields blank for an unpriced draft.", "error")
        return redirect(url_for("admin.new_arrivals", store_id=store.id))
    if not store_product:
        store_product = StoreProduct(
            store_id=store.id, product_id=product.id, cost_price=cost, selling_price=price,
            minimum_price=price, maximum_price=(price * Decimal("1.30") if price > 0 else None),
            stock_quantity=Decimal("0"), reserved_quantity=Decimal("0"), reorder_level=Decimal("5"),
            is_available=price > 0, available_online=price > 0, available_pos=price > 0,
        )
        db.session.add(store_product)
        db.session.flush()
    else:
        old_price = Decimal(str(store_product.selling_price or 0))
        if price > 0 and price != old_price:
            db.session.add(PriceHistory(
                store_product_id=store_product.id, old_price=old_price, new_price=price,
                reason="Price set while identifying a new arrival", source="NEW_ARRIVAL_SETUP",
                changed_by=current_user.id,
            ))
            store_product.selling_price = price
            store_product.minimum_price = price
            store_product.maximum_price = price * Decimal("1.30")
            store_product.is_available = True
            store_product.available_online = True
            store_product.available_pos = True
        if raw_cost:
            store_product.cost_price = cost

    if quantity > 0:
        store_product.stock_quantity = Decimal(str(store_product.stock_quantity or 0)) + quantity
        db.session.add(InventoryTransaction(
            store_id=store.id, product_id=product.id, transaction_type="OPENING_STOCK" if store_product.stock_quantity == quantity else "ADJUSTMENT_IN",
            quantity=quantity, unit_cost=store_product.cost_price, reference_type="NEW_ARRIVAL_SETUP",
            reference_id=store_product.id, notes="Opening stock entered while identifying a new arrival",
            created_by=current_user.id,
        ))

    if not ProductAlias.query.filter_by(product_id=product.id, alias=name, alias_type="SEARCH").first():
        db.session.add(ProductAlias(product_id=product.id, alias=name, alias_type="SEARCH"))
    if not ProductAlias.query.filter_by(product_id=product.id, alias=asset_alias, alias_type=ARRIVAL_ALIAS_TYPE).first():
        db.session.add(ProductAlias(product_id=product.id, alias=asset_alias, alias_type=ARRIVAL_ALIAS_TYPE))
    from services.catalogue_feeder import mark_local_override
    mark_local_override(current_user.business_id, product.id)
    db.session.commit()
    audit("NEW_ARRIVAL_PRODUCT_LINKED", "Product", product.id, new_values={
        "name": product.name, "barcode": product.barcode, "arrival_photo": filename,
        "store_id": store.id, "selling_price": str(store_product.selling_price),
        "stock_quantity_added": str(quantity),
    })
    if store_product.selling_price and store_product.selling_price > 0:
        flash(f"{product.name} is now a searchable product. Its price and mart setup are saved.", "success")
    else:
        flash(f"{product.name} is saved as a draft with its photo and barcode. Add a selling price in Edit before enabling it for sale.", "success")
    return redirect(url_for("admin.new_arrivals", store_id=store.id))


@lru_cache(maxsize=1)
def _product_catalogue_index():
    """Load the bundled product identity catalogue once per worker."""
    path = Path(current_app.root_path) / "data" / "catalogue_product_index.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("products", {})
        return {re.sub(r"\s+", "", str(row.get("barcode") or "")): row
                for row in rows.values() if row.get("barcode")}
    except Exception:
        current_app.logger.exception("Denmart barcode catalogue could not be loaded")
        return {}


@lru_cache(maxsize=256)
def _external_barcode_lookup(barcode):
    """Best-effort fallback through public Open Facts product catalogues."""
    if not barcode.isdigit() or not 8 <= len(barcode) <= 14:
        return None
    # Products outside food (electronics, beauty, pet-care, stationery) are not
    # always indexed by Open Food Facts alone. Each source is read-only; prices and
    # stock are intentionally never inferred from public catalogues.
    sources = (
        ("https://world.openproductsfacts.org", "open-products-facts"),
        ("https://world.openfoodfacts.org", "open-food-facts"),
        ("https://world.openbeautyfacts.org", "open-beauty-facts"),
        ("https://world.openpetfoodfacts.org", "open-petfood-facts"),
    )
    for host, source_name in sources:
        try:
            response = requests.get(
                f"{host}/api/v2/product/{barcode}.json",
                params={"fields": "product_name,product_name_en,brands,quantity,categories,image_front_url,image_url"},
                headers={"User-Agent": "DenmartProductLookup/1.1 (barcode enrichment)"},
                timeout=(0.45, 0.9),
            )
            if response.status_code != 200:
                continue
            result = response.json() or {}
            item = result.get("product") or {}
            if result.get("status") != 1:
                continue
            name = str(item.get("product_name_en") or item.get("product_name") or "").strip()
            if len(name) < 2:
                continue
            categories = [part.strip() for part in str(item.get("categories") or "").split(",") if part.strip()]
            photo = str(item.get("image_front_url") or item.get("image_url") or "").strip()
            if not photo.startswith("https://"):
                photo = ""
            return {
                "barcode": barcode,
                "name": name[:240],
                "brand": str(item.get("brands") or "").split(",")[0].strip()[:160],
                "pack_size": str(item.get("quantity") or "").strip()[:80],
                "unit": "unit",
                "category": (categories[0] if categories else "")[:120],
                "description": "",
                "sku": "",
                "image_url": photo,
                "source": source_name,
            }
        except Exception:
            # A slow/unavailable catalogue must not block manual product creation.
            continue
    return None


@bp.get(f"{ADMIN_BASE}/api/products/barcode-lookup")
@login_required
def product_barcode_lookup():
    """Return safe catalogue identity fields for a scanned add/edit product form."""
    if (session.get("portal") != "admin" or not current_user.is_authenticated
            or not current_user.role or current_user.role.name != "OWNER"
            or not (current_user.has_permission("products.create") or current_user.has_permission("products.edit"))):
        return jsonify(ok=False, error="forbidden"), 403
    barcode = re.sub(r"\s+", "", str(request.args.get("barcode") or "")).strip()[:80]
    if len(barcode) < 3:
        return jsonify(ok=True, found=False, barcode=barcode, message="Scan a barcode to look it up.")

    product = Product.query.filter_by(barcode=barcode).first()
    catalogue_row = _product_catalogue_index().get(barcode)
    source = "database" if product else ("local-catalogue" if catalogue_row else "")

    if product:
        category = db.session.get(Category, product.category_id) if product.category_id else None
        name, brand = product.name, product.brand or ""
        category_name = category.name if category else ""
        unit, pack_size = product.unit or "unit", product.pack_size or ""
        sku, description = product.sku or "", product.description or ""
        from services.product_images import public_product_image
        image_url = public_product_image(product)
        links = (StoreProduct.query.join(Store, Store.id == StoreProduct.store_id)
                 .filter(StoreProduct.product_id == product.id, Store.business_id == current_user.business_id)
                 .order_by(StoreProduct.created_at.asc()).all())
        store_id = str(request.args.get("store_id") or "").strip()
        linked = next((row for row in links if row.store_id == store_id), None)
        return jsonify(ok=True, found=True, source=source, existing=True, barcode=barcode,
            product_id=product.id, name=name, brand=brand, category=category_name,
            category_id=product.category_id or "", unit=unit, pack_size=pack_size,
            sku=sku, description=description, image_url=image_url,
            exists_in_business=bool(links), exists_in_selected_store=bool(linked),
            edit_url=(url_for("admin.product_edit", product_id=product.id, store_id=linked.store_id) if linked else
                      url_for("admin.product_edit", product_id=product.id, store_id=links[0].store_id) if links else ""),
            message=("This product is already in the selected mart. Open its editor to update its price or stock." if linked else
                     "Product details found. Enter the mart prices and stock to add it there." if not links else
                     "Product details found; it is already linked to another mart."))

    if catalogue_row:
        item = dict(catalogue_row)
        name = str(item.get("name") or "").strip()
        category_name = str(item.get("category") or "").strip()
        category = Category.query.filter(Category.business_id == current_user.business_id,
                                         db.func.lower(Category.name) == category_name.lower()).first() if category_name else None
        from services.product_images import real_product_image_url
        return jsonify(ok=True, found=True, existing=False, source=source, barcode=barcode,
            name=name, brand=str(item.get("brand") or ""), category=category_name,
            category_id=category.id if category else "", unit=str(item.get("unit") or "unit"),
            pack_size=str(item.get("pack_size") or ""), sku="", description="",
            image_url=real_product_image_url(name), message="Matched in Denmart's bundled catalogue. Prices and stock were left for you to enter.")

    if request.args.get("fast") == "1":
        return jsonify(ok=True, found=False, barcode=barcode,
                       message="No local product match. Barcode retained; type the product name and save without waiting for online lookups.")

    external = _external_barcode_lookup(barcode)
    if external:
        category_name = str(external.get("category") or "").strip()
        category = Category.query.filter(Category.business_id == current_user.business_id,
                                         db.func.lower(Category.name) == category_name.lower()).first() if category_name else None
        from services.product_images import real_product_image_url
        return jsonify(ok=True, found=True, existing=False, source=external.get("source"), barcode=barcode,
            name=external.get("name") or "", brand=external.get("brand") or "", category=category_name,
            category_id=category.id if category else "", unit=external.get("unit") or "unit",
            pack_size=external.get("pack_size") or "", sku="", description="",
            image_url=real_product_image_url(external.get("name") or "") or external.get("image_url") or "",
            message="Matched an external barcode catalogue. Verify the product identity before saving; price and stock were not filled.")

    return jsonify(ok=True, found=False, existing=False, barcode=barcode,
        message="No catalogue details are available for this barcode yet. The barcode is captured; enter the product details manually.")


@bp.post(f"{ADMIN_BASE}/products/resolve-images")
@admin_required("products.edit")
def resolve_product_images():
    """Audit the local catalogue cache without making a network request."""
    from services.product_images import has_public_product_image

    products = Product.query.filter_by(status="ACTIVE").order_by(Product.name).all()
    ready = sum(1 for product in products if has_public_product_image(product))
    missing = len(products) - ready
    flash(f"Real-image audit: {ready}/{len(products)} active products have a curated real image or an administrator upload. {missing} remain without a real image and will stay as neutral placeholders.", "success" if missing == 0 else "error")
    return redirect(url_for("admin.products"))


@bp.post(f"{ADMIN_BASE}/products/create")
@admin_required("products.create")
def create_product():
    name = request.form.get("name", "").strip()
    brand = request.form.get("brand", "").strip() or None
    category_id = request.form.get("category_id", "").strip() or None
    unit = request.form.get("unit", "unit").strip() or "unit"
    pack_size = request.form.get("pack_size", "").strip() or unit
    sku = request.form.get("sku", "").strip() or None
    barcode = re.sub(r"\s+", "", request.form.get("barcode", "")).strip() or None
    description = request.form.get("description", "").strip() or None
    image_url = request.form.get("image_url", "").strip() or None
    store_id = request.form.get("store_id", "").strip() or None
    stock_raw = request.form.get("stock_quantity", "").strip()
    cost_raw = request.form.get("cost_price", "").strip()
    try:
        price = Decimal(request.form.get("selling_price", "0") or "0")
        cost = Decimal(cost_raw or "0")
        stock = Decimal(stock_raw or "0")
    except (InvalidOperation, ValueError, TypeError):
        flash("Enter valid numeric values for selling price, cost and stock.", "error")
        return redirect(url_for("admin.products"))
    if not name:
        flash("Product name is required. Scan the barcode again or enter a name.", "error")
        return redirect(url_for("admin.products"))
    # Reject non-finite values before comparing Decimals. Selling above cost is valid;
    # only a selling price genuinely below its cost is a loss.
    if not all(value.is_finite() for value in (price, cost, stock)):
        flash("Selling price, cost and stock must be valid finite numbers.", "error")
        return redirect(url_for("admin.products"))
    if price < 0:
        flash("Selling price cannot be negative. Leave it at zero to save an unpriced draft.", "error")
        return redirect(url_for("admin.products"))
    if cost < 0:
        flash("Cost price cannot be negative.", "error")
        return redirect(url_for("admin.products"))
    if stock < 0:
        flash("Opening stock cannot be negative.", "error")
        return redirect(url_for("admin.products"))
    if price > 0 and cost > 0 and price <= cost:
        flash(f"Selling price (KES {price:.2f}) must be above cost price (KES {cost:.2f}).", "error")
        return redirect(url_for("admin.products"))
    if price == 0 and cost > 0:
        flash("Enter a positive selling price before saving a cost price. Leave both blank for an unpriced draft.", "error")
        return redirect(url_for("admin.products"))
    if category_id and not Category.query.filter_by(id=category_id, business_id=current_user.business_id).first():
        flash("Select a valid category.", "error"); return redirect(url_for("admin.products"))
    if store_id and not Store.query.filter_by(id=store_id, business_id=current_user.business_id).first():
        flash("Select a valid mart.", "error"); return redirect(url_for("admin.products"))

    stores = [db.session.get(Store, store_id)] if store_id else Store.query.filter_by(business_id=current_user.business_id, is_active=True).all()
    if not stores:
        flash("Create an active mart before adding stock.", "error"); return redirect(url_for("admin.products"))

    existing_by_barcode = Product.query.filter_by(barcode=barcode).first() if barcode else None
    duplicate_sku = Product.query.filter_by(sku=sku).first() if sku else None
    if duplicate_sku and (not existing_by_barcode or duplicate_sku.id != existing_by_barcode.id):
        flash("That SKU is already in use.", "error"); return redirect(url_for("admin.products"))

    # A catalogue barcode may already identify a master product. Reuse it instead of
    # rejecting the scan or creating a duplicate. Existing mart stock is never replaced
    # from this add form; a positive entered quantity is treated as a receipt/addition.
    if existing_by_barcode:
        product = existing_by_barcode
        changed_store_ids = []
        added_store_ids = []
        updated_store_ids = []
        if image_url and not product.image_url:
            try:
                _set_product_image(product, image_url, source_type="BARCODE_CATALOGUE")
            except ValueError:
                # A failed optional image must not block adding/updating catalogue stock.
                current_app.logger.warning("Could not cache optional product image for barcode %s", barcode)
        for store in stores:
            sp = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).with_for_update().first()
            if not sp:
                sp = StoreProduct(store_id=store.id, product_id=product.id, cost_price=cost,
                    selling_price=price, minimum_price=price, maximum_price=(price * Decimal("1.30") if price > 0 else None),
                    stock_quantity=stock, reserved_quantity=Decimal("0"), reorder_level=Decimal("5"),
                    is_available=price > 0, available_online=price > 0, available_pos=price > 0)
                db.session.add(sp); db.session.flush()
                if stock > 0:
                    db.session.add(InventoryTransaction(store_id=store.id, product_id=product.id,
                        transaction_type="OPENING_STOCK", quantity=stock, unit_cost=cost,
                        reference_type="PRODUCT_OPENING", reference_id=product.id,
                        notes="Opening balance when existing catalogue product was linked to a mart",
                        created_by=current_user.id))
                added_store_ids.append(store.id)
                changed_store_ids.append(store.id)
                continue

            # When a mart was explicitly selected, the scanned product can be set up
            # in-place. Prices are updated; stock quantity is additive, never an overwrite.
            if store_id:
                old_price = Decimal(str(sp.selling_price or 0))
                old_cost = Decimal(str(sp.cost_price or 0))
                if price > 0 and price != old_price:
                    sp.selling_price = price
                    sp.minimum_price = price
                    sp.maximum_price = price * Decimal("1.30")
                    db.session.add(PriceHistory(store_product_id=sp.id, old_price=old_price,
                        new_price=price, reason="Price set from barcode product form",
                        source="PRODUCT_SCAN_SETUP", changed_by=current_user.id))
                if cost_raw and cost != old_cost:
                    effective_selling = price if price > 0 else old_price
                    if effective_selling <= 0 and cost > 0:
                        db.session.rollback(); flash("Set a positive selling price before saving a cost price.", "error")
                        return redirect(url_for("admin.products"))
                    if effective_selling > 0 and cost > 0 and cost >= effective_selling:
                        db.session.rollback(); flash("Cost price must be below the existing selling price.", "error")
                        return redirect(url_for("admin.products"))
                    sp.cost_price = cost
                if stock > 0:
                    sp.stock_quantity = Decimal(str(sp.stock_quantity or 0)) + stock
                    db.session.add(InventoryTransaction(store_id=store.id, product_id=product.id,
                        transaction_type="ADJUSTMENT_IN", quantity=stock, unit_cost=sp.cost_price,
                        reference_type="PRODUCT_SCAN_RECEIPT", reference_id=sp.id,
                        notes="Additional stock received through barcode product form",
                        created_by=current_user.id))
                updated_store_ids.append(store.id)
                changed_store_ids.append(store.id)

        if not changed_store_ids:
            # All selected marts already carry this product. Keep the existing stock as-is
            # and send the administrator to its editor, where the current values are visible.
            target_store = stores[0]
            flash(f"{product.name} is already in the selected mart(s). Its existing stock was preserved; open the editor to change its setup.", "success")
            db.session.commit()
            return redirect(url_for("admin.product_edit", product_id=product.id, store_id=target_store.id))

        db.session.commit()
        audit("PRODUCT_BARCODE_SETUP", "Product", product.id, new_values={
            "barcode": barcode, "stores_added": added_store_ids, "stores_updated": updated_store_ids,
            "quantity_added": str(stock), "selling_price": str(price)})
        if added_store_ids and not updated_store_ids:
            flash(f"{product.name} was matched to the existing catalogue and added to {len(added_store_ids)} mart(s). Prices and opening stock were saved.", "success")
        else:
            flash(f"{product.name} was matched to the existing catalogue. Selected mart pricing/stock setup was saved without replacing existing quantities.", "success")
        target_store_id = store_id if store_id else (added_store_ids[0] if added_store_ids else changed_store_ids[0])
        return redirect(url_for("admin.product_edit", product_id=product.id, store_id=target_store_id))

    if sku and Product.query.filter_by(sku=sku).first():
        flash("That SKU is already in use.", "error"); return redirect(url_for("admin.products"))
    from seed import slugify
    base_slug = slugify(name) or "product"
    slug = base_slug; n = 2
    while Product.query.filter_by(slug=slug).first():
        slug = f"{base_slug}-{n}"; n += 1
    product = Product(name=name, slug=slug, brand=brand, category_id=category_id, unit=unit, pack_size=pack_size,
                      sku=sku, barcode=barcode, description=description, image_url=image_url, status="ACTIVE",
                      search_keywords=" ".join(x for x in [name.lower(), brand.lower() if brand else "", description.lower() if description else ""] if x))
    db.session.add(product); db.session.flush()
    if image_url:
        try:
            _set_product_image(product, image_url)
        except ValueError as exc:
            db.session.rollback(); flash(str(exc), "error"); return redirect(url_for("admin.products"))
    for store in stores:
        sp = StoreProduct(store_id=store.id, product_id=product.id, cost_price=cost, selling_price=price,
                          minimum_price=price, maximum_price=(price * Decimal("1.30") if price > 0 else None), stock_quantity=stock,
                          reorder_level=5, is_available=price > 0, available_online=price > 0, available_pos=price > 0)
        db.session.add(sp)
        if stock > 0:
            db.session.add(InventoryTransaction(store_id=store.id, product_id=product.id,
                transaction_type="OPENING_STOCK", quantity=stock, unit_cost=cost,
                reference_type="PRODUCT_OPENING", reference_id=product.id,
                notes="Opening stock when product was created", created_by=current_user.id))
    db.session.add(ProductAlias(product_id=product.id, alias=name, alias_type="SEARCH"))
    from services.catalogue_feeder import mark_local_override
    mark_local_override(current_user.business_id, product.id)
    db.session.commit()
    audit("PRODUCT_CREATED", "Product", product.id, new_values={"name": name, "sku": sku, "barcode": barcode, "stores": len(stores), "opening_stock": str(stock)})
    flash((f"{name} added to {len(stores)} mart(s)." if price > 0 else
           f"{name} saved as an unpriced draft in {len(stores)} mart(s). Add a selling price before enabling it online or at POS."), "success")
    return redirect(url_for("admin.product_edit", product_id=product.id, store_id=stores[0].id))


@bp.post(f"{ADMIN_BASE}/api/products/quick-create")
@admin_required("products.create")
def quick_create_product():
    """Fast, local-first barcode/keyboard product capture without a page reload."""
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:240]
    barcode = re.sub(r"\s+", "", str(data.get("barcode") or "")).strip()[:80] or None
    store_id = str(data.get("store_id") or "").strip()
    category_id = str(data.get("category_id") or "").strip() or None
    brand = str(data.get("brand") or "").strip()[:160] or None
    unit = str(data.get("unit") or "unit").strip()[:40] or "unit"
    pack_size = str(data.get("pack_size") or "").strip()[:80] or unit
    sku = str(data.get("sku") or "").strip()[:80] or None
    description = str(data.get("description") or "").strip()[:1200] or None
    raw_weight = str(data.get("weight_kg") or "").strip()
    if not name:
        return jsonify(ok=False, error="name_required", message="Enter a product name. Barcode-only capture is allowed after adding a name."), 400
    store = Store.query.filter_by(id=store_id, business_id=current_user.business_id, is_active=True).first() if store_id else Store.query.filter_by(business_id=current_user.business_id, is_active=True).order_by(Store.name).first()
    if not store:
        return jsonify(ok=False, error="store_required", message="Select an active mart first."), 400
    if category_id and not Category.query.filter_by(id=category_id, business_id=current_user.business_id, is_active=True).first():
        return jsonify(ok=False, error="invalid_category", message="Choose a valid category."), 400
    try:
        raw_price = str(data.get("selling_price") or "").strip()
        raw_cost = str(data.get("cost_price") or "").strip()
        raw_minimum = str(data.get("minimum_price") or "").strip()
        raw_maximum = str(data.get("maximum_price") or "").strip()
        raw_stock = str(data.get("stock_quantity") or "").strip()
        price = Decimal(raw_price) if raw_price else None
        cost = Decimal(raw_cost) if raw_cost else None
        minimum = Decimal(raw_minimum) if raw_minimum else None
        maximum = Decimal(raw_maximum) if raw_maximum else None
        quantity = Decimal(raw_stock) if raw_stock else Decimal("0")
        weight = Decimal(raw_weight) if raw_weight else None
    except (InvalidOperation, ValueError, TypeError):
        return jsonify(ok=False, error="invalid_number", message="Check selling price, cost, minimum/maximum price, weight and quantity."), 400
    vals = [x for x in (price, cost, minimum, maximum, quantity, weight) if x is not None]
    if not all(x.is_finite() for x in vals) or quantity < 0 or any(x < 0 for x in (price, cost, minimum, maximum, weight) if x is not None):
        return jsonify(ok=False, error="invalid_number", message="Prices, price limits, weight and stock must be finite non-negative numbers."), 400
    if price is not None and price > 0 and cost is not None and cost > 0 and price <= cost:
        return jsonify(ok=False, error="selling_below_cost", message=f"Selling price (KES {price:.2f}) must be above cost price (KES {cost:.2f})."), 400
    if price is not None and price == 0 and cost is not None and cost > 0:
        return jsonify(ok=False, error="selling_price_required", message="Enter a selling price or leave both price fields blank for identity-only capture."), 400
    if sku:
        duplicate_sku = Product.query.filter_by(sku=sku).first()
        if duplicate_sku and (not barcode or duplicate_sku.barcode != barcode):
            return jsonify(ok=False, error="duplicate_sku", message="That SKU is already in use."), 409
    try:
        product = Product.query.filter_by(barcode=barcode).first() if barcode else None
        created = False
        replaced_placeholder = False
        if product is None and barcode:
            # seed.py's synthetic 290 + nine-digit IDs are placeholders. If the
            # operator now scans the real code and the name matches exactly, keep
            # the same product row (and its images/sales links) and swap its barcode.
            normalized_name = re.sub(r"\s+", " ", name).strip().casefold()
            normalized_brand = re.sub(r"\s+", " ", brand or "").strip().casefold()
            placeholder_candidates = (Product.query.join(StoreProduct, StoreProduct.product_id == Product.id)
                .join(Store, Store.id == StoreProduct.store_id)
                .filter(Store.business_id == current_user.business_id,
                        Product.barcode.like("290%"), Product.status == "ACTIVE")
                .distinct().all())
            for candidate in placeholder_candidates:
                candidate_brand = re.sub(r"\s+", " ", str(candidate.brand or "")).strip().casefold()
                same_name = re.sub(r"\s+", " ", str(candidate.name or "")).strip().casefold() == normalized_name
                same_brand = not (normalized_brand and candidate_brand and normalized_brand != candidate_brand)
                if same_name and same_brand and re.fullmatch(r"290\d{9}", re.sub(r"\s+", "", str(candidate.barcode or ""))):
                    product = candidate; replaced_placeholder = True; break
        if product is None:
            from seed import slugify
            base_slug = slugify(name) or "product"
            slug, number = base_slug, 2
            while Product.query.filter_by(slug=slug).first():
                slug = f"{base_slug}-{number}"; number += 1
            product = Product(name=name, slug=slug, barcode=barcode, brand=brand, category_id=category_id,
                              unit=unit, pack_size=pack_size, sku=sku, description=description, weight=weight, status="ACTIVE",
                              search_keywords=" ".join(x for x in [name.lower(), (brand or "").lower(), (description or "").lower()] if x))
            db.session.add(product); db.session.flush(); created = True
            db.session.add(ProductAlias(product_id=product.id, alias=name, alias_type="SEARCH"))
        else:
            # A real scanned barcode replaces only an identified generated placeholder.
            if replaced_placeholder and barcode:
                conflict = Product.query.filter(Product.barcode == barcode, Product.id != product.id).first()
                if conflict:
                    return jsonify(ok=False, error="barcode_in_use", message="This barcode is already assigned to another product."), 409
                product.barcode = barcode
            # Shared catalogue names should not be overwritten by another store's scan.
            if not product.name.strip(): product.name = name
            if not product.category_id and category_id: product.category_id = category_id
            if not product.brand and brand: product.brand = brand
            if not product.unit: product.unit = unit
            if not product.pack_size: product.pack_size = pack_size
            if weight is not None: product.weight = weight
        sp = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).with_for_update().first()
        existing_selling = Decimal(str(sp.selling_price or 0)) if sp else Decimal("0")
        existing_cost = Decimal(str(sp.cost_price or 0)) if sp else Decimal("0")
        effective_selling = price if price is not None and price > 0 else existing_selling
        effective_cost = cost if cost is not None else existing_cost
        if effective_selling <= 0 and effective_cost > 0:
            db.session.rollback()
            return jsonify(ok=False, error="selling_price_required", message="Cost price must be below a positive selling price. Leave both blank to capture the product before pricing it."), 400
        if effective_selling <= 0 and (minimum is not None or maximum is not None):
            db.session.rollback()
            return jsonify(ok=False, error="selling_price_required", message="Set a selling price before setting minimum or maximum price limits."), 400
        if effective_selling > 0 and effective_cost > 0 and effective_cost >= effective_selling:
            db.session.rollback()
            return jsonify(ok=False, error="cost_above_selling", message=f"Cost price (KES {effective_cost:.2f}) must be below selling price (KES {effective_selling:.2f})."), 400

        if sp is None:
            initial_minimum = minimum if minimum is not None else (effective_selling if effective_selling > 0 else Decimal("0"))
            initial_maximum = maximum if maximum is not None else (effective_selling * Decimal("1.30") if effective_selling > 0 else None)
            sp = StoreProduct(store_id=store.id, product_id=product.id, cost_price=effective_cost,
                              selling_price=effective_selling, minimum_price=initial_minimum,
                              maximum_price=initial_maximum, stock_quantity=Decimal("0"),
                              reserved_quantity=Decimal("0"), reorder_level=Decimal("5"),
                              is_available=effective_selling > 0, available_online=effective_selling > 0,
                              available_pos=effective_selling > 0)
            db.session.add(sp); db.session.flush()
        else:
            if price is not None and price > 0:
                old_price = Decimal(str(sp.selling_price or 0))
                if old_price != price:
                    db.session.add(PriceHistory(store_product_id=sp.id, old_price=old_price, new_price=price,
                                                reason="Quick product entry", source="QUICK_ENTRY", changed_by=current_user.id))
                sp.selling_price = price
                # When a new selling price is entered, the default floor equals it and
                # the default ceiling is 30% above it; explicit values below override.
                sp.minimum_price = price if minimum is None else minimum
                sp.maximum_price = price * Decimal("1.30") if maximum is None else maximum
                sp.is_available = True; sp.available_pos = True; sp.available_online = True
            else:
                if minimum is not None:
                    sp.minimum_price = minimum
                if maximum is not None:
                    sp.maximum_price = maximum
            if cost is not None:
                sp.cost_price = cost

        effective_minimum = Decimal(str(sp.minimum_price or 0))
        effective_maximum = Decimal(str(sp.maximum_price)) if sp.maximum_price is not None else None
        if effective_selling > 0 and effective_minimum > effective_selling:
            db.session.rollback()
            return jsonify(ok=False, error="minimum_above_selling", message="Minimum price must be at or below the selling price."), 400
        if effective_selling > 0 and effective_maximum is not None and effective_maximum < effective_selling:
            db.session.rollback()
            return jsonify(ok=False, error="maximum_below_selling", message="Maximum price must be at or above the selling price."), 400
        if effective_minimum > 0 and effective_cost > 0 and effective_minimum <= effective_cost:
            db.session.rollback()
            return jsonify(ok=False, error="minimum_below_cost", message="Minimum price must be above cost price. Leave it blank for the default floor."), 400
        if effective_maximum is not None and effective_minimum > effective_maximum:
            db.session.rollback()
            return jsonify(ok=False, error="minimum_above_maximum", message="Minimum price cannot be higher than maximum price."), 400
        if created or replaced_placeholder:
            from services.catalogue_feeder import mark_local_override
            mark_local_override(current_user.business_id, product.id)
        if quantity > 0:
            sp.stock_quantity = Decimal(str(sp.stock_quantity or 0)) + quantity
            db.session.add(InventoryTransaction(store_id=store.id, product_id=product.id,
                transaction_type="OPENING_STOCK" if created else "ADJUSTMENT_IN", quantity=quantity,
                unit_cost=sp.cost_price, reference_type="QUICK_PRODUCT_ENTRY", reference_id=sp.id,
                notes="Stock added through quick product entry; existing stock was preserved", created_by=current_user.id))
        db.session.commit()
        audit("PRODUCT_QUICK_SAVED", "Product", product.id, new_values={"name": product.name, "barcode": barcode,
              "store_id": store.id, "selling_price": str(sp.selling_price), "cost_price": str(sp.cost_price),
              "quantity_added": str(quantity), "created": created})
        return jsonify(ok=True, created=created, replaced_placeholder=replaced_placeholder, message=(f"{product.name} saved with its scanned barcode. Add the next product." if replaced_placeholder else f"{product.name} saved. Add the next product." if sp.selling_price and sp.selling_price > 0 else f"{product.name} captured. Add prices before enabling it for sale."),
                       product={"id": product.id, "name": product.name, "barcode": product.barcode or "", "store": store.name,
                                "selling_price": str(sp.selling_price), "cost_price": str(sp.cost_price), "stock": str(sp.stock_quantity),
                                "available": bool(sp.is_available)})
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Quick product save failed")
        return jsonify(ok=False, error="save_failed", message="Could not save this product. Nothing was partially saved; check the fields and try again."), 500


@bp.post(f"{ADMIN_BASE}/api/products/bulk-create-with-images")
@admin_required("products.create")
def bulk_create_products_with_images():
    """Create a batch of photo-led product drafts in one atomic save."""
    store_id = str(request.form.get("store_id") or "").strip()
    category_id = str(request.form.get("category_id") or "").strip() or None
    store = Store.query.filter_by(
        id=store_id, business_id=current_user.business_id, is_active=True
    ).first()
    if not store:
        return jsonify(ok=False, error="store_required", message="Choose an active mart before saving the batch."), 400

    if category_id and not Category.query.filter_by(
        id=category_id, business_id=current_user.business_id, is_active=True
    ).first():
        return jsonify(ok=False, error="invalid_category", message="Choose a valid category."), 400

    files = [item for item in request.files.getlist("images") if item and item.filename]
    if not files:
        return jsonify(ok=False, error="images_required", message="Add at least one product photo first."), 400
    if len(files) > 30:
        return jsonify(ok=False, error="too_many_images", message="Save up to 30 product photos in one batch."), 400
    if request.content_length and request.content_length > 64 * 1024 * 1024:
        return jsonify(ok=False, error="batch_too_large", message="This batch is larger than 64 MB. Split it into two smaller batches."), 413

    try:
        metadata = json.loads(request.form.get("items") or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        return jsonify(ok=False, error="invalid_items", message="The product details could not be read. Please review the batch and try again."), 400
    if not isinstance(metadata, list) or len(metadata) != len(files):
        return jsonify(ok=False, error="item_count_mismatch", message="Each photo needs its own product row. Please add the photos again."), 400

    # Validate and normalize the complete batch before creating any database rows.
    prepared = []
    total_bytes = 0
    try:
        for index, (upload, row) in enumerate(zip(files, metadata), start=1):
            if not isinstance(row, dict):
                raise ValueError(f"Product {index}: its details could not be read.")
            raw_name = str(row.get("name") or "").strip()
            if not raw_name:
                stem = Path(str(upload.filename or "")).stem
                raw_name = re.sub(r"[\s_-]+", " ", stem).strip(" .-")
            name = (raw_name or f"New Product {index}")[:240]

            price_raw = str(row.get("selling_price") or "").strip()
            quantity_raw = str(row.get("stock_quantity") or "").strip()
            price = Decimal(price_raw) if price_raw else None
            quantity = Decimal(quantity_raw) if quantity_raw else Decimal("0")
            if price is not None and (not price.is_finite() or price < 0):
                raise ValueError(f"{name}: selling price must be a valid non-negative number.")
            if quantity is None or not quantity.is_finite() or quantity < 0:
                raise ValueError(f"{name}: opening quantity must be a valid non-negative number.")
            # A zero price means the same as leaving the price blank: save as a draft.
            if price is not None and price <= 0:
                price = None

            raw_size = getattr(upload, "content_length", None) or 0
            if raw_size:
                total_bytes += int(raw_size)
            image_data = _uploaded_product_image(upload, name)
            if not image_data:
                raise ValueError(f"{name}: choose a valid product photo.")
            prepared.append({
                "name": name,
                "price": price,
                "quantity": quantity,
                "image_data": image_data,
            })
        if total_bytes > 64 * 1024 * 1024:
            raise ValueError("The photos exceed the 64 MB batch limit. Split them into smaller batches.")
    except (ValueError, InvalidOperation, TypeError) as exc:
        return jsonify(ok=False, error="invalid_batch", message=str(exc)), 400

    created_products = []
    try:
        from seed import slugify
        for row in prepared:
            name = row["name"]
            base_slug = slugify(name) or "new-product"
            slug = base_slug
            suffix = 2
            while Product.query.filter_by(slug=slug).first():
                slug = f"{base_slug}-{suffix}"
                suffix += 1

            product = Product(
                name=name,
                slug=slug,
                brand=None,
                category_id=category_id,
                unit="unit",
                pack_size="unit",
                description=None,
                status="ACTIVE",
                search_keywords=name.casefold(),
            )
            db.session.add(product)
            db.session.flush()
            db.session.add(ProductAlias(product_id=product.id, alias=name, alias_type="SEARCH"))
            _set_product_image(product, row["image_data"], source_type="ADMIN_BULK_UPLOAD")

            price = row["price"] or Decimal("0")
            quantity = row["quantity"]
            store_product = StoreProduct(
                store_id=store.id,
                product_id=product.id,
                cost_price=Decimal("0"),
                selling_price=price,
                minimum_price=price if price > 0 else Decimal("0"),
                maximum_price=(price * Decimal("1.30")) if price > 0 else None,
                stock_quantity=quantity,
                reserved_quantity=Decimal("0"),
                reorder_level=Decimal("5"),
                is_available=price > 0,
                available_online=price > 0,
                available_pos=price > 0,
            )
            db.session.add(store_product)
            db.session.flush()

            if quantity > 0:
                db.session.add(InventoryTransaction(
                    store_id=store.id,
                    product_id=product.id,
                    transaction_type="OPENING_STOCK",
                    quantity=quantity,
                    unit_cost=Decimal("0"),
                    reference_type="BULK_PHOTO_PRODUCT_ENTRY",
                    reference_id=store_product.id,
                    notes="Opening stock entered through the bulk photo product editor",
                    created_by=current_user.id,
                ))
            created_products.append(product)

        # Protect locally uploaded photos from being replaced by catalogue-feeder matches.
        from services.catalogue_feeder import mark_local_override_many
        mark_local_override_many(current_user.business_id, [product.id for product in created_products])
        db.session.commit()
        audit("PRODUCT_BULK_PHOTO_CAPTURED", "Store", store.id, new_values={
            "product_count": len(created_products),
            "priced_count": sum(1 for row in prepared if row["price"] is not None),
            "unpriced_count": sum(1 for row in prepared if row["price"] is None),
            "product_ids": [product.id for product in created_products],
        })
        return jsonify(
            ok=True,
            created=len(created_products),
            priced=sum(1 for row in prepared if row["price"] is not None),
            drafts=sum(1 for row in prepared if row["price"] is None),
            message=(
                f"Saved {len(created_products)} products to {store.name}. "
                f"{sum(1 for row in prepared if row['price'] is None)} are unpriced drafts ready for editing."
            ),
            products=[{"id": product.id, "name": product.name} for product in created_products],
        )
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Bulk photo product save failed")
        return jsonify(ok=False, error="bulk_save_failed", message="The batch could not be saved. The whole batch was rolled back; your selected photos and details are still on this page so you can retry."), 500


@bp.post(f"{ADMIN_BASE}/products/import")
@admin_required("products.create")
def import_products():
    upload = request.files.get("catalogue_file")
    store_id = request.form.get("store_id", "").strip() or None
    if not upload or not upload.filename.lower().endswith(".csv"):
        flash("Choose a CSV catalogue file.", "error"); return redirect(url_for("admin.products"))
    if store_id and not Store.query.filter_by(id=store_id, business_id=current_user.business_id).first():
        flash("Select a valid mart.", "error"); return redirect(url_for("admin.products"))
    text = upload.read().decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    required = {"name", "selling_price"}
    if not required.issubset({(h or "").strip().lower() for h in (reader.fieldnames or [])}):
        flash("CSV needs at least name,selling_price columns.", "error"); return redirect(url_for("admin.products"))
    from seed import slugify
    local_override_ids = set()
    stores = [db.session.get(Store, store_id)] if store_id else Store.query.filter_by(business_id=current_user.business_id, is_active=True).all()
    created = updated = 0
    errors = []
    for line_no, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        name = row.get("name", "")
        if not name: continue
        try:
            price = Decimal(row.get("selling_price", "0")); cost = Decimal(row.get("cost_price", "0") or "0"); stock = Decimal(row.get("stock_quantity", "0") or "0")
            if not all(value.is_finite() for value in (price, cost, stock)) or price <= 0 or cost < 0 or stock < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError, TypeError):
            errors.append(f"Line {line_no}: invalid numeric values"); continue
        if cost > 0 and price <= cost:
            errors.append(f"Line {line_no}: selling price is below cost price"); continue
        category = None
        category_name = row.get("category", "")
        if category_name:
            slug = slugify(category_name)
            category = Category.query.filter_by(business_id=current_user.business_id, slug=slug).first()
            if not category:
                category = Category(business_id=current_user.business_id, name=category_name, slug=slug, is_active=True); db.session.add(category); db.session.flush()
        sku = row.get("sku") or None; barcode = row.get("barcode") or None
        product = None
        if sku: product = Product.query.filter_by(sku=sku).first()
        if not product and barcode: product = Product.query.filter_by(barcode=barcode).first()
        if not product: product = Product.query.filter_by(slug=slugify(name)).first()
        product_is_new = product is None
        if product:
            product.name = name; product.brand = row.get("brand") or product.brand; product.category_id = category.id if category else product.category_id
            product.unit = row.get("unit") or product.unit; product.pack_size = row.get("pack_size") or product.pack_size
            product.description = row.get("description") or product.description; product.image_url = row.get("image_url") or product.image_url
            if sku: product.sku = sku
            if barcode: product.barcode = barcode
            updated += 1
        else:
            base = slugify(name) or "product"; slug = base; n = 2
            while Product.query.filter_by(slug=slug).first(): slug = f"{base}-{n}"; n += 1
            product = Product(name=name, slug=slug, brand=row.get("brand") or None, category_id=category.id if category else None,
                              unit=row.get("unit") or "unit", pack_size=row.get("pack_size") or row.get("unit") or "unit",
                              sku=sku, barcode=barcode, description=row.get("description") or None, image_url=row.get("image_url") or None,
                              search_keywords=f"{name.lower()} {(row.get('brand') or '').lower()} {(category_name or '').lower()}".strip())
            db.session.add(product); db.session.flush(); db.session.add(ProductAlias(product_id=product.id, alias=name, alias_type="SEARCH")); created += 1
        # New CSV rows are administrator-created local products. For existing
        # products, a price-only/stock-only import must not silently turn off the
        # online feeder; explicit barcode/image values do establish local ownership.
        if product_is_new or bool(row.get("barcode")) or bool(row.get("image_url")):
            local_override_ids.add(product.id)
        for store in stores:
            sp = StoreProduct.query.filter_by(store_id=store.id, product_id=product.id).first()
            was_new_link = sp is None
            if not sp:
                sp = StoreProduct(store_id=store.id, product_id=product.id, stock_quantity=0, reserved_quantity=0); db.session.add(sp); db.session.flush()
            old_stock = Decimal(str(sp.stock_quantity or 0))
            stock_delta = stock - old_stock
            sp.cost_price = cost; sp.selling_price = price; sp.minimum_price = price; sp.maximum_price = price * Decimal("1.30")
            sp.stock_quantity = stock; sp.is_available = row.get("enabled", "1").lower() not in {"0", "no", "false"}
            sp.available_online = row.get("online", "1").lower() not in {"0", "no", "false"}; sp.available_pos = row.get("pos", "1").lower() not in {"0", "no", "false"}
            if stock_delta:
                db.session.add(InventoryTransaction(store_id=store.id, product_id=product.id,
                    transaction_type=("OPENING_STOCK" if was_new_link else "ADJUSTMENT_IN" if stock_delta > 0 else "ADJUSTMENT_OUT"),
                    quantity=stock_delta, unit_cost=cost, reference_type="CATALOGUE_IMPORT",
                    reference_id=sp.id, notes=("Opening stock from catalogue import" if was_new_link else "Stock quantity reconciled by catalogue import"),
                    created_by=current_user.id))
    from services.catalogue_feeder import mark_local_override_many
    mark_local_override_many(current_user.business_id, local_override_ids)
    db.session.commit()
    audit("PRODUCT_CSV_IMPORTED", "Business", current_user.business_id, new_values={"created": created, "updated": updated, "errors": len(errors)})
    msg = f"Catalogue import complete: {created} added, {updated} updated."
    if errors: msg += f" {len(errors)} row(s) skipped."
    flash(msg, "success" if not errors else "error")
    return redirect(url_for("admin.products"))


@bp.get(f"{ADMIN_BASE}/products/export.csv")
@admin_required("backup.create")
def export_products_csv():
    rows = (StoreProduct.query.join(Product).join(Store).filter(Store.business_id == current_user.business_id)
            .order_by(Product.name, Store.name).limit(10000).all())
    out = io.StringIO(); writer = csv.writer(out)
    writer.writerow(["name","brand","sku","barcode","category","unit","pack_size","description","image_url","mart","mart_code","cost_price","selling_price","stock_quantity","online","pos","enabled"])
    for sp in rows:
        p = sp.product; cat = db.session.get(Category, p.category_id) if p.category_id else None
        writer.writerow([p.name,p.brand or "",p.sku or "",p.barcode or "",cat.name if cat else "",p.unit or "",p.pack_size or "",p.description or "",p.image_url or "",sp.store.name,sp.store.code,sp.cost_price,sp.selling_price,sp.stock_quantity,int(sp.available_online),int(sp.available_pos),int(sp.is_available)])
    audit("CATALOGUE_CSV_EXPORTED", "Business", current_user.business_id, new_values={"rows": len(rows)})
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition":"attachment; filename=denmart-catalogue.csv"})


@bp.get(f"{ADMIN_BASE}/products/<product_id>/image")
@bp.post(f"{ADMIN_BASE}/products/<product_id>/image")
@admin_required("products.edit")
def save_product_image(product_id):
    """Update only the product photograph; never parse or modify prices/stock."""
    product = db.session.get(Product, product_id)
    if not product:
        return "Not found", 404
    links = StoreProduct.query.filter_by(product_id=product.id).all()
    if not links or not any(link.store.business_id == current_user.business_id for link in links):
        return "Forbidden", 403
    if any(link.store.business_id != current_user.business_id for link in links):
        return "Forbidden", 403

    if request.method == "GET":
        linked_store_ids = [link.store_id for link in links]
        stores = Store.query.filter(Store.business_id == current_user.business_id,
                                    Store.id.in_(linked_store_ids)).order_by(Store.name).all()
        requested_store_id = request.args.get("store_id", "").strip()
        selected_store = next((store for store in stores if store.id == requested_store_id), None) or (stores[0] if stores else None)
        return render_template("admin/product_image_edit.html", product=product,
                               stores=stores, selected_store=selected_store)

    old_image = product.image_url
    try:
        uploaded = _uploaded_product_image(request.files.get("product_image"), product.name)
        image_url = request.form.get("image_url", "").strip()
        remove_image = request.form.get("remove_image") == "1"
        if uploaded:
            _set_product_image(product, uploaded, source_type="ADMIN_UPLOAD")
        elif remove_image:
            product.image_url = IMAGE_REMOVED_SENTINEL
            ProductImage.query.filter_by(product_id=product.id).delete(synchronize_session=False)
        elif image_url:
            _set_product_image(product, image_url, source_type="ADMIN_URL")
        else:
            flash("Choose a replacement photo, enter an image URL, or select Remove photo.", "error")
            return redirect(url_for("admin.save_product_image", product_id=product.id, store_id=request.form.get("store_id", "").strip()))
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return redirect(url_for("admin.save_product_image", product_id=product.id, store_id=request.form.get("store_id", "").strip()))

    from services.catalogue_feeder import mark_local_override
    mark_local_override(current_user.business_id, product.id)
    db.session.commit()
    audit("PRODUCT_IMAGE_UPDATED", "Product", product.id, old_values={"image_url": old_image},
          new_values={"image_url": product.image_url})
    flash(f"Photo for {product.name} was saved. Prices and stock were not changed.", "success")
    return redirect(url_for("admin.save_product_image", product_id=product.id, store_id=request.form.get("store_id", "").strip()))


@bp.get(f"{ADMIN_BASE}/products/<product_id>/edit")
@admin_required("products.edit")
def product_edit(product_id):
    product = db.session.get(Product, product_id)
    if not product:
        return "Not found", 404
    owns_store = Store.query.filter_by(business_id=current_user.business_id).filter(Store.id.in_([sp.store_id for sp in StoreProduct.query.filter_by(product_id=product.id).all()])).first() if StoreProduct.query.filter_by(product_id=product.id).count() else None
    if not Category.query.filter_by(id=product.category_id, business_id=current_user.business_id).first() if product.category_id else False:
        pass
    stores = Store.query.filter_by(business_id=current_user.business_id).order_by(Store.name).all()
    store_id = request.args.get("store_id", "").strip()
    selected_store = next((s for s in stores if s.id == store_id), None) or (owns_store if owns_store and owns_store.business_id == current_user.business_id else (stores[0] if stores else None))
    if product.category_id and not Category.query.filter_by(id=product.category_id, business_id=current_user.business_id).first():
        return "Forbidden", 403
    for sp in StoreProduct.query.filter_by(product_id=product.id).all():
        if sp.store.business_id == current_user.business_id:
            continue
        return "Forbidden", 403
    return render_template("admin/product_edit.html", product=product, stores=stores, categories=Category.query.filter_by(business_id=current_user.business_id).order_by(Category.sort_order, Category.name).all(),
                           selected_store=selected_store, store_product=(StoreProduct.query.filter_by(product_id=product.id, store_id=selected_store.id).first() if selected_store else None))


@bp.post(f"{ADMIN_BASE}/products/<product_id>/edit")
@admin_required("products.edit")
def save_product(product_id):
    product = db.session.get(Product, product_id)
    if not product:
        return "Not found", 404
    if product.category_id and not Category.query.filter_by(id=product.category_id, business_id=current_user.business_id).first():
        return "Forbidden", 403
    old = {"name": product.name, "brand": product.brand, "sku": product.sku, "barcode": product.barcode, "status": product.status, "image_url": product.image_url}
    product.name = request.form.get("name", product.name).strip() or product.name
    product.brand = request.form.get("brand", "").strip() or None
    product.category_id = request.form.get("category_id", "").strip() or None
    product.unit = request.form.get("unit", "unit").strip() or "unit"
    product.pack_size = request.form.get("pack_size", "").strip() or product.unit
    product.sku = request.form.get("sku", "").strip() or None
    new_barcode = re.sub(r"\s+", "", request.form.get("barcode", "")).strip() or None
    if new_barcode:
        conflict = Product.query.filter(Product.barcode == new_barcode, Product.id != product.id).first()
        if conflict:
            db.session.rollback(); flash("That barcode already belongs to another product.", "error")
            return redirect(url_for("admin.product_edit", product_id=product.id, store_id=request.form.get("store_id", "").strip()))
    product.barcode = new_barcode
    raw_weight = request.form.get("weight_kg", "").strip()
    try:
        product.weight = Decimal(raw_weight) if raw_weight else None
        if product.weight is not None and (not product.weight.is_finite() or product.weight < 0):
            raise InvalidOperation
    except (InvalidOperation, ValueError, TypeError):
        db.session.rollback(); flash("Weight must be a valid non-negative value in kilograms.", "error")
        return redirect(url_for("admin.product_edit", product_id=product.id, store_id=request.form.get("store_id", "").strip()))
    product.description = request.form.get("description", "").strip() or None
    submitted_image_url = request.form.get("image_url", "").strip()
    try:
        uploaded_image = _uploaded_product_image(request.files.get("product_image"), product.name)
    except ValueError as exc:
        db.session.rollback(); flash(str(exc), "error")
        return redirect(url_for("admin.product_edit", product_id=product.id, store_id=request.form.get("store_id", "").strip()))
    try:
        if uploaded_image:
            _set_product_image(product, uploaded_image)
        elif request.form.get("remove_image") == "1":
            product.image_url = IMAGE_REMOVED_SENTINEL
            ProductImage.query.filter_by(product_id=product.id).delete(synchronize_session=False)
        elif submitted_image_url:
            _set_product_image(product, submitted_image_url, source_type="ADMIN_URL")
    except ValueError as exc:
        db.session.rollback(); flash(str(exc), "error")
        return redirect(url_for("admin.product_edit", product_id=product.id, store_id=request.form.get("store_id", "").strip()))
    product.status = "ACTIVE" if request.form.get("status") == "ACTIVE" else "ARCHIVED"
    product.search_keywords = " ".join(x for x in [product.name.lower(), (product.brand or "").lower(), (product.description or "").lower()] if x)
    sp_store_id = request.form.get("store_id", "").strip()
    sp = StoreProduct.query.filter_by(product_id=product.id, store_id=sp_store_id).first()
    if sp and sp.store.business_id == current_user.business_id:
        old_stock = Decimal(str(sp.stock_quantity or 0))
        old_cost = Decimal(str(sp.cost_price or 0))
        old_selling_price = Decimal(str(sp.selling_price or 0))
        try:
            def _decimal_field(field, current, default=None):
                raw = request.form.get(field)
                if raw is None or not str(raw).strip():
                    return Decimal(str(current if current is not None else (default if default is not None else 0)))
                return Decimal(str(raw).strip())

            sp.cost_price = _decimal_field("cost_price", sp.cost_price, 0)
            sp.selling_price = _decimal_field("selling_price", sp.selling_price, 0)
            sp.minimum_price = _decimal_field("minimum_price", sp.minimum_price, sp.selling_price)
            maxv = request.form.get("maximum_price", "").strip()
            sp.maximum_price = Decimal(maxv) if maxv else None
            new_stock = _decimal_field("stock_quantity", sp.stock_quantity, 0)
            sp.reorder_level = _decimal_field("reorder_level", sp.reorder_level, 0)
        except (InvalidOperation, ValueError, TypeError):
            db.session.rollback(); flash("Enter valid decimal values for cost, selling, price limits and stock.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        numeric_values = [sp.cost_price, sp.selling_price, sp.minimum_price, new_stock, sp.reorder_level]
        if sp.maximum_price is not None:
            numeric_values.append(sp.maximum_price)
        if not all(value.is_finite() for value in numeric_values):
            db.session.rollback(); flash("Cost, selling price, minimum/maximum price and stock must be finite numbers.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if sp.cost_price < 0 or sp.selling_price < 0 or sp.minimum_price < 0 or (sp.maximum_price is not None and sp.maximum_price < 0) or sp.reorder_level < 0:
            db.session.rollback(); flash("Prices, price limits and reorder level cannot be negative.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        requested_enabled = request.form.get("enabled") == "1" and product.status == "ACTIVE"
        wants_enabled = requested_enabled
        wants_online = request.form.get("online") == "1"
        wants_pos = request.form.get("pos") == "1"
        if sp.selling_price == 0 and requested_enabled:
            db.session.rollback(); flash("Add a positive selling price before enabling this product for online orders or POS sales.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        prices_changed = sp.cost_price != old_cost or sp.selling_price != old_selling_price
        if sp.selling_price > 0 and sp.cost_price > 0 and sp.cost_price >= sp.selling_price:
            db.session.rollback(); flash(f"Cost price (KES {sp.cost_price:.2f}) must be below selling price (KES {sp.selling_price:.2f}).", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if sp.selling_price <= 0 and (sp.minimum_price > 0 or sp.maximum_price is not None):
            db.session.rollback(); flash("Set a selling price before adding minimum or maximum price limits.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if sp.selling_price > 0 and sp.minimum_price > sp.selling_price:
            db.session.rollback(); flash("Minimum price must be at or below the selling price.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if sp.selling_price > 0 and sp.maximum_price is not None and sp.maximum_price < sp.selling_price:
            db.session.rollback(); flash("Maximum price must be at or above the selling price.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if sp.maximum_price is not None and sp.minimum_price > sp.maximum_price:
            db.session.rollback(); flash("Minimum price cannot be higher than maximum price.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if sp.minimum_price > 0 and sp.cost_price > 0 and sp.cost_price >= sp.minimum_price:
            db.session.rollback(); flash("Minimum price must be above cost price. Set it to zero to leave the floor unset.", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        if new_stock < 0 or new_stock < Decimal(str(sp.reserved_quantity or 0)):
            db.session.rollback(); flash(f"Stock cannot fall below reserved quantity ({sp.reserved_quantity}).", "error"); return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))
        sp.stock_quantity = new_stock
        stock_delta = new_stock - old_stock
        if stock_delta:
            db.session.add(InventoryTransaction(
                store_id=sp.store_id, product_id=product.id,
                transaction_type="ADJUSTMENT_IN" if stock_delta > 0 else "ADJUSTMENT_OUT",
                quantity=stock_delta, unit_cost=sp.cost_price,
                reference_type="PRODUCT_EDIT", reference_id=sp.id,
                notes=("Stock increased in product editor" if stock_delta > 0 else "Stock reduced in product editor"),
                created_by=current_user.id,
            ))
        sp.is_available = wants_enabled and product.status == "ACTIVE" and sp.selling_price > 0
        sp.available_online = wants_online and sp.is_available
        sp.available_pos = wants_pos and sp.is_available
    alias = ProductAlias.query.filter_by(product_id=product.id, alias=product.name).first()
    if not alias: db.session.add(ProductAlias(product_id=product.id, alias=product.name, alias_type="SEARCH"))
    if product.barcode != old["barcode"] or product.image_url != old["image_url"]:
        from services.catalogue_feeder import mark_local_override
        mark_local_override(current_user.business_id, product.id)
    db.session.commit()
    audit("PRODUCT_UPDATED", "Product", product.id, old_values=old, new_values={"name": product.name, "brand": product.brand, "sku": product.sku, "barcode": product.barcode, "status": product.status, "image_url": product.image_url})
    flash("Product updated.", "success")
    return redirect(url_for("admin.product_edit", product_id=product.id, store_id=sp_store_id))


@bp.post(f"{ADMIN_BASE}/products/<product_id>/delete")
@admin_required("products.delete")
def delete_product(product_id):
    product = db.session.get(Product, product_id)
    if not product:
        flash("Product not found.", "error"); return redirect(url_for("admin.products"))
    references = (SaleItem.query.filter_by(product_id=product.id).count() + InventoryTransaction.query.filter_by(product_id=product.id).count())
    old_name = product.name
    if references:
        product.status = "ARCHIVED"
        StoreProduct.query.filter_by(product_id=product.id).update({"is_available": False, "available_online": False, "available_pos": False})
        db.session.commit()
        audit("PRODUCT_ARCHIVED", "Product", product.id, new_values={"reason":"historical references", "references": references})
        flash(f"{old_name} was archived because it has transaction history.", "success")
    else:
        StoreProduct.query.filter_by(product_id=product.id).delete(synchronize_session=False)
        ProductAlias.query.filter_by(product_id=product.id).delete(synchronize_session=False)
        ProductImage.query.filter_by(product_id=product.id).delete(synchronize_session=False)
        db.session.delete(product); db.session.commit()
        audit("PRODUCT_DELETED", "Product", product_id, new_values={"name": old_name})
        flash(f"{old_name} deleted.", "success")
    return redirect(url_for("admin.products"))


@bp.post(f"{ADMIN_BASE}/products/<store_product_id>/availability")
@admin_required("products.edit")
def toggle_product_availability(store_product_id):
    item = db.session.get(StoreProduct, store_product_id)
    if not item or item.store.business_id != current_user.business_id:
        return "Not found", 404
    item.available_online = request.form.get("online") == "1"
    item.available_pos = request.form.get("pos") == "1"
    item.is_available = request.form.get("enabled") == "1"
    db.session.commit()
    audit("PRODUCT_VISIBILITY_CHANGED", "StoreProduct", item.id,
          new_values={"online": item.available_online, "pos": item.available_pos, "enabled": item.is_available})
    flash("Product availability updated.", "success")
    return redirect(url_for("admin.products"))


@bp.get(f"{ADMIN_BASE}/products/<store_product_id>/price")
@admin_required("products.edit")
def update_price_get(store_product_id):
    return redirect(url_for("admin.products"))


@bp.post(f"{ADMIN_BASE}/products/<store_product_id>/price")
@admin_required("products.edit")
def update_price(store_product_id):
    item = db.session.get(StoreProduct, store_product_id)
    if not item or item.store.business_id != current_user.business_id:
        return "Not found", 404
    try:
        new_price = Decimal(request.form.get("selling_price", "0"))
    except (InvalidOperation, ValueError, TypeError):
        flash("Invalid price.", "error"); return redirect(url_for("admin.products"))
    if not new_price.is_finite() or new_price <= 0:
        flash("Price must be a valid number greater than zero.", "error"); return redirect(url_for("admin.products"))
    item_cost = Decimal(str(item.cost_price or 0))
    if item_cost > 0 and new_price <= item_cost:
        flash(f"Selling price (KES {new_price:.2f}) must be above cost price (KES {item_cost:.2f}).", "error"); return redirect(url_for("admin.products"))
    minimum = Decimal(str(item.minimum_price or 0))
    maximum = Decimal(str(item.maximum_price)) if item.maximum_price is not None else None
    if minimum > 0 and new_price < minimum:
        flash(f"Selling price cannot be below the configured minimum (KES {minimum:.2f}).", "error"); return redirect(url_for("admin.products"))
    if maximum is not None and new_price > maximum:
        flash(f"Selling price cannot exceed the configured maximum (KES {maximum:.2f}).", "error"); return redirect(url_for("admin.products"))
    old = Decimal(str(item.selling_price))
    item.selling_price = new_price
    db.session.add(PriceHistory(store_product_id=item.id, old_price=old, new_price=new_price,
                                reason="Admin adjustment", changed_by=current_user.id))
    db.session.commit()
    audit("PRODUCT_PRICE_CHANGED", "StoreProduct", item.id, old_values={"price": str(old)}, new_values={"price": str(new_price)})
    flash("Price updated.", "success")
    return redirect(url_for("admin.products"))



@bp.get(f"{ADMIN_BASE}/stock")
@bp.get(f"{ADMIN_BASE}/stock-room")
@admin_required("inventory.view")
def inventory_legacy_alias():
    """Keep older Stock links working; Inventory is the canonical page."""
    return redirect(url_for("admin.inventory", **request.args))


@bp.get(f"{ADMIN_BASE}/orders")
@bp.get(f"{ADMIN_BASE}/payments")
@admin_required()
def legacy_orders_alias():
    """Send legacy order/payment menu links to the current unified Pay workspace."""
    return redirect(url_for("pay.admin_pay"))


@bp.get(f"{ADMIN_BASE}/payment-gateway")
@admin_required()
def legacy_gateway_alias():
    """Keep old gateway bookmarks working with the current Android Gateway page."""
    return redirect(url_for("admin.android_gateway_settings"))


@bp.get(f"{ADMIN_BASE}/inventory")
@bp.post(f"{ADMIN_BASE}/inventory/adjust")
@bp.post(f"{ADMIN_BASE}/stock/adjust")
@admin_required("inventory.view")
def inventory():
    business_id = current_user.business_id
    stores = Store.query.filter_by(business_id=business_id).order_by(Store.name).all()
    store_id = (request.args.get("store_id") or request.form.get("store_id") or "").strip()
    selected_store = db.session.get(Store, store_id) if store_id else None
    if selected_store and selected_store.business_id != business_id:
        selected_store = None
        store_id = ""

    if request.method == "POST":
        if not current_user.has_permission("inventory.adjust") and current_user.role.name != "OWNER":
            return "Forbidden", 403
        product_id = request.form.get("product_id", "").strip()
        try:
            delta = Decimal(request.form.get("quantity_delta", "0").strip() or "0")
            unit_cost = Decimal(request.form.get("unit_cost", "0").strip() or "0")
        except (InvalidOperation, ValueError, TypeError):
            flash("Quantity and cost must be valid decimal numbers.", "error")
            return redirect(url_for("admin.inventory", store_id=store_id))
        if not selected_store or not product_id or delta == 0 or not delta.is_finite() or not unit_cost.is_finite() or unit_cost < 0:
            flash("Choose a mart and product, enter a non-zero quantity and a valid non-negative cost.", "error")
            return redirect(url_for("admin.inventory", store_id=store_id))
        product = db.session.get(Product, product_id)
        if not product:
            flash("Product not found.", "error")
            return redirect(url_for("admin.inventory", store_id=store_id))
        sp = StoreProduct.query.filter_by(store_id=selected_store.id, product_id=product.id).with_for_update().first()
        if not sp:
            sp = StoreProduct(store_id=selected_store.id, product_id=product.id, cost_price=unit_cost, selling_price=Decimal("0"), stock_quantity=0, reserved_quantity=0)
            db.session.add(sp); db.session.flush()
        current_stock = Decimal(str(sp.stock_quantity or 0))
        reserved = Decimal(str(sp.reserved_quantity or 0))
        new_stock = current_stock + delta
        if new_stock < 0 or new_stock < reserved:
            flash(f"Stock cannot fall below reserved quantity ({reserved}).", "error")
            return redirect(url_for("admin.inventory", store_id=store_id))
        old = {"stock": str(current_stock), "cost": str(sp.cost_price or 0)}
        sp.stock_quantity = new_stock
        if unit_cost > 0:
            sp.cost_price = unit_cost
        txn_type = "ADJUSTMENT_IN" if delta > 0 else "ADJUSTMENT_OUT"
        db.session.add(InventoryTransaction(
            store_id=selected_store.id, product_id=product.id, transaction_type=txn_type,
            quantity=delta, unit_cost=sp.cost_price, reference_type="ADMIN_ADJUSTMENT",
            reference_id=sp.id, notes=request.form.get("notes", "").strip()[:500] or None, created_by=current_user.id,
        ))
        db.session.commit()
        audit("INVENTORY_ADJUSTED", "StoreProduct", sp.id, old_values=old, new_values={"stock": str(sp.stock_quantity), "cost": str(sp.cost_price), "delta": str(delta)})
        flash(f"{product.name}: stock is now {sp.stock_quantity} at {selected_store.name}.", "success")
        return redirect(url_for("admin.inventory", store_id=selected_store.id))

    q = (request.args.get("q") or "").strip()[:160]
    low = request.args.get("low") == "1"
    query = StoreProduct.query.join(Store).join(Product).filter(Store.business_id == business_id)
    if selected_store:
        query = query.filter(StoreProduct.store_id == selected_store.id)
    if low:
        query = query.filter(StoreProduct.stock_quantity <= db.func.coalesce(StoreProduct.reorder_level, 0))
    if q:
        pattern = f"%{q}%"
        alias_ids = db.session.query(ProductAlias.product_id).filter(ProductAlias.alias.ilike(pattern))
        query = query.filter(or_(Product.name.ilike(pattern), Product.brand.ilike(pattern), Product.sku.ilike(pattern),
                                 Product.barcode.ilike(pattern), Product.search_keywords.ilike(pattern), Product.id.in_(alias_ids)))
    rows = query.order_by((StoreProduct.stock_quantity - db.func.coalesce(StoreProduct.reorder_level, 0)).asc(), Product.name.asc()).limit(400).all()
    total_cost = sum((Decimal(str(r.stock_quantity or 0)) * Decimal(str(r.cost_price or 0)) for r in rows), Decimal("0"))
    total_retail = sum((Decimal(str(r.stock_quantity or 0)) * Decimal(str(r.selling_price or 0)) for r in rows), Decimal("0"))
    low_count = sum(1 for r in rows if Decimal(str(r.stock_quantity or 0)) <= Decimal(str(r.reorder_level or 0)))

    # Load the ledger in one query for the displayed pairs instead of issuing one
    # transaction-history query per product row. This keeps large catalogues usable.
    txn_map = {}
    history_available = True
    pairs = {(r.store_id, r.product_id) for r in rows}
    if pairs:
        try:
            txn_rows = (InventoryTransaction.query
                        .filter(tuple_(InventoryTransaction.store_id, InventoryTransaction.product_id).in_(list(pairs)))
                        .order_by(InventoryTransaction.created_at.asc(), InventoryTransaction.id.asc()).all())
            for txn in txn_rows:
                txn_map.setdefault((txn.store_id, txn.product_id), []).append(txn)
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Inventory ledger could not be loaded; displaying current stock without layer history")
            history_available = False

    def stock_layers(sp):
        txns = txn_map.get((sp.store_id, sp.product_id), [])
        net_tx = sum((Decimal(str(t.quantity or 0)) for t in txns), Decimal("0"))
        opening = Decimal(str(sp.stock_quantity or 0)) - net_tx
        layers = []
        if opening > 0:
            layers.append({"qty": opening, "remaining": opening, "when": sp.created_at, "label": "Opening stock", "source": "OLD"})
        for t in txns:
            qty = Decimal(str(t.quantity or 0))
            if qty > 0:
                layers.append({"qty": qty, "remaining": qty, "when": t.created_at,
                               "label": (t.notes or t.transaction_type or "Stock received").strip()[:80],
                               "source": "NEW" if t.transaction_type in {"PURCHASE", "ADJUSTMENT", "ADJUSTMENT_IN", "RECEIVE", "SCAN_STOCK", "OPENING_STOCK"} else "OLD"})
            elif qty < 0:
                to_consume = -qty
                for layer in layers:
                    if to_consume <= 0:
                        break
                    take = min(layer["remaining"], to_consume)
                    layer["remaining"] -= take
                    to_consume -= take
        remaining = [x for x in layers if x["remaining"] > 0]
        def _sort_timestamp(layer):
            when = layer.get("when")
            if not when:
                return 0.0
            try:
                return when.timestamp()
            except (AttributeError, OSError, ValueError):
                return 0.0
        remaining.sort(key=_sort_timestamp, reverse=True)
        for i, layer in enumerate(remaining):
            layer["is_newest"] = i == 0 and layer["source"] == "NEW"
        return remaining

    display_rows = [{"item": r, "layers": stock_layers(r)} for r in rows]
    return render_template("admin/inventory.html", rows=rows, display_rows=display_rows, stores=stores, store_id=store_id, selected_store=selected_store,
                           q=q, low=low, total_cost=total_cost, total_retail=total_retail, low_count=low_count,
                           history_available=history_available)


@bp.route(f"{ADMIN_BASE}/categories", methods=["GET", "POST"])
@admin_required("products.edit")
def categories():
    business_id = current_user.business_id
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Category name is required.", "error")
        elif Category.query.filter_by(business_id=business_id, name=name).first():
            flash("That category already exists.", "error")
        else:
            slug = re_slug = "-".join(name.lower().split())[:140]
            if Category.query.filter_by(business_id=business_id, slug=slug).first():
                slug = f"{slug}-{secrets.token_hex(2)}"
            db.session.add(Category(business_id=business_id, name=name, slug=slug, description=request.form.get("description", "").strip() or None, sort_order=int(request.form.get("sort_order", 0) or 0), is_active=True))
            db.session.commit(); audit("CATEGORY_CREATED", "Category", None, new_values={"name": name}); flash("Category created.", "success")
    cats = Category.query.filter_by(business_id=business_id).order_by(Category.sort_order, Category.name).all()
    usage = {c.id: Product.query.filter_by(category_id=c.id).count() for c in cats}
    return render_template("admin/categories.html", categories=cats, usage=usage)


@bp.post(f"{ADMIN_BASE}/categories/<category_id>/edit")
@admin_required("products.edit")
def edit_category(category_id):
    category = Category.query.filter_by(id=category_id, business_id=current_user.business_id).first_or_404()
    name = (request.form.get("name") or "").strip()[:160]
    if not name:
        flash("Category name is required.", "error")
        return redirect(url_for("admin.categories"))
    duplicate = Category.query.filter(Category.business_id == current_user.business_id,
                                      db.func.lower(Category.name) == name.lower(),
                                      Category.id != category.id).first()
    if duplicate:
        flash("Another category already uses that name.", "error")
        return redirect(url_for("admin.categories"))
    try:
        order = int(request.form.get("sort_order") or 0)
    except (TypeError, ValueError):
        flash("Sort order must be a whole number.", "error")
        return redirect(url_for("admin.categories"))
    old = {"name": category.name, "sort_order": category.sort_order}
    category.name = name
    category.description = (request.form.get("description") or "").strip() or None
    category.sort_order = order
    db.session.commit()
    audit("CATEGORY_UPDATED", "Category", category.id, old_values=old, new_values={"name": name, "sort_order": order})
    flash("Category updated.", "success")
    return redirect(url_for("admin.categories"))


@bp.post(f"{ADMIN_BASE}/categories/<category_id>/toggle")
@admin_required("products.edit")
def toggle_category(category_id):
    category = db.session.get(Category, category_id)
    if not category or category.business_id != current_user.business_id:
        return "Not found", 404
    category.is_active = not category.is_active
    db.session.commit(); audit("CATEGORY_STATUS_CHANGED", "Category", category.id, new_values={"active": category.is_active})
    flash(f"{category.name} is now {'active' if category.is_active else 'hidden'}.", "success")
    return redirect(url_for("admin.categories"))


@bp.route(f"{ADMIN_BASE}/suppliers", methods=["GET", "POST"])
@admin_required("inventory.view")
def suppliers():
    business_id = current_user.business_id
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Supplier name is required.", "error")
        else:
            supplier = Supplier(business_id=business_id, name=name, phone=request.form.get("phone", "").strip() or None,
                                email=request.form.get("email", "").strip() or None, address=request.form.get("address", "").strip() or None,
                                tax_identifier=request.form.get("tax_identifier", "").strip() or None, is_active=True)
            db.session.add(supplier); db.session.commit(); audit("SUPPLIER_CREATED", "Supplier", supplier.id, new_values={"name": name}); flash("Supplier added.", "success")
            return redirect(url_for("admin.suppliers"))
    rows = Supplier.query.filter_by(business_id=business_id).order_by(Supplier.is_active.desc(), Supplier.name.asc()).all()
    return render_template("admin/suppliers.html", suppliers=rows)


@bp.post(f"{ADMIN_BASE}/suppliers/<supplier_id>/toggle")
@admin_required("inventory.view")
def toggle_supplier(supplier_id):
    supplier = db.session.get(Supplier, supplier_id)
    if not supplier or supplier.business_id != current_user.business_id:
        return "Not found", 404
    supplier.is_active = not supplier.is_active
    db.session.commit(); audit("SUPPLIER_STATUS_CHANGED", "Supplier", supplier.id, new_values={"active": supplier.is_active})
    return redirect(url_for("admin.suppliers"))


@bp.route(f"{ADMIN_BASE}/purchases", methods=["GET", "POST"])
@admin_required("inventory.view")
def purchases():
    business_id = current_user.business_id
    stores = Store.query.filter_by(business_id=business_id).order_by(Store.name).all()
    suppliers = Supplier.query.filter_by(business_id=business_id, is_active=True).order_by(Supplier.name).all()
    products = Product.query.filter_by(status="ACTIVE").order_by(Product.name).limit(1500).all()
    if request.method == "POST":
        store = db.session.get(Store, request.form.get("store_id", ""))
        supplier = db.session.get(Supplier, request.form.get("supplier_id", ""))
        product = db.session.get(Product, request.form.get("product_id", ""))
        try:
            qty = Decimal(request.form.get("quantity", "0")); unit_cost = Decimal(request.form.get("unit_cost", "0")); tax = Decimal(request.form.get("tax", "0") or "0")
        except InvalidOperation:
            qty = Decimal("0"); unit_cost = Decimal("0"); tax = Decimal("0")
        if not store or store.business_id != business_id or not supplier or supplier.business_id != business_id or not product or qty <= 0 or unit_cost < 0 or tax < 0:
            flash("Select valid mart, supplier, product, quantity and cost.", "error")
        else:
            subtotal = qty * unit_cost
            ref = f"PO-{now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
            po = PurchaseOrder(business_id=business_id, store_id=store.id, supplier_id=supplier.id, reference_number=ref,
                               status="ORDERED", subtotal=subtotal, tax=tax, total=subtotal + tax, created_by=current_user.id)
            db.session.add(po); db.session.flush()
            db.session.add(PurchaseOrderItem(purchase_order_id=po.id, product_id=product.id, quantity=qty, unit_cost=unit_cost, tax=tax, total=subtotal + tax))
            db.session.commit(); audit("PURCHASE_ORDER_CREATED", "PurchaseOrder", po.id, new_values={"reference": ref, "total": str(po.total)})
            flash(f"Purchase order {ref} created.", "success")
            return redirect(url_for("admin.purchases"))
    rows = PurchaseOrder.query.filter_by(business_id=business_id).order_by(PurchaseOrder.created_at.desc()).limit(250).all()
    items = {}
    for po in rows:
        items[po.id] = PurchaseOrderItem.query.filter_by(purchase_order_id=po.id).all()
    stores_map = {s.id: s.name for s in stores}; suppliers_map = {s.id: s.name for s in suppliers}
    product_map = {p.id: p.name for p in products}
    return render_template("admin/purchases.html", purchases=rows, stores=stores, suppliers=suppliers, products=products, items=items,
                           stores_map=stores_map, suppliers_map=suppliers_map, product_map=product_map)


@bp.post(f"{ADMIN_BASE}/purchases/<purchase_id>/receive")
@admin_required("inventory.adjust")
def receive_purchase(purchase_id):
    po = db.session.get(PurchaseOrder, purchase_id)
    if not po or po.business_id != current_user.business_id:
        return "Not found", 404
    if po.status == "RECEIVED":
        flash("That purchase order is already received.", "error")
        return redirect(url_for("admin.purchases"))
    if po.status == "CANCELLED":
        flash("Cancelled purchase orders cannot be received.", "error")
        return redirect(url_for("admin.purchases"))
    lines = PurchaseOrderItem.query.filter_by(purchase_order_id=po.id).all()
    for line in lines:
        sp = StoreProduct.query.filter_by(store_id=po.store_id, product_id=line.product_id).first()
        if not sp:
            sp = StoreProduct(store_id=po.store_id, product_id=line.product_id, stock_quantity=0, reserved_quantity=0,
                              cost_price=line.unit_cost, selling_price=Decimal("0"), minimum_price=0,
                              is_available=False, available_online=False, available_pos=False)
            db.session.add(sp); db.session.flush()
        sp.stock_quantity = Decimal(sp.stock_quantity or 0) + Decimal(line.quantity)
        sp.cost_price = Decimal(line.unit_cost)
        db.session.add(InventoryTransaction(store_id=po.store_id, product_id=line.product_id, transaction_type="PURCHASE",
                                            quantity=Decimal(line.quantity), unit_cost=Decimal(line.unit_cost), reference_type="PURCHASE_ORDER",
                                            reference_id=po.id, created_by=current_user.id, notes=po.reference_number))
    po.status = "RECEIVED"
    db.session.commit(); audit("PURCHASE_RECEIVED", "PurchaseOrder", po.id, new_values={"status": po.status})
    flash(f"{po.reference_number} received and stock updated.", "success")
    return redirect(url_for("admin.purchases"))


@bp.get(f"{ADMIN_BASE}/messages")
@admin_required()
def customer_messages():
    business_id = current_user.business_id
    status_filter = (request.args.get("status") or "ALL").strip().upper()
    query = ContactMessage.query.filter_by(business_id=business_id)
    if status_filter in {"NEW", "IN_PROGRESS", "RESOLVED"}:
        query = query.filter_by(status=status_filter)
    rows = query.order_by(ContactMessage.created_at.desc()).limit(500).all()
    counts = {
        "NEW": ContactMessage.query.filter_by(business_id=business_id, status="NEW").count(),
        "IN_PROGRESS": ContactMessage.query.filter_by(business_id=business_id, status="IN_PROGRESS").count(),
        "RESOLVED": ContactMessage.query.filter_by(business_id=business_id, status="RESOLVED").count(),
    }
    return render_template("admin/customer_messages.html", rows=rows,
                           status_filter=status_filter, counts=counts)


@bp.post(f"{ADMIN_BASE}/messages/<message_id>/status")
@admin_required()
def update_customer_message_status(message_id):
    row = ContactMessage.query.filter_by(id=message_id, business_id=current_user.business_id).first_or_404()
    new_status = (request.form.get("status") or "").strip().upper()
    if new_status not in {"NEW", "IN_PROGRESS", "RESOLVED"}:
        flash("Choose a valid message status.", "error")
        return redirect(url_for("admin.customer_messages"))
    old_status = row.status
    row.status = new_status
    db.session.commit()
    audit("CUSTOMER_MESSAGE_STATUS_UPDATED", "ContactMessage", row.id,
          old_values={"status": old_status}, new_values={"status": new_status})
    flash("Message status updated.", "success")
    return redirect(url_for("admin.customer_messages", status=status_filter_for_redirect(new_status)))


def status_filter_for_redirect(value):
    return value if value in {"NEW", "IN_PROGRESS", "RESOLVED"} else "ALL"


@bp.get(f"{ADMIN_BASE}/customers")
@admin_required("reports.view")
def customers():
    business_id=current_user.business_id
    q=(request.args.get("q") or "").strip()
    query=Customer.query.filter_by(business_id=business_id)
    if q:
        needle=f"%{q}%"
        query=query.filter(or_(Customer.name.ilike(needle),Customer.phone.ilike(needle),Customer.email.ilike(needle)))
    rows=query.order_by(Customer.created_at.desc()).limit(500).all()
    ids=[c.id for c in rows]
    accounts=LoyaltyAccount.query.filter(LoyaltyAccount.business_id==business_id,LoyaltyAccount.customer_id.in_(ids)).all() if ids else []
    amap={a.customer_id:a for a in accounts}
    data=[]
    for customer in rows:
        account=amap.get(customer.id)
        data.append({"customer":customer,"points":account.points_balance if account else 0,"lifetime_points":account.lifetime_points if account else 0})
    return render_template("admin/customers.html",rows=data,q=q)

@bp.post(f"{ADMIN_BASE}/customers/<customer_id>/loyalty")
@admin_required("reports.view")
def adjust_loyalty(customer_id):
    customer = db.session.get(Customer, customer_id)
    if not customer or customer.business_id != current_user.business_id:
        return "Not found", 404
    try:
        points = int(request.form.get("points", "0"))
    except (TypeError, ValueError):
        points = 0
    if not points or abs(points) > 100000:
        flash("Enter a non-zero adjustment of up to 100,000 points.", "error")
        return redirect(url_for("admin.customers"))
    account = LoyaltyAccount.query.filter_by(business_id=current_user.business_id, customer_id=customer.id).first()
    if not account:
        account = LoyaltyAccount(business_id=current_user.business_id, customer_id=customer.id, points_balance=0, lifetime_points=0)
        db.session.add(account); db.session.flush()
    new_balance = account.points_balance + points
    if new_balance < 0:
        flash("Loyalty balance cannot go below zero.", "error")
        return redirect(url_for("admin.customers"))
    account.points_balance = new_balance
    if points > 0:
        account.lifetime_points += points
    db.session.add(LoyaltyTransaction(business_id=current_user.business_id, customer_id=customer.id, points=points,
                                      transaction_type="ADJUSTMENT", note="Administrator loyalty adjustment"))
    db.session.commit(); audit("LOYALTY_ADJUSTED", "Customer", customer.id, new_values={"points": points, "balance": new_balance})
    flash(f"{customer.name}: loyalty balance is now {new_balance} points.", "success")
    return redirect(url_for("admin.customers"))


@bp.get(f"{ADMIN_BASE}/shifts")
@admin_required("reports.view")
def shifts():
    business_id = current_user.business_id
    rows = (Shift.query.join(Store, Store.id == Shift.store_id).join(User, User.id == Shift.cashier_id)
            .filter(Store.business_id == business_id).order_by(Shift.opened_at.desc()).limit(300).all())
    stores = {s.id: s for s in Store.query.filter_by(business_id=business_id).all()}
    users = {u.id: u for u in User.query.filter_by(business_id=business_id).all()}
    return render_template("admin/shifts.html", shifts=rows, store_map=stores, user_map=users)


# ---------------------------------------------------------------------------
# Full control-centre management routes. These were intentionally kept out of
# the public shopping/merchant blueprints so the admin remains one protected
# workspace.
# ---------------------------------------------------------------------------

@bp.route(f"{ADMIN_BASE}/users", methods=["GET", "POST"])
@admin_required("users.manage")
def users():
    business_id = current_user.business_id
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        role_id = request.form.get("role_id") or ""
        store_id = request.form.get("store_id") or None
        email = (request.form.get("email") or "").strip() or None
        phone = (request.form.get("phone") or "").strip() or None
        role = db.session.get(Role, role_id)
        store = db.session.get(Store, store_id) if store_id else None
        if not name or not username or len(password) < 8 or not role:
            flash("Name, username, a role and a password of at least 8 characters are required.", "error")
        elif role.name == "OWNER":
            flash("Use the existing master administrator account for owner access. Create staff as Manager, Cashier, Stock Controller or another staff role.", "error")
        elif User.query.filter_by(username=username).first():
            flash("That username is already in use.", "error")
        elif email and User.query.filter(User.email == email).first():
            flash("That email is already in use.", "error")
        elif store and store.business_id != business_id:
            flash("The selected mart does not belong to this business.", "error")
        else:
            user = User(
                business_id=business_id, store_id=store.id if store else None,
                name=name, username=username, email=email, phone=phone,
                role_id=role.id, is_active=True,
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            audit("STAFF_CREATED", "User", user.id, new_values={"name": name, "username": username, "role": role.name, "store_id": store.id if store else None})
            flash(f"{name} can now sign in as {role.name.replace('_', ' ').title()}.", "success")
            return redirect(url_for("admin.users"))
    roles = Role.query.filter(Role.name != "OWNER").order_by(Role.name).all()
    stores = Store.query.filter_by(business_id=business_id).order_by(Store.name).all()
    rows = User.query.filter_by(business_id=business_id).order_by(User.is_active.desc(), User.name.asc()).all()
    return render_template("admin/users.html", users=rows, roles=roles, stores=stores)


@bp.post(f"{ADMIN_BASE}/users/<user_id>/toggle")
@admin_required("users.manage")
def toggle_user(user_id):
    user = db.session.get(User, user_id)
    if not user or user.business_id != current_user.business_id:
        return "Not found", 404
    if user.id == current_user.id:
        flash("You cannot disable the account you are currently using.", "error")
        return redirect(url_for("admin.users"))
    user.is_active = not user.is_active
    db.session.commit()
    audit("STAFF_STATUS_CHANGED", "User", user.id, new_values={"active": user.is_active})
    flash(f"{user.name} is now {'active' if user.is_active else 'disabled'}.", "success")
    return redirect(url_for("admin.users"))


@bp.post(f"{ADMIN_BASE}/users/<user_id>/reset-password")
@admin_required("users.manage")
def reset_user_password(user_id):
    user = db.session.get(User, user_id)
    if not user or user.business_id != current_user.business_id or user.id == current_user.id:
        return "Not found", 404
    password = request.form.get("password") or ""
    if len(password) < 8:
        flash("New password must be at least 8 characters.", "error")
    else:
        user.set_password(password)
        db.session.commit()
        audit("STAFF_PASSWORD_RESET", "User", user.id)
        flash(f"Password reset for {user.name}.", "success")
    return redirect(url_for("admin.users"))


@bp.route(f"{ADMIN_BASE}/stores", methods=["GET", "POST"])
@admin_required("inventory.view")
def stores():
    business_id = current_user.business_id
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        code = (request.form.get("code") or "").strip().upper()
        phone = (request.form.get("phone") or "").strip() or None
        address = (request.form.get("address") or "").strip() or None
        def _store_num(v):
            try:
                return float(v) if str(v or "").strip() else None
            except ValueError:
                return None
        latitude = _store_num(request.form.get("latitude"))
        longitude = _store_num(request.form.get("longitude"))
        if latitude is not None and not -90 <= latitude <= 90:
            latitude = None
        if longitude is not None and not -180 <= longitude <= 180:
            longitude = None
        if not name or not code:
            flash("Mart name and code are required.", "error")
        elif Store.query.filter_by(business_id=business_id, code=code).first():
            flash("That mart code is already in use.", "error")
        else:
            store = Store(business_id=business_id, name=name, code=code, phone=phone, address=address, latitude=latitude, longitude=longitude, is_active=True)
            db.session.add(store)
            db.session.commit()
            audit("MART_CREATED", "Store", store.id, new_values={"name": name, "code": code})
            flash(f"{name} created.", "success")
            return redirect(url_for("admin.stores"))
    rows = Store.query.filter_by(business_id=business_id).order_by(Store.is_active.desc(), Store.name.asc()).all()
    return render_template("admin/stores.html", stores=rows)


@bp.post(f"{ADMIN_BASE}/stores/<store_id>/edit")
@admin_required("inventory.view")
def edit_store(store_id):
    store = db.session.get(Store, store_id)
    if not store or store.business_id != current_user.business_id:
        return "Not found", 404
    name = (request.form.get("name") or "").strip()
    code = (request.form.get("code") or "").strip().upper()
    if not name or not code:
        flash("Mart name and code are required.", "error")
        return redirect(url_for("admin.stores"))
    duplicate = Store.query.filter(Store.business_id == store.business_id, Store.code == code, Store.id != store.id).first()
    if duplicate:
        flash("That mart code belongs to another mart.", "error")
        return redirect(url_for("admin.stores"))
    def _num(v):
        try:
            return float(v) if str(v or "").strip() else None
        except ValueError:
            return None
    old = {"name": store.name, "code": store.code, "phone": store.phone, "address": store.address, "active": store.is_active}
    store.name = name; store.code = code; store.phone = (request.form.get("phone") or "").strip() or None
    store.address = (request.form.get("address") or "").strip() or None
    store.latitude = _num(request.form.get("latitude")); store.longitude = _num(request.form.get("longitude"))
    store.is_active = request.form.get("active") == "1"
    db.session.commit()
    audit("MART_UPDATED", "Store", store.id, old_values=old, new_values={"name": store.name, "code": store.code, "active": store.is_active})
    flash(f"{store.name} updated.", "success")
    return redirect(url_for("admin.stores"))


@bp.post(f"{ADMIN_BASE}/stores/<store_id>/delete")
@admin_required("inventory.view")
def delete_store(store_id):
    store = db.session.get(Store, store_id)
    if not store or store.business_id != current_user.business_id:
        return "Not found", 404
    active_count = Store.query.filter_by(business_id=store.business_id, is_active=True).count()
    if store.is_active and active_count <= 1:
        flash("Keep at least one active mart. Deactivate it only after another mart is active.", "error")
        return redirect(url_for("admin.stores"))
    store.is_active = False
    db.session.commit()
    audit("MART_DEACTIVATED", "Store", store.id, new_values={"active": False})
    flash(f"{store.name} has been deactivated. Historical sales remain intact.", "success")
    return redirect(url_for("admin.stores"))


@bp.route(f"{ADMIN_BASE}/expenses", methods=["GET", "POST"])
@admin_required("reports.view")
def expenses():
    business_id = current_user.business_id
    stores = Store.query.filter_by(business_id=business_id).order_by(Store.name).all()
    if request.method == "POST":
        category = (request.form.get("category") or "General").strip() or "General"
        description = (request.form.get("description") or "").strip()
        store_id = request.form.get("store_id") or None
        try:
            amount = Decimal(request.form.get("amount", "0"))
        except InvalidOperation:
            amount = Decimal("0")
        store = db.session.get(Store, store_id) if store_id else None
        if not description or amount <= 0 or (store and store.business_id != business_id):
            flash("Enter a description, positive amount and valid mart.", "error")
        else:
            row = Expense(business_id=business_id, store_id=store.id if store else None, category=category,
                          description=description, amount=amount, created_by=current_user.id)
            db.session.add(row); db.session.commit()
            audit("EXPENSE_RECORDED", "Expense", row.id, new_values={"category": category, "amount": str(amount), "store_id": store.id if store else None})
            flash("Expense recorded.", "success")
            return redirect(url_for("admin.expenses"))
    rows = Expense.query.filter_by(business_id=business_id).order_by(Expense.incurred_at.desc()).limit(500).all()
    total = db.session.query(db.func.coalesce(db.func.sum(Expense.amount), 0)).filter_by(business_id=business_id).scalar() or 0
    return render_template("admin/expenses.html", rows=rows, stores=stores, total=total)


@bp.route(f"{ADMIN_BASE}/pricing", methods=["GET", "POST"])
@admin_required("products.edit")
def pricing():
    business_id = current_user.business_id
    stores = Store.query.filter_by(business_id=business_id).order_by(Store.name).all()
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        rule_type = (request.form.get("rule_type") or "COST_PLUS_PERCENT").strip().upper()
        store_id = request.form.get("store_id") or None
        try:
            margin = Decimal(request.form.get("margin_percent", "0") or "0")
            markup = Decimal(request.form.get("fixed_markup", "0") or "0")
            rounding = Decimal(request.form.get("rounding_rule", "1") or "1")
            min_margin = Decimal(request.form.get("min_margin_percent", "0") or "0")
            max_discount = Decimal(request.form.get("max_discount_percent", "0") or "0")
            priority = int(request.form.get("priority", "100") or "100")
        except (InvalidOperation, ValueError):
            margin = markup = min_margin = max_discount = Decimal("0"); rounding = Decimal("1"); priority = 100
        store = db.session.get(Store, store_id) if store_id else None
        if not name or rule_type not in {"COST_PLUS_PERCENT", "FIXED_MARKUP"} or (store and store.business_id != business_id):
            flash("Enter a rule name and valid mart/type.", "error")
        elif margin < 0 or markup < 0 or rounding <= 0 or min_margin < 0 or max_discount < 0:
            flash("Pricing values cannot be negative and rounding must be greater than zero.", "error")
        else:
            rule = PricingRule(business_id=business_id, store_id=store.id if store else None, name=name,
                               rule_type=rule_type, margin_percent=margin, fixed_markup=markup,
                               rounding_rule=rounding, min_margin_percent=min_margin,
                               max_discount_percent=max_discount, priority=priority, is_active=True)
            db.session.add(rule); db.session.commit()
            audit("PRICING_RULE_CREATED", "PricingRule", rule.id, new_values={"name": name, "type": rule_type})
            flash("Pricing rule created.", "success")
            return redirect(url_for("admin.pricing"))
    rows = PricingRule.query.filter_by(business_id=business_id).order_by(PricingRule.priority.asc(), PricingRule.name.asc()).all()
    store_map = {s.id: s.name for s in stores}
    return render_template("admin/pricing.html", rules=rows, stores=stores, store_map=store_map)


@bp.post(f"{ADMIN_BASE}/pricing/<rule_id>/toggle")
@admin_required("products.edit")
def toggle_pricing_rule(rule_id):
    rule = db.session.get(PricingRule, rule_id)
    if not rule or rule.business_id != current_user.business_id:
        return "Not found", 404
    rule.is_active = not rule.is_active
    db.session.commit()
    audit("PRICING_RULE_STATUS_CHANGED", "PricingRule", rule.id, new_values={"active": rule.is_active})
    flash(f"{rule.name} is now {'active' if rule.is_active else 'off'}.", "success")
    return redirect(url_for("admin.pricing"))


@bp.post(f"{ADMIN_BASE}/pricing/apply")
@admin_required("products.edit")
def apply_pricing_rules():
    from services.pricing import suggested_price
    business_id = current_user.business_id
    changed = 0
    rows = StoreProduct.query.join(Store).filter(Store.business_id == business_id).all()
    active_rules = PricingRule.query.filter_by(business_id=business_id, is_active=True).order_by(PricingRule.priority.asc()).all()
    for sp in rows:
        rule = next((r for r in active_rules if r.store_id in {None, sp.store_id}), None)
        if not rule:
            continue
        new_price = suggested_price(sp, rule)
        old_price = Decimal(str(sp.selling_price or 0))
        if new_price != old_price:
            sp.selling_price = new_price
            sp.pricing_rule_id = rule.id
            db.session.add(PriceHistory(store_product_id=sp.id, old_price=old_price, new_price=new_price,
                                        reason=f"Applied pricing rule: {rule.name}", source="RULE", changed_by=current_user.id))
            changed += 1
    db.session.commit()
    audit("PRICING_RULES_APPLIED", "Business", business_id, new_values={"changed_prices": changed})
    flash(f"Pricing engine applied to {changed} store prices.", "success")
    return redirect(url_for("admin.pricing"))


@bp.route(f"{ADMIN_BASE}/settings", methods=["GET", "POST"])
@admin_required()
def settings():
    business_id=current_user.business_id
    business=Business.query.filter_by(id=business_id).first_or_404()
    footer_setting=SystemSetting.query.filter_by(business_id=business_id,key="footer_text").first()
    loyalty_setting=SystemSetting.query.filter_by(business_id=business_id,key="loyalty_points_per_100").first()
    brand_setting=SystemSetting.query.filter_by(business_id=business_id,key="brand_name").first()
    announcement_setting=SystemSetting.query.filter_by(business_id=business_id,key="storefront_announcement").first()
    sidebar_ad_title_setting=SystemSetting.query.filter_by(business_id=business_id,key="storefront_sidebar_ad_title").first()
    sidebar_ad_body_setting=SystemSetting.query.filter_by(business_id=business_id,key="storefront_sidebar_ad_body").first()
    sidebar_ad_link_setting=SystemSetting.query.filter_by(business_id=business_id,key="storefront_sidebar_ad_link").first()
    control2_approval_setting=SystemSetting.query.filter_by(business_id=business_id,key="control2_can_approve_payments").first()
    advertising_phone_setting=SystemSetting.query.filter_by(business_id=business_id,key="advertising_contact_phone").first()
    advertising_email_setting=SystemSetting.query.filter_by(business_id=business_id,key="advertising_contact_email").first()
    social_settings = {name: SystemSetting.query.filter_by(business_id=business_id, key="social_" + name).first() for name in ("facebook", "instagram", "tiktok", "whatsapp")}
    gateway_setting = SystemSetting.query.filter_by(business_id=business_id,key="storefront_gateway_links").first()
    proof_setting_keys = (
        "storefront_public_visitors", "storefront_rating_score", "storefront_rating_count",
        "storefront_review_quote_1", "storefront_review_author_1", "storefront_review_area_1",
        "storefront_review_quote_2", "storefront_review_author_2", "storefront_review_area_2",
        "storefront_review_quote_3", "storefront_review_author_3", "storefront_review_area_3",
    )
    proof_settings = {row.key: row for row in SystemSetting.query.filter(
        SystemSetting.business_id == business_id, SystemSetting.key.in_(proof_setting_keys)
    ).all()}
    default_gateway_text = "\n".join([
        "Denmart Property | Homes, rentals & land | https://trorinovationstech.co.ke/ | P",
        "Denmart Schools | Schools & institutions | https://kenyanschools.co.ke/ | S",
        "Denmart Travels | Travel, tickets & events | https://travel.trorinovationstech.co.ke/ | T",
        "Denmart Furniture | Furniture enquiries | mailto:tororinnovations@gmail.com?subject=Denmart%20Furniture%20enquiry | F",
        "Cakes & Bakery | Sell cakes and baked goods | mailto:tororinnovations@gmail.com?subject=Sell%20cakes%20with%20Denmart | B",
        "Sell with us | Become a Denmart partner | mailto:tororinnovations@gmail.com?subject=Sell%20on%20Denmart | +",
    ])
    announcement_display = (brand_display_copy(announcement_setting.value, brand_display_name(brand_setting.value if brand_setting else "")) if announcement_setting and announcement_setting.value else f"{brand_display_name(brand_setting.value if brand_setting else '')}  •  YOUR NEIGHBOURHOOD SUPERMARKET  •  SHOP ONLINE AT DENMART.CO.KE")
    if announcement_display.strip().upper() == "DENMART SUPERMARKET  •  EVERYDAY ESSENTIALS  •  SHOP ONLINE AT DENMART.CO.KE":
        announcement_display = f"{brand_display_name(brand_setting.value if brand_setting else '')}  •  YOUR NEIGHBOURHOOD SUPERMARKET  •  SHOP ONLINE AT DENMART.CO.KE"
    if request.method=="POST":
        name=(request.form.get("business_name") or "").strip()[:200]
        brand_name=(request.form.get("brand_name") or "").strip()[:100]
        announcement=(request.form.get("storefront_announcement") or "").strip()[:300]
        sidebar_ad_title=(request.form.get("sidebar_ad_title") or "").strip()[:100]
        sidebar_ad_body=(request.form.get("sidebar_ad_body") or "").strip()[:300]
        sidebar_ad_link=(request.form.get("sidebar_ad_link") or "").strip()[:300]
        advertising_phone=(request.form.get("advertising_contact_phone") or "").strip()[:40]
        advertising_email=(request.form.get("advertising_contact_email") or "").strip()[:160]
        social_values = {name: (request.form.get("social_" + name) or "").strip()[:300] for name in social_settings}
        gateway_lines = (request.form.get("gateway_links") or "").splitlines()
        gateway_rows = []
        for line in gateway_lines:
            bits = [part.strip() for part in line.split("|", 3)]
            if len(bits) != 4 or not all(bits[:3]):
                continue
            gate_name, gate_description, gate_url, gate_symbol = bits
            if not gate_url.startswith(("https://", "http://", "mailto:")):
                continue
            gateway_rows.append({"name":gate_name[:60],"description":gate_description[:90],"url":gate_url[:300],"symbol":(gate_symbol[:2] or gate_name[:1]).upper()})
        gateway_rows = gateway_rows[:12]
        for name, value in social_values.items():
            if value and not value.startswith(("https://", "http://")):
                flash(f"Enter a full HTTPS link for {name.title()}.", "error")
                return redirect(url_for("admin.settings"))
        if advertising_email and ("@" not in advertising_email or " " in advertising_email):
            flash("Enter a valid advertising contact email address.", "error")
            return redirect(url_for("admin.settings"))
        control2_can_approve = "1" if request.form.get("control2_can_approve_payments") == "1" else "0"
        visitors_raw = (request.form.get("storefront_public_visitors") or "").strip().replace(",", "")
        rating_score_raw = (request.form.get("storefront_rating_score") or "").strip()
        rating_count_raw = (request.form.get("storefront_rating_count") or "").strip().replace(",", "")
        try:
            visitors_value = str(max(0, int(visitors_raw))) if visitors_raw else ""
        except ValueError:
            flash("Enter a whole number for the public visitor figure, or leave it blank.", "error")
            return redirect(url_for("admin.settings"))
        try:
            rating_score = Decimal(rating_score_raw) if rating_score_raw else None
            if rating_score is not None and (not rating_score.is_finite() or rating_score < 0 or rating_score > 5):
                raise ValueError
        except (InvalidOperation, ValueError):
            flash("Enter a rating between 0 and 5, or leave it blank.", "error")
            return redirect(url_for("admin.settings"))
        try:
            rating_count_value = str(max(0, int(rating_count_raw))) if rating_count_raw else ""
        except ValueError:
            flash("Enter a whole number for the rating count, or leave it blank.", "error")
            return redirect(url_for("admin.settings"))
        proof_values = {
            "storefront_public_visitors": visitors_value,
            "storefront_rating_score": (str(rating_score.quantize(Decimal("0.1"))) if rating_score is not None else ""),
            "storefront_rating_count": rating_count_value,
        }
        for index in range(1, 4):
            proof_values[f"storefront_review_quote_{index}"] = (request.form.get(f"storefront_review_quote_{index}") or "").strip()[:360]
            proof_values[f"storefront_review_author_{index}"] = (request.form.get(f"storefront_review_author_{index}") or "").strip()[:100]
            proof_values[f"storefront_review_area_{index}"] = (request.form.get(f"storefront_review_area_{index}") or "").strip()[:80]
        if sidebar_ad_link and not (sidebar_ad_link.startswith("/") or sidebar_ad_link.startswith("https://")):
            sidebar_ad_link = ""
        footer=(request.form.get("footer_text") or "").strip()[:500]
        if name: business.name=name
        brand_setting=brand_setting or SystemSetting(business_id=business_id,key="brand_name")
        brand_setting.value=brand_name or "Denmart Supermarket"
        announcement_setting=announcement_setting or SystemSetting(business_id=business_id,key="storefront_announcement")
        announcement_setting.value=announcement
        sidebar_ad_title_setting=sidebar_ad_title_setting or SystemSetting(business_id=business_id,key="storefront_sidebar_ad_title")
        sidebar_ad_title_setting.value=sidebar_ad_title
        sidebar_ad_body_setting=sidebar_ad_body_setting or SystemSetting(business_id=business_id,key="storefront_sidebar_ad_body")
        sidebar_ad_body_setting.value=sidebar_ad_body
        sidebar_ad_link_setting=sidebar_ad_link_setting or SystemSetting(business_id=business_id,key="storefront_sidebar_ad_link")
        sidebar_ad_link_setting.value=sidebar_ad_link
        control2_approval_setting=control2_approval_setting or SystemSetting(business_id=business_id,key="control2_can_approve_payments")
        control2_approval_setting.value=control2_can_approve
        advertising_phone_setting=advertising_phone_setting or SystemSetting(business_id=business_id,key="advertising_contact_phone")
        advertising_phone_setting.value=advertising_phone
        advertising_email_setting=advertising_email_setting or SystemSetting(business_id=business_id,key="advertising_contact_email")
        advertising_email_setting.value=advertising_email
        for name, value in social_values.items():
            row = social_settings[name] or SystemSetting(business_id=business_id, key="social_" + name)
            row.value = value
            db.session.add(row)
        gateway_setting = gateway_setting or SystemSetting(business_id=business_id,key="storefront_gateway_links")
        gateway_setting.value = json.dumps(gateway_rows, ensure_ascii=False)
        db.session.add(gateway_setting)
        for key, value in proof_values.items():
            row = proof_settings.get(key) or SystemSetting(business_id=business_id, key=key)
            row.value = value
            db.session.add(row)
        footer_setting=footer_setting or SystemSetting(business_id=business_id,key="footer_text")
        footer_setting.value=footer
        try: lp=max(0,int(request.form.get("loyalty_points_per_100","1") or "1"))
        except ValueError: lp=1
        loyalty_setting=loyalty_setting or SystemSetting(business_id=business_id,key="loyalty_points_per_100")
        loyalty_setting.value=str(lp)
        uploaded=request.files.get("business_logo")
        if uploaded and uploaded.filename:
            raw=uploaded.read()
            if raw:
                business.logo_url="data:"+(uploaded.mimetype or "image/png")+";base64,"+base64.b64encode(raw).decode("ascii")
        if request.form.get("remove_logo")=="1": business.logo_url=None
        db.session.commit(); audit("SETTINGS_UPDATED","Business",business_id,new_values={"business_name":business.name})
        flash("Settings saved.","success")
    return render_template("admin/settings.html",business=business,footer_text=brand_display_copy(footer_setting.value, brand_display_name(brand_setting.value if brand_setting else "")) if footer_setting else "",
                           brand_name=brand_display_name(brand_setting.value if brand_setting else ""),
                           storefront_announcement=announcement_display,
                           sidebar_ad_title=brand_display_copy(sidebar_ad_title_setting.value, brand_display_name(brand_setting.value if brand_setting else "")) if sidebar_ad_title_setting else "",
                           sidebar_ad_body=brand_display_copy(sidebar_ad_body_setting.value, brand_display_name(brand_setting.value if brand_setting else "")) if sidebar_ad_body_setting else "",
                           sidebar_ad_link=sidebar_ad_link_setting.value if sidebar_ad_link_setting else "",
                           control2_can_approve_payments=(control2_approval_setting.value if control2_approval_setting else "0") == "1",
                           advertising_contact_phone=advertising_phone_setting.value if advertising_phone_setting else "",
                           advertising_contact_email=advertising_email_setting.value if advertising_email_setting else "",
                           social_links={name: (row.value if row else "") for name, row in social_settings.items()},
                           gateway_links_text=("\n".join(" | ".join([g.get("name",""),g.get("description",""),g.get("url",""),g.get("symbol","")]) for g in (json.loads(gateway_setting.value or "[]") if gateway_setting and gateway_setting.value else [])) if gateway_setting else default_gateway_text),
                           storefront_proof={key: (row.value if row else "") for key, row in proof_settings.items()},
                           loyalty_points_per_100=loyalty_setting.value if loyalty_setting else "1")

def _reports_payload(days):
    """Return correctly aggregated, gap-filled report data for charts and tables."""
    business_id = current_user.business_id
    today = now().date()
    start_date = today - timedelta(days=days - 1)
    since = datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc)

    # Aggregate sales without joining SaleItem: joining items first multiplies each
    # receipt total by its number of lines and gives incorrect reports.
    sales_rows = db.session.query(
        db.func.date(Sale.created_at),
        db.func.coalesce(db.func.sum(Sale.total), 0),
    ).filter(
        Sale.business_id == business_id,
        Sale.status == "COMPLETED",
        Sale.created_at >= since,
    ).group_by(db.func.date(Sale.created_at)).all()

    item_rows = db.session.query(
        db.func.date(Sale.created_at),
        db.func.coalesce(db.func.sum(SaleItem.quantity), 0),
    ).join(Sale, Sale.id == SaleItem.sale_id).filter(
        Sale.business_id == business_id,
        Sale.status == "COMPLETED",
        Sale.created_at >= since,
    ).group_by(db.func.date(Sale.created_at)).all()

    sales_by_day = {str(day): float(total or 0) for day, total in sales_rows}
    items_by_day = {str(day): float(qty or 0) for day, qty in item_rows}
    daily_rows = []
    for offset in range(days):
        day = (start_date + timedelta(days=offset)).isoformat()
        daily_rows.append({"date": day, "sales": round(sales_by_day.get(day, 0.0), 2),
                           "items": round(items_by_day.get(day, 0.0), 3)})

    top_rows = db.session.query(
        SaleItem.product_id,
        SaleItem.product_name_snapshot,
        db.func.coalesce(db.func.sum(SaleItem.quantity), 0),
        db.func.coalesce(db.func.sum(SaleItem.line_total), 0),
    ).join(Sale, Sale.id == SaleItem.sale_id).filter(
        Sale.business_id == business_id,
        Sale.status == "COMPLETED",
        Sale.created_at >= since,
    ).group_by(SaleItem.product_id, SaleItem.product_name_snapshot).order_by(
        db.func.sum(SaleItem.line_total).desc()
    ).limit(12).all()

    total_sales = round(sum(row["sales"] for row in daily_rows), 2)
    total_items = round(sum(row["items"] for row in daily_rows), 3)
    sales_count = Sale.query.filter(
        Sale.business_id == business_id,
        Sale.status == "COMPLETED",
        Sale.created_at >= since,
    ).count()

    previous_since = since - timedelta(days=days)
    previous_sales = db.session.query(db.func.coalesce(db.func.sum(Sale.total), 0)).filter(
        Sale.business_id == business_id,
        Sale.status == "COMPLETED",
        Sale.created_at >= previous_since,
        Sale.created_at < since,
    ).scalar() or 0
    previous_sales = float(previous_sales)
    change_percent = None if previous_sales == 0 else round(((total_sales - previous_sales) / previous_sales) * 100, 1)

    top_products = [{"name": name or "Unnamed product", "qty": round(float(qty or 0), 3),
                     "sales": round(float(amount or 0), 2)} for _, name, qty, amount in top_rows]
    return {
        "days": days,
        "daily_rows": daily_rows,
        "top_products": top_products,
        "total_sales": total_sales,
        "total_items": total_items,
        "sales_count": sales_count,
        "average_basket": round(total_sales / sales_count, 2) if sales_count else 0.0,
        "average_daily_sales": round(total_sales / days, 2) if days else 0.0,
        "previous_sales": round(previous_sales, 2),
        "change_percent": change_percent,
        "refreshed_at": now().isoformat(),
    }


@bp.get(f"{ADMIN_BASE}/reports/data")
@admin_required("reports.view")
def reports_data():
    try:
        days = max(1, min(int(request.args.get("days", 30)), 365))
    except (TypeError, ValueError):
        days = 30
    response = jsonify(_reports_payload(days))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@bp.get(f"{ADMIN_BASE}/reports")
@admin_required("reports.view")
def reports():
    try:
        days = max(1, min(int(request.args.get("days", 30)), 365))
    except (TypeError, ValueError):
        days = 30
    report_payload = _reports_payload(days)
    return render_template(
        "admin/reports.html",
        days=days,
        report_payload=report_payload,
        total_sales=report_payload["total_sales"],
        total_items=report_payload["total_items"],
        daily_rows=report_payload["daily_rows"],
        top_products=report_payload["top_products"],
    )

@bp.get(f"{ADMIN_BASE}/audit")
@admin_required()
def audit_page():
    q = (request.args.get("q") or "").strip()
    query = AuditLog.query.filter_by(business_id=current_user.business_id)
    if q:
        needle = f"%{q}%"
        query = query.filter(or_(AuditLog.action.ilike(needle), AuditLog.entity_type.ilike(needle), AuditLog.entity_id.ilike(needle)))
    logs = query.order_by(AuditLog.created_at.desc()).limit(500).all()
    user_ids = {row.user_id for row in logs if row.user_id}
    audit_users = {user.id: user for user in User.query.filter(User.business_id == current_user.business_id, User.id.in_(user_ids)).all()} if user_ids else {}
    return render_template("admin/audit.html", logs=logs, audit_users=audit_users, q=q)


@bp.route(f"{ADMIN_BASE}/system-errors", methods=["GET", "POST"])
@admin_required()
def system_errors():
    business_id = current_user.business_id
    if request.method == "POST":
        if request.form.get("action") == "clear_all":
            count = SystemError.query.filter_by(business_id=business_id).count()
            SystemError.query.filter_by(business_id=business_id).delete(synchronize_session=False)
            audit("SYSTEM_ERROR_LOG_CLEARED", "Business", business_id, new_values={"deleted_errors": count})
            db.session.commit()
            flash(f"Cleared {count} historical system-error entries. New incidents will be recorded normally.", "success")
            return redirect(url_for("admin.system_errors"))
        error_id = request.form.get("error_id") or ""
        row = db.session.get(SystemError, error_id)
        if row and row.business_id == business_id:
            row.resolved = True
            db.session.commit()
            audit("SYSTEM_ERROR_RESOLVED", "SystemError", row.id)
            flash("System error marked resolved.", "success")
        return redirect(url_for("admin.system_errors"))
    errors = SystemError.query.filter_by(business_id=business_id).order_by(SystemError.resolved.asc(), SystemError.created_at.desc()).limit(500).all()
    return render_template("admin/system_errors.html", errors=errors)


@bp.get(f"{ADMIN_BASE}/security")
@admin_required()
def security():
    business_id = current_user.business_id
    users = User.query.filter_by(business_id=business_id).all()
    logs = AuditLog.query.filter_by(business_id=business_id).order_by(AuditLog.created_at.desc()).limit(500).all()
    return render_template("admin/security.html", users=users, logs=logs)


@bp.get(f"{ADMIN_BASE}/backups")
@admin_required("backup.create")
def backups():
    latest = AuditLog.query.filter_by(business_id=current_user.business_id).filter(
        AuditLog.action.in_(["BACKUP_JSON_EXPORTED", "BACKUP_SQLITE_EXPORTED", "BACKUP_JSON_RESTORED", "BACKUP_SQLITE_RESTORED", "PRICE_INVENTORY_EXPORTED", "PRICE_INVENTORY_RESTORED"])
    ).order_by(AuditLog.created_at.desc()).limit(40).all()
    return render_template("admin/backups.html", latest=latest)


@bp.get(f"{ADMIN_BASE}/export.json")
@admin_required("backup.create")
def export_json():
    payload = export_database_json()
    audit("BACKUP_JSON_EXPORTED", "Business", current_user.business_id, new_values={"format": "json"})
    raw = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    return send_file(BytesIO(raw), mimetype="application/json", as_attachment=True,
                     download_name=f"real-mart-backup-{now().strftime('%Y%m%d-%H%M%S')}.json")


@bp.get(f"{ADMIN_BASE}/export.sqlite")
@admin_required("backup.create")
def export_sqlite():
    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    path = Path(tmp.name)
    try:
        # Build and verify the complete snapshot before opening it to the browser.
        create_sqlite_snapshot(path)
        audit("BACKUP_SQLITE_EXPORTED", "Business", current_user.business_id, new_values={"format": "sqlite"})

        @after_this_request
        def cleanup(response):
            try:
                path.unlink(missing_ok=True)
            except Exception:
                current_app.logger.warning("Could not remove temporary SQLite backup %s", path)
            return response

        return send_file(
            path,
            mimetype="application/vnd.sqlite3",
            as_attachment=True,
            conditional=True,
            etag=False,
            max_age=0,
            download_name=f"real-mart-backup-{now().strftime('%Y%m%d-%H%M%S')}.sqlite",
        )
    except Exception as exc:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        current_app.logger.exception("SQLite backup generation failed")
        flash(f"SQLite backup could not be generated: {str(exc)[:220]}", "error")
        return redirect(url_for("admin.backups"))


@bp.get(f"{ADMIN_BASE}/export.price-inventory")
@admin_required("backup.create")
def export_price_inventory():
    """Export current per-store prices and stock, without operational history."""
    from decimal import Decimal

    stores = Store.query.filter_by(business_id=current_user.business_id).all()
    store_by_id = {store.id: store for store in stores}
    store_products = (StoreProduct.query.join(Store, Store.id == StoreProduct.store_id)
                      .filter(Store.business_id == current_user.business_id)
                      .order_by(Store.code.asc(), StoreProduct.product_id.asc()).all())
    rows = []
    for item in store_products:
        store = store_by_id.get(item.store_id)
        if not store:
            continue
        product = item.product
        rows.append({
            "store_code": str(store.code or "").strip().upper(),
            "store_name": str(store.name or "").strip(),
            "product_id": str(item.product_id),
            "product_slug": str(product.slug or "") if product else "",
            "product_name": str(product.name or "") if product else "",
            "sku": str(product.sku or "") if product else "",
            "barcode": str(product.barcode or "") if product else "",
            "cost_price": str(item.cost_price if item.cost_price is not None else 0),
            "selling_price": str(item.selling_price if item.selling_price is not None else 0),
            "minimum_price": str(item.minimum_price if item.minimum_price is not None else 0),
            "maximum_price": str(item.maximum_price) if item.maximum_price is not None else None,
            "stock_quantity": str(item.stock_quantity if item.stock_quantity is not None else 0),
            "reserved_quantity": str(item.reserved_quantity if item.reserved_quantity is not None else 0),
            "reorder_level": str(item.reorder_level if item.reorder_level is not None else 0),
            "is_available": bool(item.is_available),
            "available_online": bool(item.available_online),
            "available_pos": bool(item.available_pos),
            "storefront_sort_order": item.storefront_sort_order,
        })

    payload = {
        "format": "denmart-price-inventory-v1",
        "exported_at": now().isoformat(),
        "currency": "KES",
        "business_name": str(current_user.business.name or "Denmart Supermarket"),
        "store_count": len(stores),
        "row_count": len(rows),
        "rows": rows,
    }
    audit("PRICE_INVENTORY_EXPORTED", "Business", current_user.business_id,
          new_values={"format": payload["format"], "rows": len(rows), "stores": len(stores)})
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return send_file(BytesIO(raw), mimetype="application/json", as_attachment=True,
                     download_name=f"denmart-price-stock-{now().strftime('%Y%m%d-%H%M%S')}.json")


@bp.post(f"{ADMIN_BASE}/restore/price-inventory")
@admin_required("backup.create")
def restore_price_inventory():
    """Restore only SKU pricing/inventory state; retain all operational tables."""
    from decimal import Decimal, InvalidOperation

    upload = request.files.get("price_inventory_file")
    if request.form.get("confirm_price_inventory") != "APPLY" or not upload:
        flash("Choose a price and stock snapshot and confirm APPLY before importing.", "error")
        return redirect(url_for("admin.backups"))

    try:
        raw = upload.stream.read()
        if not raw:
            raise ValueError("The selected price and stock file is empty.")
        payload = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(payload, dict) or payload.get("format") != "denmart-price-inventory-v1":
            raise ValueError("Unsupported file. Choose a Denmart price and stock snapshot.")
        incoming_rows = payload.get("rows")
        if not isinstance(incoming_rows, list) or not incoming_rows:
            raise ValueError("The snapshot has no price and stock rows.")
        if len(incoming_rows) > 100000:
            raise ValueError("The snapshot contains too many rows to process safely.")

        target_stores = Store.query.filter_by(business_id=current_user.business_id).all()
        target_by_code = {str(store.code or "").strip().upper(): store for store in target_stores}
        source_codes = {str(row.get("store_code") or "").strip().upper()
                        for row in incoming_rows if isinstance(row, dict)}
        incoming_product_ids = {str(row.get("product_id") or "").strip()
                                for row in incoming_rows if isinstance(row, dict)}
        incoming_product_ids.discard("")
        incoming_product_slugs = {str(row.get("product_slug") or "").strip()
                                  for row in incoming_rows if isinstance(row, dict)}
        incoming_product_slugs.discard("")
        known_products_by_id = {product.id: product for product in Product.query
                                .filter(Product.id.in_(incoming_product_ids)).all()} if incoming_product_ids else {}
        known_products_by_slug = {product.slug: product for product in Product.query
                                  .filter(Product.slug.in_(incoming_product_slugs)).all()} if incoming_product_slugs else {}
        # Only infer a branch when both source and destination have exactly one.
        single_store_fallback = (len(target_stores) == 1 and len(source_codes) == 1)
        if not target_stores:
            raise ValueError("No store is configured for this business. Complete setup first.")

        decimal_fields = ("cost_price", "selling_price", "minimum_price", "maximum_price",
                          "stock_quantity", "reserved_quantity", "reorder_level")
        boolean_fields = ("is_available", "available_online", "available_pos")
        seen = set()
        prepared = []
        for index, source in enumerate(incoming_rows, start=1):
            if not isinstance(source, dict):
                raise ValueError(f"Row {index} is not a valid object.")
            store_code = str(source.get("store_code") or "").strip().upper()
            store = target_by_code.get(store_code)
            if not store and single_store_fallback:
                store = target_stores[0]
            if not store:
                # Do not silently assign one branch's stock to another branch.
                continue
            source_product_id = str(source.get("product_id") or "").strip()
            product_slug = str(source.get("product_slug") or "").strip()
            if not source_product_id and not product_slug:
                raise ValueError(f"Row {index} is missing its product ID and slug.")
            product = known_products_by_id.get(source_product_id)
            if product and product_slug and product.slug != product_slug:
                product = None
            if not product and product_slug:
                product = known_products_by_slug.get(product_slug)
            if not product:
                continue
            product_id = product.id
            key = (store.id, product_id)
            if key in seen:
                raise ValueError(f"The snapshot contains a duplicate product/store row at row {index}.")
            seen.add(key)
            values = {}
            for field in decimal_fields:
                value = source.get(field)
                if value is None and field == "maximum_price":
                    values[field] = None
                    continue
                try:
                    number = Decimal(str(value if value is not None else 0))
                except (InvalidOperation, TypeError, ValueError):
                    raise ValueError(f"Row {index} has an invalid {field.replace('_', ' ')} value.")
                if not number.is_finite() or number < 0:
                    raise ValueError(f"Row {index} has a negative or invalid {field.replace('_', ' ')} value.")
                values[field] = number
            for field in boolean_fields:
                value = source.get(field, False)
                if not isinstance(value, (bool, int)) or value not in (True, False, 0, 1):
                    raise ValueError(f"Row {index} has an invalid {field.replace('_', ' ')} flag.")
                values[field] = bool(value)
            sort_order = source.get("storefront_sort_order")
            if sort_order is not None:
                try:
                    sort_order = int(sort_order)
                except (TypeError, ValueError):
                    raise ValueError(f"Row {index} has an invalid storefront order.")
            values["storefront_sort_order"] = sort_order
            # Products without a valid selling price must not be switched on for online sales.
            if values["selling_price"] <= 0:
                values["available_online"] = False
                values["available_pos"] = False
            prepared.append((store, product_id, values))

        if not prepared:
            raise ValueError("No rows matched products and stores in this database. Check that the GitHub catalogue has loaded and store codes match.")

        target_store_ids = {store.id for store, _, _ in prepared}
        target_product_ids = {product_id for _, product_id, _ in prepared}
        existing_rows = (StoreProduct.query.filter(StoreProduct.store_id.in_(target_store_ids),
                                                   StoreProduct.product_id.in_(target_product_ids)).all()
                         if target_store_ids and target_product_ids else [])
        existing_map = {(item.store_id, item.product_id): item for item in existing_rows}
        pricing_rules = {}
        applied = created = 0
        for store, product_id, values in prepared:
            item = existing_map.get((store.id, product_id))
            if not item:
                if store.id not in pricing_rules:
                    pricing_rules[store.id] = (PricingRule.query.filter_by(
                        business_id=current_user.business_id, store_id=store.id
                    ).order_by(PricingRule.priority.asc()).first())
                active_rule = pricing_rules[store.id]
                item = StoreProduct(store_id=store.id, product_id=product_id,
                                    pricing_rule_id=active_rule.id if active_rule else None)
                db.session.add(item)
                existing_map[(store.id, product_id)] = item
                created += 1
            for field, value in values.items():
                setattr(item, field, value)
            applied += 1

        db.session.commit()
        skipped = len(incoming_rows) - len(prepared)
        audit("PRICE_INVENTORY_RESTORED", "Business", current_user.business_id,
              new_values={"format": payload["format"], "rows_applied": applied,
                          "rows_created": created, "rows_skipped": skipped,
                          "exported_at": payload.get("exported_at")})
        flash(f"Price and stock snapshot applied: {applied:,} product/store rows. {created:,} missing rows created; {skipped:,} unmatched rows skipped. Sales, customers, orders and payments were not changed.", "success")
        return redirect(url_for("admin.backups"))
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception("Price and stock restore failed")
        flash(f"Price and stock restore failed: {str(exc)[:220]}", "error")
        return redirect(url_for("admin.backups"))


@bp.post(f"{ADMIN_BASE}/restore/json")
@admin_required("backup.create")
def restore_json():
    upload = request.files.get("backup_file")
    if request.form.get("confirm") != "RESTORE" or not upload:
        flash("Choose a backup and confirm RESTORE before importing.", "error")
        return redirect(url_for("admin.backups"))
    try:
        raw = upload.stream.read()
        if not raw:
            raise ValueError("The selected backup file is empty.")
        # UTF-8 BOMs and filename extensions are both accepted; the content is
        # the authority, so files exported by Real Mart are accepted regardless
        # of browser-provided MIME type or filename casing.
        payload = json.loads(raw.decode("utf-8-sig"))
        restore_database_json(payload)
        # Keep the current admin session after restore. If the restored database
        # does not contain this account, Flask-Login will naturally reject it later.
        flash("JSON backup restored successfully. Your current admin session has been retained.", "success")
        return redirect("/control")
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception("JSON restore failed")
        flash(f"Restore failed: {str(exc)[:220]}", "error")
        return redirect(url_for("admin.backups"))


@bp.post(f"{ADMIN_BASE}/restore/sqlite")
@admin_required("backup.create")
def restore_sqlite():
    import tempfile
    upload = request.files.get("backup_file")
    if request.form.get("confirm") != "RESTORE" or not upload:
        flash("Choose a backup and confirm RESTORE before importing.", "error")
        return redirect(url_for("admin.backups"))
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    path = Path(tmp.name)
    try:
        upload.save(path)
        restore_sqlite_snapshot(path)
        # Keep the current admin session after restore. If the restored database
        # does not contain this account, Flask-Login will naturally reject it later.
        flash("SQLite backup restored successfully. Your current admin session has been retained.", "success")
        return redirect("/control")
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception("SQLite restore failed")
        flash(f"Restore failed: {str(exc)[:220]}", "error")
        return redirect(url_for("admin.backups"))
    finally:
        try: path.unlink(missing_ok=True)
        except Exception: pass


