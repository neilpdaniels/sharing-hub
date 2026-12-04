from django.test import SimpleTestCase
from unittest import IsolatedAsyncioTestCase
from datetime import timedelta

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from transaction.temporal_workflows import RentalEventObserver, ReturnDeadlineObserver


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

    async def test_return_deadline_waits_for_warning_and_grace_period(self):
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            async with Worker(environment.client, task_queue='deadline-test', workflows=[ReturnDeadlineObserver]):
                now = await environment.get_current_time()
                handle = await environment.client.start_workflow(
                    ReturnDeadlineObserver.run,
                    args=[(now + timedelta(minutes=5)).isoformat(), (now + timedelta(minutes=10)).isoformat()],
                    id='deadline-test-1', task_queue='deadline-test',
                )
                await environment.sleep(timedelta(minutes=6))
                self.assertEqual(await handle.query(ReturnDeadlineObserver.current_state), 'warning_due')
                await environment.sleep(timedelta(minutes=149))
                self.assertEqual(await handle.result(), 'resolution_due')

    async def test_missing_report_before_deadline_stops_resolution(self):
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            async with Worker(environment.client, task_queue='deadline-test', workflows=[ReturnDeadlineObserver]):
                now = await environment.get_current_time()
                handle = await environment.client.start_workflow(
                    ReturnDeadlineObserver.run,
                    args=[(now + timedelta(minutes=5)).isoformat(), (now + timedelta(minutes=155)).isoformat()],
                    id='deadline-test-2', task_queue='deadline-test',
                )
                await environment.sleep(timedelta(minutes=6))
                await handle.signal(ReturnDeadlineObserver.report_missing)
                self.assertEqual(await handle.result(), 'missing_reported')
