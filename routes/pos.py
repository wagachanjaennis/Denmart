from decimal import Decimal, InvalidOperation
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo
import secrets
from flask import Blueprint, jsonify, render_template, request, Response
from flask_login import current_user, login_required
from sqlalchemy import literal, select, union_all, or_, cast, String, func, exists
from extensions import csrf, db
from models import (Sale, SaleItem, StoreProduct, InventoryTransaction, Shift, now, Store, User, SystemSetting,
                    PayOrder, PayOrderItem, PayReceipt)
from services.branding import brand_display_name
from services.audit import audit

bp=Blueprint("pos", __name__)

def _history_iso(value):
    """Serialize database timestamps with an explicit UTC offset for all browsers."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()

def cashier_required(fn):
    from functools import wraps
    @wraps(fn)
    @login_required
    def wrapped(*args,**kwargs):
        from flask import session
        if session.get("portal")!="pos" or not current_user.is_active or not current_user.business_id or not current_user.role:
            return jsonify(error="forbidden"),403
        if not current_user.store_id:
            store=Store.query.filter_by(business_id=current_user.business_id,is_active=True).order_by(Store.created_at).first()
            if not store:return jsonify(error="no_active_store"),503
            current_user.store_id=store.id; db.session.commit()
        return fn(*args,**kwargs)
    return wrapped

@bp.get("/merchant/on")
@cashier_required
def dashboard_entry():
    store=db.session.get(Store,current_user.store_id)
    shift=Shift.query.filter_by(store_id=current_user.store_id,cashier_id=current_user.id,status="OPEN").first()
    last_agent=User.query.filter(User.business_id==current_user.business_id,User.store_id==current_user.store_id,User.id!=current_user.id,User.last_login_at.isnot(None)).order_by(User.last_login_at.desc()).first()
    brand = SystemSetting.query.filter_by(business_id=current_user.business_id, key="brand_name").first()
    display_name = brand_display_name(brand.value if brand else "")
    return render_template("pos/index.html",store=store,shift=shift,last_agent=last_agent,business_name=display_name,footer_text="",title="Till")

@bp.get("/merchant/manifest.webmanifest")
def pos_manifest():
    base=request.host_url.rstrip("/")
    business = Store.query.filter_by(is_active=True).order_by(Store.created_at).first()
    brand = SystemSetting.query.filter_by(business_id=(business.business_id if business else None), key="brand_name").first() if business else None
    display_name = brand_display_name(brand.value if brand else "")
    return jsonify({"name":f"{display_name} Till","short_name":"Till","start_url":f"{base}/merchant/on","scope":f"{base}/merchant","display":"standalone","background_color":"#f5faf7","theme_color":"#10a37f","description":"Store sales application.","icons":[{"src":f"{base}/static/pwa/icon.svg","sizes":"any","type":"image/svg+xml","purpose":"any maskable"}]})

@bp.get("/merchant/sw.js")
def pos_service_worker():
    js = r"""const CACHE='denmart-agent-offline-v4-sales-history-pwa-scroll';
