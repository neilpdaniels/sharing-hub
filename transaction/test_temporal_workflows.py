import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread

from django.contrib.auth.models import User
from django.db import close_old_connections, connection, transaction as db_transaction
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from datetime import timedelta

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker
from temporalio import activity
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy

from transaction.temporal_workflows import RentalEventObserver, ReturnDeadlineObserver, RentalReturnWorkflow, RentalAgreementWorkflow
from transaction.temporal_activities import prepare_return_warning, begin_return_resolution, settle_return_deposit
from transaction.models import Transaction
from common.models import Category, Product


class RentalEventObserverTests(SimpleTestCase):
    def test_duplicate_delivery_is_recorded_once(self):
        observer = RentalEventObserver()
        event = {'event_id': 'event-1', 'event_type': 'return.reported_missing', 'payload': {}}

        observer.record_event(event)
        observer.record_event(event)

        self.assertEqual(observer.recorded_events(), [event])


class RentalEventObserverIntegrationTests(IsolatedAsyncioTestCase):
    async def test_agreement_signal_rechecks_confirmation(self):
        calls = []
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            now = await environment.get_current_time()

            @activity.defn(name='check_agreement_deadline')
            async def check(transaction_id: int) -> dict:
                calls.append(transaction_id)
                if len(calls) == 1:
                    return {'active': True, 'wait_until': (now + timedelta(hours=1)).isoformat()}
                return {'active': False}

            async with Worker(environment.client, task_queue='agreement-test',
                              workflows=[RentalAgreementWorkflow], activities=[check]):
                handle = await environment.client.start_workflow(
                    RentalAgreementWorkflow.run, 42, id='agreement-test-42', task_queue='agreement-test',
                )
                await handle.signal(RentalAgreementWorkflow.record_event, {
                    'event_id': 'confirmation-1', 'event_type': 'agreement.changed', 'payload': {},
                })
                self.assertEqual(await handle.result(), 'agreement_finished')
            self.assertEqual(calls, [42, 42])

    async def test_missing_report_wakes_the_actual_return_workflow(self):
        calls = []
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            now = await environment.get_current_time()

            @activity.defn(name='prepare_return_warning')
            async def warning(transaction_id: int) -> dict:
                calls.append(transaction_id)
                if len(calls) == 1:
                    return {'active': True, 'wait_until': (now + timedelta(days=7)).isoformat()}
                return {'active': False}

            async with Worker(environment.client, task_queue='wake-return-test',
                              workflows=[RentalReturnWorkflow], activities=[warning]):
                handle = await environment.client.start_workflow(
                    RentalReturnWorkflow.run, 42, id='wake-return-test-42', task_queue='wake-return-test',
                )
                await handle.signal(RentalReturnWorkflow.record_event, {
                    'event_id': 'report-1', 'event_type': 'return.reported_missing', 'payload': {},
                })
                self.assertEqual(await handle.result(), 'stopped')
            self.assertEqual(calls, [42, 42])

    async def test_signal_with_start_retries_do_not_duplicate_events(self):
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            async with Worker(environment.client, task_queue='signal-start-test', workflows=[RentalEventObserver]):
                event = {'event_id': 'retry-1', 'event_type': 'return.reported_missing', 'payload': {}}
                for _ in range(2):
                    handle = await environment.client.start_workflow(
                        RentalEventObserver.run, 7, id='signal-start-test-7', task_queue='signal-start-test',
                        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                        start_signal='record_event', start_signal_args=[event],
                    )
                self.assertEqual(await handle.query(RentalEventObserver.recorded_events), [event])
                await handle.cancel()

    async def test_return_workflow_runs_warning_resolution_and_settlement(self):
        calls = []
        async with await WorkflowEnvironment.start_time_skipping() as environment:
            now = await environment.get_current_time()

            @activity.defn(name='prepare_return_warning')
            async def warning(transaction_id: int) -> dict:
                calls.append(('warning', transaction_id))
                return {'active': True, 'deadline': (now + timedelta(minutes=2)).isoformat()}

            @activity.defn(name='begin_return_resolution')
            async def resolve(transaction_id: int) -> str:
                calls.append(('resolve', transaction_id))
                return 'settle'

            @activity.defn(name='settle_return_deposit')
            async def settle(transaction_id: int) -> str:
                calls.append(('settle', transaction_id))
                return 'done'

            async with Worker(environment.client, task_queue='live-return-test',
                              workflows=[RentalReturnWorkflow], activities=[warning, resolve, settle]):
                result = await environment.client.execute_workflow(
                    RentalReturnWorkflow.run, 42, id='live-return-test-42', task_queue='live-return-test',
                )
            self.assertEqual(result, 'done')
            self.assertEqual(calls, [('warning', 42), ('resolve', 42), ('settle', 42)])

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


