"""Strict product-image policy: only exact barcode files from the approved folder."""
from __future__ import annotations
import re
from pathlib import Path
from flask import current_app
from models import Product, ProductImage
from services.product_images import IMAGE_REMOVED_SENTINEL

_EXTENSIONS = (".webp", ".png", ".jpg", ".jpeg", ".avif")

def is_approved_product_image(product, value):
    barcode = str(getattr(product, "barcode", "") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", barcode):
        return False
    candidate = str(value or "").split("?", 1)[0].strip()
    if candidate not in {f"/static/catalogue/by-barcode/{barcode}{ext}" for ext in _EXTENSIONS}:
        return False
    root = Path(current_app.static_folder or (Path(current_app.root_path) / "static")).resolve()
    file_path = (root / candidate.removeprefix("/static/")).resolve()
    try:
        file_path.relative_to(root / "catalogue" / "by-barcode")
    except ValueError:
        return False
    return file_path.is_file() and file_path.stat().st_size > 0

def enforce_barcode_image_policy():
    """Drop old remote/data/gallery references without touching stock, price, or products."""
    changed = 0
    for product in Product.query.all():
        raw = str(product.image_url or "").strip()
        if raw and raw != IMAGE_REMOVED_SENTINEL and not is_approved_product_image(product, raw):
            product.image_url = None
            changed += 1
    removed = ProductImage.query.delete(synchronize_session=False)
    return {"product_image_fields_cleared": changed, "legacy_gallery_rows_deleted": int(removed or 0)}
