# Denmart — three independent advertising screens and durable product-photo cache

## Advertising screens

The advertising studio now has three explicit workspaces:

- `/advertcontrol?zone=main` — the existing large advertisement screen. Its existing campaigns, publication and schedule are retained.
- `/advertcontrol?zone=left` — the online shop's left advertising screen, with its own drafts, published campaign and schedules.
- `/advertcontrol?zone=right` — the online shop's right advertising screen, with its own drafts, published campaign and schedules.

The left and right workspaces each have a connection selector:

- **Use this screen's own campaigns** — independent creative, drafts, schedule and publishing.
- **Mirror the main advertisement** — display the main screen's current or scheduled campaign without copying it.

Both shop panels are now equal-width, full-frame players. The old left-side static welcome copy, QR prompt and image have been removed from the shop layout. The main advertisement campaign is not overwritten by either shop panel.

Campaign settings remain in existing `system_settings` rows; no new database tables or schema migration are needed. Zone settings use `advert_zone_left_*` and `advert_zone_right_*` keys. Existing main keys remain unchanged.

## Green-screen and offline-cache repair

If a published campaign pointer is missing, the player now attempts to recover the newest saved, non-scheduled campaign before using the built-in fallback. The built-in fallback is no longer the green welcome design.

The public service worker uses a new cache version. It discards old advertisement page cache entries, stores left/right query-specific screens separately, and does not let one zone fall back to another zone's saved screen. This addresses the old behavior where left, right and full-screen advertisement pages shared a canonical offline cache key.

## Photo recovery already included in the supplied database

The supplied December 12 database was matched against the older December 3 repaired backup by exact product barcode. Thirty-two previously cached legacy product photos were recovered into the current database. Four additional administrator-uploaded photos from the current GitHub catalogue vault were added. Known poor/mismatched Coca-Cola 500ml and 2L image references were cleared, and the legacy multi-bottle image was removed from the Coca-Cola 1.25L listing. The filled Coca-Cola 300ml pack photo was retained.

The resulting database contains 46 persistent `product_images` rows, representing 36 unique cached image files, and 59 products have at least one image reference. Some of the remaining product image references are still external URLs; the import command below can replace those only when an Open Food Facts / Open Beauty Facts match passes the strict checks.

The new-arrivals collection was not bulk-added to the catalogue and no product prices, stock, new-arrival prices or main advertisement campaign content were changed by the photo recovery.

## Importing more verified photos into the live database

The repository includes `scripts/import_verified_catalogue_photos.py`. It is intentionally manual rather than part of app startup. It:

- prefers an exact barcode match; for Denmart's internal barcodes, it can use a strict product-name, brand and package-size match;
- accepts images only from Open Food Facts or Open Beauty Facts;
- checks the product identity, image content type, image dimensions and proportions;
- rejects duplicate image bytes across SKUs;
- saves the image bytes as a WebP data URL in both `products.image_url` and `product_images`, with provider and CC BY-SA attribution metadata;
- does not change prices, stock, availability or new-arrival records;
- leaves an existing local/admin photo or saved gallery untouched, and leaves an external URL untouched if no verified replacement is found.

Run from the Render Shell after this patch is deployed and while the live service's `DATABASE_URL` is available:

```bash
python scripts/import_verified_catalogue_photos.py --limit 250 --branch MAIN
```

The script can return fewer than 250 photos when no reliable match is available. That is deliberate: it does not fill gaps with unrelated packaging or generated product art. Cached bytes are stored in the database so those downloaded images do not depend on the upstream host on later visits or redeploys.

## Deployment

Upload the files in the accompanying GitHub patch ZIP to the matching paths in the existing repository, then let Render deploy. Restore the accompanying SQLite database only if you intend to replace the live database with the December 12 snapshot; back up the current live database first because restoring a snapshot can overwrite newer orders or sales. The JSON file is an alternative restore format, not a second file to restore after SQLite.
