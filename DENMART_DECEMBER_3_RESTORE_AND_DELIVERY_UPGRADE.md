# Denmart — 3 December 2026 restoration and fulfilment update

This is an update-only source patch for the existing Denmart GitHub repository.

## Catalogue integrity
- The existing Kenyan retail estimate service remains the source for missing selling prices.
- Positive owner-entered prices are never overwritten.
- Missing prices are restored from valid price history first, then estimated using product name, brand, pack size and category.
- Every generated price is recorded in `price_history` with its method and a note that it is a starter retail estimate, not a supplier invoice.
- Inactive/archived catalogue records with missing prices receive an internal estimate so the database has no zero-price store-product rows; they remain unavailable for sale.
- Scanner-only malformed records are archived, not published.
- Existing positive stock quantities are preserved exactly. Only active products with missing/zero stock (or stock below reservations) receive a traceable launch baseline.
- All identifiable active products are enabled for online and POS sale after they have a positive price and usable stock quantity.

Important: generated prices are starter retail estimates and need owner review against actual supplier cost and shelf labels. A stock baseline is not a physical stocktake; verify actual shelf quantities before fulfilling orders.

## Image-reference audit
- The supplied database has 219 gallery rows across 165 products. In this snapshot, every gallery row is marked `RESTORE_PRESERVED`, and no product's current primary gallery image differs from its direct image field.
- Therefore, no old image URL was deleted from the backup: there was no verified replacement pair to justify deleting a stored image. Removing those links blindly could remove the only remaining photo.
- Existing code suppresses remote image URLs reused across multiple product identities, preventing a shared wrong-pack image from being shown as if it were a verified match. When an administrator saves a replacement photo, the existing image editor replaces the old image references for that product.

## Both marts
- The repaired backup includes Toll Branch and Ebenezer Centre, Kimbo.
- Toll's existing positive stock quantities are preserved; only active items with missing/zero stock are raised to the requested baseline.
- Ebenezer Centre receives the same active catalogue, positive prices, and a separately ledgered 50-unit starting quantity for each active item. This is an owner-requested catalogue baseline, not a physical count; confirm actual Kimbo shelf quantities before fulfilling orders.

## Storefront
- Adds a compact mobile department drawer directly below the logo/header; desktop layout is retained.
- Balances the twin ad panels and keeps them wide rather than square on phones. The left panel now has a clear supermarket promotion and shop link.
- Protects product links against touch-scroll gestures being mistaken for taps.
- Reduces infinite-scroll batch size and automatic prefetch distance, and prevents recursive empty-page fetch loops.
- A deliberate page refresh returns to the top instead of restoring an accidental mid-catalogue position.

## Delivery desk
- Adds `/control/deliveries` for authorised owner/staff users.
- Paid online orders appear in one queue. One colleague can claim an order; the claim is recorded and other open delivery desks show who took it.
- The assigned colleague can open the customer's GPS pin in Google Maps and mark the delivery complete.
- Customers can share a GPS pin during checkout using the existing location-permission button. If they decline, the written delivery location remains available.
- The existing Control alert engine now watches newly approved online orders from every authorised Control page, not just the Deliveries desk. It can play an audible alert and browser notification after the user enables alerts.

The owner is always authorised. Other staff need the `deliveries.manage` permission, which is added to the permissions catalogue and can be granted from the existing staff/access controls.

## Backup restore
- The Backups page now accepts JSON, SQLite, or both matching files in one submission.
- If both are selected, Denmart validates SQLite integrity, table counts, product identities, product prices and stock quantities before restoring SQLite once.
- Individual JSON-only and SQLite-only restores remain supported.
- The current owner remains signed in when the restored backup contains the same owner account. If it does not, sign in using the restored account credentials.

## Main workspace entry points
- Merchants: `/merchant`
- Control: `/control`
- Deliveries: `/control/deliveries`
- Advert control: `/advertcontrol`
- Developer admin: `/qaz`

Developer admin credentials are not stored in the source ZIP or SQLite backup. They are supplied through the Render environment variables `DEV_NAME` and `DEV_PASS`; reset them in Render if unavailable.

## Upload
1. Back up the live Render database first.
2. Extract this update-only ZIP into the root of the existing GitHub repository, preserving the relative paths in `GITHUB_UPLOAD_LIST.txt`.
3. Commit and push. Do not delete the existing repository or replace unrelated files.
4. Deploy on Render.
5. After deployment, use Control → Backups to upload the repaired JSON and SQLite pair if you want to restore the supplied data. Do not commit database backups or secrets to GitHub.
6. Enable sound alerts on the Deliveries page from each authorised device/browser.

## Validation performed in this workspace
- Python compile checks passed for all modified Python modules.
- JavaScript syntax checks passed for `app.js` and `shop-infinite.js`.
- Jinja parsing checks passed for the modified storefront, cart, backup and delivery templates.
- The repaired SQLite backup was checked for SQLite integrity, positive prices on all store-product rows, and active catalogue availability.
- Full Flask/browser/live Render integration tests were not possible in this workspace because the Flask runtime dependencies and production environment are not connected. Complete the post-deploy smoke tests before accepting live orders.
