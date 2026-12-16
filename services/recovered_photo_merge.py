"""Restore cached photographs from the December Denmart backup by exact SKU barcode.

This is an image-only additive merge. It never replaces product names, prices, stock,
barcodes, product.image_url, orders or ad settings.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from extensions import db
from models import Product, ProductImage


def restore_recovered_product_photos() -> dict:
    root = Path(__file__).resolve().parents[1]
    manifest_path = root / "data" / "recovered_product_photo_manifest.json"
    photo_dir = root / "static" / "catalogue" / "recovered-db-cache"
    if not manifest_path.is_file():
        return {"found": 0, "restored": 0, "skipped": 0, "message": "No recovered photo manifest."}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return {"found": 0, "restored": 0, "skipped": 0, "message": "Recovered photo manifest unreadable."}

    restored = skipped = 0
    for item in manifest.get("photos", []):
        barcode = str(item.get("barcode") or "").strip()
        filename = Path(str(item.get("file") or "")).name
        image_path = photo_dir / filename
        if not barcode or not image_path.is_file():
            skipped += 1
            continue
        product = Product.query.filter_by(barcode=barcode, status="ACTIVE").first()
        # The earlier backup retained the exact product name alongside the image.
        # Barcode + normalized name are both required because Denmart barcodes are
        # internal identifiers, not necessarily manufacturer GTINs.
        expected = " ".join(str(item.get("name") or "").lower().split())
        actual = " ".join(str(getattr(product, "name", "") or "").lower().split()) if product else ""
        if not product or not expected or expected != actual:
            skipped += 1
            continue
        raw = image_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        # A customer/administrator-uploaded image is authoritative. Do not replace it
        # with an older cached source, even if the old cache also matches the barcode.
        product_image_url = str(product.image_url or "").strip()
        if product_image_url.startswith(("data:image/", "/static/")):
            skipped += 1
            continue
        existing_rows = ProductImage.query.filter_by(product_id=product.id).all()
        if any(str(row.source_type or "").upper().startswith("ADMIN_") for row in existing_rows):
            skipped += 1
            continue
        found_duplicate = False
        for row in existing_rows:
            if str(row.source_type or "") != "denmart-offline-cache":
                continue
            data = str(row.image_url or "")
            if data.startswith("data:image/") and "," in data:
                try:
                    old = base64.b64decode(data.split(",", 1)[1], validate=True)
                    if hashlib.sha256(old).hexdigest() == digest:
                        found_duplicate = True
                        break
                except Exception:
                    pass
        if found_duplicate:
            skipped += 1
            continue
        encoded = "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")
        original_license = str(item.get("license_info") or "Source details were retained in the previous Denmart database.")
        attribution = (original_license + " | Recovered from Denmart's prior SQLite photo cache; "
                       "original source/rights metadata retained for review.")[:2000]
        db.session.add(ProductImage(
            product_id=product.id,
            image_url=encoded,
            thumbnail_url=encoded,
            alt_text=(str(item.get("alt_text") or product.name)[:230]),
            source_type="denmart-offline-cache",
            license_info=attribution,
            sort_order=0,
            is_primary=True,
        ))
        restored += 1
    if restored:
        db.session.commit()
    else:
        db.session.rollback()
    return {"found": len(manifest.get("photos", [])), "restored": restored,
            "skipped": skipped, "message": "Recovered photo merge completed by exact barcode and product-name check."}
