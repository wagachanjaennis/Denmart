DENMART HOMEPAGE CATEGORY MENU — GITHUB UPDATE ONLY
Date: 4 December 2026

This is a small update for the existing Denmart GitHub repository.
It contains only the three application files changed for the homepage category menu:

1. templates/shop/home.html
   Replaces the mobile-only category drawer and homepage category grid with one
   category menu bar directly beneath the site header. Includes All products and
   every category supplied by the application.

2. static/css/app.css
   Styles the horizontal category bar, with larger readable labels, touch scrolling
   on phones, and horizontal scrolling on desktop.

3. templates/base.html
   Updates the app.css cache version so browsers fetch the new menu styling.

UPLOAD:
- Extract this ZIP.
- Copy the folders/files into the ROOT of your existing GitHub repository.
- Keep the folder paths exactly as shown.
- Allow the files to replace the matching existing files.
- Commit and push to deploy through Render.

Do NOT upload this ZIP as a single file.
Do NOT delete or replace your repository.
No database files or database restoration are included or required.
No credentials or environment-variable changes are required.
