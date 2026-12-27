DENMART HOMEPAGE ERROR HOTFIX

This is a one-file corrective patch for the image-first update. It restores the homepage catalogue route by defining the real-photo manifest lookup and importing the curated photo map used by the sorting rule. It retains photo-first ordering for product.image_url, saved ProductImage galleries, barcode-named images in static/catalogue/products/by-barcode, and verified manifest photos.

UPLOAD
1. Extract this ZIP.
2. Upload the included routes/shop.py to the same path in the existing Denmart GitHub repository, replacing the current routes/shop.py.
3. Commit and push. Render should deploy the commit automatically if auto-deploy is enabled.

No database, prices, stock, orders, templates, product records, or environment variables are included or changed.

This fixes the undefined photo-manifest references in the previous image-first patch. After deploy, confirm the homepage loads and check Render logs for a clean request to /.
