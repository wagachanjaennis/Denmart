DENMART — FIND ME IMAGES PATCH

Install into a COPY of the current Denmart project, not over an unrelated/older build:
1. Extract the ZIP, then copy/merge the contents of its denmart_find_me_images_patch folder into your Denmart project root.
2. Run from the Denmart project root: python INSTALL_PATCH.py
3. Commit/deploy the resulting changed files.
4. Sign in to Denmart Admin as OWNER and open Catalogue and stock > Find Me Images.

HOW IT WORKS
- Uses Bing Images HTML results through ordinary HTTP scraping. No paid API key and no API subscription are required.
- Searches up to 100 product names (one per line) in a batch.
- Looks up each entered name in the existing Product table to display a matching product ID/barcode/SKU when found. This lookup is read-only.
- Shows a first image candidate and optional alternate candidates; you must visually verify brand, size and packaging before downloading.
- Downloads one selected image at a time using the product's catalogue name (or your entered name if no catalogue match) as the filename.
- Does not create/update products, images, prices, stock, sales, orders, or any database rows.

IMPORTANT LIMITS
This is best-effort scraping, not a guaranteed image-identification system. Search engines can change page markup, throttle automated requests, or return wrong variants. A text search cannot reliably distinguish every package size/flavour. The feature deliberately asks the administrator to inspect the image before downloading. If Bing blocks scraping, results may fail temporarily; no paid API is silently substituted.

SECURITY / DATA
- Search and download endpoints require the existing owner-admin session.
- Download validates public HTTP(S) destinations, checks the response is an image, and limits downloads to 12 MB.
- No search history or selected images are written to SQLite.
- Downloaded files go to the browser's normal Downloads folder; they are not added to the live catalogue. Upload them to GitHub static assets separately when verified.

The install script adds a blueprint import/registration and one Admin navigation link. It does not overwrite app.py wholesale. Back up app.py and templates/admin/_nav.html before running it.
