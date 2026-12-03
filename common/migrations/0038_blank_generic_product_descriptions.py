from html import unescape

from django.db import migrations
from django.utils.html import strip_tags


def blank_generated_descriptions(apps, schema_editor):
    Product = apps.get_model('common', 'Product')
    database = schema_editor.connection.alias
    batch = []

    for product in Product.objects.using(database).only('id', 'name', 'description').iterator():
        description = ' '.join(unescape(strip_tags(product.description or '')).split())
        expected = f'{product.name}. Ready to hire.'
        if description.casefold() == expected.casefold():
            product.description = ''
            batch.append(product)
        if len(batch) >= 500:
            Product.objects.using(database).bulk_update(batch, ['description'], batch_size=500)
            batch.clear()

    if batch:
        Product.objects.using(database).bulk_update(batch, ['description'], batch_size=500)


class Migration(migrations.Migration):

    dependencies = [
        ('common', '0037_catalogimagecandidate_is_dismissed'),
    ]

    operations = [
        migrations.RunPython(blank_generated_descriptions, migrations.RunPython.noop),
    ]
