# Denmart authentic product photography

The storefront must show a product photograph only when it is a real, product-matched photo from a retailer/product source, a barcode-matched saved image, or a direct owner upload. It must never show AI-generated product imagery, bottle/cylinder silhouettes, generic SVG pack art, or an unrelated product pack as a substitute.

When no verified photo exists, the card uses the restrained “Photo being added” state. This is preferable to showing a fabricated product picture. The old generic illustrated pack-shot files and their unused SVG generator have been removed from the source build. The image resolver accepts catalogue-folder assets only when the product's manifest entry explicitly marks that exact asset as a verified photo. Owner-uploaded image data and saved barcode-matched photos remain supported.

## Photo coverage and queue

All **1,298** active catalogue products are present in the photo-priority manifest. The build-time photo cache checks product-specific local/database images first, then unique curated source URLs and eligible barcode/product lookups. It rejects shared source URLs when they could return the wrong pack size or flavour. A queued product is not counted as photographed until an actual image has downloaded, passed image validation, and been stored against that product.

A full 1,298-item queue is not the same as 1,298 completed photos. The supplied catalogue currently has a small saved-photo subset; the rest remain honestly pending until a real image can be verified. The deployment build performs discovery outside customer page requests so it does not slow down the storefront.

Before commercial use, confirm the retailer/source license and attribution requirements. Preserve owner-uploaded images and their product mappings when rebuilding the cache.
