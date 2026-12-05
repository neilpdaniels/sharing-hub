from datetime import date, timedelta
from decimal import Decimal
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_save
from django.utils import timezone

from account.models import Profile
from common.models import Category, Order, OrderImage, Product
from transaction.models import Transaction, TransactionImage, TransactionMessageImage
from account.signals import notify_new_user_registration
from common.signals import notify_new_order
from transaction.signals import notify_new_transaction


MARKER = 'MOBILE_DEMO:'
CATEGORY_TITLE = 'Mobile Screenshot Demo (not in main catalogue)'
DEMO_PASSWORD = 'DemoRentalution!2026'
ASSET_DIR = Path(settings.BASE_DIR) / 'demo_data' / 'mobile_screenshot_images'

USERS = {
    'mobile-demo-lender': {
        'email': 'mobile-demo-lender@example.test',
        'first_name': 'Sam',
        'last_name': 'Lender',
    },
    'mobile-demo-renter': {
        'email': 'mobile-demo-renter@example.test',
        'first_name': 'Alex',
        'last_name': 'Renter',
    },
}

ITEMS = [
    {
        'key': 'popcorn',
        'product': 'Mobile demo — used popcorn machine',
        'listing': 'Used countertop popcorn machine',
        'image': 'used-popcorn-machine.png',
        'description': 'A clean, used countertop popcorn machine for a film night or small party. Includes the kettle and serving tray.',
        'price': 8,
        'deposit': 30,
    },
    {
        'key': 'fancy-dress',
        'product': 'Mobile demo — adult pirate fancy dress',
        'listing': 'Adult pirate fancy-dress costume',
        'image': 'adult-pirate-fancy-dress.png',
        'description': 'Adult pirate fancy-dress outfit with coat, shirt, sash, hat and boots. Please check fit before booking.',
        'price': 7,
        'deposit': 20,
    },
    {
        'key': 'compactor',
        'product': 'Mobile demo — petrol plate wacker',
        'listing': 'Used petrol plate wacker (plate compactor)',
        'image': 'plate-compactor.png',
        'description': 'Demo listing for a compact petrol plate compactor, suitable for small paving and landscaping jobs.',
        'price': 25,
        'deposit': 100,
    },
    {
        'key': 'drill',
        'product': 'Mobile demo — cordless combi drill kit',
        'listing': 'Cordless combi drill kit',
        'image': 'cordless-combi-drill-kit.png',
        'description': 'Demo listing for a cordless combi drill with case, charger and two batteries.',
        'price': 10,
        'deposit': 40,
    },
    {
        'key': 'washer',
        'product': 'Mobile demo — electric pressure washer',
        'listing': 'Electric pressure washer with accessories',
        'image': 'electric-pressure-washer.png',
        'description': 'Demo listing for an electric pressure washer with hose, lance and patio-cleaning attachment.',
        'price': 14,
        'deposit': 50,
    },
]

TRANSACTIONS = [
    {
        'key': 'enquiry',
        'item_key': 'popcorn',
        'status': Transaction.RENTAL_ENQUIRY,
        'previous_status': Transaction.RENTAL_ENQUIRY,
        'start_delta': 4,
        'end_delta': 5,
        'message': 'Hi Sam, is the popcorn machine available for our film night?',
        'agreed': False,
    },
    {
        'key': 'agreed',
        'item_key': 'fancy-dress',
        'status': Transaction.RENTAL_AGREED,
        'previous_status': Transaction.RENTAL_ENQUIRY,
        'start_delta': 2,
        'end_delta': 3,
        'message': 'Demo booking for screenshot testing.',
        'agreed': True,
    },
    {
        'key': 'ongoing',
        'item_key': 'compactor',
        'status': Transaction.RENTAL_ONGOING,
        'previous_status': Transaction.RENTAL_DAY_AWAITING_VERIFICATION,
        'start_delta': -1,
        'end_delta': 0,
        'message': 'Demo rental for the return workflow. No payment was taken.',
        'agreed': True,
    },
    {
        'key': 'agreement-pending',
        'item_key': 'washer',
        'status': Transaction.RENTAL_AGREED,
        'previous_status': Transaction.RENTAL_ENQUIRY,
        'start_delta': 3,
        'end_delta': 4,
        'message': 'Demo agreement awaiting borrower confirmation.',
        'agreed': True,
        'borrower_agreed': False,
    },
]


