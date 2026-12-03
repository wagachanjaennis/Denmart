DENMART CATALOGUE FEEDER + ADMIN SESSION RESTORE PATCH

UPLOAD these files to the root of the EXISTING Denmart GitHub repository, preserving paths:
- app.py
- routes/admin.py
- catalogue_feeder.py (new)
- seed/catalogue_seed.json (new; catalogue-only data)

WHAT IT DOES
- A fresh SQLite database is initialized by the existing bootstrap, then receives the permanent catalogue feeder.
- Existing non-empty databases are not wiped or replaced. Missing catalogue records are inserted idempotently.
- The feeder contains categories, products, store-product rows, aliases and product-image metadata only.
- It does NOT contain user accounts/password hashes, customers, sales, orders, payment records, M-PESA messages, audit logs or private operational records.
- Successful JSON/SQLite restore no longer explicitly clears the current Flask session. The restored database must still contain the same admin user ID for the session to remain valid.

IMPORTANT DEPLOYMENT
1. Download a full current backup from the live Control Centre before uploading. Keep it offline.
2. Upload this patch to GitHub and deploy. Do not delete the Render persistent disk or database.
3. The feeder is intended for a new/empty catalogue and is additive; it is not a database reset tool.
4. Verify /healthz, storefront, admin login, stock and checkout after deployment.
5. Routine downloaded backups will contain the live database, which naturally grows as sales/orders/operations occur.

PRICE DATA
This feeder preserves the current catalogue selling prices exactly, including zero values. It deliberately does not fabricate prices. A separate SKU-matched Kenyan retail-price update is required before changing thousands of prices; product brand, pack size and unit must match. Do not treat category-level estimates as verified selling prices.

DATABASE NOTE
The catalogue seed is a business-data export. Do not add customer/admin/payment tables to this JSON or commit a full production SQLite database to a public repository.
