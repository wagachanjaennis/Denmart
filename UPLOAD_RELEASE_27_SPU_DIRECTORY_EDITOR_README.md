# Kenya Schools — Release 27: SPU Limuru photographs and Directory Editor

This is a targeted continuation of the existing Kenya Schools project. It does not replace the public website design or remove existing services.

## What changed

- Adds the two photographs supplied by the site administrator for St. Paul's University Limuru Main Campus as bundled project assets:
  - `static/images/institutions/spu-limuru-main-gate.png` — the labelled St. Paul's University gate, used as the profile cover when the existing cover is blank or is the previously incorrect Church House campus image.
  - `static/images/institutions/spu-limuru-campus-building.webp` — added to the campus photo gallery.
- Restores SPU's image-bearing profile card in the existing continuous institution showcase. It remains after Mang'u, Alliance, Kenyatta University and University of Nairobi, and before Utalii and the other featured campuses.
- Adds an administrator Directory Editor at `/admin/directory`, linked from the existing admin navigation under Business First.
- Supports searching and filtering school, college/TVET and university records; adding records; setting campus/branch names; linking a campus to a parent institution; editing education levels/programmes, location, intake, contact details and descriptions; and uploading/replacing/removing cover, logo and gallery images.
- Adds parent/campus relationships to institution profiles so visitors can navigate between a main institution and its listed campuses.

## How to use the Directory Editor

1. Sign in to the existing administrator account.
2. Open **Business First → Directory editor** in the existing admin navigation, or visit `/admin/directory`.
3. Search or filter by institution name, campus, town, county, institution type or status.
4. Expand an existing record to edit it, or use **Add institution / campus** to create a record.
5. For a campus, select its parent institution and enter the campus/branch name. The parent profile then links to the campus profile.
6. Use the education levels/programmes field to describe the actual levels offered by schools or courses/programmes offered by colleges and universities.
7. Upload only clear photographs of the correct institution/campus. JPG, PNG and WebP are supported, up to 8 MB per image.

New administrator-created records are published as **unverified** directory records. Verify names, location, education levels/programmes and photographs before marking the institution recognised or confirmed.

## Database and deployment safety

- `schools.sqlite` and database backups are not included in this update package.
- The app adds `campus_name` and `parent_institution_id` columns through its existing additive startup migration. Existing school data and public profile URLs are retained.
- Do not replace the deployed SQLite database or Render persistent disk when deploying these files.
- Apply the changed-files archive over the existing repository, preserving the folder structure.

## Checks performed

- Python bytecode compilation passed.
- All 56 Jinja HTML templates parsed successfully.
- SQLite tests passed for the editor's create/update SQL, parent-campus relationship, directory search and SPU image path/gallery persistence.
- Full Flask runtime and live Render/database behaviour were not exercised in this build environment.
