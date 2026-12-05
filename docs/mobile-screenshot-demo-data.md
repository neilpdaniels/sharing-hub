# Local mobile screenshot demo data

Use `./run_mobile_screenshot_demo` to create and remove a local-only screenshot dataset. The management command is pinned to `rentalution.settings.local`, rejects production settings and non-SQLite databases, and suppresses registration/order/transaction operational-alert signals while seeding.

## Seed and sign in

```bash
./run_mobile_screenshot_demo seed
./run_rentalution
```

Run `./run_rentalution_mobile_dev` and select an Android emulator/device. That dev app uses the local API configured by the launcher. A mobile app configured with the production API will not see this local dataset.

Demo credentials:

- `mobile-demo-lender@example.test` / `DemoRentalution!2026`
- `mobile-demo-renter@example.test` / `DemoRentalution!2026`

The dataset creates a separate category that is not attached to the main catalogue, five mock lending listings with generated illustrative photos (including the popcorn machine and petrol plate wacker), and four uncharged sample transactions. The pressure-washer agreement awaits borrower confirmation. The ongoing plate-wacker rental has a simulated payment and no deposit, allowing the return flow to be exercised without Stripe. All listing copy labels the images and items as local demo data. The mock users are ordinary non-staff accounts. No Stripe API call is made by the seed.

To exercise Temporal with the ongoing demo rental, start `./run_temporal_local` in a separate terminal. Find the demo transaction ID, then assign it:

```bash
RENTALUTION_SECRET_KEY=local-temporal-development-only uv run python manage.py shell --settings=rentalution.settings.local -c "from transaction.models import Transaction; print(Transaction.objects.get(transpact_text_status='MOBILE_DEMO:transaction:ongoing').pk)"
RENTALUTION_SECRET_KEY=local-temporal-development-only uv run python manage.py assign_temporal_return TRANSACTION_ID --settings=rentalution.settings.local
```

Replace `TRANSACTION_ID` with the number printed by the first command. The lender can report a missing return through the app on the return day. The Temporal UI is available at `http://localhost:8233` while the local starter is running. The workflow waits until at least 23:30 UK time and at least 150 minutes after its warning before resolving an unreported return.

To inspect the agreement timer, find and assign the pressure-washer agreement instead:

```bash
RENTALUTION_SECRET_KEY=local-temporal-development-only uv run python manage.py shell --settings=rentalution.settings.local -c "from transaction.models import Transaction; print(Transaction.objects.get(transpact_text_status='MOBILE_DEMO:transaction:agreement-pending').pk)"
RENTALUTION_SECRET_KEY=local-temporal-development-only uv run python manage.py assign_temporal_agreement TRANSACTION_ID --settings=rentalution.settings.local
```

Replace `TRANSACTION_ID` with the printed number. In the Temporal UI, look for `rental-agreement-TRANSACTION_ID`. Confirm the agreement as the demo borrower to wake and finish the agreement workflow.

## Cleanup

```bash
./run_mobile_screenshot_demo status
./run_mobile_screenshot_demo cleanup
```

Cleanup removes demo transactions, orders created from the demo category/accounts, the demo products/category, the two mock users, and media files attached to those demo transactions/listings. It does not remove other catalogue items or users.

Do not seed this dataset in production, even if the app is not yet in public use. A test-labelled app build still writes to whichever API URL it is configured to use, and deleting records later cannot undo notifications, external activity, or copies made by other users.
