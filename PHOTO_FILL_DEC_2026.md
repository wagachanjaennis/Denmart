# Denmart Supermarket — missing product-photo fill

## Scope

This pass is additive. It targets products with no usable customer-facing image and does not refresh, replace, resize, or rewrite a product that already has a working image URL, uploaded image, gallery image, stored image, local photo, or exact curated photo source.

The first queue is built from the live database during the Render build (not from old product IDs in a static JSON snapshot). Only `ACTIVE` catalogue products enter the queue. Products already priced and available for online sale rank first; products with a price but not currently online rank next; unpriced products follow after them.

## Discovery and quality controls

- Render builds a queue of up to 350 missing-photo products to aim for 200 successful additions.
- Sources are matched by exact barcode where available, otherwise product name, brand and pack size.
- Source URLs and normalized image bytes are not reused across different SKUs.
- Pack size is checked against the source page/data when available.
- Downloaded images must be at least 200 × 200 pixels, use a product-like aspect ratio, and pass a light/neutral-background check. Low-resolution thumbnails, banners, collage/shelf shots and dark lifestyle photos are rejected.
- Accepted images are normalized to 800 × 800 WEBP on a white background and stored as a new primary photo. A compact database copy is also stored when it fits the configured limit.
- Existing direct photos and gallery rows are retained; only missing products receive a new photo row.

## Current backup findings (1 December 2026)

- Product records: 4,767.
- Active products: 2,009.
- Active, priced products with no direct image and no gallery photo: 638.
- Active products with no direct image and no gallery photo: 1,845.
- Existing direct product image URLs: 207.
- Existing `product_images` rows: 219.

These counts are from the uploaded SQLite backup. The deployment queue recalculates against the live database at build time.

## Newly curated barcode mappings

Sixteen exact product/pack matches were added to `data/catalogue_image_sources.json`: Ajab Mandazi Flour 2kg; Fresh Fri Cooking Oil 2L, 3L and 5L; Soko Maize Meal 2kg; Zesta Mayonnaise 340g; Tropical Heat Paprika 45g; Ajab All Purpose Flour 1kg and 2kg; Afia Mango Juice 500ml; 7 Up Soft Drink 500ml; and Broadways White Bread 400g and 600g; Soko Maize Meal 1kg and 5kg; and Afia Mango Juice 1L.

These are source mappings, not a claim that the image bytes have already been downloaded into the live database. Render downloads and verifies them during the next source deployment. The build report records the actual number of accepted images.

## Price integrity

This photo pass does not invent catalogue prices. The uploaded database has 1,298 active products with no positive selling price, but only 36 of all 4,767 store-product rows have a positive cost price and there are no purchase-order item rows to establish current acquisition cost. A broad automatic retail-price fill would therefore risk setting prices below Denmart's cost. Zero-priced products are now marked unavailable for online sale, display a price-verification label instead of KES 0, are blocked by the basket script, and are rejected again by server-side checkout validation. Existing zero-priced POS availability is left unchanged. A supplier cost list or approved price list is still needed before publishing prices for those products.

## Zero-price checkout protection

A startup migration disables online availability for existing zero-priced store products without changing POS availability. The browser basket drops legacy zero-price entries and refuses new zero-price additions. Checkout independently verifies online availability, a positive price, and the currently available quantity before creating an order.
