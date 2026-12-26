DENMART GITHUB IMAGE UPLOAD PACKAGE

This package contains 76 images screened as the best first-upload candidates.

UPLOAD LOCATION
Copy/merge the contents of this ZIP into the EXISTING Denmart repository root.
The images are already in the path used by the catalogue:
  static/catalogue/products/by-barcode/<barcode>.webp

IMPORTANT
- Filenames are barcode IDs, not product names. This is intentional: the catalogue uses barcode-based image lookup. Do not rename these files to human-readable names.
- Merge the static folder with the existing repository. Do not delete or replace other static assets.
- This package does not contain app.py, templates, database files, product prices, stock, or configuration changes.
- IMAGE_MAPPING.csv and IMAGE_MAPPING.json are reference manifests; keep them if useful, but the catalogue image path is the static folder above.
- The input included 150 files across five ZIPs, representing 120 unique barcodes. The first two ZIPs repeated the same 30 barcodes. Duplicate copies were collapsed.
- Only images marked READY_TO_UPLOAD are included in the live static path. Ambiguous images and rejected matches are in the separate audit ZIP.
- Every source currently carries an unknown/restricted-use warning in the source manifest. Confirm that you have permission to use third-party product photos commercially; the package does not grant image rights.
- Preview screening checks product appearance, not a guarantee of exact SKU, packaging, or licensing. A final human check is still recommended.

COUNTS
Ready for first upload: 76
Manual review (not in live static path): 23
Do not upload (not in live static path): 21
Unique barcode products: 120
Valid WebP files checked: 150/150
