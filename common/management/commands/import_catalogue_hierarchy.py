from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from common.catalogue_transfer import import_catalogue


class Command(BaseCommand):
    help = 'Import a catalogue hierarchy archive into a local SQLite database; never imports users, listings, or transactions.'

    def add_arguments(self, parser):
        parser.add_argument('archive', help='Path to the ZIP archive created by export_catalogue_hierarchy.')

    def handle(self, *args, **options):
        environment = str(getattr(settings, 'ENVIRONMENT_NAME', '')).strip().lower()
        settings_module = str(getattr(settings, 'SETTINGS_MODULE', '')).lower()
        engine = settings.DATABASES.get('default', {}).get('ENGINE', '')
        if 'prod' in environment or 'production' in settings_module or engine != 'django.db.backends.sqlite3':
            raise CommandError(
                'Catalogue import is local-only. Use local settings with SQLite; production and remote databases are refused.'
            )

        created_categories, created_products, total_categories, total_products = import_catalogue(options['archive'])
        self.stdout.write(self.style.SUCCESS(
            f'Imported {total_categories} categories ({created_categories} new) and '
            f'{total_products} products ({created_products} new).'
        ))
        self.stdout.write('Existing catalogue rows were updated by hierarchy path and product name. No rows were deleted.')
