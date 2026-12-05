from zoneinfo import ZoneInfo
from celery import shared_task
import json
import logging
import shutil
from pathlib import Path
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from django.conf import settings
from django.db import transaction as db_transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account

from common.models import Order, OrderImage, SiteFailure
from common.emails import send_branded_email
from account.models import PaymentMethod, Profile
from account.models import NotificationPreference
from common.celery_tasks import scheduled_task
from .models import DisputeCase, StripeSettlement, Transaction, TransactionMessageImage
from .stripe_connect import stripe_connect_service
from common.failures import record_site_failure


logger = logging.getLogger(__name__)
RETURN_RESOLUTION_TIMEZONE = ZoneInfo('Europe/London')
ACTIVE_RETURN_STATUSES = (Transaction.RENTAL_ONGOING, Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION)


@scheduled_task()
def assign_active_returns_to_temporal():
    """Adopt active rentals only when Temporal return processing is enabled."""
    if not getattr(settings, 'TEMPORAL_RETURN_AUTO_ASSIGN', False):
        return {'assigned': 0}
    from .management.commands.assign_temporal_return import assign_return

    ids = Transaction.objects.filter(
        temporal_return_owned=False,
        transaction_status__in=(Transaction.RENTAL_ONGOING, Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION),
        rental_end_date__isnull=False,
    ).values_list('id', flat=True)
    assigned = 0
    for transaction_id in ids.iterator():
        try:
            assigned += int(assign_return(transaction_id))
        except (Transaction.DoesNotExist, ValueError):
            continue
    return {'assigned': assigned}


@scheduled_task()
def assign_agreements_to_temporal():
    """Queue a durable agreement timer when Temporal processing is enabled."""
    if not getattr(settings, 'TEMPORAL_RETURN_AUTO_ASSIGN', False):
        return {'assigned': 0}
    from .management.commands.assign_temporal_agreement import assign_agreement

    ids = Transaction.objects.filter(transaction_status=Transaction.RENTAL_AGREED,
                                     renter_agreed_at__isnull=True).values_list('id', flat=True)
    assigned = 0
    for transaction_id in ids.iterator():
        try:
            assigned += int(assign_agreement(transaction_id))
        except (Transaction.DoesNotExist, ValueError):
            continue
    return {'assigned': assigned}


@scheduled_task()
def monitor_temporal_returns():
    """Report stale delivery, warning, or deposit work to site operators."""
    from django.core.mail import send_mail
    from .models import WorkflowEvent

    now = timezone.now()
    stale_events = WorkflowEvent.objects.filter(
        Q(transaction__temporal_return_owned=True) | Q(event_type__in=('agreement.workflow.start', 'agreement.changed')),
        delivered_at__isnull=True,
        created_at__lt=now - timedelta(minutes=10),
    ).count()
    missing_warnings = Transaction.objects.filter(
        temporal_return_owned=True, transaction_status__in=ACTIVE_RETURN_STATUSES,
        rental_end_date__lt=Transaction.workflow_today(), return_auto_resolution_eod_alert_at__isnull=True,
    ).count()
    overdue_returns = Transaction.objects.filter(
        temporal_return_owned=True, transaction_status__in=ACTIVE_RETURN_STATUSES,
        rental_end_date__lte=Transaction.workflow_today(),
        return_auto_resolution_eod_alert_at__lt=now - timedelta(hours=3),
    ).count()
    pending_deposits = Transaction.objects.filter(
        temporal_return_owned=True, return_auto_resolved_at__lt=now - timedelta(hours=1),
        transaction_status=Transaction.RENTAL_RETURNED_DEPOSIT_PENDING,
        deposit_status=Transaction.DEPOSIT_PENDING,
    ).count()
    counts = {'stale_events': stale_events, 'missing_warnings': missing_warnings,
              'overdue_returns': overdue_returns, 'pending_deposits': pending_deposits}
    if not any(counts.values()):
        return counts
    title = 'Temporal return processing needs attention'
    if SiteFailure.objects.filter(title=title, created_at__gte=now - timedelta(hours=1)).exists():
        return counts
    details = ', '.join(f'{key}: {value}' for key, value in counts.items())
    record_site_failure(title, details=details, context=counts)
    recipients = getattr(settings, 'OPERATIONAL_ALERT_RECIPIENTS', ())
    if recipients:
        try:
            send_mail(title, details, settings.DEFAULT_FROM_EMAIL, recipients)
        except Exception:
            logger.exception('Failed to email Temporal return monitoring alert')
    return counts


# Evidence connected to an unresolved or historic dispute is deliberately
# excluded.  Those files follow the longer dispute/claim retention schedule.
CONDITION_MEDIA_RETENTION_DAYS = 90
CONDITION_MEDIA_ARCHIVE_GRACE_DAYS = 90
CONDITION_MEDIA_PURGEABLE_STATUSES = (
    Transaction.CANCEL_ACCEPTED,
    Transaction.RENTAL_RETURNED_DEPOSIT_RETURNED,
    Transaction.RENTAL_PROCESS_COMPLETED,
    Transaction.RENTAL_PROCESS_COMPLETED_ONE_SIDED,
    Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK,
)


class ConditionMediaArchiveError(Exception):
    """The evidence could not be safely moved to or from the local archive."""


def _clear_evidence_urls_from_transaction(transaction, evidence_urls):
    """Remove URLs which would otherwise point to a just-purged local file."""
    video_fields = (
        'checkout_condition_video_url',
        'checkout_borrower_video_url',
        'return_condition_video_url',
        'return_borrower_video_url',
        'return_lender_video_url',
    )
    changed_fields = [
        field for field in video_fields
        if getattr(transaction, field) in evidence_urls
    ]
    if changed_fields:
        for field in changed_fields:
            setattr(transaction, field, '')
        transaction.save(update_fields=[*changed_fields, 'amended'])


def _archive_path(name):
    archive_root = Path(settings.CONDITION_MEDIA_ARCHIVE_ROOT).resolve()
    destination = (archive_root / name).resolve()
    if archive_root not in destination.parents:
        raise ConditionMediaArchiveError('Unsafe archive file name.')
    return destination


def _condition_media_fields(evidence):
    return {
        'video': evidence.video,
        'video_raw': evidence.video_raw,
        'video_preview': evidence.video_preview,
    }


def archive_condition_media(evidence):
    """Move one evidence record out of live media, retaining restoration data."""
    if evidence.archived_at:
        return False
    if evidence.transaction.dispute_cases.exists():
        raise ConditionMediaArchiveError('Evidence belongs to a dispute.')

    fields = _condition_media_fields(evidence)
    names = {field.name for field in fields.values() if field and field.name}
    if not names:
        raise ConditionMediaArchiveError('Evidence has no stored media.')

    storage = evidence.video.storage
    moves = []
    evidence_urls = set()
    for name in names:
        try:
            source = Path(storage.path(name)).resolve()
        except (AttributeError, NotImplementedError) as exc:
            raise ConditionMediaArchiveError('Condition-media archiving requires local file storage.') from exc
        if not source.is_file():
            raise ConditionMediaArchiveError(f'Live evidence file is missing: {name}')
        destination = _archive_path(name)
        if destination.exists():
            raise ConditionMediaArchiveError(f'Archive destination already exists: {name}')
        moves.append((source, destination))
    for field in fields.values():
        if field and field.name:
            try:
                evidence_urls.add(field.url)
            except Exception:
                logger.warning('Could not resolve media URL for evidence %s.', evidence.pk)

    moved = []
    try:
        for source, destination in moves:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            moved.append((source, destination))
    except Exception as exc:
        for source, destination in reversed(moved):
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(destination), str(source))
            except Exception:
                logger.exception('Could not roll back archive move for %s.', source)
        raise ConditionMediaArchiveError('Could not move all evidence files to archive.') from exc

    now = timezone.now()
    manifest = {
        'files': {name: field.name for name, field in fields.items() if field and field.name},
        'transaction_urls': {
            field: getattr(evidence.transaction, field)
            for field in (
                'checkout_condition_video_url', 'checkout_borrower_video_url',
                'return_condition_video_url', 'return_borrower_video_url',
                'return_lender_video_url',
            )
            if getattr(evidence.transaction, field) in evidence_urls
        },
        'preview_status': evidence.preview_status,
    }
    evidence.video = ''
    evidence.video_raw = ''
    evidence.video_preview = ''
    evidence.active = False
    evidence.archived_at = now
    evidence.archive_expires_at = now + timedelta(days=CONDITION_MEDIA_ARCHIVE_GRACE_DAYS)
    evidence.archive_manifest = manifest
    evidence.save(update_fields=[
        'video', 'video_raw', 'video_preview', 'active', 'archived_at',
        'archive_expires_at', 'archive_manifest',
    ])
    _clear_evidence_urls_from_transaction(evidence.transaction, evidence_urls)
    return True


