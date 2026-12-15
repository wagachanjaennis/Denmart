# Denmart market-price refresh — 15 December 2026

This is an **incremental GitHub patch**, not a replacement project and not a database backup. Extract it at the root of the latest Denmart project ZIP already uploaded to GitHub. It replaces only the relative paths included here.

## What this changes

- Refreshes 14 existing catalogue SKUs by exact barcode and pack match using Kenyan retailer listings checked on 15 Dec 2026 (Naivas and Carrefour). Source URLs and notes are embedded in each matching price-map record.
- Keeps the other 1,284 records from the existing 1,298-row map as starter market estimates. They are **not** verified live shelf prices and are not represented as direct retailer observations.
- Records direct retail observations in PriceHistory with source `DENMART_RETAIL_OBSERVED_20261215`. For those exact matches only, an earlier positive price is refreshed only when its latest PriceHistory record proves it came from a known system-generated estimate/copy source. Owner/manual prices and positive prices with no recognized automatic-history marker are preserved.
- Updates the market-estimator anchors used for subsequent catalogue imports.
- Improves new-arrival identification where the supplied image text is readable. The Jasiri 2kg price is a supplier-derived recommendation; the Cadbury Dream 80g price is a direct retailer-listing reference. Comparable listings for Star Brand rice and Always pads are shown as reference-only, with no suggested price prefilled.

## Observed retail prices checked on 15 Dec 2026

| Exact catalogue pack | Retail listing | Price (KES) | Note |
|---|---:|---:|---|
| Brookside Fresh Milk 500ml | Naivas | 85 | Pack match |
| Brookside Fresh Milk 1L | Naivas | 159 | Pack match |
| Brookside Fresh Milk 2L | Naivas | 312 | Pack match |
| Blue Band Margarine 500g | Naivas | 300 | Pack match |
| Fresh Fri Vegetable Oil 3L | Naivas | 799 | Promotional listing (regular price shown as 1,060) |
| Fresh Fri Vegetable Oil 5L | Naivas | 1,399 | Promotional listing (regular price shown as 1,600) |
| Mumias Sugar 1kg | Naivas | 145 | Pack match |
| Mumias Sugar 2kg | Naivas | 289 | Pack match |
| Soko Maize Meal 1kg | Carrefour | 82 | Pack match |
| Soko Maize Meal 2kg | Carrefour | 157 | Pack match |
| Rina Vegetable Oil 2L | Naivas | 659 | Pack match |
| Rina Vegetable Oil 5L | Naivas | 1,299 | Pack match |
| Sunrice Basmati Rice 2kg | Naivas | 605 | Pack match |
| Sunrice Basmati Rice 5kg | Naivas | 1,299 | Pack match |

These are online retailer listings observed on the check date, not a guarantee that the same price is available at every branch or remains valid after that date. The source URL, product label and caveat are retained in each row of the price map.

## Safety / operating rules

- For the existing 1,298 catalogue rows, this patch does **not** change cost prices, stock quantities, availability, product images, names, orders, or sales. New-arrival records created after deployment follow the stated 100-unit launch-baseline behavior.
- Prices are market references, not Denmart's actual purchase cost or guaranteed shelf price. Naivas promotional prices may expire or vary by branch. Verify against Denmart's invoice and local shelf before treating them as permanent.
- When all arrival photos are registered, each receives the requested 100-unit launch baseline and an audit transaction; individually created arrivals default to 100 units. This is a setup baseline, not a verified physical count: reconcile it to actual stock before fulfilling customer orders. Only Jasiri 2kg and Cadbury Dream White Biscuit 80g receive suggested prices; arrivals with unverified exact SKU/pack matches remain disabled until the admin confirms their details.

## Files included

- `data/denmart_recovered_prices_20261212.json`
- `services/recovered_price_merge.py`
- `services/market_price_estimates.py`
- `services/new_arrivals.py`
- `templates/admin/new_arrivals.html`
- `static/css/admin-new-arrivals.css`
- `routes/admin.py`

## Apply

1. Keep the full upgraded ZIP you already uploaded as the project baseline.
2. Extract this patch ZIP **over the project root**, preserving the folder paths.
3. Commit/push the changed files to GitHub and deploy as usual.
4. On deployment, the bootstrap price-recovery mechanism fills zero/missing prices and refreshes only the 14 exact retailer-observed matches when their latest price-history entry shows that the old value came from a recognized system-generated estimate/copy source. Positive owner/manual prices and positive prices without a recognized automatic-history marker are not replaced.
5. Review the source notes and new-arrival price guidance in Admin → New arrivals before publishing those products.

This patch does not contain a SQLite or JSON database backup.
