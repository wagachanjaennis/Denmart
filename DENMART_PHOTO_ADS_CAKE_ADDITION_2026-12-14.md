# Denmart photo advertisements + cake addition

This is a source-only GitHub update for the existing Denmart project.

## What changes

- The online shop's **left** advertising frame shows a dedicated, bright cake promotion: “Cakes for every occasion” / “Make every moment sweeter”. It is a product-category promotion, not a Denmart-owned bakery or Denmart-branded cake.
- The online shop's **right** frame continues to call the existing right-zone campaign/player. This patch does not edit, delete, republish, or replace its campaign settings.
- The public `/advertisement` page becomes a shareable direct-photo promotions board: the cake feature plus real Denmart product photographs (cooking oil, rice, drinks, chocolate and coffee). Existing saved main-campaign product photos are retained in the board when present.
- `/advertisement?legacy=1` and `/advertisement/screen?zone=main` retain the original canvas campaign player. The advertisement studio and editor are not redesigned.
- The promotion artwork uses bright orange, yellow, coral, cyan and pink. Copy is intentionally short. No product prices, stock levels or availability claims are displayed.

## Data safety

- The photo assets for the product promotions are the genuine product photographs extracted from the supplied 14 December SQLite backup's `product_images` records.
- This patch does not import or replace a database, alter `system_settings`, publish or delete campaigns, or modify product prices, stock quantities, reservations, availability flags, orders or payments.
- The supplied 14 December database contains only three `system_settings` rows and no saved ad-campaign JSON. Existing live campaign records are therefore left untouched by this update; the bundled real product photographs provide the product ads when a saved campaign is absent.
- The original project's bootstrap stock and saved-price recovery code is not changed by this patch.

## Upload

1. Extract the ZIP into the root of the existing GitHub repository, preserving the paths.
2. Commit and push the listed files only.
3. Do not upload or restore the SQLite or JSON backup as part of this advertising update.
4. After deployment, open the homepage and `/advertisement` once while online so the PWA can cache the updated ad assets.