def restore_archived_condition_media(evidence):
    """Restore archived evidence for a staff correction during its grace period."""
    if not evidence.archived_at:
        return False
    manifest = evidence.archive_manifest or {}
    files = manifest.get('files') or {}
    if not files:
        raise ConditionMediaArchiveError('Archived evidence has no restoration manifest.')
    storage = evidence.video.storage
    moves = []
    seen_names = set()
    for name, original_name in files.items():
        if original_name in seen_names:
            continue
        seen_names.add(original_name)
        source = _archive_path(original_name)
        try:
            destination = Path(storage.path(original_name)).resolve()
        except (AttributeError, NotImplementedError) as exc:
            raise ConditionMediaArchiveError('Condition-media restoration requires local file storage.') from exc
        if not source.is_file():
            raise ConditionMediaArchiveError(f'Archived evidence file is missing: {original_name}')
        if destination.exists():
            raise ConditionMediaArchiveError(f'Live destination already exists: {original_name}')
        moves.append((name, source, destination))

    moved = []
    try:
        for name, source, destination in moves:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            moved.append((source, destination))
    except Exception as exc:
        for source, destination in reversed(moved):
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(destination), str(source))
            except Exception:
                logger.exception('Could not roll back restoration move for %s.', source)
        raise ConditionMediaArchiveError('Could not restore all archived evidence files.') from exc

    for name, original_name in files.items():
        setattr(evidence, name, original_name)
    evidence.active = True
    evidence.archived_at = None
    evidence.archive_expires_at = None
    evidence.preview_status = manifest.get('preview_status') or 'pending'
    evidence.archive_manifest = {}
    evidence.save(update_fields=[
        *files.keys(), 'active', 'archived_at', 'archive_expires_at',
        'preview_status', 'archive_manifest',
    ])
    transaction_urls = manifest.get('transaction_urls') or {}
    update_fields = [field for field, value in transaction_urls.items() if not getattr(evidence.transaction, field)]
    if update_fields:
        for field in update_fields:
            setattr(evidence.transaction, field, transaction_urls[field])
        evidence.transaction.save(update_fields=[*update_fields, 'amended'])
    return True


@scheduled_task()
def archive_expired_condition_media():
    """Archive routine, undisputed condition uploads after 90 days."""
    cutoff = timezone.now() - timedelta(days=CONDITION_MEDIA_RETENTION_DAYS)
    candidates = (
        TransactionMessageImage.objects
        .filter(
            transaction__isnull=False,
            evidence_stage__in=(
                'checkout_lender', 'checkout_borrower',
                'return_borrower', 'return_lender',
            ),
            uploaded_at__lt=cutoff,
            transaction__transaction_status__in=CONDITION_MEDIA_PURGEABLE_STATUSES,
            archived_at__isnull=True,
        )
        .filter(transaction__dispute_cases__isnull=True)
        .exclude(video='')
        .select_related('transaction')
        .distinct()
    )
    result = {'archived': 0, 'skipped': 0, 'failed': 0}

    for evidence in candidates.iterator():
        # A case could be raised after this job's query has begun.
        if evidence.transaction.dispute_cases.exists():
            result['skipped'] += 1
            continue

        try:
            if archive_condition_media(evidence):
                result['archived'] += 1
        except ConditionMediaArchiveError:
            logger.warning('Could not archive condition evidence %s.', evidence.pk, exc_info=True)
            result['failed'] += 1

    if any(result.values()):
        logger.info('Condition-media archive run: %s', result)
    return result


@scheduled_task()
def delete_expired_archived_condition_media():
    """Permanently delete archive records after their 90-day restoration grace period."""
    candidates = TransactionMessageImage.objects.filter(
        archived_at__isnull=False,
        archive_expires_at__lte=timezone.now(),
    ).select_related('transaction')
    result = {'deleted': 0, 'preserved_for_dispute': 0, 'failed': 0}
    for evidence in candidates.iterator():
        if evidence.transaction and evidence.transaction.dispute_cases.exists():
            evidence.archive_expires_at = None
            evidence.save(update_fields=['archive_expires_at'])
            result['preserved_for_dispute'] += 1
            continue
        files = (evidence.archive_manifest or {}).get('files') or {}
        try:
            for name in set(files.values()):
                path = _archive_path(name)
                if path.exists():
                    path.unlink()
            evidence.delete()
            result['deleted'] += 1
        except Exception:
            logger.exception('Failed to permanently delete archived condition evidence %s.', evidence.pk)
            result['failed'] += 1
    if any(result.values()):
        logger.info('Archived condition-media deletion run: %s', result)
    return result


@shared_task
def send_transaction_message_email(message_id):
    """Email a recipient about an in-site transaction message when requested."""
    from .models import TransactionMessage

    try:
        message = TransactionMessage.objects.select_related(
            'user_from', 'user_to', 'transaction__order_passive__product',
        ).get(pk=message_id)
    except TransactionMessage.DoesNotExist:
        logger.info('TransactionMessage %s was removed before email delivery.', message_id)
        return {'ok': False, 'reason': 'message_not_found'}

    if not message.email_to_recepient or not message.user_to.email:
        return {'ok': True, 'sent': False, 'reason': 'email_not_requested_or_missing'}

    transaction_reference = getattr(message.transaction, 'transaction_reference', '')
    item_name = getattr(getattr(getattr(message.transaction, 'order_passive', None), 'product', None), 'name', '')
    detail_url = ''
    if transaction_reference:
        detail_url = '{}{}'.format(
            getattr(settings, 'SITE_URL', '').rstrip('/'),
            reverse('transaction:view_transaction', kwargs={'transaction_reference': transaction_reference}),
        )
    try:
        send_branded_email(
            subject=message.subject or 'New Rentalution message',
            recipient=message.user_to.email,
            heading=message.subject or 'New Rentalution message',
            intro=(message.description or '').strip() or 'Open Rentalution to view the update.',
            cta_label='Open Rentalution',
            cta_url=detail_url,
            details=[('Listing', item_name)] if item_name else [],
        )
    except Exception:
        logger.exception('Failed to email TransactionMessage %s.', message_id)
        return {'ok': False, 'reason': 'send_failed'}
    return {'ok': True, 'sent': True}


def _transaction_url(txn):
    return '{}{}'.format(
        getattr(settings, 'SITE_URL', '').rstrip('/'),
        reverse('transaction:view_transaction', kwargs={'transaction_reference': txn.transaction_reference}),
    )


def _send_lifecycle_email(txn, user, event):
    preferences, _ = NotificationPreference.objects.get_or_create(user=user)
    if not preferences.email_rental_updates:
        return 0
    order = txn.order_passive
    item_name = getattr(getattr(order, 'product', None), 'name', 'your rental')
    details = [
        ('Item', item_name),
        ('Collection', txn.rental_start_date.strftime('%A %-d %B') if txn.rental_start_date else 'To be agreed'),
        ('Return', txn.rental_end_date.strftime('%A %-d %B') if txn.rental_end_date else 'To be agreed'),
    ]
    collection_note = getattr(order, 'collection_details', '') or ''
    collection_address = getattr(order, 'collection_address', '') or getattr(order, 'collection_postcode', '') or ''
    if event == 'ready':
        heading = 'Your rental is good to go'
        intro = 'Your rental has been confirmed. Here is the simple plan for collection and return.'
        steps = [
            'Agree any final collection timing in the Rentalution message thread.',
            'On collection day, follow the handover prompts and use the PIN / QR code when shown.',
            'Keep the item safe, then complete the return handover on the agreed return date.',
        ]
    elif event == 'collection':
        heading = 'Collection is tomorrow'
        intro = 'A quick reminder so collection day is smooth for both of you.'
        steps = [
            'Check the agreed collection time and location in your Rentalution messages.',
            'The lender records checkout evidence; the borrower reviews it.',
            'Complete the handover using the one-time PIN / QR code shown in Rentalution.',
        ]
    else:
        heading = 'Return is tomorrow'
        intro = 'A quick reminder to make the return handover simple and well recorded.'
        steps = [
            'Confirm the return time and location with the other person in Rentalution.',
            'The borrower returns the item and the lender records return evidence.',
            'Complete the return handover using the one-time PIN / QR code shown in Rentalution.',
        ]
    if collection_note:
        details.append(('Collection note', collection_note))
    if collection_address:
        details.append(('Location', collection_address))
    return send_branded_email(
        subject=f'{heading} · {item_name}', recipient=user.email, heading=heading,
        intro=intro, details=details, steps=steps,
        cta_label='Open rental details', cta_url=_transaction_url(txn),
    )


