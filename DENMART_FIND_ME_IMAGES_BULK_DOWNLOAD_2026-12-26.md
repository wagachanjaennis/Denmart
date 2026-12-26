# Denmart Find Me Images — admin integration and bulk download

This is an update-only patch for the existing Denmart GitHub project.

## What was repaired

- Registered the existing `routes/find_images.py` blueprint in `app.py`. The page files existed, but the blueprint was not registered, so `/control/find-me-images` was not reachable.
- Added **Find Me Images** to the admin **Catalogue and stock** sidebar and to the Products photo-tools area.
- Kept **Catalogue photo recovery** as a separate workflow. That page performs strict Open Food Facts identity checks and saves eligible photos into Denmart's shared database. Find Me Images searches broader public image results and downloads candidates to the administrator's computer for review.

## What was added

- Search up to 100 unique product names in visible chunks of ten. Progress and completed results remain on screen if a later chunk fails.
- Look up the product in Denmart first, then include available brand and pack-size details in the image query.
- Collect up to five candidates per product, extract available result titles, and rank candidates using matching words and pack-size evidence when the search engine provides those details.
- Keep alternate candidates selectable and retain the existing one-image download action.
- Add a one-click **Download selected images as one ZIP** action. Each included product contributes its currently selected candidate. The bulk endpoint validates image responses, follows only checked public redirects, rejects tiny/invalid files, normalizes accepted images to compact WEBP, avoids duplicate source URLs and reports failed items in `sources.csv`.
- Include `sources.csv` and `README.txt` in the ZIP. The CSV maps product names to downloaded filenames and source URLs.

## Safety and data boundaries

- The new bulk download writes only to the ZIP sent to the administrator's browser.
- It does not upload photos to GitHub, publish product photos, or modify Denmart product records, prices, stock, inventory, orders, payments or advertisements.
- Search candidates are not guaranteed exact pack/variant matches. Review each photo before publishing it and check the original source's reuse/licensing terms. The source URL is preserved in `sources.csv`.
- A batch is limited to 100 images, each normalized image is capped at 900 KB, and each incoming source image is capped at 12 MB.

## Upload these files to the existing GitHub repository

Replace the files at these exact paths:

- `app.py`
- `routes/find_images.py`
- `templates/admin/_nav.html`
- `templates/admin/products.html`
- `templates/admin/find_me_images.html`
- `static/js/find-me-images.js`
- `static/css/find-me-images.css`

No database migration, database restore, `requirements.txt` change, or full-project replacement is required.

## After deployment

1. Sign in to Denmart admin.
2. Open **Catalogue and stock → Find Me Images**, or open Products and use **Find and download up to 100 images**.
3. Paste one product name per line and select **Find product images**.
4. Review the candidates. Uncheck products you do not want; open the alternatives panel to choose a different candidate.
5. Select **Download selected images as one ZIP**. The ZIP contains WEBP files, `sources.csv`, and `README.txt`.

The separate **Catalogue photo recovery** page remains available for its existing automatic, strict-match database-saving workflow.
