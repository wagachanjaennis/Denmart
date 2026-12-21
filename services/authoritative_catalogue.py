"""One-time, transactional import of the supplied Denmart price sheet.
No stock quantities or existing product images are overwritten.
"""
import json
from pathlib import Path
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from extensions import db
from models import Business, Store, Product, StoreProduct, PriceHistory, SystemSetting, InventoryTransaction


def norm(s):
    return ' '.join(str(s or '').casefold().split())


def apply_update():
    businesses = Business.query.all()
    if len(businesses) != 1:
        return
    business = businesses[0]
    key = 'denmart_authoritative_prices_20261221_v2'
    if SystemSetting.query.filter_by(business_id=business.id, key=key).first():
        return
    source = json.loads((Path(__file__).resolve().parent.parent / 'data' / 'denmart-price-update.json').read_text())
    counts = Counter(str(r['barcode']).strip() for r in source)
    products = Product.query.all()
    by_code, by_name = defaultdict(list), defaultdict(list)
    for p in products:
        if p.barcode: by_code[str(p.barcode).strip()].append(p)
        by_name[norm(p.name)].append(p)
    stores = Store.query.filter_by(business_id=business.id).all()
    rows = {(r.store_id, r.product_id): r for r in StoreProduct.query.join(Store).filter(Store.business_id == business.id).all()}
    updated = created = skipped = prices = 0
    for item in source:
        code, name = str(item['barcode']).strip(), str(item['name']).strip()
        try:
            cost = Decimal(item['cost']).quantize(Decimal('.01'))
            price = Decimal(item['selling_price']).quantize(Decimal('.01'))
            if not code or not name or len(name) > 240 or not cost.is_finite() or not price.is_finite() or min(cost, price) < 0:
                raise ValueError()
        except (InvalidOperation, ValueError, TypeError):
            skipped += 1; continue
        if counts[code] != 1 or len(by_code[code]) > 1:
            skipped += 1; continue
        if by_code[code]:
            p = by_code[code][0]
        elif len(by_name[norm(name)]) == 1:
            p = by_name[norm(name)][0]
            # Do not repurpose a different source barcode already imported.
            if p.barcode and str(p.barcode).strip() in counts:
                skipped += 1; continue
        elif by_name[norm(name)]:
            skipped += 1; continue
        else:
            p = Product(name=name, barcode=code, slug='price-update-' + uuid4().hex, status='ACTIVE')
            db.session.add(p); db.session.flush(); created += 1
        p.name, p.barcode = name, code
        by_code[code] = [p]
        updated += 1
        for store in stores:
            pair = (store.id, p.id)
            row = rows.get(pair)
            if row is None:
                row = StoreProduct(store_id=store.id, product_id=p.id, stock_quantity=0,
                                   reserved_quantity=0, is_available=True, available_online=True, available_pos=True)
                db.session.add(row); db.session.flush(); rows[pair] = row
            if row.stock_quantity < 100:
                delta = Decimal(100) - Decimal(str(row.stock_quantity or 0))
                row.stock_quantity = 100
                db.session.add(InventoryTransaction(store_id=store.id, product_id=p.id,
                    transaction_type='OWNER_CATALOGUE_BASELINE', quantity=delta, unit_cost=cost,
                    reference_type='PRICE_SHEET_BASELINE_V2', reference_id=row.id,
                    notes='Owner-requested launch baseline; not a physical stock count.'))
            row.is_available = row.available_online = row.available_pos = True
            old = Decimal(str(row.selling_price or 0))
            row.cost_price, row.selling_price = cost, price
            if old != price:
                db.session.add(PriceHistory(store_product_id=row.id, old_price=old, new_price=price,
                    reason='Authoritative supplied price sheet', source='DENMART_PRICE_UPDATE_20261221'))
                prices += 1
    # Persist the initial storefront ordering once; subsequent admin edits remain intact.
    from services.product_images import has_public_product_image
    latest_codes = set(counts)
    image_flags = {}
    for store in stores:
        store_rows = [r for (sid, _), r in rows.items() if sid == store.id]
        for r in store_rows:
            if r.product_id not in image_flags:
                image_flags[r.product_id] = bool(has_public_product_image(r.product))
        store_rows.sort(key=lambda r: (not image_flags[r.product_id],
            str(r.product.barcode or '').strip() not in latest_codes,
            str(r.product.name or '').casefold(), str(r.product_id)))
        for position, r in enumerate(store_rows):
            r.storefront_sort_order = position
    db.session.add(SystemSetting(business_id=business.id, key=key,
        value=f'Processed {updated}; new products {created}; skipped ambiguous/invalid {skipped}; price changes {prices}.'))
    db.session.commit()
