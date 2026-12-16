# Denmart GitHub update — 16 December 2026

This is an **update-only overlay** for the existing Denmart repository. Extract these files into the repository root, keeping their folder paths, and overwrite the matching files. Do not replace the whole project.

## Included application changes

- The advert studio now accepts original JPG, PNG, GIF, WebP, AVIF and MP4 media.
- Animated GIFs are stored in their original form, retaining their animation frames.
- MP4 videos can be assigned to an individual advert scene as its moving background, with design text and graphic elements layered over it.
- The original MP4 soundtrack is retained. Use the **Enable video sound** control on the preview/player; browsers generally block autoplay with sound until a user gesture.
- The advert-control route sends no-store headers, and the editor/player asset versions have been bumped to avoid stale cached controls.
- Save/publish failures show the HTTP status and server-provided reason, rather than only a generic failure message.
- The Denmart online-shopping home page displays its linked Denmart services as colourful cards and no longer lists Denmart Furniture.
- Existing daily photo-first product ordering/reshuffling is retained.
- Default campaign artwork now points to the actual Denmart GIF filenames already present in the December 15 repository update.

## Files in this overlay

- `routes/advertising.py`
- `static/css/advert-player.css`
- `static/css/advert-studio.css`
- `static/css/denmart-services.css` (new)
- `static/js/advert-design-editor.js`
- `static/js/advert-player.js`
- `static/js/advert-studio.js`
- `templates/advertising/screen.html`
- `templates/advertising/studio.html`
- `templates/shop/home.html`
- `UPDATE-NOTES-2026-12-16.md`

## Upload and deploy

1. Extract this ZIP into the root of the existing GitHub repository.
2. Commit and push the changed/new files.
3. Let the existing deployment build complete.
4. Sign into `/advertcontrol` on the PC and another device using the authorised developer account. The cache fix does not grant permissions or repair an expired login.
5. Test one still image, one animated GIF, one short MP4 with sound, draft save, publish, public-screen playback, then the online-shopping service cards.

## Important data boundary

This update contains **no database, SQLite file, backup, customer data, credentials or environment secrets**. It does not change product prices, stock, orders, payments or transactions, and it does not recover prices that are already missing from the live database. The price-loss issue is a separate data-reconciliation task; do not import November's historical prices as current prices without checking them against approved current price information.

## Media limits

- Images and animated GIFs: 8 MB maximum each.
- MP4: 20 MB maximum each.
- MP4 is the recommended video format. Convert MOV/AVI/WebM to MP4 before upload.

The code was syntax-checked during preparation, but a live authenticated publish cannot be claimed as verified until tested on your deployed Denmart instance.