const CACHE_PREFIX='denmart-agent-offline-';
const STATIC=CACHE+'-static', PAGES=CACHE+'-pages', IMAGES=CACHE+'-images', DB='denmart-device-v2', STORE='records';
const ASSETS=['/static/css/app.css?v=20261127-merchant-history-scroll-v2','/static/js/pos.js?v=20261127-sales-history-pwa-scroll','/static/js/offline-core.js?v=20261127-merchant-history-scroll-v2','/static/pwa/icon.svg','/static/pwa/pos-offline.html','/merchant/manifest.webmanifest','/merchant/offline-login'];
async function openDB(){return new Promise((resolve,reject)=>{const r=indexedDB.open(DB,1);r.onupgradeneeded=()=>{if(!r.result.objectStoreNames.contains(STORE))r.result.createObjectStore(STORE,{keyPath:'key'});};r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});}
async function readLocal(key){try{const db=await openDB();return await new Promise((resolve,reject)=>{const r=db.transaction(STORE,'readonly').objectStore(STORE).get(key);r.onsuccess=()=>resolve(r.result?.value);r.onerror=()=>reject(r.error);});}catch(_){return null;}}
async function writeLocal(key,value){try{const db=await openDB();await new Promise((resolve,reject)=>{const tx=db.transaction(STORE,'readwrite');tx.objectStore(STORE).put({key,value,updatedAt:new Date().toISOString()});tx.oncomplete=resolve;tx.onerror=tx.onabort=()=>reject(tx.error);});}catch(_){}}
async function allowedOffline(){const session=await readLocal('offline:session:pos');if(!session||!session.username||Date.now()-Number(session.lastActive||0)>30*60*1000)return false;const owner=await readLocal('offline:cache-owner:pos');const cred=await readLocal('offline:credential:pos:'+session.username);if(!owner||owner.username!==session.username||!cred||!cred.verified||Date.now()-Number(cred.activatedAt||0)>30*24*60*60*1000)return false;await writeLocal('offline:session:pos',{...session,lastActive:Date.now()});return true;}
async function cachePage(request,response){try{if(!response.ok||response.redirected||new URL(response.url).pathname!==new URL(request.url).pathname)return;const body=await response.clone().text();if(!body.includes('<html')&&!body.includes('<!doctype'))return;if(!body.includes('name="offline-access-portal" content="pos"'))return;const match=body.match(/<meta name="offline-access-user" content="([^"]+)"/);if(!match||!match[1])return;const username=match[1].trim().toLocaleLowerCase();const cred=await readLocal('offline:credential:pos:'+username);const pending=await readLocal('offline:pending-credential:pos:'+username);if(!(cred&&cred.verified)&&!(pending&&pending.createdAt&&Date.now()-Number(pending.createdAt)<10*60*1000))return;const owner=await readLocal('offline:cache-owner:pos');const pageCache=await caches.open(PAGES);if(owner&&owner.username&&owner.username!==username){for(const key of await pageCache.keys())await pageCache.delete(key);}await pageCache.put(request,response.clone());}catch(_){}}
async function offlinePage(request){const url=new URL(request.url),path=url.pathname;if(path==='/merchant/offline-login'||path==='/merchant')return (await caches.match('/merchant/offline-login'))||(await caches.match('/merchant'))||new Response('Offline. Sign in online once to enable offline till access.',{status:503});if(await allowedOffline()){const c=await caches.open(PAGES);const hit=await c.match(request)||await c.match(url.origin+path);if(hit)return hit;const home=await c.match('/merchant/on');if(home)return home;}return (await caches.match('/merchant/offline-login'))||(await caches.match('/static/pwa/pos-offline.html'))||new Response('Till offline. Sign in online once first.',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}});}
self.addEventListener('install',e=>e.waitUntil((async()=>{const c=await caches.open(STATIC);await Promise.all(ASSETS.map(async u=>{try{const r=await fetch(u,{cache:'no-store'});if(r.ok)await c.put(u,r);}catch(_){}}));await self.skipWaiting();})()));
self.addEventListener('activate',e=>e.waitUntil((async()=>{
  const keys=await caches.keys();
  for(const oldKey of keys){
    if(!oldKey.startsWith(CACHE_PREFIX)||oldKey.startsWith(CACHE))continue;
    const suffix=['-static','-pages','-images'].find(value=>oldKey.endsWith(value));
    if(!suffix)continue;
    const destination=suffix==='-static'?STATIC:suffix==='-pages'?PAGES:IMAGES;
    try{
      const oldCache=await caches.open(oldKey),newCache=await caches.open(destination);
      for(const request of await oldCache.keys()){
        if(await newCache.match(request))continue;
        const response=await oldCache.match(request);
        if(response){try{await newCache.put(request,response);}catch(_){}}
      }
    }catch(_){}
  }
  for(const key of keys){if(key.startsWith(CACHE_PREFIX)&&!key.startsWith(CACHE))await caches.delete(key);}
  await self.clients.claim();
})()));
self.addEventListener('fetch',e=>{const req=e.request,u=new URL(req.url);if(req.method!=='GET')return;if(req.destination==='image'){e.respondWith((async()=>{const c=await caches.open(IMAGES);const old=await c.match(req);const refresh=fetch(req).then(async r=>{if(r.ok||r.type==='opaque'){try{await c.put(req,r.clone());}catch(_){}}return r;}).catch(()=>null);if(old){e.waitUntil(refresh);return old;}return await refresh||new Response('',{status:504});})());return;}if(u.origin!==location.origin)return;const asset=req.destination==='style'||req.destination==='script'||req.destination==='font'||['/static/css/app.css','/static/js/pos.js','/static/js/offline-core.js','/static/pwa/icon.svg','/static/pwa/pos-offline.html','/merchant/manifest.webmanifest'].includes(u.pathname);if(asset){e.respondWith((async()=>{const c=await caches.open(STATIC);try{const r=await fetch(req);if(r.ok)c.put(req,r.clone());return r;}catch(_){return await c.match(req,{ignoreSearch:true})||new Response('',{status:503});}})());return;}if(u.pathname==='/merchant/offline-login'||u.pathname==='/merchant'||u.pathname==='/merchant/on'||u.pathname.startsWith('/merchant/')){if(u.pathname==='/merchant/sw.js')return;e.respondWith((async()=>{try{const r=await fetch(req);if(req.mode==='navigate')await cachePage(req,r);return r;}catch(_){if(req.mode==='navigate')return offlinePage(req);return new Response('Till action unavailable offline. Cash sales can be queued by the local POS workspace.',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}});}})());}});
"""
    return Response(js, mimetype="application/javascript", headers={"Service-Worker-Allowed": "/merchant", "Cache-Control": "no-cache"})
@bp.get("/merchant/receipt/<receipt_number>")
@cashier_required
def receipt(receipt_number):
    sale=Sale.query.filter_by(receipt_number=receipt_number).first_or_404()
    if sale.store_id!=current_user.store_id:return "Forbidden",403
    if sale.status != "COMPLETED":
        return Response("This sale has not been approved and completed yet. No receipt is available until approval.", status=409, mimetype="text/plain")
    items=SaleItem.query.filter_by(sale_id=sale.id).all()
    sale_stamp=sale.completed_at or sale.created_at
    if sale_stamp.tzinfo is None:
        sale_stamp=sale_stamp.replace(tzinfo=timezone.utc)
    sale_time=sale_stamp.astimezone(ZoneInfo("Africa/Nairobi")).strftime("%d %b %Y, %H:%M")
    return render_template("pos/receipt.html",sale=sale,items=items,sale_time=sale_time)

def _create_sale(data):
    items=data.get("items") or []
    client_ref=(data.get("client_ref") or "").strip()[:60]
    # Idempotency lookup must run before shift validation: the original request may
    # have committed while its response was lost and the shift may since be closed.
    if client_ref:
        existing=Sale.query.filter_by(receipt_number=client_ref).first()
        if existing:
            if existing.store_id != current_user.store_id or existing.cashier_id != current_user.id:
                return None,(jsonify(error="client_ref_conflict",message="This sale reference belongs to another till or cashier."),409)
            return existing,(jsonify(ok=True,sale_id=existing.id,receipt_number=existing.receipt_number,total=str(existing.total),status=existing.status,approval_required=existing.status!="COMPLETED",duplicate=True),200)
    shift=Shift.query.filter_by(store_id=current_user.store_id,cashier_id=current_user.id,status="OPEN").first()
    if not shift: return None,(jsonify(error="shift_not_open"),409)
    if not items: return None,(jsonify(error="cart_empty"),400)
    subtotal=Decimal("0"); prepared=[]
    for raw in items:
        sp=(StoreProduct.query.filter_by(id=raw.get("store_product_id"),store_id=current_user.store_id).with_for_update().first())
        try: qty=Decimal(str(raw.get("quantity",0)))
        except InvalidOperation:return None,(jsonify(error="invalid_quantity"),400)
        if not sp or not sp.available_pos or not sp.is_available or qty<=0:return None,(jsonify(error="invalid_item"),400)
        # Offline transactions carry the price the cashier actually saw. Never
        # silently recalculate at a changed price during reconnect/sync.
        if raw.get("unit_price") is not None:
            try: expected_price=Decimal(str(raw.get("unit_price"))).quantize(Decimal("0.01"))
            except InvalidOperation:return None,(jsonify(error="invalid_price"),400)
            current_price=Decimal(str(sp.selling_price)).quantize(Decimal("0.01"))
            if expected_price != current_price:
                return None,(jsonify(error="price_changed",product=sp.product.name,recorded_price=str(expected_price),current_price=str(current_price),message="The product price changed since this basket was saved. This sale was not submitted; review the basket and confirm the price with the customer."),409)
        available=Decimal(str(sp.stock_quantity or 0))-Decimal(str(sp.reserved_quantity or 0))
        if available<qty:return None,(jsonify(error="insufficient_stock",product=sp.product.name,available=str(available)),409)
        line=Decimal(str(sp.selling_price))*qty; subtotal+=line; prepared.append((sp,qty,line))
    receipt_number=client_ref or f"DM-{now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3).upper()}"
    customer_name = str(data.get("customer_name") or "").strip()[:160] or None
    customer_phone = str(data.get("customer_phone") or "").strip()[:40] or None
    sale=Sale(business_id=current_user.business_id,store_id=current_user.store_id,cashier_id=current_user.id,
              receipt_number=receipt_number,subtotal=subtotal,total=subtotal,customer_name=customer_name,
              customer_phone=customer_phone,status="PENDING_APPROVAL",completed_at=None)
    db.session.add(sale); db.session.flush()
    for sp,qty,line in prepared:
        # Hold stock while cash approval is pending. Cashiers cannot complete a sale
        # merely by pressing the button; inventory changes only after owner approval.
        sp.reserved_quantity=Decimal(str(sp.reserved_quantity or 0))+qty
        db.session.add(SaleItem(sale_id=sale.id,product_id=sp.product_id,product_name_snapshot=sp.product.name,barcode_snapshot=sp.product.barcode,unit_price=sp.selling_price,quantity=qty,line_total=line))
    db.session.commit(); audit("SALE_PENDING_APPROVAL","Sale",sale.id,new_values={"total":str(sale.total),"status":"PENDING_APPROVAL"})
    return sale,(jsonify(ok=True,sale_id=sale.id,receipt_number=receipt_number,total=str(sale.total),status=sale.status,approval_required=True,message="Cash sale submitted for administrator approval. It is not completed and stock has not been deducted yet."),200)

@csrf.exempt
@bp.post("/api/pos/sales")
@cashier_required
def create_sale():
    sale,response=_create_sale(request.get_json(silent=True) or {})
    if response:return response

@csrf.exempt
@bp.post("/api/pos/shifts/open")
@cashier_required
def open_shift():
    existing=Shift.query.filter_by(store_id=current_user.store_id,cashier_id=current_user.id,status="OPEN").first()
    if existing:return jsonify(error="shift_already_open",id=existing.id),409
    shift=Shift(store_id=current_user.store_id,cashier_id=current_user.id)
    db.session.add(shift); db.session.commit(); audit("SHIFT_OPENED","Shift",shift.id,new_values={})
    return jsonify(ok=True,shift_id=shift.id)

@csrf.exempt
@bp.post("/api/pos/shifts/close")
@cashier_required
def close_shift():
    shift=Shift.query.filter_by(store_id=current_user.store_id,cashier_id=current_user.id,status="OPEN").first()
    if not shift:return jsonify(error="shift_not_open"),409
    shift.closed_at=now(); shift.status="CLOSED"
    db.session.commit(); audit("SHIFT_CLOSED","Shift",shift.id,new_values={})
    return jsonify(ok=True,shift_id=shift.id)

@bp.get("/api/pos/day-summary")
@cashier_required
def day_summary():
    today=db.func.date(Sale.created_at)==db.func.current_date()
    count,total=db.session.query(db.func.count(Sale.id),db.func.coalesce(db.func.sum(Sale.total),0)).filter(Sale.store_id==current_user.store_id,Sale.status=="COMPLETED",today).first()
    return jsonify(ok=True,sales_count=int(count or 0),sales_total=str(total or 0))

@bp.get("/api/pos/sales-history")
@cashier_required
def sales_history():
    """Return the authenticated cashier's store-scoped transaction timeline."""
    return _sales_history_payload(current_user.store_id, current_user.business_id)


