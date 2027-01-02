# Denmart catalogue photo recovery and preservation

This is an **overlay** for the existing Denmart GitHub repository. Extract the ZIP into the repository root and allow matching source files to be overwritten. Do not delete unrelated files.

## What this adds

- Restores 46 photographs recovered from the earlier Denmart SQLite photo-cache backup. Every recovered file is paired with a manifest entry and checked against the current product by **both barcode and exact normalized product name** before it is added to `product_images`.
- Carries forward 53 previously uploaded WhatsApp/WebP catalogue images into `static/catalogue/products/by-barcode/`. Five have a confirmed barcode mapping; the other 48 are retained with `PENDING-BARCODE-` filenames until the exact barcode is verified. The retired arrivals workflow is no longer used.
- Adds the missing admin photo-recovery page at `/control/catalogue/photo-recovery`, with start, pause, resume and progress reporting. The admin page processes one public-source lookup per request.
- Adds conservative on-access discovery: when a visitor loads a product image that Denmart does not have locally, the image route may look for a high-confidence product match, download the image, convert it to WEBP, and save it in the shared `product_images` table. Subsequent visits use the saved database copy.
- Uses barcode lookups where a genuine GTIN is present and strict product-name/brand/pack checks for Denmart's internal `290...` barcodes. Ambiguous matches remain without a new image rather than showing the wrong product.
- Keeps attribution/source notes and adds a public `/product-photo-credits` page.

## What it deliberately does not change

The photo-recovery services only add rows to `product_images` and shared photo-recovery progress settings. They do not modify product names, barcodes, selling prices, costs, price history, stock quantities, inventory transactions, orders, payment records, advertising campaigns, or administrator credentials. The existing `recovered_price_merge.py` and price reference data are retained unchanged by this photo work.

The 46 recovered image rows are a restoration of photos found in a prior Denmart database backup, not 46 additional products. The 53 WhatsApp images are kept as files and are not blindly assigned to products without a reliable match.

## Important source and coverage limits

The automatic public lookup currently uses Open Food Facts and its relevant sister product databases; it is **not** a Naivas/Quickmart image scraper. Public product-database coverage is uneven, especially for local fresh produce, household goods and brands not represented in those datasets. There is no promise that all 1,298 products—or 500 products—will receive a photograph. Unknown or weak matches remain empty for manual review. Open Food Facts sets search limits and provides licence guidance; the recovery code shares a database-backed rate gate and intentionally does not launch thousands of simultaneous searches.

Open Food Facts contributor photos are licensed under CC BY-SA; the site retains attribution. The source page itself explains the licence obligations. Legacy recovered source notes are preserved but do not themselves establish permission to redistribute every legacy image. Review those records before commercial reuse.

## Database and backups: do not skip this

1. Download a fresh live database backup and media backup before deploying. Keep your independent local backups.
2. **Do not upload any `.sqlite`, `.db`, `.env`, credentials, or live backup to GitHub.** This patch contains code, a small recovery manifest, and image assets only.
3. Keep the existing Render `DATABASE_URL`, database, persistent storage, secret environment variables and service configuration. On Render, the shared PostgreSQL database is the common store; local SQLite remains a backup/local-development format.
4. The first startup after deploy imports the 46 exact-matched recovery photos additively into `product_images`. It does not restore or replace the database.
5. After deploy, open `/control/catalogue/photo-recovery` while logged in as an administrator with product-edit permission and start the one-click process. Keep the page open while the browser is driving the batches; pause/resume are available. Public product-page visits share the same database rate limiter.
6. Check `/product-photo-credits`, Render logs, mobile catalogue image loading and the Admin photo-recovery counts. Take another database/media backup after the restore has completed.

## Deployment build change

The old Render build used a 12-worker search pass. This patch removes that parallel search from deploy builds. The local-cache preparation step remains, while network lookups are done through the shared, rate-limited admin/on-access recovery path.

## Tests and limits

The included focused matching/safety tests pass in the build workspace (3 tests). Python compilation also passes. This does not constitute a live Render deployment test, nor a full phone/desktop shopping, checkout, payments, advert-playback, offline-cache or backup-restore acceptance test.
