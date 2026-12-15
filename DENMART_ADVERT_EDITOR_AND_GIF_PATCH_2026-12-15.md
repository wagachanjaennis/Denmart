# Denmart Advert Editor + GIF Screen Upgrade

**Build base:** `Denmart-main-launch-upgraded-2026-12-15.zip`  
**Date:** 15 December 2026

## What changed

- The main advertisement, shop left screen, and shop right screen now each receive an image-backed, editable campaign when there is no saved campaign for that zone. The main screen has three scenes; the right screen has two; the left screen has the Eglah's Cakes showcase.
- Existing published Eglah's Cakes campaign is prepared for display using the animated cake artwork. The previous bottom launch-day ribbon is cropped out. Its editable contact layers, including `+254 794 241 177`, are retained.
- Existing generated Denmart and cake GIFs are bundled under `static/advertising/gifs/` and included in the public service-worker precache list.
- The Inspector now selects the main text layer when the editor opens or a scene/campaign changes. The wording field can be typed into immediately; click a different text layer on the canvas or in the Layers list to edit it. Text content supports up to 600 characters.
- The cake visual uses a light float, rotation, and soft shadow for depth. This is a 2D layered dimensional treatment, not a 3D model.
- Cache-busting versions were updated for the editor/player assets and the public service-worker cache was incremented so old blank/blue advert assets are not reused.

## Files changed or added

### Changed

- `routes/advertising.py`
- `routes/shop.py`
- `templates/advertising/studio.html`
- `templates/advertising/screen.html`
- `static/js/advert-design-editor.js`
- `static/css/advert-studio.css`

### Added

- `static/advertising/gifs/denmart-supermarket-colorful.gif`
- `static/advertising/gifs/denmart-supermarket-shopping.gif`
- `static/advertising/gifs/eglahs-cakes-showcase-original.gif`
- `static/advertising/gifs/eglahs-cake-artwork-loop.gif`

## Apply the patch

Copy the files in this patch into the matching paths in the existing GitHub project, keeping the `Denmart-main/` folder structure. Allow the new GIF files to be added. Do not replace or upload a SQLite database as part of this patch.

## After deployment

1. Open `/advertcontrol?zone=main`, `/advertcontrol?zone=left`, and `/advertcontrol?zone=right`.
2. The headline should be selected automatically. Type new wording in the Inspector on the right. Select other text by clicking its canvas handle or its entry in Layers.
3. Save draft to retain edits privately, or Publish to update that screen.
4. View `/advertisement` for the main screen. The shop left/right panels use their own `zone=left` and `zone=right` advertisement screens.

## Data safety and validation

- No SQLite database, JSON database backup, product, stock, quantity, price, payment, or inventory file was edited by this patch.
- No database migration is required. Campaign design data continues to use the existing advertisement settings.
- Python syntax, JavaScript syntax, template syntax, campaign fallback structures, GIF animation metadata, and ZIP contents were checked. A full live Flask/Render deployment test was not run in this environment.
