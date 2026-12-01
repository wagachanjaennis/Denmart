DENMART SUPERMARKET — 1 DECEMBER 2026 CATALOGUE + MOBILE SEARCH PATCH
UPDATE-ONLY OVERLAY — NOT A FULL PROJECT OR DATABASE BACKUP

WHAT THIS PATCH FIXES
- Fixes the public shop's progressive-loading JavaScript error that stopped later batches from rendering. The old code referenced an undefined `product` variable while looping over `item` records.
- Keeps the catalogue fast: 60 products are rendered at a time, with the next batch fetched as the shopper approaches the end of the current products. It does not place thousands of cards into the phone's DOM in one go.
- Makes the home-page search update the visible product grid as well as show compact product suggestions. Search accepts names, brands, SKUs and barcodes; clearing the search restores the original catalogue and pagination.
- Makes product cards and public product-search APIs report a product as purchasable only when it has a positive selling price AND available stock above reserved quantities.
- Updates public-shop cache versions so browsers and installed PWAs request the corrected scripts and styles.
- Improves the storefront editor's product filter so all catalogue entries in the selected mart can be found, not just the first few visible entries.
- Adds the browser exception stack to future unhandled-rejection log entries when the browser supplies it. This is to make the previously logged `M_ID` error diagnosable if it recurs; the supplied log does not identify the source of that error.

DATABASE MIGRATION ON STARTUP
- `bootstrap.py` runs a one-time, additive migration identified by `denmart_active_catalogue_sellable_20261201_v2`.
- It preserves existing positive selling prices, restores a recent usable price-history value where available, and gives a traceable Kenyan retail starter estimate to the remaining valid active products without a positive price.
- In the supplied 1 December backup: 4,767 product records; 2,009 ACTIVE; 711 already had positive selling prices; 1,298 active rows had no positive price. The migration's expected result is 2,004 identifiable active sellable products per branch. Two prices can be restored from usable history and 1,291 use starter estimates; five malformed barcode-only/combined scan records are archived for review, not deleted.
- The migration applies a 50-unit minimum catalogue quantity to the valid active products at Toll and Ebenezer Centre, Kimbo, and records increases in the inventory ledger. Existing higher stock and reserved quantities are preserved.
- The migration also ensures the Kimbo branch has the same active product catalogue and price list as Toll.

IMPORTANT PRICE AND STOCK NOTE
- Estimated selling prices are starter retail estimates, not supplier costs, invoices or guaranteed current shelf prices. Check supplier costs, desired margins and shelf labels in the Visual Shop Editor.
- The 50-unit starting quantity is the owner's requested catalogue baseline, NOT a physical stocktake. Verify actual stock at BOTH branches before fulfilling orders. Correct the figures in the editor where shelf quantities differ.
- Inactive products remain inactive. The five malformed scan-only identities are archived for correction; they are retained in the database.

FILES TO PLACE IN THE EXISTING REPOSITORY ROOT
1. app.py
2. bootstrap.py
3. routes/admin.py
4. routes/api.py
5. routes/shop.py
6. services/market_price_estimates.py   [NEW]
7. static/css/admin-storefront-order.css
8. static/css/app.css
9. static/js/admin-storefront-order.js
10. static/js/app.js
11. static/js/shop-infinite.js
12. templates/admin/settings.html
13. templates/admin/storefront_order.html
14. templates/base.html
15. templates/shop/home.html
16. templates/shop/shop.html

DEPLOYMENT
1. Back up the current Render database first.
2. Extract this ZIP over the ROOT of your existing GitHub repository. Keep every folder path exactly as listed above. Replace files with matching names and add the new `services/market_price_estimates.py` file.
3. Commit and push these overlay files to the branch Render already deploys. Do not upload the whole project again.
4. Do NOT upload or restore the JSON/SQLite database backup from this patch. The existing production database must stay in place; the migration adds/updates catalogue values when the app boots.
5. After the deployment, check the home page and /shop on a phone and desktop, search by a product name and barcode, scroll until later batches load, and test a basket add for a priced/in-stock item.
6. Check the Toll and Kimbo stock records in Control → Inventory before taking real orders because the 50-unit quantities are baseline values, not counted stock.

VALIDATION IN THIS PACKAGE ENVIRONMENT
- Python bytecode compilation passed for the changed Python modules.
- Node syntax checks passed for the changed JavaScript files.
- Jinja syntax parsing passed for the changed templates.
- Existing `tests_search.py` and `tests_mpesa_matcher_rules.py` scripts passed.
- The full Flask/Render/database integration and physical phone/PWA behavior cannot be certified from this package environment; they must be confirmed on the deployed service.

The `M_ID` error in the supplied log was not found in the checked source files. This patch improves future stack capture, but does not claim to have identified or eliminated that separate exception. The many unrelated NOT_FOUND entries in the supplied log are automated probes for common PHP/WordPress/configuration paths, not evidence that those resources exist.
