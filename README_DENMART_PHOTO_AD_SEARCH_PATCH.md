# Denmart persistent product photos, instant search and advertisement screens

This is an **update-only overlay** for the existing Denmart Flask repository. Extract the ZIP at the repository root and allow the included paths to overwrite the matching files. It is not a full repository or a database backup.

## Included repairs

### 1. Persistent verified product-photo recovery

- Adds the owner control page at `/control/catalogue/photo-recovery`.
- Scans the selected active store's online catalogue, one product per short server request.
- Aims for **up to 500 new photos**. Five hundred is a ceiling/target, not a promise: products with no trustworthy exact match remain without a photo.
- Checks exact barcode records first in the relevant food or beauty catalogue. The fallback requires a strong product-name match and matching brand and pack size where those details exist.
- Uses a conservative request pace rather than hammering public catalogue APIs while it works through the SKU list.
- Accepts only approved product-image hosts, verifies the image response is an image, decodes it, checks dimensions/aspect ratio, converts to compact WebP and rejects duplicate image bytes.
- Saves the image bytes into the existing `products.image_url` and `product_images` tables, with source and attribution/licence notes. These database-backed photos survive a normal application redeploy; they are not just browser or temporary Render-disk cache files.
- Preserves existing administrator uploads, existing gallery selections, existing local images, and explicit image-removal markers. It will not replace an existing photo with a look-alike.
- Includes the owner-provided Mount Kenya Premium Fino Milk 500ml link, and pins it only to the matching product ID, barcode, brand, name and 500ml pack. It cannot be used for another milk or another pack size.
- Saves progress and deduplication hashes in the existing `system_settings` table. The scan can be paused, resumed, or continued by reopening the recovery page after a connection interruption.

The recovery uses product metadata from Open Food Facts / Open Beauty Facts and the project's unique exact-name curated photo map. The provider records and image files are checked by software; **the server does not perform human visual review of every returned image**. A barcode/metadata/image-integrity match is the acceptance rule. If the match is uncertain, the image is skipped rather than guessed. Open Food Facts / Open Beauty Facts image licence and attribution terms apply; the retailer CDN image supplied by the owner should only be redistributed where the owner has permission.

### 2. Faster type-as-you-type catalogue search

- Keeps a short 60ms input debounce and shows matching saved suggestions immediately from the in-page/device cache when available.
- Requests fresh server results in parallel, replacing previews with current product details, prices and availability.
- Uses bounded SQL candidate searches instead of loading/ranking the entire product catalogue on every keypress.
- On PostgreSQL, attempts optional `pg_trgm` indexes for product name, brand, search keywords and aliases. If the database role cannot create the extension/indexes, the normal indexed/token search still works and the index setup is not retried on every keystroke.
- Supports search by product name, brand, barcode, SKU, keywords and saved aliases. The first uncached query still depends on database/Render response time; no patch can guarantee literal zero-latency results.

Saved suggestions are labelled as previews while fresh prices/stock are checked. The basket continues to use the fresh server result, not an old cached price.

### 3. Restore the advertisement screens

Includes the main advertisement experience and restores the independent left and right storefront advertising screens, their player/studio assets, and zone-specific settings/publishing. The service-worker version is advanced so the old cached green fallback is not reused for the advertisement screens.

## Apply the patch

1. Make a normal GitHub commit or backup of the current repository first.
2. Extract this ZIP into the **root** of the existing Denmart repository. Keep the folder structure intact and overwrite matching files.
3. Commit and push the included files. Allow Render to deploy.
4. Sign in to the Denmart owner control panel and open `/control/catalogue/photo-recovery`.
5. Select the MAIN branch and press **Start 500-photo recovery**. Keep the page open while it runs. If the connection or page is interrupted, reopen the same page; an in-progress scan resumes from its saved database cursor. It can also be paused and resumed from that page.
6. After deployment, hard-refresh the public shop (`Ctrl + F5`). The advertisement screens and search changes are code-side; photos appear as verified rows are saved to the live database.

## Database safety

- **Do not upload or restore a replacement SQLite/JSON database for this patch.**
- No database migration or new table is required. The patch uses the existing `products`, `product_images` and `system_settings` tables.
- It changes photo fields and its own recovery-state setting only. It does not change product prices, costs, stock, availability, barcode, orders, purchases, payment records or sales.
- Previously cached database images remain intact. A successful recovery adds image rows; it does not delete the existing image cache.

## Verification performed before packaging

- Python syntax compilation passed for all changed Python modules/scripts.
- JavaScript syntax checks passed for the changed storefront and advertisement scripts.
- The supplied photo-cache database was inspected read-only: it contains 1,298 products and 46 existing `product_images` rows with embedded image data; those existing rows are preserved by the recovery rules.
- A full Flask/Render integration test and the 500-product live download have not been run in this packaging environment. The live downloads occur only after deployment, when the owner starts the recovery page and Render has outbound network access.
