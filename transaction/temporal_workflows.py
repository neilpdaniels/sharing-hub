"""Temporal workflow used to observe events during the migration."""

import asyncio
from datetime import datetime, timedelta

from temporalio import workflow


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