class RentalReturnDatabaseIntegrationTests(TransactionTestCase):
    def _booking(self, deposit):
        lender = User.objects.create_user(username='temporal-integration-lender')
        renter = User.objects.create_user(username='temporal-integration-renter')
        category = Category.objects.create(title='Temporal integration')
        product = Product.objects.create(category_id=category, name='Integration item')
        return Transaction.objects.create(
            user_passive=lender, user_aggressive=renter, product=product,
            transaction_status=Transaction.RENTAL_ONGOING,
            prev_transaction_status=Transaction.RENTAL_AGREED,
            rental_start_date=timezone.localdate() - timedelta(days=3),
            rental_end_date=timezone.localdate() - timedelta(days=1),
            return_auto_resolution_eod_alert_at=timezone.now() - timedelta(days=1),
            temporal_return_owned=True, price=10, deposit=deposit,
            current_spot_value=10, price_as_pct_spot_value=100,
        )

    def _run_workflow(self, txn):
        async def run_workflow():
            async with await WorkflowEnvironment.start_time_skipping() as environment:
                with ThreadPoolExecutor(max_workers=2) as executor:
                    async with Worker(
                        environment.client, task_queue='return-database-test',
                        workflows=[RentalReturnWorkflow],
                        activities=[prepare_return_warning, begin_return_resolution, settle_return_deposit],
                        activity_executor=executor,
                    ):
                        return await environment.client.execute_workflow(
                            RentalReturnWorkflow.run, txn.pk,
                            id='return-database-test', task_queue='return-database-test',
                        )

        return asyncio.run(run_workflow())

    def test_worker_resolves_a_real_zero_deposit_booking(self):
        txn = self._booking(0)
        self.assertEqual(self._run_workflow(txn), 'done')
        txn.refresh_from_db()
        self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK)
        self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_RETURNED_FULL)

    def test_assignment_dispatch_and_worker_process_a_booking(self):
        from transaction.management.commands.assign_temporal_return import assign_return
        from transaction.management.commands.dispatch_temporal_events import Command

        txn = self._booking(0)
        txn.temporal_return_owned = False
        txn.save(update_fields=['temporal_return_owned', 'amended'])
        self.assertTrue(assign_return(txn.pk))
        event = txn.workflow_events.get(event_type='return.workflow.start')

        async def run_workflow():
            async with await WorkflowEnvironment.start_time_skipping() as environment:
                with ThreadPoolExecutor(max_workers=2) as executor:
                    async with Worker(
                        environment.client, task_queue='rentalution-observer',
                        workflows=[RentalReturnWorkflow],
                        activities=[prepare_return_warning, begin_return_resolution, settle_return_deposit],
                        activity_executor=executor,
                    ):
                        with patch('transaction.management.commands.dispatch_temporal_events.Client.connect',
                                   new_callable=AsyncMock, return_value=environment.client):
                            await Command().deliver([event])
                        return await environment.client.get_workflow_handle(f'rental-return-{txn.pk}').result()

        self.assertEqual(asyncio.run(run_workflow()), 'done')
        event.refresh_from_db()
        txn.refresh_from_db()
        self.assertIsNotNone(event.delivered_at)
        self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK)

    @patch('transaction.stripe_connect.stripe_connect_service.resolve_deposit_hold')
    def test_worker_retries_stripe_failure_before_finishing(self, resolve):
        txn = self._booking(50)
        resolve.side_effect = [
            {'ok': False, 'error': 'Temporary Stripe failure'},
            {'ok': True, 'returned_amount': 50},
        ]
        self.assertEqual(self._run_workflow(txn), 'done')
        self.assertEqual(resolve.call_count, 2)
        txn.refresh_from_db()
        self.assertEqual(txn.transaction_status, Transaction.RENTAL_PROCESS_COMPLETED_NO_FEEDBACK)
        self.assertEqual(txn.deposit_status, Transaction.DEPOSIT_RETURNED_FULL)

    def test_missing_report_wins_when_it_locks_booking_first(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL is required to verify row-lock concurrency.')
        from transaction.overdue import report_non_return

        txn = self._booking(50)
        report_saved, release_report, closure_finished = Event(), Event(), Event()
        outcomes, errors = [], []

        def report():
            close_old_connections()
            try:
                with db_transaction.atomic():
                    current = Transaction.objects.get(pk=txn.pk)
                    report_non_return(current, current.user_passive)
                    report_saved.set()
                    if not release_report.wait(10):
                        raise RuntimeError('Timed out waiting to commit report')
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        def close():
            close_old_connections()
            try:
                outcomes.append(begin_return_resolution(txn.pk))
            except Exception as exc:
                errors.append(exc)
            finally:
                closure_finished.set()
                close_old_connections()

        reporter, closer = Thread(target=report), Thread(target=close)
        reporter.start()
        try:
            self.assertTrue(report_saved.wait(10), 'Missing return report did not acquire the row lock')
            closer.start()
            self.assertFalse(closure_finished.wait(0.3), 'Closure did not wait for the report transaction')
        finally:
            release_report.set()
            reporter.join(timeout=10)
            if closer.ident is not None:
                closer.join(timeout=10)
        self.assertFalse(errors, errors)
        self.assertEqual(outcomes, ['stopped'])
        txn.refresh_from_db()
        self.assertEqual(txn.transaction_status, Transaction.DISPUTE_REQUESTED)
        self.assertIsNone(txn.return_auto_resolved_at)
