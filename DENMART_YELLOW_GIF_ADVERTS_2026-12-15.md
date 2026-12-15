# Denmart yellow GIF advert deployment patch — 15 December 2026

This patch accompanies `Denmart-yellow-gif-advert-restoration-pack-2026-12-15.zip`.

## Included

- Three animated, ready-to-display advert GIFs under `static/advertising/gifs/`.
- Cache version bump to `denmart-public-v36-yellow-advert-gifs` and precache entries for the three GIFs.
- Campaign sanitizer now preserves `design.preserve_uploaded_artwork`.
- The left-screen Eglah's Cakes fallback no longer overwrites a campaign that explicitly marks its own artwork as preserved. Older cake campaigns without the marker continue using the previous fallback.

## Database restoration

The restore pack embeds each GIF as a `data:image/gif;base64` image in the published campaign stored in both the SQLite and JSON backups. Main uses `advert_campaigns` / `advert_published_campaign`; left and right use their zone-specific published settings. Each is enabled, unscheduled and set to priority 100.

## Deployment

Apply this patch over the matching `Denmart-main` source tree (or upload the full updated source ZIP). Restore either the prepared SQLite backup or the prepared JSON backup; do not import both sequentially. Keep the original backups in the restore pack untouched for rollback.

## Verification scope

Python syntax compilation, SQLite integrity, GIF frame counts and embedded campaign payload consistency were checked. A live Render deployment/browser playback test was not available in the build environment.