@shared_task
def send_rental_ready_email(transaction_id):
    """Tell both parties the agreed rental and its handover process are ready."""
    txn = Transaction.objects.select_related('user_passive', 'user_aggressive', 'order_passive__product').get(pk=transaction_id)
    if txn.rental_ready_email_sent_at or not (txn.lender_agreed_at and txn.renter_agreed_at):
        return {'sent': False, 'reason': 'not_ready_or_already_sent'}
    for user in (txn.user_passive, txn.user_aggressive):
        _send_lifecycle_email(txn, user, 'ready')
    txn.rental_ready_email_sent_at = timezone.now()
    txn.save(update_fields=['rental_ready_email_sent_at', 'amended'])
    return {'sent': True}


@scheduled_task()
def send_rental_day_reminders():
    """Send one collection and one return reminder the day before each handover."""
    tomorrow = timezone.localdate() + timedelta(days=1)
    collection_sent = return_sent = 0
    confirmed = {'lender_agreed_at__isnull': False, 'renter_agreed_at__isnull': False}
    collection_qs = Transaction.objects.filter(
        **confirmed, transaction_status=Transaction.RENTAL_AGREED,
        rental_start_date=tomorrow,
    ).exclude(rental_day_reminder_sent_for=tomorrow).select_related(
        'user_passive', 'user_aggressive', 'order_passive__product',
    )
    for txn in collection_qs:
        for user in (txn.user_passive, txn.user_aggressive):
            _send_lifecycle_email(txn, user, 'collection')
        txn.rental_day_reminder_sent_for = tomorrow
        txn.save(update_fields=['rental_day_reminder_sent_for', 'amended'])
        collection_sent += 1

    return_qs = Transaction.objects.filter(
        **confirmed, transaction_status__in=[Transaction.RENTAL_ONGOING, Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION],
        rental_end_date=tomorrow,
    ).exclude(return_day_reminder_sent_for=tomorrow).select_related(
        'user_passive', 'user_aggressive', 'order_passive__product',
    )
    for txn in return_qs:
        for user in (txn.user_passive, txn.user_aggressive):
            _send_lifecycle_email(txn, user, 'return')
        txn.return_day_reminder_sent_for = tomorrow
        txn.save(update_fields=['return_day_reminder_sent_for', 'amended'])
        return_sent += 1
    return {'collection': collection_sent, 'return': return_sent}


@shared_task
def process_order_image(image_id):
    """Convert and resize an advert image outside the web upload request."""
    from io import BytesIO

    from django.core.files.base import ContentFile
    from PIL import Image, ImageOps

    try:
        image_obj = OrderImage.objects.get(pk=image_id)
    except OrderImage.DoesNotExist:
        logger.info('OrderImage %s was removed before processing started.', image_id)
        return

    original_name = image_obj.image.name
    try:
        with image_obj.image.open('rb') as source:
            with Image.open(source) as opened_image:
                processed_image = ImageOps.exif_transpose(opened_image)
                if processed_image.mode != 'RGB':
                    processed_image = processed_image.convert('RGB')
                processed_image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)

                output = BytesIO()
                processed_image.save(output, format='JPEG', quality=85, optimize=True)

        filename = '{}.jpg'.format(original_name.rsplit('.', 1)[0])
        image_obj.image.save(filename, ContentFile(output.getvalue()), save=False)
        image_obj.processing_status = OrderImage.READY
        image_obj.processing_error = ''
        image_obj.saveNoImageModification(
            update_fields=['image', 'processing_status', 'processing_error'],
        )
        # Keep the original briefly: the upload response has already handed
        # its URL to the browser. A retention job can remove these originals
        # later without breaking an in-progress listing form.
        logger.info('Processed OrderImage %s.', image_id)
    except Exception as exc:
        OrderImage.objects.filter(pk=image_id).update(
            processing_status=OrderImage.FAILED,
            processing_error=str(exc)[:255],
        )
        logger.exception('Failed to process OrderImage %s.', image_id)


def _notify_payment_failure_parties(transaction, error_message, *, point):
    subject = f'Payment issue on transaction {transaction.transaction_reference}'
    message = (
        f'There was a payment issue during {point} for transaction {transaction.transaction_reference}.\n\n'
        f'Error: {error_message}\n\n'
        'Please review the transaction and try again if needed.'
    )
    for user in (transaction.user_passive, transaction.user_aggressive):
        if user and user.email:
            try:
                user.email_user(subject, message)
            except Exception:
                logger.exception('Failed to email payment failure notice to user %s', user.id)


def _notify_settlement_parties(transaction, result, *, kind):
    """Keep both parties informed without exposing Stripe identifiers."""
    if result.get('existing'):
        return
    if kind == 'rental':
        gross_amount = ((transaction.quantity or 0) * (transaction.price or 0)) + (transaction.delivery_cost or 0)
        label = 'rental proceeds'
    else:
        gross_amount = float(result.get('gross_amount') or result.get('net_amount') or 0)
        label = 'deposit award'
    if result.get('ok'):
        if kind == 'deposit' and gross_amount == 0:
            description = 'The deposit was released in full. No lender transfer was created.'
            subject = f'Deposit released {transaction.transaction_reference}'
        else:
            description = f'£{gross_amount:.2f} {label} payout has been recorded.'
            subject = f'{label.title()} settlement complete {transaction.transaction_reference}'
    else:
        if result.get('error') == 'Lender is not enabled to receive Stripe transfers.':
            description = (
                f'Your {label} is ready. Set up lender payouts in My details to receive it. '
                'The payout is pending and will not be sent twice.'
            )
        else:
            description = f'{label.title()} payout needs staff attention. The rental workflow is unaffected.'
        subject = f'{label.title()} settlement pending {transaction.transaction_reference}'
    for sender, recipient in ((transaction.user_passive, transaction.user_aggressive), (transaction.user_aggressive, transaction.user_passive)):
        _send_system_alert(
            txn=transaction,
            user_from=sender,
            user_to=recipient,
            subject=subject,
            description=description,
            include_admin=not result.get('ok'),
        )


def _in_reminder_window(now):
    start_hour = int(getattr(settings, 'TRANSACTION_REMINDER_WINDOW_START_HOUR', 9))
    end_hour = int(getattr(settings, 'TRANSACTION_REMINDER_WINDOW_END_HOUR', 20))
    return start_hour <= now.hour <= end_hour


def _should_send_by_interval(last_sent_at, now, interval_hours):
    if last_sent_at is None:
        return True
    return (now - last_sent_at) >= timedelta(hours=max(1, int(interval_hours)))


def _format_time_left(delta):
    if delta.total_seconds() <= 0:
        return '0h 0m'
    total_seconds = int(delta.total_seconds())
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    return f'{hours}h {minutes}m'


def _format_end_of_day_notice(now):
    local_now = timezone.localtime(now)
    end_of_day = local_now.replace(hour=23, minute=59, second=59, microsecond=0)
    countdown = _format_time_left(end_of_day - local_now)
    return countdown


def _send_system_alert(*, txn, user_from, user_to, subject, description, include_admin=False):
    from .models import TransactionMessage

    TransactionMessage.objects.create(
        user_from=user_from,
        user_to=user_to,
        transaction=txn,
        subject=subject,
        description=description,
        email_to_recepient=True,
        include_admin=include_admin,
        is_system_generated=True,
    )


def _configured_pending_statuses():
    return {
        Transaction.RENTAL_ENQUIRY,
        Transaction.RENTAL_AGREED,
        Transaction.RENTAL_DAY_AWAITING_VERIFICATION,
        Transaction.RENTAL_ONGOING,
        Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION,
        Transaction.RENTAL_RETURNED_DEPOSIT_PENDING,
        Transaction.RENTAL_RETURNED_DEPOSIT_CONTESTED,
        Transaction.DISPUTE_REQUESTED,
        Transaction.AWAITING_FEEDBACK,
        Transaction.FEEDBACK_ONE_SIDED,
    }


