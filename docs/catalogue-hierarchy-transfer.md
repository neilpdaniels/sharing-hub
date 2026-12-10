# Moving the catalogue hierarchy to a local database

The export/import commands copy the production category tree and reusable catalogue products into a local SQLite database. The archive includes category and product settings, attribute definitions and values, tags, and the current category/product images. It deliberately excludes users, orders/listings, transactions, and image-generation audit records.

## Export from production

Run on the production Django environment with production settings and a writable output path:

```bash
uv run python manage.py export_catalogue_hierarchy --settings=rentalution.settings.production --output=/tmp/rentalution-catalogue.zip
```

Copy `/tmp/rentalution-catalogue.zip` to the development laptop using the normal secure file transfer for that environment.

## Import to local SQLite

From the repository root on the laptop:

```bash
uv run python manage.py migrate --settings=rentalution.settings.local
uv run python manage.py import_catalogue_hierarchy /path/to/rentalution-catalogue.zip --settings=rentalution.settings.local
```

The importer refuses production settings and non-SQLite databases. It matches categories by their full title path and products by name within their primary category, updates matching rows, and creates missing rows. It does not delete local rows, so local screenshot demo data is preserved. If the local database contains duplicate matching category paths or product identities, import stops and reports the ambiguous item rather than choosing one.

Re-running import is safe for the same archive. Category and product image files are copied into the local media storage with new local filenames.
