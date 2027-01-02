# Denmart — Consolidated System & Operations Report
**Updated:** 2 January 2027  
**Repository:** `wagachanjaennis/Denmart`  
**Production branch:** `main`

## 1. Product image source policy

The only public product-photo source is:

`static/catalogue/by-barcode/`

A product photo must use the product's exact barcode as its filename, for example `1234567890123.webp`. The image resolver accepts WebP, PNG, JPG/JPEG and AVIF files in that directory only. Pending filenames and legacy image references are not public product photos.

The storefront resolver no longer uses remote supplier URLs, name-based photo mappings, recovered galleries, data-URL galleries, or legacy catalogue folders. Legacy catalogue URL paths outside `by-barcode` return 404. The normal admin image upload writes its optimized WebP into the canonical directory; external image URLs are rejected. CSV imports do not create external image references.

Startup cleanup removes old `ProductImage` gallery rows and clears stale product image references while preserving an explicit administrator image-removal marker. It does not delete products, stock, prices, orders, customer records, sales, or inventory transactions.

The brand mark and PWA icon remain as application identity assets; they are not product catalogue images.

## 2. Image delivery and performance

- Product cards load lazily except the first two visible items.
- Product card image dimensions are declared as 360 × 360 to reduce layout shifting and unnecessary decode work.
- The left/right advertising frames load lazily.
- Barcode catalogue images receive browser cache headers for one week, with stale-while-revalidate support.
- Public image resolution returns one exact barcode image rather than scanning a gallery of alternatives.
- Old advertising artwork and uploaded advertising image files are removed from the repository.

These changes reduce repeat downloads and keep the initial storefront load lighter. Actual speed still depends on the deployed host, network and individual image sizes.

## 3. Catalogue categories

The first startup after this release creates/activates the catalogue departments and classifies all store-linked products. Exact matches against the curated catalogue are preferred; product names, brand, description and search terms are used for department-specific rules on older or manually created products.

Unmatched grocery items are placed in **Food Cupboard** rather than left uncategorized. Future product creation, barcode quick-add, bulk entry and CSV import automatically assign a category only when the operator has not selected a valid department. Subsequent restarts preserve manual category choices.

## 4. Visitor reporting

Owner-only admin page: `/control/visitors`

The dashboard includes an all-visitors shortcut. The report contains paginated anonymous browser-session records, first/last seen times, first/last public page, referrer domain, device class and page-view count.

Privacy safeguards: the tracking code stores a random session key, not an IP address or the full browser user-agent string. Admin, payment, API, static-file and advertising-screen requests are excluded. The new `visitor_sessions` table is created by the existing database bootstrap.

## 5. Advertising

The public screens use three separate text-first editorial rotations:

- **Main screen:** everyday shopping, convenience and the wider Denmart range.
- **Left screen:** home, kitchen, household and personal-care messaging.
- **Right screen:** breakfast, pantry, treats and refreshments.

Each screen has five scenes, using typography, restrained colour fields, accent rules and clear calls to action. No product photos, QR codes, videos, GIFs or uploaded ad images are required. The old published campaigns, schedules and saved advertising media blobs are retired by a one-time startup migration.

The ad editor's public campaign validation is text-only. Image and video upload endpoints return a clear disabled response.

## 6. Historical notes and retained data

Historical patch notes, upload instructions, duplicate deployment notes, checksum notes and obsolete visual-advert instructions are consolidated into this report. Runtime dependencies remain in `requirements.txt`.

Separate CSV/JSON mapping and restore-data files are retained as data records rather than being treated as explanatory notes. They must not be used to reintroduce legacy image sources or override the canonical barcode image policy.

## 7. Deployment and verification

The release relies on the app's existing startup bootstrap:

1. Create any missing database tables, including `visitor_sessions`.
2. Seed/refresh the existing catalogue and pricing as before.
3. publish the text-first ad rotations once per business.
4. synchronize the existing storefront barcode availability rules.
5. perform the one-time category pass and strict image-reference cleanup.

After deployment, verify the admin visitor page, one product with a matching barcode photo, one product without a photo, category navigation, each of the three ad screens, and a backup export. The repository changes do not themselves confirm that the live Render deployment has completed or that production pages have been browser-tested.
