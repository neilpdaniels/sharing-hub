from django.test import SimpleTestCase
from unittest import IsolatedAsyncioTestCase

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from transaction.temporal_workflows import RentalEventObserver


class RentalEventObserverTests(SimpleTestCase):
    def test_duplicate_delivery_is_recorded_once(self):
        observer = RentalEventObserver()
        event = {'event_id': 'event-1', 'event_type': 'return.reported_missing', 'payload': {}}

        observer.record_event(event)
        observer.record_event(event)

        self.assertEqual(observer.recorded_events(), [event])


class RentalEventObserverIntegrationTests(IsolatedAsyncioTestCase):
    async def test_worker_records_and_deduplicates_signals(self):
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            async with Worker(environment.client, task_queue='observer-test', workflows=[RentalEventObserver]):
                handle = await environment.client.start_workflow(
                    RentalEventObserver.run, 7, id='observer-test-7', task_queue='observer-test',
                )
                event = {'event_id': 'event-1', 'event_type': 'return.reported_missing', 'payload': {}}
                await handle.signal(RentalEventObserver.record_event, event)
                await handle.signal(RentalEventObserver.record_event, event)
                self.assertEqual(await handle.query(RentalEventObserver.recorded_events), [event])
                await handle.cancel()
