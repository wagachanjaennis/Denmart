"""Owner price import and five-scene TV programming. One-time, transactional per business."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json, re, uuid
from extensions import db
from models import Business, Store, Product, Category, StoreProduct, PriceHistory, InventoryTransaction, SystemSetting
from services.launch_campaigns import _photo_pool, _text, _image, _slide, _campaign

ROOT = Path(__file__).resolve().parents[1]
MARK = 'denmart_owner_latest_prices_v7'
ADMARK = 'denmart_five_tv_spots_v7'
def norm(s): return re.sub(r'[^a-z0-9]+', '', str(s or '').casefold())
def barcode(s):
    # Use the exact barcode/identifier values in the owner's supplied catalogue.
    # Do not strip leading zeroes or reject the hyphenated shelf labels in the list.
    s = str(s or '').strip()
    return s if re.fullmatch(r'[A-Za-z0-9_-]{1,80}', s) else ''
def amount(s):
    try:
        n = Decimal(str(s)).quantize(Decimal('.01'))
        return n if n.is_finite() and n > 0 else None
    except (InvalidOperation, ValueError, TypeError): return None
def businesses():
    rows = Business.query.all()
    matches = [b for b in rows if 'denmart' in str(b.name or '').lower() or 'denmart' in str(b.legal_name or '').lower()]
    return matches or (rows if len(rows) == 1 else [])
def marked(b, key): return SystemSetting.query.filter_by(business_id=b.id, key=key).first() is not None
def mark(b, key, value): db.session.add(SystemSetting(business_id=b.id, key=key, value=value))

def apply_prices():
    rows = json.loads((ROOT/'data/denmart-price-update.json').read_text())
    saved = json.loads((ROOT/'data/denmart_recovered_prices_20261216.json').read_text())['records']
    for b in businesses():
        if marked(b, MARK): continue
        stores = Store.query.filter_by(business_id=b.id, is_active=True).all()
        if not stores: continue
        cats = Category.query.filter_by(business_id=b.id).all()
        ids = {c.id for c in cats}
        links = StoreProduct.query.filter(StoreProduct.store_id.in_([s.id for s in stores])).all()
        linked = {r.product_id for r in links}
        products = [p for p in Product.query.all() if p.id in linked or p.category_id in ids or p.subcategory_id in ids]
        names, codes = defaultdict(list), defaultdict(list)
        for p in products:
            names[norm(p.name)].append(p)
            if barcode(p.barcode): codes[barcode(p.barcode)].append(p)
        by_pair = {(r.store_id, r.product_id): r for r in links}
        targets = {}; skipped = 0; created = 0; changed = 0
        # Saved reference is a fallback only; the supplied list always takes precedence.
        for item in saved:
            ps = codes.get(barcode(item.get('barcode')), [])
            price = amount(item.get('selling_price'))
            if len(ps) == 1 and price: targets[ps[0].id] = (price, None, False)
        # Latest file is authoritative. Resolve by unique name first, then unique valid barcode.
        # Repeated source entries use the last row in file order.
        for item in rows:
            name = str(item.get('name') or '').strip(); price = amount(item.get('selling_price'))
            if not name or not price: skipped += 1; continue
            code = barcode(item.get('barcode')); ns = names.get(norm(name), []); cs = codes.get(code, []) if code else []
            if len(ns) == 1: p = ns[0]
            elif len(cs) == 1 and not ns: p = cs[0]
            elif ns or cs: skipped += 1; continue
            else:
                # New latest-list item; no fabricated barcode or image. Reuse category if exact.
                category = next((c for c in cats if norm(c.name) == norm(item.get('category'))), None)
                p = Product(name=name[:240], barcode=code or None, slug='owner-'+uuid.uuid4().hex,
                            category_id=category.id if category else None, status='ACTIVE')
                db.session.add(p); db.session.flush(); products.append(p); names[norm(name)].append(p)
                if code: codes[code].append(p)
                created += 1
            p.name = name[:240]
            p.status = 'ACTIVE'
            # Do not replace an existing barcode with a short/invalid one or steal another SKU's code.
            if code and not any(q.id != p.id for q in codes.get(code, [])):
                if not barcode(p.barcode): p.barcode = code; codes[code].append(p)
            cost = amount(item.get('cost'))
            targets[p.id] = (price, cost, True)
        for p in products:
            target = targets.get(p.id)
            if not target: continue
            target_price, cost, latest = target
            for store in stores:
                key = (store.id, p.id); r = by_pair.get(key)
                if r is None:
                    r = StoreProduct(store_id=store.id, product_id=p.id, selling_price=0, cost_price=0,
                                     stock_quantity=0, reserved_quantity=0)
                    db.session.add(r); db.session.flush(); by_pair[key] = r
                price = target_price
                old = Decimal(str(r.selling_price or 0))
                # Baseline estimates must never replace a positive live price.
                if not latest and old > 0:
                    price = old
                # Latest list is applied even when a previous importer wrote a positive price.
                if old != price:
                    r.selling_price = price; r.minimum_price = price
                    r.maximum_price = max(price, Decimal(str(r.maximum_price or 0)))
                    db.session.add(PriceHistory(store_product_id=r.id, old_price=old, new_price=price,
                        source='DENMART_OWNER_LATEST_V7' if latest else 'DENMART_SAVED_BASELINE_V7',
                        reason='Owner latest price list' if latest else 'Saved reference price baseline'))
                    changed += 1
                if cost is not None: r.cost_price = cost
                stock = Decimal(str(r.stock_quantity or 0)); reserved = Decimal(str(r.reserved_quantity or 0))
                minimum = max(Decimal(100), reserved + 1)
                if stock < minimum:
                    r.stock_quantity = minimum
                    db.session.add(InventoryTransaction(store_id=store.id, product_id=p.id,
                        transaction_type='OWNER_CATALOGUE_BASELINE', quantity=minimum-stock,
                        unit_cost=r.cost_price or 0, reference_type='DENMART_OWNER_V7', reference_id=r.id,
                        notes='Owner-requested launch baseline; not a physical stocktake.'))
                r.is_available = r.available_online = r.available_pos = True
        mark(b, MARK, f'Price import: {changed} branch prices changed, {created} products created, {skipped} source rows skipped. Stock baseline 100.')
        db.session.commit()

def publish_ads():
    pool = _photo_pool()
    if not pool: raise RuntimeError('Dedicated advertising creatives are missing; adverts unchanged')
    # Five distinct commercial concepts, no orange, diagrams, filler paragraphs or external brands.
    concepts = [
      ('Pantry spotlight', '#102B46', 'Stock the pantry', 'SHOP GROCERIES', ('rice','oil','chocolate'), 0),
      ('Coffee moment', '#163E36', 'Make mornings matter', 'DISCOVER COFFEE', ('coffee','nescafe'), 1),
      ('Refreshment break', '#342451', 'Refresh your moment', 'EXPLORE DRINKS', ('coca-cola','fanta'), 2),
      ('Sweet moments', '#214557', 'A little something sweet', 'DISCOVER TREATS', ('cake','chocolate'), 3),
      ('Everyday favourites', '#242D50', 'Good things for every day', 'SHOP ONLINE', ('oil','rice','coffee','coca-cola'), 4),
    ]
    for b in businesses():
        if marked(b, ADMARK): continue
        for zi, zone in enumerate(('main','left','right')):
            slides = []
            for i in range(5):
                title, bg, headline, cta, terms, style = concepts[(i+zi*2)%5]
                matches = [p for p in pool if any(t in p['keywords'] for t in terms)]
                if not matches: continue
                hero = matches[(zi+i)%len(matches)]
                # A single large product photograph, different cinematic framing per concept.
                positions = [(925,85,900,910),(65,75,920,930),(820,30,1050,1020),(920,65,900,950),(110,50,920,980)]
                x,y,w,h = positions[style]
                left = x > 500
                tx = 95 if left else 1060
                tw = 760 if left else 760
                elements = [_image(hero,x,y,w,h,'immersive3d',.05),
                    _text(tx,125,tw,60,'SHOP ONLINE',36,effect='fade',weight=800),
                    _text(tx,330,tw,360,headline,100,effect='rise',delay=.15),
                    _text(tx,865,tw,70,cta,34,effect='slide-left',delay=.65),
                    _text(tx,945,tw,60,'EVERYDAY ESSENTIALS',27,effect='fade',delay=.9)]
                slides.append(_slide(bg,elements,headline,'',cta))
            if len(slides) < 5: raise RuntimeError('Not enough matching existing photos for five ad concepts')
            campaign = _campaign(zone,'Five spot rotation · '+zone,'#102B46',slides)
            campaign['id'] = 'barcode-product-ads-v7-'+zone
            def put(key,value):
                s = SystemSetting.query.filter_by(business_id=b.id,key=key).first()
                if s: s.value=value
                else: mark(b,key,value)
            prefix = 'advert_' if zone=='main' else 'advert_zone_'+zone+'_'
            put(prefix+'published_campaign',json.dumps(campaign))
            put(prefix+'campaigns',json.dumps([campaign]))
            put(prefix+'scheduled_campaigns','[]')
            if zone!='main': put('advert_zone_'+zone+'_mode','independent')
        mark(b,ADMARK,'Five distinct product-led spots per screen, using existing photo URLs.')
        db.session.commit()