@contextmanager
def suppress_demo_alerts():
    """Prevent local fixture creation from sending operational alerts externally."""
    receivers = (
        (User, notify_new_user_registration),
        (Order, notify_new_order),
        (Transaction, notify_new_transaction),
    )
    for sender, receiver in receivers:
        post_save.disconnect(receiver=receiver, sender=sender)
    try:
        yield
    finally:
        for sender, receiver in receivers:
            post_save.connect(receiver=receiver, sender=sender)


class Command(BaseCommand):
    help = 'Seed or remove local-only mobile screenshot demo users, listings, images, and transactions.'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=('seed', 'cleanup', 'status'), nargs='?', default='seed')

    def handle(self, *args, **options):
        self._require_local_database()
        action = options['action']
        if action == 'cleanup':
            self.cleanup()
        elif action == 'status':
            self.status()
        else:
            self.seed()

    def _require_local_database(self):
        environment = str(getattr(settings, 'ENVIRONMENT_NAME', '')).strip().lower()
        engine = settings.DATABASES.get('default', {}).get('ENGINE', '')
        if 'prod' in environment or engine != 'django.db.backends.sqlite3':
            raise CommandError(
                'Mobile screenshot demo data is local-only. Use rentalution.settings.local '
                'and its SQLite database; production and remote databases are refused.'
            )

    def _ensure_user(self, username, info):
        user = User.objects.filter(username=username).first()
        if user and (user.email != info['email'] or user.is_staff or user.is_superuser):
            raise CommandError(
                f'Refusing to reuse {username}: its email or privileges do not match the demo account.'
            )
        if user is None:
            user = User.objects.create_user(
                username=username,
                email=info['email'],
                password=DEMO_PASSWORD,
                first_name=info['first_name'],
                last_name=info['last_name'],
            )
        Profile.objects.get_or_create(
            user=user,
            defaults={
                'email_confirmed': True,
                'mobile_verified': False,
                'address_verified': False,
                'stripe_identity_verified': False,
                'date_of_birth': date(1990, 1, 1),
                'mobile_number': '07700900123',
                'address_line_1': '1 Demo Street',
                'town': 'Mobberley',
                'postcode': 'WA16 7AA',
                'latitude': Decimal('53.316900'),
                'longitude': Decimal('-2.316300'),
            },
        )
        return user

    def seed(self):
        missing_assets = [item['image'] for item in ITEMS if not (ASSET_DIR / item['image']).is_file()]
        if missing_assets:
            raise CommandError(f'Demo image files are missing: {", ".join(missing_assets)}')

        with suppress_demo_alerts(), transaction.atomic():
            lender = self._ensure_user('mobile-demo-lender', USERS['mobile-demo-lender'])
            renter = self._ensure_user('mobile-demo-renter', USERS['mobile-demo-renter'])
            category, _ = Category.objects.get_or_create(
                title=CATEGORY_TITLE,
                defaults={
                    'description': 'Local-only screenshot data. Not part of the Rentalution catalogue.',
                    'parent_category': None,
                },
            )

            orders = {}
            for item in ITEMS:
                product, _ = Product.objects.get_or_create(
                    category_id=category,
                    name=item['product'],
                    defaults={'description': item['description']},
                )
                order, created = Order.objects.get_or_create(
                    user=lender,
                    listing_title=item['listing'],
                    defaults={
                        'product': product,
                        'direction': Order.TO_LET,
                        'expiry_date': timezone.now() + timedelta(days=90),
                        'quantity': 1,
                        'status': Order.ACTIVE,
                        'price': item['price'],
                        'deposit': item['deposit'],
                        'postcode': 'WA16 7AA',
                        'latitude': Decimal('53.316900'),
                        'longitude': Decimal('-2.316300'),
                        'radius_km': 15,
                        'description': item['description'],
                        'additional_comments': (
                            'LOCAL DEMO ONLY. This is a mock listing with an AI-generated illustrative image; '
                            'it is not a real item available to rent.'
                        ),
                        'let_visibility': Order.PUBLIC_ONLY,
                        'collection_policy': Order.MUST_COLLECT,
                        'collection_details': 'Demo collection area: Mobberley. Not a real collection address.',
                        'max_rental_days': 7,
                    },
                )
                orders[item['key']] = order
                if not order.images.exists():
                    image_path = ASSET_DIR / item['image']
                    image = OrderImage(
                        order=order,
                        user=lender,
                        active=True,
                        first_image=True,
                        is_main=True,
                        processing_status=OrderImage.READY,
                    )
                    image.image.save(image_path.name, ContentFile(image_path.read_bytes()), save=True)
                state = 'Created' if created else 'Exists'
                self.stdout.write(f'{state} listing: {item["listing"]}')

            today = Transaction.workflow_today()
            for spec in TRANSACTIONS:
                marker = f'{MARKER}transaction:{spec["key"]}'
                existing = Transaction.objects.filter(transpact_text_status=marker).first()
                if existing:
                    self.stdout.write(f'Exists transaction: {spec["key"]} ({existing.transaction_reference})')
                    continue
                order = orders[spec['item_key']]
                now = timezone.now()
                Transaction.objects.create(
                    user_passive=lender,
                    user_aggressive=renter,
                    order_passive=order,
                    product=order.product,
                    transaction_status=spec['status'],
                    prev_transaction_status=spec['previous_status'],
                    lender_agreed_at=now if spec['agreed'] else None,
                    renter_agreed_at=now if spec.get('borrower_agreed', spec['agreed']) else None,
                    rental_start_date=today + timedelta(days=spec['start_delta']),
                    rental_end_date=today + timedelta(days=spec['end_delta']),
                    quantity=1,
                    price=order.price,
                    deposit=0 if spec['key'] == 'ongoing' else order.deposit or 0,
                    payment_status=(Transaction.PAYMENT_CAPTURED_PLACEHOLDER if spec['key'] == 'ongoing'
                                    else Transaction.PAYMENT_PENDING),
                    payment_collected_placeholder=spec['key'] == 'ongoing',
                    checkout_handover_verified_at=now if spec['key'] == 'ongoing' else None,
                    current_spot_value=100,
                    price_as_pct_spot_value=order.price,
                    enquiry_message=spec['message'],
                    transpact_text_status=marker,
                )
                self.stdout.write(f'Created transaction: {spec["key"]}')

        self.stdout.write(self.style.SUCCESS(
            'Local demo data is ready. Sign in with mobile-demo-lender@example.test or '
            'mobile-demo-renter@example.test; password: DemoRentalution!2026'
        ))
        self.stdout.write('These listings are explicitly marked as non-real demo data and must not be seeded in production.')

    def status(self):
        usernames = tuple(USERS)
        user_ids = list(User.objects.filter(username__in=usernames).values_list('id', flat=True))
        orders = Order.objects.filter(user_id__in=user_ids, listing_title__in=[item['listing'] for item in ITEMS])
        txns = Transaction.objects.filter(transpact_text_status__startswith=MARKER)
        self.stdout.write(f'Demo users: {len(user_ids)}')
        self.stdout.write(f'Demo listings: {orders.count()}')
        self.stdout.write(f'Demo transactions: {txns.count()}')

    def cleanup(self):
        usernames = tuple(USERS)
        demo_user_ids = list(User.objects.filter(username__in=usernames).values_list('id', flat=True))
        demo_orders = Order.objects.filter(
            Q(user_id__in=demo_user_ids)
            | Q(product__category_id__title=CATEGORY_TITLE)
        ).distinct()
        demo_order_ids = list(demo_orders.values_list('id', flat=True))
        demo_transactions = Transaction.objects.filter(
            Q(transpact_text_status__startswith=MARKER)
            | Q(order_passive_id__in=demo_order_ids)
            | Q(user_passive_id__in=demo_user_ids)
            | Q(user_aggressive_id__in=demo_user_ids)
        ).distinct()
        transaction_ids = list(demo_transactions.values_list('id', flat=True))

        # Delete only media attached to the demo orders and demo transactions.
        media_rows = list(OrderImage.objects.filter(order_id__in=demo_order_ids))
        media_rows.extend(TransactionImage.objects.filter(transaction_id__in=transaction_ids))
        media_rows.extend(TransactionMessageImage.objects.filter(transaction_id__in=transaction_ids))
        for row in media_rows:
            for field_name in ('image', 'video', 'video_raw', 'video_preview'):
                file_field = getattr(row, field_name, None)
                if file_field and getattr(file_field, 'name', ''):
                    file_field.storage.delete(file_field.name)

        with transaction.atomic():
            demo_transactions.delete()
            demo_orders.delete()
            Category.objects.filter(title=CATEGORY_TITLE).delete()
            User.objects.filter(username__in=usernames).delete()

        self.stdout.write(self.style.SUCCESS(
            f'Cleaned up {len(demo_order_ids)} demo listings and {len(transaction_ids)} marked demo transactions.'
        ))
