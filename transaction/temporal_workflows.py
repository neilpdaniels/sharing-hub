"""Temporal workflow used to observe events during the migration."""

import asyncio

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
