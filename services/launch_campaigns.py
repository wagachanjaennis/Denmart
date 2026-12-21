"""Publish three distinct launch campaigns once; later editor changes are retained."""
import json
from extensions import db
from models import Business, Product, SystemSetting
from services.product_images import product_image_source


def publish_launch_campaigns():
    businesses = Business.query.all()
    if len(businesses) != 1:
        return
    business = businesses[0]
    marker = 'denmart_launch_campaigns_20261221_v1'
    if SystemSetting.query.filter_by(business_id=business.id, key=marker).first():
        return
    products = Product.query.filter_by(status='ACTIVE').all()
    photos = []
    for p in products:
        src = product_image_source(p)
        if src and src.startswith('/static/') and src not in [x[1] for x in photos]:
            photos.append((p.name, src))
        if len(photos) >= 9:
            break
    specs = [
        ('main', '#102b43', 'Everyday essentials', 'Shop groceries and household favourites online', 'Explore the catalogue'),
        ('left', '#163c30', 'Home & pantry', 'Discover products for your everyday shop', 'Visit denmart.co.ke'),
        ('right', '#35204e', 'Shop Denmart online', 'Browse products from your neighbourhood supermarket', 'Explore denmart.co.ke'),
    ]
    for n, (zone, bg, headline, body, cta) in enumerate(specs):
        slides = []
        for i in range(3):
            photo = photos[(n * 3 + i) % len(photos)] if photos else None
            def layer(kind, x, y, w, h, **kw):
                return dict(type=kind, x=x, y=y, w=w, h=h, **kw)
            elements = [
                layer('text', 95, 70, 900, 80, text='DENMART', font_size=48, weight=900, color='#ffffff', effect='fade'),
                layer('text', 95, 235, 900, 260, text=headline, font_size=96, weight=900, color='#ffffff', effect='rise'),
                layer('text', 95, 520, 850, 170, text=body, font_size=46, weight=600, color='#ffffff', effect='fade'),
                layer('text', 95, 845, 900, 100, text=cta, font_size=40, weight=800, color='#ffffff', effect='slide-left'),
            ]
            if photo:
                elements.append(layer('image', 1050, 140, 740, 760, image_url=photo[1], fit='contain', effect=['zoom','flip','float'][i], shadow=True))
                elements.append(layer('text', 1030, 930, 780, 110, text=photo[0], font_size=32, weight=700, color='#ffffff', effect='fade'))
            slides.append(dict(headline=headline, body=body, cta=cta, duration=10, show_qr=False,
                design=dict(enabled=True, background=bg, background2=bg, gradient=False, background_effect='none', elements=elements)))
        campaign = dict(id='denmart-launch-'+zone, name='Denmart launch · '+zone, theme='midnight',
            website='denmart.co.ke', ticker='', show_qr=False, duration=10, slides=slides,
            schedule_enabled=False, priority=0, updated_at='launch-v1')
        key = 'advert_published_campaign' if zone == 'main' else 'advert_zone_'+zone+'_published_campaign'
        row = SystemSetting.query.filter_by(business_id=business.id, key=key).first()
        if row is None:
            row = SystemSetting(business_id=business.id, key=key)
            db.session.add(row)
        row.value = json.dumps(campaign)
    db.session.add(SystemSetting(business_id=business.id, key=marker, value='Published launch campaigns once'))
    db.session.commit()
