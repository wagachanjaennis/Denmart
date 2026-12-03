DENMART — GITHUB RESTORE FIX ONLY
Date: 4 December 2026

Incremental source-code update for the existing Denmart GitHub repository.
This is NOT a full project archive and contains NO database files.

UPLOAD
1. Extract this ZIP.
2. From the extracted folder, upload/replace these two files at the same paths in the ROOT of your existing GitHub repository:
   services/backup_restore.py
   templates/admin/backups.html
3. Commit and push. Let Render deploy.
4. Retry the restore using the SAME SQLite backup (and JSON backup too, if restoring both).

WHAT THE FILES FIX
- services/backup_restore.py: accepts unsupported legacy tables only when they contain zero rows. Populated unknown tables are still rejected to prevent data loss.
- templates/admin/backups.html: removes the JavaScript confirm() call that collided with the form field named "confirm". The required confirmation checkbox remains.

No database edit, rebuild, or new backup is required for the empty legacy contact_messages table. Do not upload this ZIP itself; extract it and preserve the folder paths.
