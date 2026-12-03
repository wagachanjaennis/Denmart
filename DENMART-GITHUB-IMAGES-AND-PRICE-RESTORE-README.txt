DENMART GITHUB CATALOGUE + IMAGE VAULT + STARTUP PRICE INITIALIZATION
=====================================================================

WHAT THIS PATCH DOES
--------------------
GitHub stores the durable catalogue identity and selected local product photos.
The live/restorable SQLite database stores owner prices, cost prices, stock,
customers, sales, orders, payments and other changing business records.

On startup, the app now follows this order:
  1. Create/upgrade the database and run the existing Denmart bootstrap.
  2. Import the GitHub catalogue and apply its local image manifest.
  3. Run the existing Kenyan retail starter-pricing routine once, AFTER the
     GitHub products exist. Positive owner prices and valid recorded price
     history take priority; only missing/zero prices are estimated.

This fixes the first-boot ordering issue where GitHub products could be added
after the earlier bootstrap price pass and remain at zero until another restart.

GITHUB CATALOGUE AND IMAGES
---------------------------
- 4,767 products
- 20 categories
- 4,998 product aliases
- 144 products have a selected image stored in the GitHub vault
- 117 unique local image files (about 7.3 MB)
- 34 admin-uploaded replacement photos from the supplied database snapshot
  are included and preferred over older gallery images.
- For those 144 mapped products, older gallery rows are replaced by one
  canonical GITHUB_CATALOGUE image record unless a genuinely newer admin photo
  already exists in the database.
- 63 additional image references remain external URLs. Other catalogue items
  do not have a saved photograph in this snapshot.

The source image/catalogue snapshot carries a database timestamp of 1 December
2026, 11:15 UTC. Admin photos uploaded after that snapshot are not guaranteed
to be included. Use scripts/export_github_catalogue.py to sync from a newer
private SQLite backup when needed.

PRICE INITIALIZATION
--------------------
The GitHub seed does NOT contain selling prices, costs or inventory. The
existing Denmart project includes a Kenyan retail starter-estimator. When tested
against this 4,767-product catalogue, it returned a price for 4,762 products;
five barcode-only/invalid identities remain blocked for product identification.

These are STARTER RETAIL ESTIMATES, not verified supplier quotations, exact
store shelf audits or supplier costs. Some use item/pack-specific rules and
retailer benchmarks; others use broader category estimates. The system records
the estimate source in PriceHistory. Admins can correct prices at any time.
Existing positive owner-entered prices and acceptable non-zero price history
are preserved ahead of estimates.

The existing launch routine also applies a 50-unit starting stock baseline to
priced items, as previously configured for the Denmart catalogue launch. This
is NOT a physical stocktake. Confirm actual shelf/warehouse quantities before
fulfilling customer orders. Cost price remains zero when no genuine cost is
known; do not interpret a retail estimate as purchase cost.

The estimates are generated in the database at startup, not stored as a static
GitHub price list. Future owner edits and private price/stock backups remain
the commercial source of truth. A Price & Stock restore faithfully applies the
selected snapshot; an older snapshot containing zero prices can therefore
replace starter estimates with zeros. Inspect the snapshot before restoring it.

PATCH CONTENTS
--------------
- app.py: starts the feeder and post-import price initialization.
- catalogue_feeder.py: imports catalogue identity, applies selected GitHub images,
  protects newer admin photos and runs the one-time post-import price pass.
- routes/admin.py: separate private Price & Stock export/restore and retained
  admin session after full restore.
- services/backup_restore.py: reapplies GitHub image choices after restore.
- seed/catalogue_seed.json: catalogue identity and aliases only.
- seed/catalogue_image_manifest.json: canonical image map and hashes.
- static/catalogue/github-vault/: local product image files.
- scripts/export_github_catalogue.py: future catalogue/image sync.
- templates/admin/backups.html: Price & Stock backup controls.

HOW TO DEPLOY
-------------
1. Keep your current complete SQLite and JSON backups privately on your computer.
   Do not delete the Render disk or replace the live database during this update.
2. Extract this ZIP DIRECTLY INTO THE ROOT of the existing Denmart GitHub repo.
   The archive paths are already root-relative. Allow app.py, catalogue_feeder.py,
   routes/admin.py, services/backup_restore.py and templates/admin/backups.html to
   overwrite their matching files. Add/merge the seed, scripts and static folders.
3. Commit and push the changes. Do NOT commit a full SQLite database, private
   price/stock snapshot, customer data, sales, payment records or credentials.
4. Deploy on Render and inspect logs for both the catalogue feeder result and
   the post-catalogue price initialization result.
5. Open /control/backups and download a fresh private Price & Stock snapshot.
   Keep it alongside a complete private SQLite backup.

CLEAN START LATER
-----------------
A fresh database should be bootstrapped, then the GitHub catalogue/images will
load, followed by one-time starter-price initialization. If you have a current
private Price & Stock snapshot with correct owner-entered prices, restore it
AFTER the catalogue has loaded. It does not restore customers, orders, sales,
payments, staff accounts or audit history.

A full SQLite/JSON restore is different: it restores the whole saved business
database, including operational history. Never place that full file in a public
GitHub repository.

FUTURE IMAGE UPDATES
--------------------
After saving a replacement image in the admin panel, download a new private
SQLite backup and run this from PowerShell in the local repository:

  py scripts\export_github_catalogue.py --db "C:\path\to\latest-backup.sqlite" --project-root "." --output-root "C:\Denmart-GitHub-Media-Update"

Copy the generated seed/catalogue_seed.json, seed/catalogue_image_manifest.json
and static/catalogue/github-vault/* into the matching repository folders, then
commit and deploy. The exporter excludes store_products and operational data.

TESTING NOTE
------------
The changed Python files pass syntax compilation and the catalogue estimator
was checked against all 4,767 seed products (4,762 eligible; 5 barcode-only).
A full live Render deployment test has not been performed here. Keep the current
production database untouched until the deployment and startup logs are checked.
