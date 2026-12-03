DENMART EVOLVED — CATALOGUE, MOBILE, SEARCH & SPEED PATCH
========================================================

BASE VERSION
------------
This patch was prepared from the newly uploaded evolved Denmart project archive.
It is NOT based on the older “Denmart 5” downgrade, and it is NOT a full project.

UPLOAD ONLY THESE 13 FILES
--------------------------
app.py
bootstrap.py
routes/admin.py
routes/api.py
routes/shop.py
static/css/app.css
static/js/app.js
static/js/shop-infinite.js
templates/admin/settings.html
templates/base.html
templates/shop/_card.html
templates/shop/home.html
templates/shop/shop.html

HOW TO UPLOAD
-------------
1. Back up the current production database using the existing admin backup.
2. Extract this ZIP directly into the ROOT of the existing Denmart GitHub repo.
3. Allow the files to merge into the existing folders. Replace matching files only.
4. Do not upload the folder containing this ZIP as a nested folder.
5. Commit and push to the same branch already connected to Render.
6. Do not delete or replace other files, uploaded product photos, environment
   variables, Render settings, requirements, payment credentials, or the database.

WHAT THIS PATCH DOES
--------------------
- Keeps the evolved Denmart storefront, brand treatment, homepage layout,
  advertisements, branch presentation, product pages, basket, checkout, POS,
  M-PESA and merchant workflows in place.
- Uses a consistent 60-product paginated storefront API for both home and shop.
  The first page is bounded for fast mobile rendering; scrolling/Load more
  requests further batches until the store catalogue is exhausted.
- Adds a visible loading state, retry action and end-of-catalogue state rather
  than leaving the product area silently blank when a batch fails.
- Normalizes the public product response fields used by the different catalogue
  renderers, and avoids a per-product relationship query for each page.
- Improves the search path, typo-tolerant fallback, category matching, suggestion
  display and live product-grid filtering. Search remains separate from the full
  catalogue pager so a search does not load thousands of cards at once.
- Removes periodic product-card shuffling that caused visual movement and
  unnecessary client work during long browsing sessions.
- Adds catalogue/search indexes with IF NOT EXISTS so common list and lookup
  operations have database indexes without resetting existing records.
- Adds a one-time, additive catalogue repair for active, identifiable products:
  missing branch links are created; valid prior prices are restored when found;
  otherwise the existing Kenyan retail benchmark estimator supplies a STARTER
  PRICE that is written to price history. Existing positive selling prices are
  preserved. No price can be considered a verified supplier or shelf price
  merely because this migration supplied it.
- Applies the previously requested launch stock baseline of at least 50 units
  (or reserved quantity + 1 where higher) to the active catalogue and records
  every increase in the inventory ledger. This is an owner-requested starting
  baseline, NOT a physical stocktake or confirmation that 50 units are on the
  shelf at either Toll or Kimbo. Verify quantities before accepting/fulfilling
  real customer orders.
- Adds owner controls under Control → Settings for a manually entered public
  visitor figure, average customer rating, rating count and up to three customer
  feedback highlights. These are blank until you enter them. The visitor figure
  is a manual display value, not an automatic analytics count. Publish only real
  customer feedback with permission; no testimonials are invented by this patch.

DATABASE SAFETY / IMPORTANT NOTES
--------------------------------
- The patch does NOT contain a SQLite database or JSON backup.
- Do NOT upload a database backup to GitHub and do NOT replace the live Render
  database with a local copy.
- The startup migration uses its own version marker and runs once per business.
  It adds/updates catalogue rows and records stock/price history; it does not
  drop or recreate sales, payment, customer, or inventory tables.
- Estimated starter prices and the 50-unit stock baseline must be checked by
  the owner against real shelf prices and physically counted stock before
  fulfilment. The stock ledger records the configured baseline, not a count.
- The migration scopes products to the business's own category or existing
  store-product links rather than attaching unrelated global catalogue items.

AFTER DEPLOYMENT
----------------
1. Visit the homepage and /shop on desktop and phone while online.
2. Check the first product batch, then scroll and press Load more. Confirm that
   the catalogue continues beyond the first few dozen items and eventually
   reaches its displayed end state.
3. Search using a full product name, a brand, a barcode/SKU, and a misspelling.
   Confirm the matching products appear in the search results/grid and clearing
   the search restores normal catalogue browsing.
4. Check product prices and branch stock in Control → Inventory. Physically
   verify stock and correct any estimated prices before accepting orders.
5. Add a positively priced, in-stock product to the basket. Confirm an item
   without a positive price or available quantity cannot be added.
6. Open Control → Settings and enter your own visitor/rating numbers and genuine
   customer feedback only when you are ready to publish them.
7. Test basket, checkout, branch selection, POS and payment approval on staging
   or with a controlled test transaction. This patch intentionally does not
   replace or relax existing payment/POS safeguards.
8. Open the installed shopper PWA while online, allow it to refresh, then close
   and reopen it. Do not clear storage or uninstall a till device that may still
   have offline sales waiting to sync.

VALIDATION
----------
Python compilation, JavaScript syntax checks, the existing search test script,
M-PESA matcher rules, and Jinja parsing passed in the patch build environment.
Flask and Flask-SQLAlchemy are not installed there, so a live HTTP/database test,
Render deployment test, and physical Android/iPhone browser test were not run.
