"""Temporal workflow used to observe events during the migration."""

import asyncio
from datetime import datetime, timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn
class RentalEventObserver:
    """Keep a deduplicated record of events until transaction ownership moves."""

    def __init__(self):
        self.events = {}

    @workflow.run
    async def run(self, transaction_id: int) -> None:
        await asyncio.Event().wait()

    @workflow.signal
    def record_event(self, event: dict) -> None:
        self.events.setdefault(event['event_id'], event)

    @workflow.query
    def recorded_events(self) -> list:
        return list(self.events.values())


@workflow.defn
class ReturnDeadlineObserver:
    """Observe a return deadline without changing a Rentalution booking."""

    def __init__(self):
        self.missing_reported = False
        self.state = 'waiting_for_warning'

    @workflow.run
    async def run(self, warning_at: str, deadline_at: str) -> str:
        warning = datetime.fromisoformat(warning_at)
        deadline = datetime.fromisoformat(deadline_at)
        if warning.tzinfo is None or deadline.tzinfo is None or deadline < warning:
            raise ValueError('Warning and deadline must be ordered timezone-aware timestamps.')
        if await self._wait_for_report(warning):
            self.state = 'missing_reported'
            return self.state
        self.state = 'warning_due'
        # The live workflow must record a successful notification before using
        # its timestamp. This observer models a warning at the timer firing.
        deadline = max(deadline, workflow.now() + timedelta(minutes=150))
        if await self._wait_for_report(deadline):
            self.state = 'missing_reported'
        else:
            self.state = 'resolution_due'
        return self.state

    async def _wait_for_report(self, when: datetime) -> bool:
        timeout = max(timedelta(0), when - workflow.now())
        if self.missing_reported:
            return True
        try:
            await workflow.wait_condition(lambda: self.missing_reported, timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return self.missing_reported

    @workflow.signal
    def report_missing(self) -> None:
        self.missing_reported = True

    @workflow.query
    def current_state(self) -> str:
        return self.state


@workflow.defn
class RentalReturnWorkflow:
    """Drive return warning and settlement for one Temporal-owned booking."""

    def __init__(self):
        self.recheck_requested = False

    @workflow.signal
    def record_event(self, event: dict) -> None:
        if event.get('event_type') == 'return.reported_missing':
            self.recheck_requested = True

    @workflow.run
    async def run(self, transaction_id: int) -> str:
        policy = RetryPolicy(initial_interval=timedelta(seconds=30), maximum_interval=timedelta(hours=1))
        while True:
            result = await workflow.execute_activity(
                'prepare_return_warning', transaction_id,
                start_to_close_timeout=timedelta(minutes=2), retry_policy=policy,
            )
            if not result['active']:
                return 'stopped'
            when = datetime.fromisoformat(result.get('wait_until') or result['deadline'])
            # Re-read Django periodically so changed dates or a completed return
            # do not leave this workflow asleep until a stale deadline.
            delay = min(3600, max(0, (when - workflow.now()).total_seconds()))
            try:
                await workflow.wait_condition(lambda: self.recheck_requested, timeout=timedelta(seconds=delay))
            except asyncio.TimeoutError:
                pass
            if self.recheck_requested:
                self.recheck_requested = False
                continue
            if workflow.now() < when:
                continue
            if 'wait_until' in result:
                continue
            outcome = await workflow.execute_activity(
                'begin_return_resolution', transaction_id,
                start_to_close_timeout=timedelta(minutes=2), retry_policy=policy,
            )
            if outcome == 'retry_warning':
                continue
            if outcome == 'settle':
                return await workflow.execute_activity(
                    'settle_return_deposit', transaction_id,
                    start_to_close_timeout=timedelta(minutes=5), retry_policy=policy,
                )
            return outcome


@workflow.defn
class RentalAgreementWorkflow:
    """Track the agreement deadline and notify the lender when it expires."""

    def __init__(self):
        self.recheck_requested = False

    @workflow.signal
    def record_event(self, event: dict) -> None:
        if event.get('event_type') == 'agreement.changed':
            self.recheck_requested = True

    @workflow.run
    async def run(self, transaction_id: int) -> str:
        policy = RetryPolicy(initial_interval=timedelta(seconds=30), maximum_interval=timedelta(hours=1))
        while True:
            result = await workflow.execute_activity(
                'check_agreement_deadline', transaction_id,
                start_to_close_timeout=timedelta(minutes=2), retry_policy=policy,
            )
            if not result['active']:
                return 'agreement_finished'
            when = datetime.fromisoformat(result['wait_until'])
            try:
                await workflow.wait_condition(
                    lambda: self.recheck_requested,
                    timeout=timedelta(seconds=max(1, (when - workflow.now()).total_seconds())),
                )
            except asyncio.TimeoutError:
                pass
            self.recheck_requested = False