def _requires_action_and_pending_other_party(txn, user):
    is_lender = txn.user_passive_id == user.id
    is_renter = txn.user_aggressive_id == user.id
    status = txn.transaction_status

    if status == txn.RENTAL_ENQUIRY and is_lender:
        return True, True

    if status == txn.RENTAL_AGREED:
        lender_done = bool(txn.lender_agreed_at)
        renter_done = bool(txn.renter_agreed_at)

        if not lender_done and is_lender:
            return True, True
        if lender_done and not renter_done and is_renter:
            return True, True
        if lender_done and renter_done:
            if txn.deposit_card_setup_status != txn.CARD_READY and is_renter:
                return True, True
            if (
                is_lender
                and txn.deposit_card_setup_status == txn.CARD_READY
                and txn.rental_start_date
                and timezone.localdate() >= txn.rental_start_date
            ):
                return True, True
            return False, True

    if (
        status == txn.RENTAL_DAY_AWAITING_VERIFICATION
        and is_renter
        and txn.rental_start_date
        and timezone.localdate() >= txn.rental_start_date
    ):
        return True, True

    if status == txn.RENTAL_RETURNED_DEPOSIT_PENDING and is_lender:
        return True, True

    if status in (
        txn.RENTAL_ONGOING,
        txn.RENTAL_RETURN_DAY_AWAITING_VERIFICATION,
        txn.RENTAL_RETURNED_DEPOSIT_CONTESTED,
        txn.DISPUTE_REQUESTED,
        txn.AWAITING_FEEDBACK,
        txn.FEEDBACK_ONE_SIDED,
    ):
        return False, True

    return False, False


def _recalculate_booking_stats():
    active_statuses = _configured_pending_statuses()
    stats_by_user = {}

    pending_qs = (
        Transaction.objects.filter(transaction_status__in=active_statuses)
        .select_related('user_passive', 'user_aggressive')
    )
    for txn in pending_qs:
        for user in (txn.user_passive, txn.user_aggressive):
            if user.id not in stats_by_user:
                stats_by_user[user.id] = {
                    'pending_other_party': 0,
                    'pending_my_action': 0,
                }
            requires_action, is_not_completed = _requires_action_and_pending_other_party(txn, user)
            if not is_not_completed:
                continue
            if requires_action:
                stats_by_user[user.id]['pending_my_action'] += 1
            else:
                stats_by_user[user.id]['pending_other_party'] += 1

    if not stats_by_user:
        return {'updated': 0}

    profiles = Profile.objects.filter(user_id__in=stats_by_user.keys()).only('id', 'user_id')
    updated = 0
    for profile in profiles:
        values = stats_by_user.get(profile.user_id, {'pending_other_party': 0, 'pending_my_action': 0})
        if (
            profile.user_bookings_pending_other_party == values['pending_other_party']
            and profile.user_bookings_pending_my_action == values['pending_my_action']
        ):
            continue
        profile.user_bookings_pending_other_party = values['pending_other_party']
        profile.user_bookings_pending_my_action = values['pending_my_action']
        profile.save(update_fields=[
            'user_bookings_pending_other_party',
            'user_bookings_pending_my_action',
        ])
        updated += 1

    return {'updated': updated}


def _load_fcm_http_v1_credentials():
    service_account_file = (getattr(settings, 'FCM_SERVICE_ACCOUNT_FILE', '') or '').strip()
    if not service_account_file:
        logger.info('FCM_SERVICE_ACCOUNT_FILE not configured; skipping push send')
        return None, None

    configured_path = Path(service_account_file)
    candidate_paths = []
    if configured_path.is_absolute():
        candidate_paths.append(configured_path)
    else:
        base_dir = (getattr(settings, 'BASE_DIR', '') or '').strip()
        if base_dir:
            candidate_paths.append(Path(base_dir) / configured_path)
        candidate_paths.append(configured_path)

    resolved_path = None
    for candidate in candidate_paths:
        if candidate.is_file():
            resolved_path = candidate.resolve()
            break

    if resolved_path is None:
        logger.warning(
            'Firebase service account file not found. configured=%s tried=%s',
            service_account_file,
            [str(path.resolve()) for path in candidate_paths],
        )
        return None, None

    try:
        credentials = service_account.Credentials.from_service_account_file(
            str(resolved_path),
            scopes=['https://www.googleapis.com/auth/firebase.messaging'],
        )
    except Exception:
        logger.exception('Unable to load Firebase service account file: %s', resolved_path)
        return None, None

    project_id = (getattr(settings, 'FCM_PROJECT_ID', '') or '').strip() or credentials.project_id
    if not project_id:
        logger.warning('FCM project_id missing. Configure FCM_PROJECT_ID or use a service account with project_id.')
        return None, None

    return credentials, project_id


def _is_invalid_fcm_token_error(parsed_error):
    error_obj = (parsed_error or {}).get('error') or {}
    status = error_obj.get('status') or ''
    message = (error_obj.get('message') or '').lower()
    if status == 'UNREGISTERED':
        return True
    if status == 'INVALID_ARGUMENT' and 'registration token' in message:
        return True

    for detail in error_obj.get('details') or []:
        detail_type = detail.get('@type') or ''
        if detail_type.endswith('google.firebase.fcm.v1.FcmError'):
            if detail.get('errorCode') in ('UNREGISTERED', 'INVALID_ARGUMENT'):
                return True
    return False


@scheduled_task()
def expireOrders():
    logging.info('Running order expiry')
    orders = Order.objects.filter(expiry_date__lte=timezone.now(), status=Order.ACTIVE)
    for order in orders:
        order.status = Order.EXPIRED
        order.save()


@scheduled_task()
def auto_close_feedback_windows():
    """
    Auto-close transactions once feedback window has expired.

    - No feedback: completed without feedback.
    - One-sided feedback: completed as one-sided feedback.
    """
    now = timezone.now()
    candidates = Transaction.objects.filter(
        transaction_status__in=(
            Transaction.AWAITING_FEEDBACK,
            Transaction.FEEDBACK_ONE_SIDED,
        ),
        feedback_window_expires_at__isnull=False,
        feedback_window_expires_at__lte=now,
    )

    updated = 0
    for txn in candidates:
        feedback_count = txn.feedbacks.count()
        new_status = (
            Transaction.RENTAL_PROCESS_COMPLETED_ONE_SIDED
            if feedback_count > 0
            else Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK
        )
        if txn.transaction_status == new_status:
            continue

        txn.prev_transaction_status = txn.transaction_status
        txn.transaction_status = new_status
        txn.feedback_window_expires_at = None
        txn.save(update_fields=['prev_transaction_status', 'transaction_status', 'feedback_window_expires_at', 'amended'])
        updated += 1

    logger.info('Auto-closed feedback windows: %s', updated)
    return {'updated': updated}


@scheduled_task()
def auto_cancel_overdue_first_day_bookings():
    """Keep the scheduled entry compatible; overdue bookings need participant confirmation.

    Date-derived banners/actions are visible immediately, without waiting for Celery.
    Refresh dashboard counts instead of silently cancelling unverified collections.
    """
    stats_result = _recalculate_booking_stats()
    return {'cancelled': 0, 'stats_updated': stats_result.get('updated', 0)}


def _send_return_auto_resolution_alert(txn, *, now):
    """Warn the lender before the presumed-on-time return is settled."""
    local_now = timezone.localtime(now, RETURN_RESOLUTION_TIMEZONE)
    deadline = local_now.replace(hour=23, minute=30, second=0, microsecond=0)
    _send_system_alert(
        txn=txn,
        user_from=txn.user_aggressive,
        user_to=txn.user_passive,
        subject=f'Return check needed tonight {txn.transaction_reference}',
        description=(
            f'The rental ends today. Unless you report a missing return or another problem by 23:30 '
            f'({_format_time_left(deadline - local_now)} remaining), we will presume the item was returned, '
            'return the full deposit, and close the booking automatically.'
        ),
    )


