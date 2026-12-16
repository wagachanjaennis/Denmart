# Denmart consolidated release — 17 December 2026

## What this release corrects

- Accepts the actual `2026-12-16-denmart-market-reference-v3` price-map version. The earlier merge code expected an obsolete v2 string and could reject the included 1,298-row map.
- Runs the price merge again after seed/default catalogue and branch rows exist. Exact barcode and exact product name are required. Positive owner-entered prices are protected; price history is written for changes.
- Includes the startup import fix defining `IMAGE_REMOVED_SENTINEL`, preventing the known Gunicorn import failure.
- Restores 46 cached, product-linked photographs by exact barcode and exact product name into the shared product-image table.
- Preserves all 203 image assets found in the original repository archive. This includes duplicate WhatsApp upload copies and legacy placeholder/illustration files; preservation does not mean every legacy file is suitable for public product display.
- Seeds four new photo-led ad campaigns (20 slides in the public rotation) from real recovered product photos and current branch prices when available. The first boot of this release replaces old advert campaigns; later admin edits are preserved.
- Removes the planet/orbit decorative graphics from the ad player.
- Retains the photo recovery queue and the prior storefront, editor, price, stock, and advertising code changes.

## Price reference facts

The included map has 1,298 unique barcodes and a positive KES price for every record. Provenance counts: 1,019 market estimates, 264 market-aligned references, 10 retailer observations dated 16 December 2026, and 5 dated 15 December 2026. A market estimate is not an individual retailer shelf-price check. The startup merge preserves owner-entered prices and writes PriceHistory when it applies a recovery.

## Asset preservation facts

The original repository contains 203 image files across four image folders plus one placeholder. The final source preserves those original paths. Separately, 46 verified product-photo cache images are included and used for product-photo restoration and the new adverts. The older UUID-named files are retained as legacy assets because some are neutral placeholders or illustrations; they are not automatically treated as authentic photos.

## Deployment status

Python syntax checks, static data checks, price-map identity checks and asset-presence tests are included. This workspace has no Flask runtime dependencies installed, so it cannot prove a full Flask/Gunicorn startup or a live Render deployment. The live database must remain the existing Render `DATABASE_URL`; do not upload SQLite to GitHub or replace the live DB with the review backup.
