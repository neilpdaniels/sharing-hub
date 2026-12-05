import asyncio
import os
import time
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connections
from django.db.models import F
from django.utils import timezone
from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy

from transaction.models import WorkflowEvent
from temporalio.exceptions import WorkflowAlreadyStartedError

from transaction.temporal_workflows import RentalReturnWorkflow, RentalAgreementWorkflow


def update_event(event_id, **fields):
    close_old_connections()
    try:
        return WorkflowEvent.objects.filter(pk=event_id, delivered_at__isnull=True).update(**fields)
    finally:
        connections.close_all()


class Command(BaseCommand):
    help = 'Deliver a batch of pending transaction events to Temporal.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--watch', action='store_true', help='Keep polling for pending events.')
        parser.add_argument('--adopt', action='store_true', help='Queue eligible agreements and returns while watching.')

    def handle(self, *args, **options):
        if options['limit'] < 1:
            raise CommandError('--limit must be greater than zero')
        while True:
            try:
                if options['adopt']:
                    from transaction.tasks import assign_active_returns_to_temporal, assign_agreements_to_temporal
                    assign_agreements_to_temporal.run()
                    assign_active_returns_to_temporal.run()
                events = list(WorkflowEvent.objects.filter(delivered_at__isnull=True).order_by('attempts', 'id')[:options['limit']])
                if events:
                    asyncio.run(self.deliver(events))
                elif not options['watch']:
                    self.stdout.write('No pending events.')
            except Exception as exc:
                if not options['watch']:
                    raise
                close_old_connections()
                self.stderr.write(f'Temporal delivery failed; retrying: {exc}')
            if not options['watch']:
                return
            time.sleep(10)

    async def deliver(self, events):
        from asgiref.sync import sync_to_async

        address = os.environ.get('TEMPORAL_ADDRESS', 'localhost:7233')
        namespace = os.environ.get('TEMPORAL_NAMESPACE', 'default')
        task_queue = os.environ.get('TEMPORAL_TASK_QUEUE', 'rentalution-observer')
        client = await Client.connect(address, namespace=namespace)
        failures = 0
        for event in events:
            message = {
                'event_id': str(event.event_id),
                'event_type': event.event_type,
                'payload': event.payload,
            }
            try:
                if event.event_type in ('agreement.workflow.start', 'agreement.changed'):
                    try:
                        kwargs = {}
                        if event.event_type == 'agreement.changed':
                            kwargs = {'start_signal': 'record_event', 'start_signal_args': [message]}
                        await client.start_workflow(
                            RentalAgreementWorkflow.run, event.transaction_id,
                            id=f'rental-agreement-{event.transaction_id}', task_queue=task_queue,
                            id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                            rpc_timeout=timedelta(seconds=10), **kwargs,
                        )
                    except WorkflowAlreadyStartedError:
                        pass
                elif event.event_type in ('return.workflow.start', 'return.reported_missing'):
                    try:
                        kwargs = {}
                        if event.event_type == 'return.reported_missing':
                            kwargs = {'start_signal': 'record_event', 'start_signal_args': [message]}
                        await client.start_workflow(
                            RentalReturnWorkflow.run, event.transaction_id,
                            id=f'rental-return-{event.transaction_id}', task_queue=task_queue,
                            id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                            rpc_timeout=timedelta(seconds=10), **kwargs,
                        )
                    except WorkflowAlreadyStartedError:
                        pass
                else:
                    raise ValueError(f'Unknown workflow event type: {event.event_type}')
            except Exception as exc:
                failures += 1
                await sync_to_async(update_event)(event.pk,
                    attempts=F('attempts') + 1, last_error=str(exc)[:2000],
                )
                self.stderr.write(f'Event {event.event_id} failed: {exc}')
                continue
            await sync_to_async(update_event)(event.pk,
                attempts=F('attempts') + 1, delivered_at=timezone.now(), last_error='',
            )
            self.stdout.write(f'Delivered event {event.event_id}')
        if failures:
            raise CommandError(f'{failures} event(s) remain pending for retry.')
