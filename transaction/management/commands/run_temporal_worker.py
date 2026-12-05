import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from temporalio.client import Client
from temporalio.worker import Worker

from transaction.temporal_workflows import RentalEventObserver, ReturnDeadlineObserver, RentalReturnWorkflow, RentalAgreementWorkflow
from transaction.temporal_activities import prepare_return_warning, begin_return_resolution, settle_return_deposit, check_agreement_deadline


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
        with ThreadPoolExecutor(max_workers=4) as executor:
            worker = Worker(
                client, task_queue=task_queue,
                workflows=[RentalEventObserver, ReturnDeadlineObserver, RentalReturnWorkflow, RentalAgreementWorkflow],
                activities=[prepare_return_warning, begin_return_resolution, settle_return_deposit, check_agreement_deadline],
                activity_executor=executor,
            )
            await worker.run()
