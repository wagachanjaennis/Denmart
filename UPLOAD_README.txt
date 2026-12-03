DENMART — 3 DECEMBER 2026 MOBILE STOREFRONT + CUSTOMER MESSAGES PATCH
======================================================================

THIS IS A PATCH ONLY. It contains only the files to merge into the existing
Denmart GitHub repository. It is based on the evolved 2 December Denmart source
and the evolved catalogue/search/speed patch — not the older Denmart 5 build.

WHAT THIS UPDATE CHANGES
------------------------
PHONE EXPERIENCE
- Adds a compact Browse categories & more button immediately below the brand
  header. It opens a left-side panel containing all supermarket departments,
  the full catalogue, other Denmart services, branches, advertising, messages
  and the basket.
- Applies the same phone menu to the homepage and /shop catalogue page.
- Removes the department grid / aisle strip from the middle of the phone page;
  desktop category navigation remains available and is not replaced.
- Keeps the welcome/ad panels, search, More from Denmart and product catalogue
  in the main page flow, while giving the mobile ad and search areas more width
  and breathing room.
- Refines product card spacing and tap targets on phones.

PRICE DISPLAY
- Removes the repeated prominent “Price being verified” label from public
  product cards and live-search product grids.
- Replaces it with a small, muted “Ask for price” hint and a working View link.
- Unpriced products remain blocked from basket/checkout. A product detail page
  offers “Ask Denmart about this item” and links to the new message form.
- Priced but out-of-stock products continue to show an unavailable state.

SUBTLE EDGE LIGHT
- Adds a very thin, low-opacity light sweep along the screen edge at an
  infrequent interval. Its interval and phase vary by browser/device, and it
  is disabled when reduced motion is requested.

MESSAGE DENMART
- Adds a public form for general inquiries, complaints, concerns, product
  questions, order questions, payment issues and delivery inquiries.
- No shopper account is required. Messages are saved with the selected branch,
  contact details, timestamp and message category.
- Adds an owner-only inbox at /control/messages with New, In progress and
  Resolved states and quick phone/WhatsApp/email follow-up links.
- Adds a Customer messages shortcut to the admin dashboard and navigation.
- The database addition is additive: db.create_all() creates the new
  contact_messages table without dropping existing business data.

PRESERVED
---------
The patch retains the evolved search/pagination path, product catalogue,
advertising screens, branch pages, basket, checkout, M-PESA/PAY safeguards,
POS, merchant workflows, image data and current owner settings. It does not
rewrite product prices or stock quantities.

FILES TO UPLOAD TO THE ROOT OF THE EXISTING GITHUB REPOSITORY
-------------------------------------------------------------
app.py
bootstrap.py
models.py
routes/admin.py
routes/api.py
routes/shop.py
static/css/app.css
static/js/app.js
static/js/shop-infinite.js
templates/admin/_nav.html
templates/admin/customer_messages.html                 [NEW FILE]
templates/admin/dashboard.html
templates/admin/settings.html
templates/admin/storefront_order.html
templates/base.html
templates/shop/_card.html
templates/shop/home.html
templates/shop/product.html
templates/shop/shop.html

Keep the folder paths exactly as shown. Extract this ZIP directly into the
existing GitHub repository root and let the folders merge. Replace matching
files and add the one new template. Do not upload the enclosing ZIP folder as
a nested directory. Do not delete any existing files.

DEPLOYMENT
----------
1. Before deploying, make a fresh backup from the live Denmart Control Centre.
2. Upload/merge only the 19 application files listed above. The README is
   optional and is not an application file.
3. Commit and push to the same branch already connected to the existing Render
   service. Keep existing environment variables, persistent disk, payment
   settings and Render configuration unchanged.
4. Let Render deploy. The additive contact_messages table is created by the
   existing db.create_all() startup path.
5. On a phone, test the button below the logo, open/close the side panel, visit
   a department, go to /shop and confirm the same menu is available there.
6. Check that the two ad panels and More from Denmart remain in the page flow,
   and departments no longer occupy the middle of the phone homepage.
7. Inspect priced, unpriced and out-of-stock items. Confirm unpriced items show
   the understated Ask for price hint and View action, and cannot enter the
   basket until a real positive price is configured.
8. Submit a test message. In the owner Control Centre, open Customer messages
   or /control/messages, verify the submission, then mark it In progress and
   Resolved. Delete/close any test message after verification if desired.
9. Re-test search, Load more, basket, checkout, branch selection, M-PESA/PAY,
   POS and merchant history using controlled test records/transactions.

DATABASE BACKUPS INCLUDED SEPARATELY
------------------------------------
The paired SQLite and JSON files supplied with this patch retain the records
from the clean backup files available in this conversation. Their internal
snapshot/export timestamp is 1 December 2026 11:15 UTC. I added an empty
contact_messages table to the SQLite copy and an empty contact_messages table
entry to the JSON copy; all pre-existing records are unchanged.

These are recovery/offline backups, not a live Render database download as of
3 December. Do not upload them to GitHub and do not overwrite the live Render
persistent database with them during deployment. A fresh live backup should be
taken immediately before any restore, because live orders, payments, stock,
and sales may have changed since the snapshot.

VALIDATION PERFORMED
--------------------
- Python source compilation: passed.
- JavaScript syntax checks for app.js and shop-infinite.js: passed.
- Jinja template parsing: passed.
- Existing search test script: passed (no failures reported).
- Existing M-PESA matcher rules: passed.
- SQLite integrity_check: passed.

A Flask runtime test and real phone/browser test were not available in this
editing environment. Confirm the listed routes and form on the Render deploy.