@scheduled_task()
def process_uncontested_overdue_returns():
    """Apply the presumed-on-time-return policy on the rental end date.

    A report of missing return moves the booking into the dispute workflow, so it
    is deliberately outside this candidate set and prevents automatic closure.
    """
    now = timezone.now()
    # Bookings and customer-facing deadlines are UK local time, not the
    # deployment's UTC clock (including across BST changes).
    local_now = timezone.localtime(now, RETURN_RESOLUTION_TIMEZONE)
    today = local_now.date()
    active_statuses = (
        Transaction.RENTAL_ONGOING,
        Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION,
    )
    candidates = Transaction.objects.filter(
        transaction_status__in=active_statuses,
        temporal_return_owned=False,
        rental_end_date__isnull=False,
        return_auto_resolved_at__isnull=True,
    ).select_related('user_passive', 'user_aggressive')
    result = {'return_day_alerts': 0, 'resolved': 0}

    if local_now.hour == 21 and local_now.minute == 0:
        for txn_id in candidates.filter(rental_end_date=today, return_auto_resolution_eod_alert_at__isnull=True).values_list('id', flat=True):
            with db_transaction.atomic():
                txn = Transaction.objects.select_for_update().get(pk=txn_id)
                if txn.temporal_return_owned or txn.transaction_status not in active_statuses or txn.return_auto_resolution_eod_alert_at:
                    continue
                _send_return_auto_resolution_alert(txn, now=now)
                txn.return_auto_resolution_eod_alert_at = now
                txn.save(update_fields=['return_auto_resolution_eod_alert_at', 'amended'])
                result['return_day_alerts'] += 1
    elif local_now.hour == 23 and local_now.minute == 30:
        for txn_id in candidates.filter(rental_end_date=today).values_list('id', flat=True):
            with db_transaction.atomic():
                txn = Transaction.objects.select_for_update().get(pk=txn_id)
                if txn.temporal_return_owned or txn.transaction_status not in active_statuses or txn.return_auto_resolved_at:
                    continue
                txn.prev_transaction_status = txn.transaction_status
                txn.transaction_status = Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK
                txn.deposit_status = Transaction.DEPOSIT_RETURNED_FULL
                txn.deposit_proposed_return_amount = txn.deposit
                txn.deposit_proposal_accepted_at = now
                txn.return_auto_resolved_at = now
                note = '[AUTO_RETURN_RESOLVED] No return problem reported by the deadline; full deposit returned.'
                existing_notes = (txn.deposit_resolution_notes or '').strip()
                if note not in existing_notes:
                    txn.deposit_resolution_notes = f'{existing_notes}\n{note}'.strip()
                txn.save(update_fields=[
                    'prev_transaction_status', 'transaction_status', 'deposit_status',
                    'deposit_proposed_return_amount', 'deposit_proposal_accepted_at',
                    'return_auto_resolved_at', 'deposit_resolution_notes', 'amended',
                ])
                if txn.deposit > 0:
                    db_transaction.on_commit(lambda pk=txn.id, deposit=txn.deposit: async_resolve_deposit_hold.delay(pk, deposit))
                result['resolved'] += 1

    if result != {'return_day_alerts': 0, 'resolved': 0}:
        logger.info('Processed uncontested overdue returns: %s', result)
    return result


@scheduled_task()
def send_pending_action_reminders():
    """
    Send reminder nudges for pending contract confirmations, return verification,
    and feedback actions.

    Cadence rules:
    - Contract (counterparty already signed): every 4 hours (configurable) in reminder window, with 24h countdown.
    - Contract first signer pending: extra reminders twice/day equivalent via 12-hour interval in reminder window.
    - Return verification pending: every 4 hours in reminder window with 24h countdown from PIN generation.
    - Feedback pending: every 4 hours in reminder window with feedback window countdown.
    - Deposit review pending: borrower/lender reminders include end-of-day escalation language.
    """
    now = timezone.now()
    if not _in_reminder_window(now):
        return {'contract_counterparty': 0, 'contract_first_signer': 0, 'return_verification': 0, 'feedback': 0}

    contract_counterparty_sent = 0
    contract_first_signer_sent = 0
    return_verification_sent = 0
    feedback_sent = 0
    deposit_review_sent = 0

    counterparty_every = int(getattr(settings, 'TRANSACTION_REMINDER_COUNTERPARTY_EVERY_HOURS', 4))
    first_signer_every = int(getattr(settings, 'TRANSACTION_REMINDER_FIRST_SIGNER_EVERY_HOURS', 12))
    return_every = int(getattr(settings, 'TRANSACTION_REMINDER_RETURN_EVERY_HOURS', 4))
    feedback_every = int(getattr(settings, 'TRANSACTION_REMINDER_FEEDBACK_EVERY_HOURS', 4))
    deposit_review_every = int(getattr(settings, 'TRANSACTION_REMINDER_DEPOSIT_EVERY_HOURS', 4))

    # Contract reminders: lender has signed, borrower pending (24h countdown from lender signature)
    contract_pending_qs = Transaction.objects.filter(
        transaction_status=Transaction.RENTAL_AGREED,
        lender_agreed_at__isnull=False,
        renter_agreed_at__isnull=True,
    ).select_related('user_passive', 'user_aggressive', 'order_passive__product')
    for txn in contract_pending_qs:
        deadline = txn.lender_agreed_at + timedelta(hours=24)
        if deadline <= now:
            continue
        if not _should_send_by_interval(txn.contract_counterparty_reminder_at, now, counterparty_every):
            continue

        countdown = _format_time_left(deadline - now)
        _send_system_alert(
            txn=txn,
            user_from=txn.user_passive,
            user_to=txn.user_aggressive,
            subject=f'Contract confirmation reminder {txn.transaction_reference}',
            description=(
                f'The lender has already confirmed this contract. Please confirm within the next {countdown} '
                f'(24-hour window from first signature).'
            ),
        )
        txn.contract_counterparty_reminder_at = now
        txn.save(update_fields=['contract_counterparty_reminder_at', 'amended'])
        contract_counterparty_sent += 1

    # Contract reminders: first signer (lender) still pending
    first_signer_qs = Transaction.objects.filter(
        transaction_status=Transaction.RENTAL_AGREED,
        lender_agreed_at__isnull=True,
    ).select_related('user_passive', 'user_aggressive', 'order_passive__product')
    for txn in first_signer_qs:
        if not _should_send_by_interval(txn.contract_first_signer_reminder_at, now, first_signer_every):
            continue

        _send_system_alert(
            txn=txn,
            user_from=txn.user_aggressive,
            user_to=txn.user_passive,
            subject=f'First signature reminder {txn.transaction_reference}',
            description=(
                'You are the first signer for this contract. Please sign to start the 24-hour confirmation window '
                'for the other party.'
            ),
        )
        txn.contract_first_signer_reminder_at = now
        txn.save(update_fields=['contract_first_signer_reminder_at', 'amended'])
        contract_first_signer_sent += 1

    # Return verification reminder to borrower after return PIN is generated
    return_qs = Transaction.objects.filter(
        transaction_status=Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION,
        return_handover_pin__isnull=False,
        return_handover_verified_at__isnull=True,
        return_handover_pin_generated_at__isnull=False,
    ).exclude(return_handover_pin='').select_related('user_passive', 'user_aggressive')
    for txn in return_qs:
        deadline = txn.return_handover_pin_generated_at + timedelta(hours=24)
        if deadline <= now:
            continue
        if not _should_send_by_interval(txn.return_verification_reminder_at, now, return_every):
            continue

        countdown = _format_time_left(deadline - now)
        _send_system_alert(
            txn=txn,
            user_from=txn.user_passive,
            user_to=txn.user_aggressive,
            subject=f'Return verification reminder {txn.transaction_reference}',
            description=(
                f'Return verification is pending. Please submit the return verification PIN within {countdown}.'
            ),
        )
        txn.return_verification_reminder_at = now
        txn.save(update_fields=['return_verification_reminder_at', 'amended'])
        return_verification_sent += 1

    # Feedback reminders to whichever party has not submitted feedback yet
    feedback_qs = Transaction.objects.filter(
        transaction_status__in=(Transaction.AWAITING_FEEDBACK, Transaction.FEEDBACK_ONE_SIDED),
        feedback_window_expires_at__isnull=False,
    ).select_related('user_passive', 'user_aggressive')
    for txn in feedback_qs:
        if txn.feedback_window_expires_at <= now:
            continue
        if not _should_send_by_interval(txn.feedback_reminder_at, now, feedback_every):
            continue

        lender_left = txn.feedbacks.filter(left_by=txn.user_passive).exists()
        renter_left = txn.feedbacks.filter(left_by=txn.user_aggressive).exists()

        recipients = []
        if not lender_left:
            recipients.append((txn.user_aggressive, txn.user_passive))
        if not renter_left:
            recipients.append((txn.user_passive, txn.user_aggressive))
        if not recipients:
            continue

        countdown = _format_time_left(txn.feedback_window_expires_at - now)
        for user_from, user_to in recipients:
            _send_system_alert(
                txn=txn,
                user_from=user_from,
                user_to=user_to,
                subject=f'Feedback reminder {txn.transaction_reference}',
                description=(
                    f'Please leave feedback for this transaction. Time left before auto-close: {countdown}.'
                ),
            )

        txn.feedback_reminder_at = now
        txn.save(update_fields=['feedback_reminder_at', 'amended'])
        feedback_sent += 1

    # Deposit review reminders:
    # - borrower receives the first reminder when lender proposes less than the full deposit
    # - lender receives reminders while borrower has contested and the lender has not responded
    deposit_qs = Transaction.objects.filter(
        transaction_status__in=(
            Transaction.RENTAL_RETURNED_DEPOSIT_PENDING,
            Transaction.RENTAL_RETURNED_DEPOSIT_CONTESTED,
        ),
        deposit_proposed_by_lender_at__isnull=False,
    ).select_related('user_passive', 'user_aggressive')
    for txn in deposit_qs:
        if not _should_send_by_interval(txn.deposit_reminder_at, now, deposit_review_every):
            continue

        lender_responded = bool(txn.deposit_resolution_notes and txn.transaction_status == txn.RENTAL_RETURNED_DEPOSIT_CONTESTED)
        borrower_responded = bool(txn.deposit_proposal_accepted_at)

        recipients = []
        if txn.transaction_status == Transaction.RENTAL_RETURNED_DEPOSIT_PENDING and not borrower_responded:
            recipients.append(
                (
                    txn.user_passive,
                    txn.user_aggressive,
                    'Deposit return proposal pending',
                    (
                        'The lender has proposed a deposit return outcome. Please respond by the end of today '
                        'or the case may be escalated for review.'
                    ),
                )
            )
        elif txn.transaction_status == Transaction.RENTAL_RETURNED_DEPOSIT_CONTESTED and not lender_responded:
            recipients.append(
                (
                    txn.user_aggressive,
                    txn.user_passive,
                    'Deposit contest pending',
                    (
                        'The borrower has contested the deposit outcome. Please respond by the end of today '
                        'or the case may be escalated for review.'
                    ),
                )
            )

        if not recipients:
            continue

        countdown = _format_end_of_day_notice(now)
        for user_from, user_to, subject_prefix, body in recipients:
            _send_system_alert(
                txn=txn,
                user_from=user_from,
                user_to=user_to,
                subject=f'{subject_prefix} {txn.transaction_reference}',
                description=f'{body} Time left today: {countdown}.',
            )

        txn.deposit_reminder_at = now
        txn.save(update_fields=['deposit_reminder_at', 'amended'])
        deposit_review_sent += 1

    result = {
        'contract_counterparty': contract_counterparty_sent,
        'contract_first_signer': contract_first_signer_sent,
        'return_verification': return_verification_sent,
        'feedback': feedback_sent,
        'deposit_review': deposit_review_sent,
    }
    logger.info('Pending action reminders sent: %s', result)
    return result


