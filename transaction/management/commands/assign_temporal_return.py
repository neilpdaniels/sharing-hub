from django.core.management.base import BaseCommand, CommandError
from django.db import transaction as db_transaction

from transaction.models import Transaction, WorkflowEvent


def assign_return(transaction_id):
    with db_transaction.atomic():
        txn = Transaction.objects.select_for_update().get(pk=transaction_id)
        if txn.temporal_return_owned:
            return False
        if txn.transaction_status not in (txn.RENTAL_ONGOING, txn.RENTAL_RETURN_DAY_AWAITING_VERIFICATION) or not txn.rental_end_date:
            raise ValueError('Only an active rental with a return date can be assigned.')
        txn.temporal_return_owned = True
        txn.save(update_fields=['temporal_return_owned', 'amended'])
        WorkflowEvent.objects.create(transaction=txn, event_type='return.workflow.start')
        return True


class Command(BaseCommand):
    help = 'Assign an active rental return to Temporal and enqueue its workflow start.'

    def add_arguments(self, parser):
        parser.add_argument('transaction_id', type=int)

    def handle(self, *args, **options):
        try:
            assigned = assign_return(options['transaction_id'])
        except (Transaction.DoesNotExist, ValueError) as exc:
            raise CommandError(str(exc) or 'Transaction not found.') from exc
        message = 'Workflow start queued.' if assigned else 'This return is already assigned to Temporal.'
        self.stdout.write(self.style.SUCCESS(message))
