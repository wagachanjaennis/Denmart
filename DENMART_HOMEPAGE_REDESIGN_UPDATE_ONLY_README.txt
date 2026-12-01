DENMART SUPERMARKET — HOMEPAGE REDESIGN (UPDATE ONLY)
1 December 2026

This is a small overlay patch for the existing Denmart project. It contains only files changed for this homepage/admin presentation update. It does not include the full application, catalogue database, product photos, or previous sellable-catalogue changes.

WHAT CHANGES
- Homepage order: brand/header, two distinct ad screens, search, departments and service gateways, then the single product catalogue.
- Removes duplicate Shop/Marts links from the homepage header.
- Removes old DENMART PICKS/search copy and duplicate catalogue headings/explanatory notes.
- Replaces generic service symbols with a consistent orange monogram treatment on black.
- Uses black surfaces, white text and orange accents through the top/search/gateway sections; product cards remain on a clean white catalogue surface.
- Adds a responsive, denser product grid with more balanced card/image/button sizing.
- Adds subtle 150-second shuffle motion among products with working images; no-photo products remain after photo-bearing products.
- Adds editable service gateways in Admin > Settings. Use one line per gateway:
  Name | Short description | Full URL | Letter mark
  Remove a line to remove that gateway. Denmart Supermarket itself remains permanent.
- Displays live Open now / Closed now branch status using Africa/Nairobi time and refreshes it every minute.
- Labels MAIN as Toll Branch and KIMBO as Ebenezer Centre, Kimbo.
- Improves the site's Denmart Supermarket title/description and branch structured data.
- Replaces the old default announcement copy with “YOUR NEIGHBOURHOOD SUPERMARKET”.

UPLOAD
1. Back up the existing Render database and current GitHub branch.
2. Extract this ZIP into the root of the existing GitHub repository, preserving folder paths.
3. Commit and push the changed files.
4. Allow Render to deploy.

DO NOT upload or replace the production database with any preview database.

GOOGLE MAPS NOTE
The website can show Google Maps area searches and branch hours, but this patch cannot create or verify a Google Business Profile or force a Google Maps knowledge panel. Exact branch pins and owner verification are still required for the two Google Maps business listings. The current map embeds are area searches until those exact pins are supplied.

VALIDATION
- Python compilation passed for app.py, routes/admin.py and routes/shop.py.
- JavaScript syntax checks passed for app.js and shop-infinite.js.
- Jinja parsing passed for all changed templates.
- Existing search and M-PESA matcher tests passed.
