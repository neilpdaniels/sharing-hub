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

The dataset creates a separate category that is not attached to the main catalogue, five mock lending listings with generated illustrative photos (including the popcorn machine and petrol plate wacker), and two uncharged sample transactions. All listing copy labels the images and items as local demo data. The mock users are ordinary non-staff accounts. No Stripe API call is made.

## Cleanup

```bash
./run_mobile_screenshot_demo status
./run_mobile_screenshot_demo cleanup
```

Cleanup removes demo transactions, orders created from the demo category/accounts, the demo products/category, the two mock users, and media files attached to those demo transactions/listings. It does not remove other catalogue items or users.

Do not seed this dataset in production, even if the app is not yet in public use. A test-labelled app build still writes to whichever API URL it is configured to use, and deleting records later cannot undo notifications, external activity, or copies made by other users.
