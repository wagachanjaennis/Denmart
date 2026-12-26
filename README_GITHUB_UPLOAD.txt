DENMART PHOTO BATCH 001 — ALL 40 SOURCE IMAGES

This is the complete set of 40 image files from the ZIP supplied by the user. No source image was deleted.

CONTENTS
- 32 primary images have exact/strong product matches and are named by the price-list barcode under:
  static/catalogue/products/by-barcode/
- 7 images are retained under static/catalogue/photo-review/batch-001/ because the pictured product does not safely match a product/pack in PRICE UPDATE(1).txt. They are not auto-displayed, preventing wrong photos on product cards.
- 1 additional Dola 2L photo is retained as an alternate because the batch contains two photos for the same SKU.
- PHOTO_BATCH_001_MAPPING.csv lists all 40 original filenames, product interpretation, barcode mapping, file path, and reason/status.
- PHOTO_BATCH_001_MANIFEST.json is a machine-readable version of that mapping.
- services/product_images.py is a minimal, barcode-restricted resolver update. It permits a local image only when its filename exactly equals the product's own numeric barcode. It does not change any database data.

GITHUB INSTRUCTIONS
1. Extract this ZIP at the root of the existing Denmart repository, merging the folders.
2. Keep the paths exactly as packaged. Do not upload the review folder into the public by-barcode folder.
3. Commit the added image files and the updated services/product_images.py.
4. If Render Auto-Deploy is enabled, the commit will trigger a deploy; otherwise manually deploy the latest commit.
5. Once deployed, products whose live Product.barcode values match the barcode filenames can resolve their local images automatically. No price, stock, new-arrival, order, or sales records are edited.

IMPORTANT MATCHING NOTES
- The source images included in this batch were not all photographs of the first 40 priority products. Several represent other products/pack sizes, some are duplicates, and a few pictured items do not appear in the supplied price list. These are included rather than discarded, but are staged for review and are not falsely attached to another SKU.
- The catalogue's live product records must contain the matching barcode for an image to display. If a product record is absent, adding an image file alone does not create a product record.
- This update only enables barcode-specific static image lookup; it makes no product/pricing/stock/database changes.

COUNTS
- Source image files received: 40
- Primary barcode-mapped images: 32
- Review/staging images: 7
- Alternate images: 1