@shared_task
def escalate_overdue_disputes():
    """
    Escalate disputes that have passed their SLA without a staff decision.
    """
    now = timezone.now()
    candidates = DisputeCase.objects.filter(
        status__in=(DisputeCase.STATUS_OPEN, DisputeCase.STATUS_NEEDS_INFO, DisputeCase.STATUS_UNDER_REVIEW),
        sla_due_at__isnull=False,
        sla_due_at__lte=now,
    ).select_related('transaction', 'transaction__user_passive', 'transaction__user_aggressive')

    updated = 0
    for case in candidates:
        if case.status == DisputeCase.STATUS_ESCALATED:
            continue

        case.status = DisputeCase.STATUS_ESCALATED
        case.escalated_at = now
        case.resolution_notes = (
            f'{case.resolution_notes}\n'
            f'[SLA_ESCALATED] SLA deadline reached; dispute team review required.'
        ).strip()
        case.save(update_fields=['status', 'escalated_at', 'resolution_notes', 'amended'])

        txn = case.transaction
        txn.deposit_status = txn.DEPOSIT_MEDIATION
        txn.transaction_status = txn.DISPUTE_REQUESTED
        txn.deposit_resolution_notes = (
            f'{txn.deposit_resolution_notes}\n'
            f'[DISPUTE_SLA_ESCALATED] dispute_case={case.case_number}'
        ).strip()
        txn.save(update_fields=['deposit_status', 'transaction_status', 'deposit_resolution_notes', 'amended'])

        from .models import TransactionMessage

        for user_from, user_to in (
            (txn.user_passive, txn.user_aggressive),
            (txn.user_aggressive, txn.user_passive),
        ):
            TransactionMessage.objects.create(
                user_from=user_from,
                user_to=user_to,
                transaction=txn,
                subject=f'Dispute escalated {txn.transaction_reference}',
                description=(
                    'The dispute team SLA expired before a decision was recorded. '
                    'The dispute remains open and you should keep all evidence and messages on-platform.'
                ),
                include_admin=True,
                is_system_generated=True,
            )
        updated += 1

    return {'updated': updated}


@shared_task
def async_transfer_rental_proceeds(transaction_id):
    """Release rental proceeds to the lender after return handover is verified."""
    try:
        transaction = Transaction.objects.get(id=transaction_id)
    except Transaction.DoesNotExist:
        logger.error('Transaction %s not found for rental transfer', transaction_id)
        return {'ok': False, 'error': 'Transaction not found.'}
    if not transaction.return_handover_verified_at:
        return {'ok': False, 'error': 'Return handover is not verified.'}
    result = stripe_connect_service.transfer_rental_proceeds(transaction=transaction)
    _notify_settlement_parties(transaction, result, kind='rental')
    return result


@shared_task
def async_retry_stripe_settlement(settlement_id):
    """Retry only a previously failed Connect transfer using its stable idempotency key."""
    try:
        settlement = StripeSettlement.objects.select_related('transaction').get(id=settlement_id)
    except StripeSettlement.DoesNotExist:
        return {'ok': False, 'error': 'Settlement not found.'}
    if settlement.status != StripeSettlement.STATUS_FAILED:
        return {'ok': False, 'error': 'Only failed settlements can be retried.'}
    transaction = settlement.transaction
    if settlement.kind == StripeSettlement.KIND_RENTAL:
        if not transaction.return_handover_verified_at:
            return {'ok': False, 'error': 'Return handover is not verified.'}
        result = stripe_connect_service.transfer_rental_proceeds(transaction=transaction)
    else:
        result = stripe_connect_service.transfer_deposit_award(
        transaction=transaction,
        payment_intent_id=settlement.payment_intent_id or transaction.deposit_collection_reference,
        award_amount=settlement.gross_amount,
        )
    _notify_settlement_parties(transaction, result, kind=settlement.kind)
    return result


@shared_task
def async_confirm_card_setup(transaction_id, setup_intent_id, payment_method_id):
    """
    Async task to confirm Stripe card setup and run test hold.
    Updates transaction with card details and test hold results.
    """
    transaction = None
    try:
        transaction = Transaction.objects.get(id=transaction_id)
        logger.info(f'Starting async card setup confirmation for transaction {transaction.transaction_reference}')

        # Persist submitted Stripe identifiers early for visibility/debugging.
        transaction.stripe_setup_intent_id = setup_intent_id or ''
        transaction.stripe_payment_method_id = payment_method_id or ''
        transaction.save(update_fields=['stripe_setup_intent_id', 'stripe_payment_method_id', 'amended'])
        
        result = stripe_connect_service.confirm_card_setup(
            transaction=transaction,
            setup_intent_id=setup_intent_id,
            payment_method_id=payment_method_id,
        )
        
        if result.get('ok'):
            # Update transaction with successful card setup
            transaction.deposit_card_setup_status = result.get('card_setup_status', transaction.CARD_READY)
            transaction.deposit_cardholder_name = result.get('cardholder_name', '')
            transaction.deposit_card_brand = result.get('card_brand', '')[:20]
            transaction.deposit_card_funding = result.get('card_funding', '')[:20]
            transaction.deposit_card_last4 = result.get('card_last4', '')
            transaction.stripe_setup_intent_id = setup_intent_id
            transaction.stripe_payment_method_id = payment_method_id
            transaction.stripe_customer_id = result.get('stripe_customer_id', '')
            
            transaction.deposit_test_hold_status = result.get('test_hold_status', transaction.TEST_HOLD_SUCCESS)
            transaction.deposit_test_hold_amount = result.get('test_hold_amount', 0.30)
            transaction.deposit_test_hold_at = result.get('test_hold_at', timezone.now())
            transaction.deposit_test_hold_reference = result.get('test_hold_reference', '')
            
            transaction.save()
            PaymentMethod.objects.update_or_create(
                stripe_payment_method_id=payment_method_id,
                defaults={
                    'user': transaction.user_aggressive,
                    'stripe_setup_intent_id': setup_intent_id or '',
                    'card_brand': transaction.deposit_card_brand or 'Card',
                    'card_funding': transaction.deposit_card_funding or '',
                    'card_last4': transaction.deposit_card_last4 or 'xxxx',
                },
            )
            logger.info(f'Card setup confirmed for transaction {transaction.transaction_reference}')
        else:
            # Update transaction with failure status
            transaction.deposit_card_setup_status = transaction.CARD_FAILED
            transaction.deposit_test_hold_status = transaction.TEST_HOLD_FAILED
            transaction.save()
            logger.error(f'Card setup failed for transaction {transaction.transaction_reference}: {result.get("error")}')
            
    except Transaction.DoesNotExist:
        logger.error(f'Transaction {transaction_id} not found for card setup')
    except Exception as e:
        logger.exception(f'Async card setup failed: {str(e)}')
        if transaction is not None:
            transaction.deposit_card_setup_status = transaction.CARD_FAILED
            transaction.deposit_test_hold_status = transaction.TEST_HOLD_FAILED
            transaction.save(update_fields=['deposit_card_setup_status', 'deposit_test_hold_status', 'amended'])


