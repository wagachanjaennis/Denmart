# Real product-photo pipeline

The Render build uses a current-database photo queue rather than the older static product-ID snapshot:

1. `scripts/rebuild_missing_catalogue_photo_queue.py --limit 350` scans the current database and excludes every active product already served by an existing photo, upload, gallery item, local image, stored image or curated fallback.
2. `scripts/github_catalogue_image_cache.py --limit 350 --workers 8` discovers exact product photos by barcode or name/brand/pack-size evidence, applies duplicate-source and clean-packshot checks, and writes only verified image files to the static manifest.
3. `scripts/prepare_catalogue_images.py --missing-only` adds new photo rows only for queued products that still have no valid image. It does not refresh existing images.

The aim is 200 new, clean photos; 350 candidates are attempted because some catalogue products have no reliable public image source. The build report is `data/github_catalogue_image_report.json`; the apply result is printed in the Render build log.

No image is fabricated. Sources that cannot be matched confidently, are too small, have a non-packshot background, or duplicate another SKU's image are left pending. Existing customer-facing images remain untouched.


Zero-priced products are marked unavailable online and display “Price being verified” rather than KES 0. Browser basket and server checkout validation both reject products without a confirmed positive price. Existing POS availability is not changed.
