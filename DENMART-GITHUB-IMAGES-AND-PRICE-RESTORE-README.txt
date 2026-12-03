DENMART: GITHUB IMAGE VAULT + PRIVATE PRICE/STOCK RESTORE
=======================================================

WHAT THIS PATCH CHANGES
-----------------------
GitHub becomes the durable home for the selected catalogue photos and catalogue
identity. The live/restorable SQLite database remains the source of truth for
selling prices, cost prices, inventory, customers, sales, orders, payments and
other changing business records.

The catalogue seed intentionally excludes the store_products table. It does not
copy any selling prices, costs, stock counts or online/POS availability into
GitHub. On a fresh database, the feeder creates zero-price/zero-stock placeholder
store rows only where needed. Zero-priced rows are kept out of online and POS
sales until an actual price is entered. The private price-and-stock snapshot
restores the current commercial values separately.

IMAGE CONTENT IN THIS SNAPSHOT
-----------------------------
- 4,767 catalogue products
- 20 categories
- 4,998 product aliases
- 144 product records have a selected image stored in the GitHub vault
- 117 unique local image files (about 7.3 MB)
- The 34 ADMIN_UPLOAD replacement photos found in the source database are
  included and selected ahead of older gallery images.
- For the 144 mapped products, the old image-gallery rows are replaced by one
  canonical GITHUB_CATALOGUE image record so earlier poor pictures do not return.
- 63 other product image references remain external URLs. They have not been
  downloaded into GitHub; their reuse across product variants and image rights
  need separate review.
- Many products in the source snapshot still have no saved photo. This patch
  does not invent product photography or reactivate placeholder illustrations.

SOURCE SNAPSHOT CAVEAT
---------------------
The image/catalogue export was built from the supplied SQLite snapshot whose
internal backup timestamp is 1 December 2026, 11:15 UTC. It is not a fresh pull
of the live Render database. Any image uploads made after that snapshot are not
included in this first vault unless they were already in the supplied project
static files. Use the exporter script below with a newer SQLite backup to sync
later admin uploads into GitHub.

FILES IN THIS PATCH
-------------------
- app.py: starts the catalogue feeder after database bootstrap.
- routes/admin.py: keeps the current admin session after full restore and adds
  separate price/stock-only export and restore actions.
- catalogue_feeder.py: imports catalogue data without prices and applies the
  GitHub image manifest while protecting newer database image edits.
- services/backup_restore.py: reapplies the GitHub image choices after a full
  SQLite/JSON restore, without allowing an older restored image to replace a
  newer admin image edit.
- seed/catalogue_seed.json: catalogue identity and aliases; no store_products.
- seed/catalogue_image_manifest.json: canonical image map and image hashes.
- static/catalogue/github-vault/: image files addressed by the manifest.
- scripts/export_github_catalogue.py: exporter for future image/catalogue syncs.
- templates/admin/backups.html: separate price/stock-only tools in Backups.

HOW TO DEPLOY THIS PATCH
------------------------
1. Keep your existing complete SQLite and JSON backups safely offline. Do not
   delete the Render database, persistent disk or backups during this update.
2. Extract this ZIP into the ROOT of your existing Denmart GitHub repository.
   Allow it to overwrite the listed existing files and add the new folders/files.
   Do not upload this ZIP as a ZIP file inside the repository.
3. Commit and push the changed files and the static/catalogue/github-vault folder
   to the existing GitHub repository. The actual full SQLite database is NOT part
   of this patch and must NOT be committed to a public repository.
4. Deploy the repository on Render and check the application logs for any
   catalogue-feeder errors.
5. Open /control/backups. Download the new "Price & Stock" snapshot and keep it
   privately on your computer alongside the complete SQLite backup.

CLEAN START WITHOUT LOSING CURRENT PRICES
-----------------------------------------
After the new code is deployed, the /control/backups page has a separate
"Price and stock snapshot" section:

- Download Price & Stock: exports current per-store costs, selling prices,
  minimum/maximum prices, stock/reserved/reorder quantities, availability and
  storefront order for each product. It does not export customers, orders,
  sales, payments, staff accounts or audit history.
- Restore Prices & Stock Only: applies that snapshot to an already bootstrapped
  database after the GitHub catalogue has loaded. It matches products by their
  stable product IDs and stores by store code. It does not replace the database.

For a new clean operational database, first ensure the new database has been
created and the GitHub catalogue has loaded, then restore the private Price &
Stock file from /control/backups. This returns prices and stock without returning
old sales/orders/customers/payments. Keep the snapshot private; do not put it in
GitHub. It is a point-in-time state, not a historical price ledger.

Important: the supplied source snapshot has 3,566 store-product rows with a
selling price of zero. The price/stock export preserves those zeros faithfully;
it does not invent prices. Before using that old snapshot as a live price
reference, export a fresh price/stock file from the live site after this patch
is deployed and review any remaining zero-priced SKUs.

FULL RESTORE VS PRICE/STOCK RESTORE
----------------------------------
- Full SQLite/JSON restore: brings back the complete saved database, including
  users, customers, transactions and history. Use only when you intend a full
  business recovery.
- Price & Stock restore: brings back only the current product/store price and
  inventory state. Use for a clean-start database.
- GitHub: holds catalogue identity and the selected product image files. It is
  not a private database backup and it is not the source of selling prices.

FUTURE IMAGE UPDATE WORKFLOW
----------------------------
Whenever you replace a product photo in Denmart admin:

1. Download a fresh SQLite backup from /control/export.sqlite after the photo
   changes have been saved.
2. On your Windows computer, open PowerShell in your local Denmart repository
   and run (replace the backup path with the actual downloaded filename):

   py scripts\export_github_catalogue.py --db "C:\\path\\to\\latest-backup.sqlite" --project-root "." --output-root "C:\\Denmart-GitHub-Media-Update"

3. Copy the generated files back into the repository, replacing:
   - C:\\Denmart-GitHub-Media-Update\seed\catalogue_seed.json
   - C:\\Denmart-GitHub-Media-Update\seed\catalogue_image_manifest.json
   - C:\\Denmart-GitHub-Media-Update\static\catalogue\github-vault\*
   into the matching seed and static folders in your repository.
4. Commit and push those generated files. Deploy Render. The new GitHub image
   manifest will become the persistent image reference for the next restore.

The exporter deliberately excludes store_products, users, customers, sales,
orders, payments and operational history. It only transfers catalogue identity
and image files. Do not add the full SQLite or JSON backup to GitHub.

SESSION NOTE
------------
The full restore routes no longer deliberately clear the current admin session.
The restored database must still contain the same admin user for that session to
remain valid after the restore.