@shared_task
def async_setup_deposit_card_and_test_hold(transaction_id, cardholder_name, card_brand, card_last4):
    """
    Async task to setup deposit card and run test hold with manual card details.
    """
    transaction = None
    try:
        transaction = Transaction.objects.get(id=transaction_id)
        logger.info(f'Starting async deposit card setup for transaction {transaction.transaction_reference}')
        
        result = stripe_connect_service.setup_deposit_card_and_test_hold(
            transaction=transaction,
            cardholder_name=cardholder_name,
            card_brand=card_brand,
            card_last4=card_last4,
        )
        
        if result.get('ok'):
            # Update transaction with card setup details
            transaction.deposit_card_setup_status = result.get('card_setup_status', transaction.CARD_READY)
            transaction.deposit_cardholder_name = result.get('cardholder_name', cardholder_name)
            transaction.deposit_card_brand = result.get('card_brand', card_brand.upper()[:20])
            transaction.deposit_card_funding = result.get('card_funding', '')[:20]
            transaction.deposit_card_last4 = result.get('card_last4', card_last4)
            
            transaction.deposit_test_hold_status = result.get('test_hold_status', transaction.TEST_HOLD_SUCCESS)
            transaction.deposit_test_hold_amount = result.get('test_hold_amount', 0.30)
            transaction.deposit_test_hold_at = result.get('test_hold_at', timezone.now())
            transaction.deposit_test_hold_reference = result.get('test_hold_reference', '')
            
            transaction.save()
            logger.info(f'Deposit card setup complete for transaction {transaction.transaction_reference}')
        else:
            transaction.deposit_card_setup_status = transaction.CARD_FAILED
            transaction.deposit_test_hold_status = transaction.TEST_HOLD_FAILED
            transaction.save()
            logger.error(f'Deposit card setup failed for transaction {transaction.transaction_reference}: {result.get("error")}')
            
    except Transaction.DoesNotExist:
        logger.error(f'Transaction {transaction_id} not found for deposit card setup')
    except Exception as e:
        logger.exception(f'Async deposit card setup failed: {str(e)}')
        if transaction is not None:
            transaction.deposit_card_setup_status = transaction.CARD_FAILED
            transaction.deposit_test_hold_status = transaction.TEST_HOLD_FAILED
            transaction.save(update_fields=['deposit_card_setup_status', 'deposit_test_hold_status', 'amended'])


@shared_task
def async_collect_deposit_hold(transaction_id):
    """
    Async task to collect full deposit hold authorization.
    """
    transaction = None
    try:
        transaction = Transaction.objects.get(id=transaction_id)
        logger.info(f'Starting async deposit collection for transaction {transaction.transaction_reference}')
        
        result = stripe_connect_service.collect_deposit_hold(transaction=transaction)
        
        if result.get('ok'):
            transaction.deposit_collection_status = result.get('collection_status', transaction.COLLECT_SUCCESS)
            transaction.deposit_collection_requested_at = result.get('collection_requested_at', timezone.now())
            transaction.deposit_collection_reference = result.get('collection_reference', '')
            stripe_customer_id = (result.get('stripe_customer_id') or '').strip()
            if stripe_customer_id:
                transaction.stripe_customer_id = stripe_customer_id
            
            update_fields = [
                'deposit_collection_status',
                'deposit_collection_requested_at',
                'deposit_collection_reference',
                'amended',
            ]
            if stripe_customer_id:
                update_fields.append('stripe_customer_id')

            payment_intent_status = (result.get('payment_intent_status') or '').strip()
            if payment_intent_status:
                status_note = f'[STRIPE_HOLD] status={payment_intent_status} ref={transaction.deposit_collection_reference}'
                existing_notes = (transaction.deposit_resolution_notes or '').strip()
                if status_note not in existing_notes:
                    transaction.deposit_resolution_notes = f'{existing_notes}\n{status_note}'.strip()
                    update_fields.append('deposit_resolution_notes')

            transaction.save(update_fields=update_fields)
            transaction.ensure_checkout_pin()
            logger.info(f'Deposit collection complete for transaction {transaction.transaction_reference}')
        else:
            transaction.deposit_collection_status = transaction.COLLECT_FAILED
            transaction.save()
            logger.error(f'Deposit collection failed for transaction {transaction.transaction_reference}: {result.get("error")}')
            record_site_failure(
                'Deposit hold failed',
                details=f'Deposit hold failed for transaction {transaction.transaction_reference}.',
                context={
                    'transaction_id': transaction.id,
                    'transaction_reference': transaction.transaction_reference,
                    'error': result.get('error', ''),
                    'provider': result.get('provider', 'stripe'),
                },
            )
            _notify_payment_failure_parties(transaction, result.get('error', ''), point='deposit hold')
            
    except Transaction.DoesNotExist:
        logger.error(f'Transaction {transaction_id} not found for deposit collection')
    except Exception as e:
        logger.exception(f'Async deposit collection failed: {str(e)}')
        if transaction is not None:
            transaction.deposit_collection_status = transaction.COLLECT_FAILED
            transaction.save(update_fields=['deposit_collection_status', 'amended'])
            record_site_failure(
                'Deposit hold task exception',
                details=f'Exception while collecting deposit hold for transaction {transaction.transaction_reference}.',
                exception=e,
                context={'transaction_id': transaction.id, 'transaction_reference': transaction.transaction_reference},
            )
            _notify_payment_failure_parties(transaction, str(e), point='deposit hold')


@shared_task
def async_resolve_deposit_hold(transaction_id, return_amount):
    """
    Async task to settle deposit hold after agreed return amount.
    """
    transaction = None
    try:
        transaction = Transaction.objects.get(id=transaction_id)
        logger.info(
            'Starting async deposit settlement for transaction %s (return_amount=%s)',
            transaction.transaction_reference,
            return_amount,
        )

        result = stripe_connect_service.resolve_deposit_hold(
            transaction=transaction,
            return_amount=return_amount,
        )

        if result.get('ok'):
            action = (result.get('resolution_action') or '').strip()
            resolution_ref = (result.get('resolution_reference') or '').strip()
            charged_amount = float(result.get('charged_amount') or 0)
            returned_amount = float(result.get('returned_amount') or 0)

            if result.get('refund_pending'):
                settlement_note = (
                    f'[STRIPE_REFUND_PENDING] refund_status={result.get("refund_status", "pending")} '
                    f'refund={resolution_ref} award={charged_amount:.2f}'
                )
                existing_notes = (transaction.deposit_resolution_notes or '').strip()
                if settlement_note not in existing_notes:
                    transaction.deposit_resolution_notes = f'{existing_notes}\n{settlement_note}'.strip()
                    transaction.save(update_fields=['deposit_resolution_notes', 'amended'])
                logger.info(
                    'Deposit refund pending for transaction %s; lender transfer deferred.',
                    transaction.transaction_reference,
                )
                return result

            settlement_note = (
                f'[STRIPE_SETTLEMENT] action={action} charged={charged_amount:.2f} '
                f'returned={returned_amount:.2f} ref={resolution_ref}'
            )
            existing_notes = (transaction.deposit_resolution_notes or '').strip()
            if settlement_note not in existing_notes:
                transaction.deposit_resolution_notes = f'{existing_notes}\n{settlement_note}'.strip()

            transaction.save(update_fields=['deposit_resolution_notes', 'amended'])
            # Record every final deposit outcome in the ledger. A full release
            # creates a zero-value settlement and deliberately no lender transfer.
            transfer_result = stripe_connect_service.transfer_deposit_award(
                transaction=transaction,
                payment_intent_id=transaction.deposit_collection_reference,
                award_amount=charged_amount,
            )
            if not transfer_result.get('ok'):
                logger.error(
                    'Deposit award transfer failed for transaction %s: %s',
                    transaction.transaction_reference, transfer_result.get('error'),
                )
            _notify_settlement_parties(transaction, transfer_result, kind='deposit')
            logger.info('Deposit settlement complete for transaction %s', transaction.transaction_reference)
        else:
            logger.error(
                'Deposit settlement failed for transaction %s: %s',
                transaction.transaction_reference,
                result.get('error'),
            )
    except Transaction.DoesNotExist:
        logger.error(f'Transaction {transaction_id} not found for deposit settlement')
    except Exception as e:
        logger.exception(f'Async deposit settlement failed: {str(e)}')


