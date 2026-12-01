DENMART SUPERMARKET — 1 DECEMBER 2026 SELLABLE-CATALOGUE PATCH
UPDATE-ONLY PATCH — NOT A FULL PROJECT ZIP

FILES IN THIS PATCH
1. bootstrap.py
2. routes/admin.py
3. templates/admin/storefront_order.html
4. services/market_price_estimates.py   (new)
5. scripts/fetch_200_catalogue_photos.py (new, manual one-time image importer)

WHAT CHANGES ON THE NEXT RENDER DEPLOY
- Removes the startup call that disabled every zero-priced product before the owner had a chance to set prices.
- Runs one one-time, database-preserving migration. It does not replace the production database.
- Keeps existing positive selling prices unchanged.
- For active, identifiable products with no price, restores a recent valid positive price-history value where available; otherwise it assigns a traceable Kenyan retail starter estimate using product name, brand, pack size and category.
- Applies a minimum catalogue stock baseline of 50 to valid active products at BOTH branches. Larger quantities and reserved quantities are preserved. Every stock increase is recorded in the inventory ledger.
- Enables online and POS availability for the valid active, priced items at both branches.
- Makes Toll (branch code MAIN) the first/default mart in the Visual Shop Editor. Ebenezer Centre, Kimbo (branch code KIMBO) remains selectable and carries the same active product catalogue.
- Keeps the five malformed barcode-only / concatenated-scan records out of sale. They are archived, not deleted, so an administrator can inspect and correct them later.

DATABASE REVIEW USED FOR THE MIGRATION
- 4,767 product records in the uploaded backup.
- 2,009 products were marked ACTIVE.
- 711 active products already had a positive selling price; those prices are preserved.
- 1,298 active products had no positive selling price. Of these, 1,293 can be given a product/category-supported starter retail price (2 recovered from usable prior price history, 1,291 estimated); 5 are malformed barcode-only or concatenated scan records and are archived for review.
- Expected sellable result after migration: 2,004 identified active products at Toll and 2,004 at Ebenezer, with positive price, enabled online availability and stock above reservations.

IMPORTANT PRICING AND STOCK LIMITATIONS
- Starter retail estimates are not supplier costs, invoices or guaranteed current shelf prices. They are intended to eliminate zero-price listings and provide usable launch values. Review supplier costs, desired margins and physical shelf labels in the Visual Shop Editor before taking orders.
- The 50-unit quantity is the owner's requested catalogue baseline, not an independently counted physical stock figure. Confirm physical inventory at each branch before fulfilling orders. Change quantities in the editor where the real count differs.
- Existing positive prices are preserved, including owner-entered values. Review unusually low prices before launch.
- The five malformed scanner records are retained in the database but archived from public sale; they are not deleted.

PHOTO IMPORTER
- The new scripts/fetch_200_catalogue_photos.py targets only active, priced, online-enabled products at the selected branch that still have no usable product image.
- It will not replace existing product photos. It uses exact barcode matches, product-name/brand similarity checks, minimum image dimensions and duplicate checks, and records Open Food Facts attribution/licence metadata.
- It can add up to 200 photos, but it is NOT run automatically during Render startup. It needs to be run manually from an internet-enabled environment connected to the intended Denmart database. No new 200-image batch has been downloaded by this patch.

DEPLOYMENT
1. Back up the current Render database first.
2. Extract this ZIP over the root of the existing GitHub repository, preserving the listed relative paths.
3. Commit and push the changed/new files; Render can then deploy as usual.
4. Do NOT upload a preview SQLite database or replace the production database.
5. After Render starts, the one-time migration is applied automatically. Do not manually rerun it or reset the marker.

This is a small overlay containing only the files changed for this update, not the full Denmart application.
