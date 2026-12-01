# Denmart storefront upgrade — 1 December 2026

## Included in this patch
- Public brand default changed to **Denmart Supermarket** while the registered business identity remains separate.
- Compact network navigation for Supermarket, Property, Schools, Travels, Furniture enquiries, Cakes/Bakery and marketplace partners.
- Two-panel black advertising area: a Denmart welcome panel and the existing published advertisement player. Existing advert studio remains the control point for advertiser campaigns.
- Black-and-white editable announcement strip; its text remains editable in Control → Settings.
- Retained the shop QR and added branch map-search links and LocalBusiness/Supermarket structured data.
- Added owner-editable Facebook, Instagram, TikTok and WhatsApp URLs in Control → Settings; no unverified social handles are invented.
- Added a Kimbo/Ebenezer Centre branch record without cloning stock from Main Branch. The new branch must receive a physical stock count before accepting fulfilment.
- One-time, additive startup migration sets each existing Main Branch catalogue stock quantity to at least 50 (preserving values above 50 and protecting reserved units), records every increase in `inventory_transactions`, and enables online availability only where a positive selling price already exists. Prices are never fabricated.
- Added `scripts/fetch_200_catalogue_photos.py` to find up to 200 exact-barcode, name-checked product pack photos from Open Food Facts. It downloads only verified matches and records image-source/licence metadata. Run manually in an internet-enabled environment after backup; it is not run during web startup.

## Important operating notes
- The stock floor is an owner-requested catalogue baseline, not a physical stock count. Verify the actual shelf quantities before fulfilling orders.
- Products without a positive selling price remain unavailable for checkout until priced.
- The Kimbo branch has no cloned `store_products` inventory. Add a stock count to that branch before enabling its online catalogue.
- Map links and structured data are in place, but a Google Business Profile/Maps place listing still requires an owner-controlled Google account, exact pin placement and Google's verification process. The source patch does not claim that a Google Maps listing has already been verified.
- Property and travel URLs are wired as requested; confirm DNS/hosting for those subdomains before promoting them.

## Deployment
1. Keep the existing production database. Do not restore or replace it with the uploaded SQLite backup.
2. Upload the source changes to the existing GitHub repository and deploy through the existing Render service.
3. Startup runs the one-time stock/branch/branding migration. Check Control → Inventory and the audit/inventory transaction history after deploy.
4. Verify basket add, checkout, payment approval, search, branch selector and the two public ad displays on desktop and mobile.
5. Confirm the physical map pins with exact Google Maps share links before claiming the place is fully listed on Google Maps.
6. Add the verified social account URLs in Control → Settings.
7. Run the photo importer manually from a backed-up, internet-enabled checkout; inspect the first 20 matched photos before importing the full 200.