@bp.get("/control2/api/sales-history")
@login_required
def control2_sales_history():
    """Return the business-wide transaction timeline to Control 2 managers only."""
    from flask import session
    if (session.get("portal") != "control2" or not current_user.is_authenticated
            or not current_user.is_active or not current_user.business_id
            or not current_user.role or current_user.role.name != "MANAGER"):
        return jsonify(error="forbidden"), 403
    return _sales_history_payload(None, current_user.business_id)


def _sales_history_payload(store_filter, business_filter):
    """Return a paginated timeline for a business, optionally restricted to one store."""
    try:
        limit = max(1, min(int(request.args.get("limit", 50)), 100))
        offset = max(0, min(int(request.args.get("offset", 0)), 100000))
    except (TypeError, ValueError):
        return jsonify(error="invalid_pagination"), 400

    search_term = str(request.args.get("q") or "").strip()[:120].casefold()
    period = str(request.args.get("period") or "30")
    state = str(request.args.get("status") or "all").lower()
    if period not in {"7", "30", "all"} or state not in {"all", "completed", "pending", "rejected"}:
        return jsonify(error="invalid_filter"), 400

    # Filters come from the authenticated route wrapper: a cashier is restricted
    # to their store, while a Control 2 manager sees their whole business.
    pos_rows = select(
        literal("POS").label("kind"), Sale.id.label("record_id"), Sale.store_id.label("store_id"), Sale.created_at.label("created_at"),
        Sale.total.label("total"), literal(None).cast(Sale.total.type).label("paid_amount"),
        literal(0).cast(Sale.total.type).label("delivery_fee"), Sale.status.label("status"), Sale.receipt_number.label("reference"),
        Sale.customer_name.label("customer_name"), Sale.customer_phone.label("customer_phone"),
        Sale.cashier_id.label("cashier_id"), literal("").label("payment_status"),
        literal("").label("fulfillment_status"), literal("").label("payment_method"),
        Sale.completed_at.label("paid_at"), literal("").label("transaction_code"),
    ).where(Sale.business_id == business_filter)
    if store_filter is not None:
        pos_rows = pos_rows.where(Sale.store_id == store_filter)

    online_rows = select(
        literal("ONLINE").label("kind"), PayOrder.id.label("record_id"), PayOrder.store_id.label("store_id"), PayOrder.created_at.label("created_at"),
        PayOrder.expected_amount.label("total"), PayOrder.paid_amount.label("paid_amount"),
        PayOrder.delivery_fee.label("delivery_fee"), PayOrder.payment_status.label("status"), PayOrder.reference.label("reference"),
        PayOrder.customer_name.label("customer_name"), PayOrder.customer_phone.label("customer_phone"),
        literal(None).cast(Sale.cashier_id.type).label("cashier_id"), PayOrder.payment_status.label("payment_status"),
        PayOrder.fulfillment_status.label("fulfillment_status"), PayOrder.payment_method.label("payment_method"),
        PayOrder.paid_at.label("paid_at"), PayOrder.mpesa_transaction_code.label("transaction_code"),
    ).where(PayOrder.business_id == business_filter, PayOrder.channel == "ONLINE")
    if store_filter is not None:
        online_rows = online_rows.where(PayOrder.store_id == store_filter)

    timeline = union_all(pos_rows, online_rows).subquery()
    timeline_query = select(timeline)
    if period != "all":
        timeline_query = timeline_query.where(timeline.c.created_at >= now() - timedelta(days=int(period)))
    if state == "completed":
        timeline_query = timeline_query.where(or_(timeline.c.status == "COMPLETED", timeline.c.payment_status == "PAID"))
    elif state == "pending":
        timeline_query = timeline_query.where(or_(
            timeline.c.status.in_(["PENDING_APPROVAL", "PENDING", "MANUAL_REVIEW"]),
            timeline.c.payment_status.in_(["PENDING", "MANUAL_REVIEW", "PARTIALLY_PAID"]),
        ))
    elif state == "rejected":
        timeline_query = timeline_query.where(or_(
            timeline.c.status.in_(["REJECTED", "EXPIRED", "CANCELLED", "VOIDED"]),
            timeline.c.payment_status.in_(["REJECTED", "EXPIRED", "CANCELLED", "VOIDED"]),
        ))
    if search_term:
        like_term = f"%{search_term}%"
        search_predicates = [
            func.lower(cast(timeline.c.reference, String)).like(like_term),
            func.lower(cast(timeline.c.customer_name, String)).like(like_term),
            func.lower(cast(timeline.c.customer_phone, String)).like(like_term),
            func.lower(cast(timeline.c.transaction_code, String)).like(like_term),
            exists(select(1).where(SaleItem.sale_id == timeline.c.record_id,
                                   timeline.c.kind == "POS",
                                   func.lower(SaleItem.product_name_snapshot).like(like_term))),
            exists(select(1).where(PayOrderItem.payment_order_id == timeline.c.record_id,
                                   timeline.c.kind == "ONLINE",
                                   func.lower(PayOrderItem.product_name_snapshot).like(like_term))),
            exists(select(1).where(
                PayOrder.business_id == business_filter,
                PayOrder.store_id == timeline.c.store_id,
                PayOrder.channel == "POS",
                PayOrder.reference == func.substr(timeline.c.reference, 5),
                timeline.c.kind == "POS",
                or_(func.lower(PayOrder.customer_name).like(like_term),
                    func.lower(PayOrder.customer_phone).like(like_term),
                    func.lower(PayOrder.paid_name).like(like_term),
                    func.lower(PayOrder.paid_phone).like(like_term)),
            )),
            exists(select(1).where(
                PayOrder.id == timeline.c.record_id,
                PayOrder.business_id == business_filter,
                PayOrder.channel == "ONLINE",
                timeline.c.kind == "ONLINE",
                or_(func.lower(PayOrder.paid_name).like(like_term),
                    func.lower(PayOrder.paid_phone).like(like_term)),
            )),
            exists(select(1).select_from(PayReceipt).join(
                PayOrder, PayReceipt.matched_payment_order_id == PayOrder.id
            ).where(
                PayOrder.business_id == business_filter,
                PayOrder.store_id == timeline.c.store_id,
                PayOrder.channel == "POS",
                PayOrder.reference == func.substr(timeline.c.reference, 5),
                timeline.c.kind == "POS",
                or_(func.lower(PayReceipt.payer_name).like(like_term),
                    func.lower(PayReceipt.payer_phone).like(like_term)),
            )),
        ]
        timeline_query = timeline_query.where(or_(*search_predicates))
    result_rows = db.session.execute(
        timeline_query.order_by(timeline.c.created_at.desc(), timeline.c.reference.desc(), timeline.c.kind.asc(), timeline.c.record_id.asc())
        .limit(limit + 1).offset(offset)
    ).mappings().all()
    has_more = len(result_rows) > limit
    result_rows = result_rows[:limit]

    sale_ids = [row["record_id"] for row in result_rows if row["kind"] == "POS"]
    online_ids = [row["record_id"] for row in result_rows if row["kind"] == "ONLINE"]
    sale_items = (SaleItem.query.filter(SaleItem.sale_id.in_(sale_ids))
                  .order_by(SaleItem.product_name_snapshot).all()) if sale_ids else []
    online_items = (PayOrderItem.query.filter(PayOrderItem.payment_order_id.in_(online_ids))
                    .order_by(PayOrderItem.product_name_snapshot).all()) if online_ids else []
    online_orders = ({order.id: order for order in PayOrder.query.filter(
        PayOrder.business_id == business_filter, PayOrder.channel == "ONLINE", PayOrder.id.in_(online_ids)
    ).all()} if online_ids else {})

    sale_item_map = {}
    for item in sale_items:
        sale_item_map.setdefault(item.sale_id, []).append({
            "name": item.product_name_snapshot, "quantity": str(item.quantity),
            "unit_price": str(item.unit_price), "line_total": str(item.line_total),
        })
    online_item_map = {}
    for item in online_items:
        online_item_map.setdefault(item.payment_order_id, []).append({
            "name": item.product_name_snapshot, "quantity": str(item.quantity),
            "unit_price": str(item.unit_price), "line_total": str(item.line_total),
        })

    # POS electronic-payment orders use a stable POS-{payment reference} receipt.
    # Match only within this store and business to recover payer details safely.
    history_store_ids = list({row["store_id"] for row in result_rows if row["store_id"]})
    pos_references = [str(row["reference"])[4:] for row in result_rows
                      if row["kind"] == "POS" and str(row["reference"]).startswith("POS-")]
    pos_orders = (PayOrder.query.filter(PayOrder.business_id == business_filter,
                                        PayOrder.store_id.in_(history_store_ids),
                                        PayOrder.channel == "POS", PayOrder.reference.in_(pos_references)).all()
                  if pos_references and history_store_ids else [])
    pos_order_map = {f"POS-{order.reference}"[:60]: order for order in pos_orders}
    order_ids = [order.id for order in pos_orders]
    receipt_map = {}
    if order_ids:
        receipts = (PayReceipt.query.filter(PayReceipt.business_id == business_filter,
                                             PayReceipt.matched_payment_order_id.in_(order_ids))
                    .order_by(PayReceipt.received_at.desc()).all())
        for receipt in receipts:
            receipt_map.setdefault(receipt.matched_payment_order_id, receipt)

    cashier_ids = [row["cashier_id"] for row in result_rows if row["kind"] == "POS" and row["cashier_id"]]
    cashiers = ({user.id: user.name for user in User.query.filter(User.business_id == business_filter,
                                                                  User.id.in_(cashier_ids)).all()}
                if cashier_ids else {})
    store_ids = list({row["store_id"] for row in result_rows if row["store_id"]})
    store_names = ({store.id: store.name for store in Store.query.filter(
        Store.business_id == business_filter, Store.id.in_(store_ids)).all()} if store_ids else {})

    records = []
    for row in result_rows:
        is_pos = row["kind"] == "POS"
        order = pos_order_map.get(str(row["reference"])) if is_pos else None
        receipt = receipt_map.get(order.id) if order else None
        if is_pos:
            receipt_name = receipt.payer_name if receipt and (receipt.payer_name_normalized or "").upper() not in {"MPESA PAYER", "BANK PAYER"} else None
            buyer_name = row["customer_name"] or (order.paid_name if order else None) or receipt_name or (order.customer_name if order else None)
            buyer_phone = row["customer_phone"] or (order.paid_phone if order else None) or (receipt.payer_phone if receipt else None) or (order.customer_phone if order else None)
            payment_method = order.payment_method if order else "CASH"
            channel = "POS BANK" if payment_method == "BANK_TRANSFER" else "POS M-PESA" if order else "POS CASH"
            payment_status = order.payment_status if order else ("PAID" if row["status"] == "COMPLETED" else row["status"])
            fulfillment_status = order.fulfillment_status if order else ""
            transaction_code = (order.mpesa_transaction_code if order else None) or (receipt.transaction_code if receipt else None)
            paid_at = _history_iso(order.paid_at) if order and order.paid_at else None
            paid_by_name = (order.paid_name if order else None) or (receipt.payer_name if receipt else None)
            paid_by_phone = (order.paid_phone if order else None) or (receipt.payer_phone if receipt else None)
            items = sale_item_map.get(row["record_id"], [])
            cashier_name = cashiers.get(row["cashier_id"], "")
        else:
            online_order = online_orders.get(row["record_id"])
            buyer_name, buyer_phone = row["customer_name"], row["customer_phone"]
            paid_by_name = online_order.paid_name if online_order else None
            paid_by_phone = online_order.paid_phone if online_order else None
            payment_method = row["payment_method"]
            channel = "ONLINE"
            payment_status = row["payment_status"]
            fulfillment_status = row["fulfillment_status"]
            transaction_code = row["transaction_code"] or None
            paid_at = _history_iso(row["paid_at"])
            items = online_item_map.get(row["record_id"], [])
            cashier_name = ""
        records.append({
            "kind": row["kind"], "reference": row["reference"],
            "store_name": store_names.get(row["store_id"], ""),
            "created_at": _history_iso(row["created_at"]),
            "total": str(row["total"] or 0),
            "paid_amount": str((order.paid_amount if is_pos and order else row["paid_amount"]) or
                                (row["total"] if is_pos and row["status"] == "COMPLETED" else 0)),
            "delivery_fee": str(row["delivery_fee"] or 0), "status": row["status"],
            "payment_status": payment_status, "fulfillment_status": fulfillment_status,
            "channel": channel, "payment_method": payment_method,
            "buyer_name": buyer_name or "", "buyer_phone": buyer_phone or "",
            "paid_by_name": paid_by_name or "", "paid_by_phone": paid_by_phone or "",
            "cashier_name": cashier_name, "paid_at": paid_at,
            "transaction_code": transaction_code or "", "items": items,
        })

    return jsonify(ok=True, records=records, offset=offset, limit=limit, has_more=has_more)


@csrf.exempt
@bp.post("/api/pos/sync/offline")
@cashier_required
def sync_offline():
    data=request.get_json(silent=True) or {}; queue=data.get("sales") or []
    if not isinstance(queue,list):return jsonify(error="invalid_queue"),400
    if len(queue)>50:return jsonify(error="queue_too_large"),413
    results=[]
    for sale_data in queue:
        if not isinstance(sale_data,dict): results.append({"ok":False,"error":"invalid_sale"}); continue
        try:
            sale,response=_create_sale(sale_data)
            if response is not None:
                body,status=response
                # Flask response objects are safe to inspect only after get_json().
                payload=body.get_json(silent=True) or {}
                results.append({"ok":status<400,**payload})
            else:
                results.append({"ok":True,"sale_id":sale.id,"receipt_number":sale.receipt_number,"total":str(sale.total)})
        except Exception:
            db.session.rollback(); results.append({"ok":False,"client_ref":sale_data.get("client_ref"),"error":"sync_failed"})
    return jsonify(ok=all(x.get("ok") for x in results) if results else True,results=results)
