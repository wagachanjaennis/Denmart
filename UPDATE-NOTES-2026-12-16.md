# Denmart source update — 16 December 2026

This is a source-only update for the existing Denmart application. It contains no database or uploaded business/customer records.

## Changes

- Original image and animated GIF upload through persistent database-backed advert media storage, without canvas flattening.
- MP4 uploads attached to an individual scene as a moving background, with editable scene design layers remaining on top.
- Original MP4 audio is retained; the preview/public player has an explicit sound-enable control because browsers commonly block autoplay audio.
- Advert-control and API responses use no-store cache headers; editor/player assets use a new version token.
- Save and publish failures report HTTP status and the server-provided error.
- Online-shopping home page has colourful Denmart service cards and removes Denmart Furniture.
- Existing daily photo-first product ordering remains in place; this is not a separate seasonal-calendar scheduler.
- Default ad artwork references are aligned with the actual Denmart GIF file names already in the December 15 repository update.

## Data safety

No product, store-price, stock, order, payment or transaction rows are modified by this patch. It does not restore missing selling prices. The December 14/15 database copies examined contain missing positive selling prices; November prices are historical references, not current-price authority. Do not use an old database restore or bulk import to fix current selling prices without verifying them against current shelf prices, supplier invoices or approved price lists.

## Validation

Python syntax compilation, JavaScript syntax checks and Jinja template parsing are performed for changed files when preparing the package. Full authenticated browser tests and a live publish test must still be done on the deployed site.
