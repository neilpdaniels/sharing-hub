# Temporal transaction implementation plan

## Architecture and event flow

The website and mobile apps continue to call Django. Django authenticates and validates each request and writes the transaction change and an outbox event in the same database transaction. An outbox dispatcher delivers committed events to the corresponding Temporal workflow, identified by the Rentalution transaction ID. Temporal records the signal in its history and schedules work for a separate Rentalution Temporal worker. The worker performs database and Stripe actions as activities. The clients read transaction state from Django as they do today.

Events carry a unique event ID and a minimal payload. Delivery is at least once: the dispatcher retries failures and the workflow deduplicates event IDs. Initial workflow start uses a stable ID and handles an already-started workflow as success. Starting and signalling require careful ordering, including events committed during startup. Database locks and activity idempotency protect Stripe operations and concurrent reports. Never place card details or secrets in Temporal history.

For local development, run a Temporal development server and a worker separately. Production needs a persistent Temporal service, database, worker, private networking, backups, monitoring and an operational upgrade plan. The existing Celery services remain responsible for jobs outside the migrated transaction workflow.

## Implementation stages

1. Create the outbox table and configuration without enabling a worker or changing live processing. Add a dispatcher with bounded retries, monitoring and event deduplication.
2. Implement a return workflow behind a per-transaction ownership flag. Preserve the 21:00 UK warning, 23:30 deadline and at least 150 minutes after a delayed warning. Both missing-return reports and automatic closure lock and recheck the Django transaction before changing it. Add deterministic time and concurrency tests.
3. Persist deposit settlement as pending until Stripe confirms success. Reconcile pending refunds and retry recoverable failures using stable idempotency keys. Surface permanent failures to operators and test timeout, duplicate delivery and worker restart cases.
4. Track agreement deadlines and confirmation changes in Temporal. Once the original start date passes, offer no-collection confirmation instead of re-sending an expired agreement. Test website and mobile API actions. Agreement validation remains in Django.
5. Add reconciliation for existing bookings, choose ownership explicitly per booking, and migrate in batches. A booking must have exactly one owner for automatic return processing. Keep the existing path available for non-migrated bookings and document rollback and recovery.
6. Run end-to-end tests with a real Temporal test server, PostgreSQL and Stripe test mode, including service restarts, outbox retries, duplicate signals, simultaneous deadlines and reports, and UK daylight-saving transitions. Deploy the worker and infrastructure only after these checks pass.

## Initial status

Reporting a missing return writes an event in the same database transaction as the dispute. The dispatcher delivers events using stable workflow IDs. Missing-return events signal the return workflow to recheck the booking immediately; repeated signals are safe because the locked database state remains authoritative.

The return workflow can take ownership of an individual active booking through `assign_temporal_return`. It sends a warning, persists the warning time, waits until the later of 23:30 UK time or 150 minutes after the warning, checks the booking under a database lock, and processes the deposit through a retrying Stripe activity. The legacy return task excludes Temporal-owned bookings. Automatic adoption of active rentals can be enabled with `TEMPORAL_RETURN_AUTO_ASSIGN=1`; it requires Celery beat, the dispatcher and the Temporal worker to be running. This is an initial implementation and requires end-to-end payment, concurrency, recovery, and migration verification before production use.

`RentalAgreementWorkflow` tracks an agreed transaction before borrower confirmation, sends the lender one notification per expired confirmation deadline, and wakes when agreement fields change. Django continues to validate both parties' actions. The same automatic assignment switch queues eligible agreements, or run `assign_temporal_agreement TRANSACTION_ID` for a local booking. Agreement and return are currently separate Temporal executions; enquiry, checkout, and manual dispute settlement are not yet orchestrated by Temporal.

For local development, start Docker and run `./run_temporal_local` in a terminal. It migrates the local database and starts the Temporal development server in Docker, plus a local worker and dispatcher. Alternatively, install the Temporal CLI and set `TEMPORAL_LOCAL_BACKEND=cli`. Assign an active booking in another terminal:

```bash
uv run python manage.py assign_temporal_return TRANSACTION_ID --settings=rentalution.settings.local
```

Set `TEMPORAL_ADDRESS`, `TEMPORAL_NAMESPACE` and `TEMPORAL_TASK_QUEUE` to override the local defaults. Assignment is explicit unless automatic adoption is enabled, and the dispatcher must stay running. Run the development server with persistent storage if workflows must survive a restart. The production Compose file contains optional worker and dispatcher services under the `temporal` profile. Production deployment also needs a persistent Temporal service, private connectivity and operational monitoring.

Docker stores its development workflow history in the `rentalution-temporal-dev_temporal_dev_data` volume. The CLI backend stores its separate history in `logs/temporal-dev.sqlite`. Select the same backend when restarting if you want to see the same history. These are development servers; production needs a persistent Temporal service.

The local Django settings run Celery eagerly and skip Celery beat. When started through `./run_rentalution`, the local dispatcher adopts eligible agreements and returns automatically. A standalone `./run_temporal_local` uses explicit assignment unless `TEMPORAL_RETURN_AUTO_ASSIGN=1` is set. In production, set `COMPOSE_PROFILES=temporal` and configure `TEMPORAL_ADDRESS` to a reachable persistent service before enabling `TEMPORAL_RETURN_AUTO_ASSIGN=1`. The application image already installs the Temporal Python SDK through `uv.lock`.

Celery beat checks for undelivered events older than ten minutes, overdue warnings or closure, and deposit returns pending over an hour. It records a site failure and emails configured operational recipients, at most once an hour while work remains overdue. Monitor Celery beat itself as well: this check cannot run while beat is down.
