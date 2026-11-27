# Denmart pre-launch review — 27 November 2026

## What changed

### Merchant transaction history
- Added **Control 2 → Sales history** for authenticated business managers. It searches across the business's stores and includes till sales and online orders.
- Added a paginated API with search by buyer/contact, item name, receipt/reference and payment transaction code, plus 7-day, 30-day and all-date filters and status filters.
- Each record shows the recorded buyer/contact (where available), products, quantities, unit prices, line totals, transaction total, store, channel/payment method, payment status, till operator, payment reference/payer details, transaction time and payment/completion time where available.
- Added a printable receipt for completed POS till sales. Pending or unapproved till sales cannot generate a completed receipt.
- Kept the cashier history store-scoped; the Control 2 manager view is business-scoped. POS payer matching is additionally constrained to the same business and store.
- Added optional buyer name/phone fields to the till. They are optional so anonymous walk-in sales remain possible. Offline cash-sale records retain these fields when synced.

**Historical-data limitation:** old anonymous till sales cannot be retroactively associated with a customer if the name/phone was never recorded. For those records, history correctly displays that customer contact was not recorded. Where an M-PESA/bank payer was captured, the payer information can be shown separately from the buyer details.

### Installed PWA scrolling and cache updates
- Updated standalone-mode layout so the document is the vertical scroll container rather than the old fixed-height/overflow-hidden till shell. The merchant till's views, main panel and sale layout no longer clip their content in installed mode.
- Applied standalone overflow fixes to Control 2 on small screens.
- Versioned the public-shop, merchant-till and Control 2 service workers and their static assets.
- Changed service-worker activation to migrate previously cached static files, pages and images (and public-shop advert caches) into the new cache generation before deleting old cache buckets. This is intended to preserve offline product photos and previously cached pages during upgrade.

### Existing business safeguards retained
- Cashier cash sales continue to require manager approval. They remain pending and reserve stock; they are not shown as completed and do not receive a completed-sale receipt before approval.
- Existing payment matching and payment-approval rules were not replaced by the history view.
- The buyer fields are added using an additive database migration. Existing sale rows are not recreated or deleted.

## Validation performed

Passed in this review environment:
- Python bytecode compilation for the project.
- Node syntax checks for front-end JavaScript files.
- Node syntax checks for the embedded public-shop, merchant and Control 2 service-worker scripts.
- Jinja parsing for all 67 HTML templates.
- Existing `tests_search.py` script.
- Existing `tests_mpesa_matcher_rules.py` script.
- Targeted SQLite checks of the history query's business/store scoping and the additive buyer-column migration were also run during this review.

**Not verified in this environment:** the Flask application could not be started because Flask and its Flask extensions are not installed in the container. Therefore this review did not run a full `create_app`/HTTP/database integration test, did not connect to the live Render database, and did not submit a real M-PESA or bank payment. No physical Android, iPhone or desktop PWA was available for installed-mode scrolling tests. The pytest default discovery pattern also does not discover the repository's `tests_*.py` scripts; the two scripts above were run directly.

## Deployment notes

1. Deploy this project using the existing Render configuration. The configured `init_db.py` startup step calls `bootstrap_database()`, which adds the optional `sales.customer_name` and `sales.customer_phone` columns if they are missing. **Do not reset, drop or replace the production database.**
2. After deployment, open the existing installed app while online, allow it to refresh, then close and reopen it. The workers use `skipWaiting()` and migrate saved caches; reinstalling the PWA should not be necessary.
3. Do not clear the browser/app storage or uninstall an till device that may have unsynced offline sales. Confirm its offline queue has synced and pending approvals are visible in Control 2 first.

## Required staging acceptance checks before public launch

- On Android Chrome, install the shopper PWA and merchant till PWA separately. Open long pages and scroll vertically on the home/catalogue, product, basket, till sale, catalogue search, history and manager pages. Confirm scrolling works with touch gestures and that buttons/inputs remain usable. Repeat on iPhone Add to Home Screen if iOS is in scope, and on a desktop installed app if used.
- Submit a cash sale with a test buyer name/phone, confirm it appears in Control 2 as pending, approve it, then verify the completed history entry and printable receipt. Also test an anonymous walk-in and a rejected/pending example.
- Submit an online test order and confirm its product snapshots, amounts, buyer details, payer details, payment state and fulfillment state appear correctly.
- Test a real gateway M-PESA transaction and a bank-transfer match only with the configured production/staging gateway credentials; verify matched, unmatched and manual-review cases.
- With two stores in one business, verify the manager sees both stores and a cashier sees only their assigned store. Also verify one business cannot view another business's sales.
- Put a test till device offline, queue a cash sale, reconnect, sync, and confirm the sale appears once (not duplicated) and still awaits approval. Confirm existing offline catalogue/images remain available after the worker update.
- Verify backups and restore access for the production database before opening to customers.

## Release assessment

This archive is a **staging candidate**, not a claim that production launch has been fully certified. The code-level checks above passed, and the requested history/PWA changes are included. Go-live should follow only after the staging acceptance checks—especially real installed-device scrolling, multi-store access control, offline queue behaviour and real payment-gateway verification—pass on the actual deployment.
