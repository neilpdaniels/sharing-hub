from datetime import datetime, time, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

from django.db import close_old_connections, connections
from django.db import transaction as db_transaction
from django.utils import timezone
from temporalio import activity

from .models import PaymentAttempt, Transaction


UK = ZoneInfo('Europe/London')
ACTIVE = (Transaction.RENTAL_ONGOING, Transaction.RENTAL_RETURN_DAY_AWAITING_VERIFICATION)


def manage_database_connections(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        if not activity.in_activity():
            return function(*args, **kwargs)
        close_old_connections()
        try:
            return function(*args, **kwargs)
        finally:
            connections.close_all()
    return wrapped


@activity.defn
@manage_database_connections
def check_agreement_deadline(transaction_id: int) -> dict:
    from .models import TransactionMessage
    from .tasks import _send_system_alert

    with db_transaction.atomic():
        txn = Transaction.objects.select_for_update().get(pk=transaction_id)
        if txn.transaction_status != txn.RENTAL_AGREED or txn.renter_agreed_at:
            return {'active': False}
        now = timezone.now()
        deadline = txn.get_contract_deadline()
        if deadline and now >= deadline:
            subject = f'Agreement confirmation expired {txn.transaction_reference} {deadline.isoformat()}'
            if not TransactionMessage.objects.filter(transaction=txn, user_to=txn.user_passive, subject=subject).exists():
                action = ('Confirm that collection did not happen or contact support to change the dates.'
                          if txn.rental_start_date and txn.workflow_today() > txn.rental_start_date
                          else 'You can re-send the agreement for the borrower to confirm.')
                _send_system_alert(txn=txn, user_from=txn.user_aggressive, user_to=txn.user_passive,
                                   subject=subject, description=f'The borrower confirmation deadline has passed. {action}')
        next_check = min(deadline, now + timedelta(hours=1)) if deadline and deadline > now else now + timedelta(hours=1)
        return {'active': True, 'wait_until': next_check.isoformat()}


@activity.defn
@manage_database_connections
def prepare_return_warning(transaction_id: int) -> dict:
    from .tasks import _send_system_alert

    with db_transaction.atomic():
        txn = Transaction.objects.select_for_update().get(pk=transaction_id)
        if not txn.temporal_return_owned or txn.transaction_status not in ACTIVE or not txn.rental_end_date:
            return {'active': False}
        warning = datetime.combine(txn.rental_end_date, time(21), tzinfo=UK)
        deadline = datetime.combine(txn.rental_end_date, time(23, 30), tzinfo=UK)
        now = timezone.now()
        if now < warning:
            return {'active': True, 'wait_until': warning.isoformat()}
        if txn.return_auto_resolution_eod_alert_at is None:
            deadline = max(deadline, now + timedelta(minutes=150))
            display = timezone.localtime(deadline, UK).strftime('%d %b %Y at %H:%M')
            _send_system_alert(
                txn=txn, user_from=txn.user_aggressive, user_to=txn.user_passive,
                subject=f'Return check needed {txn.transaction_reference}',
                description=(f'Please report a missing return or other problem by {display} UK time. '
                             'After this deadline we will presume the item was returned and begin returning the deposit.'),
            )
            txn.return_auto_resolution_eod_alert_at = now
            txn.save(update_fields=['return_auto_resolution_eod_alert_at', 'amended'])
        deadline = max(deadline, txn.return_auto_resolution_eod_alert_at + timedelta(minutes=150))
        return {'active': True, 'deadline': deadline.isoformat()}


@activity.defn
@manage_database_connections
def begin_return_resolution(transaction_id: int) -> str:
    with db_transaction.atomic():
        txn = Transaction.objects.select_for_update().get(pk=transaction_id)
        if not txn.temporal_return_owned:
            return 'stopped'
        if txn.return_auto_resolved_at:
            return 'settle' if txn.deposit > 0 and txn.deposit_status != txn.DEPOSIT_RETURNED_FULL else 'done'
        if txn.transaction_status not in ACTIVE or not txn.rental_end_date or not txn.return_auto_resolution_eod_alert_at:
            return 'stopped'
        deadline = max(datetime.combine(txn.rental_end_date, time(23, 30), tzinfo=UK),
                       txn.return_auto_resolution_eod_alert_at + timedelta(minutes=150))
        if timezone.now() < deadline:
            return 'retry_warning'
        txn.prev_transaction_status = txn.transaction_status
        txn.transaction_status = txn.RENTAL_RETURNED_DEPOSIT_PENDING if txn.deposit > 0 else txn.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK
        txn.deposit_status = txn.DEPOSIT_PENDING if txn.deposit > 0 else txn.DEPOSIT_RETURNED_FULL
        txn.deposit_proposed_return_amount = txn.deposit
        txn.return_auto_resolved_at = timezone.now()
        txn.deposit_resolution_notes = '\n'.join(filter(None, [txn.deposit_resolution_notes, '[AUTO_RETURN_PENDING]']))
        txn.save(update_fields=['prev_transaction_status', 'transaction_status', 'deposit_status',
                                'deposit_proposed_return_amount', 'return_auto_resolved_at',
                                'deposit_resolution_notes', 'amended'])
        return 'settle' if txn.deposit > 0 else 'done'


@activity.defn
@manage_database_connections
def settle_return_deposit(transaction_id: int) -> str:
    from .stripe_connect import stripe_connect_service

    txn = Transaction.objects.get(pk=transaction_id)
    if not txn.temporal_return_owned or not txn.return_auto_resolved_at:
        return 'stopped'
    if txn.deposit_status == txn.DEPOSIT_RETURNED_FULL:
        return 'done'
    if txn.transaction_status != txn.RENTAL_RETURNED_DEPOSIT_PENDING or txn.deposit_status != txn.DEPOSIT_PENDING:
        return 'stopped'
    existing_refund = txn.payment_attempts.filter(
        failure_point=PaymentAttempt.POINT_DEPOSIT_SETTLEMENT,
        stripe_object_id__startswith='re_',
    ).order_by('-created_at').first()
    if existing_refund:
        context = existing_refund.context or {}
        if (float(context.get('award_amount', -1)) != 0 or
                round(float(context.get('refund_amount', -1)), 2) != round(float(txn.deposit), 2)):
            raise RuntimeError('Existing pending refund does not match the full deposit return; review required')
        stripe, error = stripe_connect_service._load_stripe_client()
        if error:
            raise RuntimeError(error.get('error', 'Stripe is unavailable'))
        refund = stripe.Refund.retrieve(existing_refund.stripe_object_id)
        status = (getattr(refund, 'status', '') or '').lower()
        if status != 'succeeded':
            raise RuntimeError(f'Stripe refund {existing_refund.stripe_object_id} is {status or "pending"}')
        result = {'ok': True, 'returned_amount': context['refund_amount']}
    else:
        result = stripe_connect_service.resolve_deposit_hold(transaction=txn, return_amount=txn.deposit)
    if not result.get('ok') or result.get('refund_pending'):
        raise RuntimeError(result.get('error') or 'Stripe refund is still pending')
    if round(float(result.get('returned_amount', 0)), 2) != round(float(txn.deposit), 2):
        raise RuntimeError('Stripe did not confirm the full deposit amount was returned')
    with db_transaction.atomic():
        txn = Transaction.objects.select_for_update().get(pk=transaction_id)
        if (txn.temporal_return_owned and txn.return_auto_resolved_at
                and txn.transaction_status == txn.RENTAL_RETURNED_DEPOSIT_PENDING
                and txn.deposit_status == txn.DEPOSIT_PENDING):
            txn.deposit_status = txn.DEPOSIT_RETURNED_FULL
            txn.prev_transaction_status = txn.transaction_status
            txn.transaction_status = txn.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK
            txn.deposit_proposal_accepted_at = timezone.now()
            txn.save(update_fields=['deposit_status', 'prev_transaction_status', 'transaction_status',
                                    'deposit_proposal_accepted_at', 'amended'])
    return 'done'
