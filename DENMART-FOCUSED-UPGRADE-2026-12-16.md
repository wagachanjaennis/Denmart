# Denmart focused upgrade — 16 December 2026

This is an overlay for the existing Denmart repository. Extract it into the repository root and allow the listed files to be replaced. It is not a full replacement website and contains no database, credentials, or Eastmatt material.

## Preserved
- Existing Denmart visual theme, navigation, search, catalogue, mobile layout, and branch pages.
- Both existing left and right advertising-screen embeds and all stored advertising campaigns/settings.
- Existing ad studio, original-byte GIF upload, MP4 background upload, separate audio upload, and publishing workflow.
- Existing image-first/date-rotating catalogue ordering.

## Restored / upgraded
- Restores the Denmart Supermarket online-shop hero, KES shopping copy, live catalogue count, QR code, and Fresh Arrivals callout.
- Gives service gateway links literal blue, white, teal, purple, orange and navy backgrounds.
- Removes Denmart Furniture from defaults, persisted public rendering, and the admin settings form.
- Adds startup price recovery and a one-time 100-unit stock baseline migration for existing live databases. Positive owner-entered prices and recorded costs are not overwritten.
- Synchronizes the recovery update with the ORM so the subsequent sellable-catalogue startup step sees the recovered values.
- Enables uploaded MP4 audio after the viewer’s first tap/click on the advert preview/screen (browsers commonly block sound autoplay until interaction).

## Price provenance and stock warning
The bundled `data/denmart_recovered_prices_20261212.json` contains exact-barcode matches for all 1,298 products in the supplied backup: 1,284 are market starter estimates and 14 are retailer-observed reference prices checked 15 December 2026. These are references, not Denmart-approved shelf prices and not supplier costs. The migration keeps existing positive owner prices and fills only missing prices. Review actual shelf prices and supplier invoices before trading.

The 100-unit quantity is the requested launch baseline, not proof that 100 units physically exist. Stock increases are ledgered as `OWNER_CATALOGUE_BASELINE`; reconcile physical stock before accepting fulfilment.

MP4 upload remains a campaign-wide background; the existing design layers can display text/graphics over it. This focused patch does not add a different MP4 file to each individual scene. GIFs remain image layers and retain their original animated file bytes.

## Upload / deploy
1. Extract this ZIP into the root of the existing Denmart GitHub repository.
2. Replace only the matching files, preserving all other repository files.
3. Commit and deploy using the current Render settings. The database migration runs through the existing bootstrap path; do not replace the live database with the supplied 15 December backup unless you have first taken a fresh production backup and intentionally chosen a full restore.
4. After deployment, check the homepage hero and both advert screens; confirm `/advertcontrol` works on the primary PC, save a draft, then publish a test campaign and verify the public screen.

## Files in this overlay
`app.py`, `bootstrap.py`, `services/recovered_price_merge.py`, `routes/admin.py`, `templates/shop/home.html`, `templates/base.html`, `static/css/app.css`, `static/js/advert-player.js`, `templates/advertising/screen.html`, `templates/advertising/studio.html`, and the exact-barcode price reference file in `data/`.
