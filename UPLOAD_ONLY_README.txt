DENMART — UPDATE-ONLY GITHUB UPLOAD (26 DECEMBER 2026)

This package contains ONLY files that were new or different when compared with the Denmart-main (5).zip project snapshot you supplied. It does not contain the full application.

HOW TO APPLY
1. Download and extract this ZIP.
2. Upload the extracted files/folders into your existing Denmart GitHub repository root.
3. Preserve the folder paths exactly. GitHub should replace 12 existing files and add 5 new files.
4. Do not delete or replace any other project files. Review the changes and commit them together.

IMPORTANT SAFETY NOTES
- Baseline used: the Denmart-main (5).zip uploaded in this conversation (snapshot dated 21 December 2026). I did not compare against a live GitHub branch because no repository URL/ref was provided. If GitHub has newer changes since that snapshot, inspect the affected paths before replacing them.
- Back up the live database and create a GitHub backup branch first.
- No database, .env, credentials or payment secrets are included.
- Do NOT run price restore, catalogue seed, stock repair, stock-floor, sales repair, database import or database restore scripts as part of this update.
- Existing prices, costs, stock, reserved quantities, availability and transaction history are intended to remain untouched by photo-only registration. New arrival store links start at zero price and zero stock.
- The image importer is included but is NOT run by uploading these files. Only run it manually after deployment, after confirming the intended production database.

UPLOAD FILES
[NEW] data/denmart_category_review_20261226.csv
[NEW] data/denmart_category_summary_20261226.json
[NEW] data/denmart_core_catalogue_manifest_20261226.json
[NEW] data/denmart_first_200_image_targets_20261226.csv
[NEW] data/denmart_image_priority_queue_20261226.csv
[REPLACE] routes/admin.py
[REPLACE] routes/pay.py
[REPLACE] routes/shop.py
[REPLACE] scripts/check_pay_flow.py
[REPLACE] scripts/fetch_200_catalogue_photos.py
[REPLACE] services/new_arrivals.py
[REPLACE] static/css/app.css
[REPLACE] templates/admin/new_arrivals.html
[REPLACE] templates/pay/checkout.html
[REPLACE] templates/shop/cart.html
[REPLACE] templates/shop/home.html
[REPLACE] templates/shop/photo_credits.html

VALIDATION AGAINST THE MERGED SUPPLIED PROJECT
- python -m compileall -q routes services scripts : PASS
- python scripts/check_pay_flow.py : PASS

Live deployment and a real payment approval still require production retesting after upload.
