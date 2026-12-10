"""Portable, user/order-free transfer of the Rentalution catalogue hierarchy."""

import json
import zipfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.management.base import CommandError
from django.db import transaction

from common.models import Category, CategoryAttribute, CategoryTag, Product


FORMAT_VERSION = 1


def _category_path(category, cache):
    if category.pk not in cache:
        if category.parent_category_id:
            cache[category.pk] = _category_path(category.parent_category, cache) + [category.title]
        else:
            cache[category.pk] = [category.title]
    return cache[category.pk]


def _image_member(image, archive, prefix):
    if not image:
        return None
    try:
        with image.open('rb') as handle:
            contents = handle.read()
    except Exception as exc:
        raise CommandError(f'Could not read catalogue image {image.name}: {exc}') from exc
    member = f'images/{prefix}/{Path(image.name).name}'
    archive.writestr(member, contents)
    return member


def export_catalogue(output_path):
    """Write categories, products, taxonomy settings, tags, and their current images."""
    path_cache = {}
    categories = list(Category.objects.prefetch_related('tags', 'category_attributes').order_by('id'))
    category_by_id = {category.pk: category for category in categories}

    payload = {'format_version': FORMAT_VERSION, 'categories': [], 'products': []}
    output_path = Path(output_path)
    if not output_path.parent.exists():
        raise CommandError(f'Output directory does not exist: {output_path.parent}')

    try:
        with zipfile.ZipFile(output_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for category in categories:
                item = {
                    'path': _category_path(category, path_cache),
                    'description': category.description,
                    'virtual_depth': category.virtual_depth,
                    'tags': sorted(tag.name for tag in category.tags.all()),
                    'image_review_status': category.image_review_status,
                    'image_review_notes': category.image_review_notes,
                    'image_reviewed_at': category.image_reviewed_at.isoformat() if category.image_reviewed_at else None,
                    'attributes': [],
                    'image': _image_member(category.image, archive, f'category-{category.pk}'),
                }
                for field in range(1, 6):
                    suffix = ('one', 'two', 'three', 'four', 'five')[field - 1]
                    item[f'attribute_{suffix}_name'] = getattr(category, f'attribute_{suffix}_name')
                    item[f'attribute_{suffix}_sortable'] = getattr(category, f'attribute_{suffix}_sortable')
                    item[f'attribute_{suffix}_filterable'] = getattr(category, f'attribute_{suffix}_filterable')
                    item[f'attribute_{suffix}_default_filtered_value'] = getattr(
                        category, f'attribute_{suffix}_default_filtered_value'
                    )
                item['default_sorted_attribute'] = category.default_sorted_attribute
                item['default_sorted_direction_ascending'] = category.default_sorted_direction_ascending
                item['risk_rating'] = category.risk_rating
                for attribute in category.category_attributes.all():
                    item['attributes'].append({
                        'order': attribute.order,
                        'name': attribute.name,
                        'value_source': attribute.value_source,
                        'sortable': attribute.sortable,
                        'filterable': attribute.filterable,
                        'default_filtered_value': attribute.default_filtered_value,
                        'allowed_values_text': attribute.allowed_values_text,
                    })
                payload['categories'].append(item)

            products = Product.objects.select_related('category_id').prefetch_related('categories', 'tags').order_by('id')
            for product in products:
                primary_category = category_by_id.get(product.category_id_id)
                if primary_category is None:
                    raise CommandError(f'Product {product.pk} has a primary category outside the exported hierarchy.')
                payload['products'].append({
                    'name': product.name,
                    'short_name': product.short_name,
                    'description': product.description,
                    'primary_category': _category_path(primary_category, path_cache),
                    'extra_categories': [
                        _category_path(category, path_cache)
                        for category in product.categories.all()
                    ],
                    'tags': sorted(tag.name for tag in product.tags.all()),
                    'attribute_values': [
                        getattr(product, f'attribute_{suffix}_value')
                        for suffix in ('one', 'two', 'three', 'four', 'five')
                    ],
                    'risk_rating': product.risk_rating,
                    'image_review_status': product.image_review_status,
                    'image_review_notes': product.image_review_notes,
                    'image_reviewed_at': product.image_reviewed_at.isoformat() if product.image_reviewed_at else None,
                    'image': _image_member(product.image, archive, f'product-{product.pk}'),
                })

            archive.writestr('catalogue.json', json.dumps(payload, indent=2, ensure_ascii=False) + '\n')
    except OSError as exc:
        raise CommandError(f'Could not write export archive {output_path}: {exc}') from exc

    return len(payload['categories']), len(payload['products'])


def _find_category(path, parent, create=False):
    matches = Category.objects.filter(title=path[-1], parent_category=parent).order_by('pk')
    count = matches.count()
    if count > 1:
        raise CommandError(f'Category path is ambiguous: "{" > ".join(path)}"')
    if count == 1:
        return matches.first(), False
    if not create:
        raise CommandError(f'Parent category was not imported: "{" > ".join(path)}"')
    return Category(title=path[-1], parent_category=parent), True


def _target_category(path, mapping, create=False):
    key = tuple(path)
    if key in mapping:
        return mapping[key], False
    parent = _target_category(path[:-1], mapping, create=create)[0] if len(path) > 1 else None
    category, created = _find_category(path, parent, create=create)
    mapping[key] = category
    return category, created


def _restore_image(field, member, archive):
    if member is None:
        field = ''
    else:
        try:
            contents = archive.read(member)
        except KeyError as exc:
            raise CommandError(f'Image file is missing from archive: {member}') from exc
        if field:
            try:
                with field.open('rb') as current:
                    if current.read() == contents:
                        return field
            except (OSError, ValueError):
                pass
        field.save(Path(member).name, ContentFile(contents), save=False)
    return field


def import_catalogue(archive_path):
    """Upsert catalogue rows by hierarchy path and product name; never deletes rows."""
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise CommandError(f'Import archive does not exist: {archive_path}')
    try:
        archive = zipfile.ZipFile(archive_path, 'r')
    except (OSError, zipfile.BadZipFile) as exc:
        raise CommandError(f'Could not open import archive {archive_path}: {exc}') from exc

    with archive:
        try:
            payload = json.loads(archive.read('catalogue.json'))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CommandError('Archive must contain a valid catalogue.json.') from exc
        if payload.get('format_version') != FORMAT_VERSION:
            raise CommandError(f'Unsupported catalogue archive version: {payload.get("format_version")!r}')

        category_map = {}
        category_created = 0
        product_created = 0

        with transaction.atomic():
            for item in sorted(payload['categories'], key=lambda row: (len(row['path']), row['path'])):
                category, created = _target_category(item['path'], category_map, create=True)
                category.description = item.get('description')
                category.virtual_depth = item.get('virtual_depth', False)
                category.image_review_status = item.get('image_review_status', 'pending')
                category.image_review_notes = item.get('image_review_notes', '')
                category.image_reviewed_at = item.get('image_reviewed_at')
                category.default_sorted_attribute = item.get('default_sorted_attribute', 1)
                category.default_sorted_direction_ascending = item.get('default_sorted_direction_ascending', True)
                category.risk_rating = item.get('risk_rating', 0)
                for suffix in ('one', 'two', 'three', 'four', 'five'):
                    for ending in ('name', 'sortable', 'filterable', 'default_filtered_value'):
                        field = f'attribute_{suffix}_{ending}'
                        if field in item:
                            setattr(category, field, item[field])
                category.image = _restore_image(category.image, item.get('image'), archive)
                category.save()
                category.tags.set([
                    CategoryTag.objects.get_or_create(name=name)[0]
                    for name in item.get('tags', [])
                ])
                category.category_attributes.all().delete()
                CategoryAttribute.objects.bulk_create([
                    CategoryAttribute(category=category, **attribute)
                    for attribute in item.get('attributes', [])
                ])
                category_map[tuple(item['path'])] = category
                category_created += int(created)

            for item in payload['products']:
                primary, _ = _target_category(item['primary_category'], category_map)
                matches = Product.objects.filter(category_id=primary, name=item['name']).order_by('pk')
                if matches.count() > 1:
                    raise CommandError(
                        f'Product identity is ambiguous: "{item["name"]}" in "{" > ".join(item["primary_category"])}".'
                    )
                product = matches.first()
                created = product is None
                if created:
                    product = Product(category_id=primary, name=item['name'])
                product.short_name = item.get('short_name')
                product.description = item.get('description')
                product.risk_rating = item.get('risk_rating')
                product.image_review_status = item.get('image_review_status', 'pending')
                product.image_review_notes = item.get('image_review_notes', '')
                product.image_reviewed_at = item.get('image_reviewed_at')
                for suffix, value in zip(('one', 'two', 'three', 'four', 'five'), item.get('attribute_values', [])):
                    setattr(product, f'attribute_{suffix}_value', value)
                product.image = _restore_image(product.image, item.get('image'), archive)
                product.save()
                product.categories.set([
                    _target_category(category_path, category_map)[0]
                    for category_path in item.get('extra_categories', [])
                ])
                product.tags.set([
                    CategoryTag.objects.get_or_create(name=name)[0]
                    for name in item.get('tags', [])
                ])
                product_created += int(created)

    return category_created, product_created, len(payload['categories']), len(payload['products'])
