from pathlib import Path

from django.core.management.base import BaseCommand

from common.catalogue_transfer import export_catalogue


class Command(BaseCommand):
    help = 'Export the catalogue hierarchy and its current images; excludes users, listings, and transactions.'

    def add_arguments(self, parser):
        parser.add_argument('--output', required=True, help='Path for the catalogue ZIP archive.')

    def handle(self, *args, **options):
        categories, products = export_catalogue(Path(options['output']))
        self.stdout.write(self.style.SUCCESS(
            f'Exported {categories} categories and {products} products to {options["output"]}.'
        ))
        self.stdout.write('Archive contains catalogue data and images only; no users, listings, or transactions.')
