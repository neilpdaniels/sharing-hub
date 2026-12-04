import asyncio
import os

from django.core.management.base import BaseCommand
from temporalio.client import Client
from temporalio.worker import Worker

from transaction.temporal_workflows import RentalEventObserver, ReturnDeadlineObserver


class Command(BaseCommand):
    help = 'Run the Temporal event observation worker.'

    def handle(self, *args, **options):
        asyncio.run(self.run_worker())

    async def run_worker(self):
        address = os.environ.get('TEMPORAL_ADDRESS', 'localhost:7233')
        namespace = os.environ.get('TEMPORAL_NAMESPACE', 'default')
        task_queue = os.environ.get('TEMPORAL_TASK_QUEUE', 'rentalution-observer')
        client = await Client.connect(address, namespace=namespace)
        self.stdout.write(f'Listening on {address}, namespace {namespace}, queue {task_queue}')
        worker = Worker(client, task_queue=task_queue, workflows=[RentalEventObserver, ReturnDeadlineObserver])
        await worker.run()
