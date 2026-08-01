# Backup and Restore

Lute backups contain separate pieces that belong to one snapshot:

- `lute_backup_<timestamp>.db.gz` is the compressed SQLite database.
- `userimages_backup/` contains term images.
- `bookimages_backup/` contains imported EPUB illustrations.

To restore, stop Lute, decompress the selected database backup over the configured
database file, copy the contents of `userimages_backup/` to the configured
`userimages` directory, and copy the contents of `bookimages_backup/` to the
configured `bookimages` directory. Restore the database and `bookimages_backup`
from the same backup snapshot; image ownership and filenames are recorded in the
database. Restart Lute only after every part has been restored.

Older backups without `bookimages_backup/` can still restore books and text, but
cannot recover EPUB illustrations imported after inline-image support was added.
