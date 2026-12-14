# Denmart — immersive cake campaign for the online left screen

## What this update does

- Publishes **Denmart · Make Every Moment Sweeter** to the online shop's independent `left` advertisement screen.
- Adds a bespoke 3D-rendered cake creative to the existing canvas player: animated perspective sway, depth rings, floating light particles, a premium chocolate-and-gold palette and a prominent shopping CTA.
- Adds the same live creative as a featured example on `/advertisement?view=advertise`, with a full-screen link to `/advertisement?zone=left`.
- Makes the full ad screen clickable through to `/shop?q=Mayfair%20Cake%20Slices`.
- Preserves the existing main and right advertisement campaigns. Any prior left-screen drafts remain in the left campaign list; the new cake campaign becomes the left screen's published campaign.

The cake artwork is a campaign illustration, not an exact photograph of a Mayfair retail pack. The copy therefore avoids making unverified price, stock, or full-cake availability claims. The CTA opens the real Mayfair Cake Slices catalogue search.

## Database behaviour

No schema change, new database table, or manual database restore is required. The current project already stores ad campaigns as JSON in the existing `system_settings` table. On the first request to the left screen (or its studio), the update creates/updates these settings once:

- `advert_zone_left_campaigns`
- `advert_zone_left_published_campaign`
- `advert_zone_left_link_mode`
- `advert_zone_left_cake_seed_v1` (one-time seed marker)

The published pointer is set to the cake campaign, and the left screen is set to independent mode. Existing saved left-screen campaigns are retained in the campaign list. The `main` and `right` campaign settings are not changed. The new campaign is stored inside the database, while its small WebP hero asset is served from GitHub's static files.

## Files to upload to the existing GitHub repository

Extract this ZIP into the **repository root**, preserving the folder paths, and allow the listed files to overwrite their matching files:

1. `routes/advertising.py`
2. `static/js/advert-player.js`
3. `static/js/advert-studio.js`
4. `static/css/advert-player.css`
5. `static/advertising/cake-hero-3d.webp` (new)
6. `templates/advertising/screen.html`
7. `templates/advertising/studio.html`
8. `templates/advertising/advertise_info.html`

No other project files need to be uploaded for this feature. No `models.py`, `bootstrap.py`, migration, database file, catalogue file, or `app.py` change is required.

## After deploying

1. Open the online shop homepage. The left advertisement panel will publish the cake campaign on its first load.
2. Open `/advertisement?zone=left` to view the campaign full-screen.
3. Open `/advertisement?view=advertise` to see the featured campaign preview and contact details.
4. Open `/advertcontrol?zone=left` to edit, schedule, export or republish it. The campaign is saved under the normal left-screen ad workspace.

The update does not require uploading the SQLite and JSON backups together. Keep the usual backup-before-restore practice; this patch only adds the cake campaign through the existing settings system.
