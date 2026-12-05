from django.core.management.base import BaseCommand, CommandError
from django.db import transaction as db_transaction

from transaction.models import Transaction, WorkflowEvent


def assign_agreement(transaction_id):
    with db_transaction.atomic():
        txn = Transaction.objects.select_for_update().get(pk=transaction_id)
        if txn.transaction_status != txn.RENTAL_AGREED or txn.renter_agreed_at:
            raise ValueError('Only an agreement awaiting borrower confirmation can be assigned.')
        _, created = WorkflowEvent.objects.get_or_create(transaction=txn, event_type='agreement.workflow.start')
        return created


class Command(BaseCommand):
    help = 'Queue a Temporal agreement workflow for an existing agreement.'

    def add_arguments(self, parser):
        parser.add_argument('transaction_id', type=int)

    def handle(self, *args, **options):
        try:
            assigned = assign_agreement(options['transaction_id'])
        except (Transaction.DoesNotExist, ValueError) as exc:
            raise CommandError(str(exc) or 'Transaction not found.') from exc
        self.stdout.write('Agreement workflow queued.' if assigned else 'Agreement workflow is already queued.')
