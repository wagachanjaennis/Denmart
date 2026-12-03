# Denmart — complete GitHub project package

This archive contains the complete Denmart application source tree, not only the changed files. The December 3 restoration, storefront, backup-restore and delivery updates are already integrated into the full source tree.

## Upload to the existing GitHub repository

1. Download and extract this ZIP on your Windows PC.
2. Open the extracted project folder. The project root is the folder containing `app.py`, `models.py`, `routes/`, `services/`, `static/` and `templates/`.
3. Copy the **contents** of that project root into the root of the existing GitHub repository, replacing files with the same paths. Keep all folders and relative paths. Do not upload the ZIP itself as one file and do not place the project inside an extra nested folder.
4. Commit and push the complete project to the branch already connected to Render.
5. Allow Render to finish deploying, then test the storefront and control pages before restoring operational data.

## Database backups are separate on purpose

The repaired JSON and SQLite backups are not included in this source archive and should not be committed to GitHub. They contain operational product, pricing, inventory and account data. Keep them private and use Control → Backups in the deployed application to restore the matching pair (or one file at a time) after deploying the source.

The repository `.gitignore` excludes local databases, runtime files, environment secrets and Python cache files. Do not commit `.env` files, passwords, API secrets or production database snapshots.

## Render configuration

Keep the existing Render service and database configuration. Do not create a new Render database just because the source ZIP is complete. Review Render environment variables in the dashboard; secret values are intentionally not included in this ZIP.

## Important operational checks

- Confirm Control login and owner access.
- Confirm product prices and quantities in both branches before accepting orders. Generated starter prices and launch stock baselines need owner verification against supplier costs and physical shelf counts.
- Test basket additions and the existing payment flow using a safe test order.
- Test approved-order alerts and delivery assignment on authorised devices; browsers may require a user gesture to enable sound notifications.
- Test map opening with a customer-provided location, and test delivery completion.
- Test the Backups page with copies of the JSON and SQLite backups before relying on it for production recovery.

This package is source code; deployment and live browser behaviour still need verification on the Render service.