@shared_task
def async_transfer_deposit_award(transaction_id, award_amount):
    """Transfer a lender deposit award after Stripe confirms its refund succeeded."""
    try:
        transaction = Transaction.objects.get(id=transaction_id)
        result = stripe_connect_service.transfer_deposit_award(
            transaction=transaction,
            payment_intent_id=transaction.deposit_collection_reference,
            award_amount=award_amount,
        )
        if not result.get('ok'):
            logger.error(
                'Deposit award transfer failed for transaction %s: %s',
                transaction.transaction_reference,
                result.get('error'),
            )
        _notify_settlement_parties(transaction, result, kind='deposit')
        return result
    except Transaction.DoesNotExist:
        logger.error('Transaction %s not found for deposit award transfer', transaction_id)
        return {'ok': False, 'error': 'Transaction not found.'}
    except Exception as exc:
        logger.exception('Async deposit award transfer failed: %s', exc)
        return {'ok': False, 'error': str(exc)}


@shared_task
def getUserTransactions(user_id):
    """Placeholder for future payment/deposit provider sync."""
    logger.info('Payment provider sync placeholder called for user_id=%s', user_id)
    return {'status': 'placeholder', 'user_id': user_id}


@shared_task
def createNewTransaction(txn_id):
    """Placeholder for future payment/deposit provider transaction setup."""
    logger.info('Payment provider create placeholder called for txn_id=%s', txn_id)
    return {'status': 'placeholder', 'transaction_id': txn_id}


@shared_task
def process_transaction_message_image(image_id):
    """
    Async task to process and resize transaction message images.
    Handles RGBA conversion, resizing, and JPEG compression.
    """
    from .models import TransactionMessageImage
    from PIL import Image
    from io import BytesIO
    from django.core.files.uploadedfile import InMemoryUploadedFile
    import sys
    
    try:
        image_obj = TransactionMessageImage.objects.get(id=image_id)
        
        if not image_obj.image:
            logger.warning(f'TransactionMessageImage {image_id} has no image to process')
            return
        
        # Open the image
        im = Image.open(image_obj.image)
        output = BytesIO()
        fill_color = 'white'
        
        # Convert RGBA to RGB
        if im.mode in ('RGBA', 'LA'):
            background = Image.new(im.mode[:-1], im.size, fill_color)
            background.paste(im, im.split()[-1])
            im = background
        
        # Resize if too large
        max_h = 1600
        if im.size[0] > max_h:
            ratio = im.size[0] / max_h
            v_height = im.size[1] / ratio
            im = im.resize((max_h, int(v_height)))
        
        max_v = 1600
        if im.size[1] > max_v:
            ratio = im.size[1] / max_v
            h_height = im.size[0] / ratio
            im = im.resize((int(h_height), max_v))
        
        # Save as JPEG
        im.save(output, format='JPEG', quality=100)
        output.seek(0)
        
        # Update the image field
        filename = f"{image_obj.image.name.split('.')[0]}.jpg"
        image_obj.image = InMemoryUploadedFile(
            output, 'ImageField', filename, 'image/jpeg', sys.getsizeof(output), None
        )
        
        # Save without triggering image processing again
        image_obj._skip_image_processing = True
        image_obj.save()
        
        logger.info(f'Successfully processed TransactionMessageImage {image_id}')
    except TransactionMessageImage.DoesNotExist:
        logger.error(f'TransactionMessageImage {image_id} not found')
    except Exception as e:
        logger.exception(f'Error processing TransactionMessageImage {image_id}: {str(e)}')


@shared_task
def send_new_message_push_notification(message_id):
    from mobile_api.models import MobileDevice
    from .models import TransactionMessage

    credentials, project_id = _load_fcm_http_v1_credentials()
    if not credentials or not project_id:
        return {'ok': False, 'reason': 'missing_fcm_http_v1_config'}

    try:
        credentials.refresh(GoogleAuthRequest())
    except Exception:
        logger.exception('Unable to refresh Firebase OAuth token for message_id=%s', message_id)
        return {'ok': False, 'reason': 'fcm_oauth_refresh_failed'}

    endpoint = 'https://fcm.googleapis.com/v1/projects/{}/messages:send'.format(
        urllib_parse.quote(project_id, safe='')
    )

    try:
        message = TransactionMessage.objects.select_related('transaction', 'user_to').get(id=message_id)
    except TransactionMessage.DoesNotExist:
        logger.warning('TransactionMessage not found for push send: %s', message_id)
        return {'ok': False, 'reason': 'message_not_found'}

    notification_type = 'transaction_message'
    if message.transaction and message.transaction.transaction_status == message.transaction.RENTAL_ENQUIRY:
        notification_type = 'transaction_enquiry'

    devices = MobileDevice.objects.filter(user=message.user_to, active=True, notify_in_app_alerts=True)
    if notification_type == 'transaction_enquiry':
        devices = devices.filter(notify_transaction_enquiry=True)
    else:
        devices = devices.filter(notify_transaction_messages=True)

    recipient_tokens = list(devices.values_list('token', flat=True))
    if not recipient_tokens:
        return {'ok': True, 'sent': 0, 'reason': 'no_active_tokens'}

    tx_ref = message.transaction.transaction_reference if message.transaction else ''
    item_name = ''
    if message.transaction and message.transaction.order_passive and message.transaction.order_passive.product:
        item_name = message.transaction.order_passive.product.name
    title = (message.subject or '').strip() or item_name or 'New message'
    body = (message.description or '').strip() or 'You have a new message in rentalution.'

    headers = {
        'Content-Type': 'application/json; UTF-8',
        'Authorization': 'Bearer {}'.format(credentials.token),
    }

    invalid_tokens = []
    sent_count = 0
    failed_count = 0
    for token in recipient_tokens:
        payload = {
            'message': {
                'token': token,
                'notification': {
                    'title': title,
                    'body': body[:180],
                },
                'data': {
                    'type': 'transaction_message',
                    'notification_type': notification_type,
                    'transaction_reference': tx_ref,
                    'message_id': str(message.id),
                },
                'android': {
                    'priority': 'high',
                },
                'apns': {
                    'headers': {
                        'apns-priority': '10',
                    },
                },
            }
        }

        request = urllib_request.Request(
            endpoint,
            data=json.dumps(payload).encode('utf-8'),
            headers=headers,
            method='POST',
        )

        try:
            with urllib_request.urlopen(request, timeout=10):
                sent_count += 1
        except urllib_error.HTTPError as exc:
            failed_count += 1
            raw_body = ''
            parsed_error = {}
            try:
                raw_body = exc.read().decode('utf-8')
                parsed_error = json.loads(raw_body)
            except Exception:
                parsed_error = {}

            if _is_invalid_fcm_token_error(parsed_error):
                invalid_tokens.append(token)
                continue

            logger.warning(
                'FCM HTTP error for message_id=%s token=%s status=%s body=%s',
                message_id,
                token[:12],
                exc.code,
                raw_body[:500],
            )
        except Exception:
            failed_count += 1
            logger.exception('Unexpected FCM error for message_id=%s', message_id)

    if invalid_tokens:
        MobileDevice.objects.filter(token__in=set(invalid_tokens)).update(active=False)

    return {
        'ok': True,
        'sent': sent_count,
        'failed': failed_count,
        'invalid_token_count': len(invalid_tokens),
    }


@shared_task(bind=True, queue='video', acks_late=True, reject_on_worker_lost=True, time_limit=360)
def generate_video_preview(self, evidence_id):
    from .models import TransactionMessageImage
    if (self.request.delivery_info or {}).get('redelivered'):
        TransactionMessageImage.objects.filter(pk=evidence_id, preview_status='processing').update(preview_status='pending')
    from .video import generate_preview
    return generate_preview(evidence_id)
