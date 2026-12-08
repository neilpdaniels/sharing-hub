class AppConfig {
  static const String appName = String.fromEnvironment(
    'APP_NAME',
    defaultValue: 'Rentalution',
  );

  // Override at launch: --dart-define=API_BASE_URL=http://<host>:8000/api/v1
  static const String baseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'http://neil-laptop:8000/api/v1',
  );

  // Used by the Tailscale development launcher to take precedence over a
  // server address previously saved in the simulator's local storage.
  static const String devApiBaseUrlOverride = String.fromEnvironment(
    'DEV_API_BASE_URL_OVERRIDE',
    defaultValue: '',
  );

  static String websiteBaseUrlFor(String apiBaseUrl) {
    final uri = Uri.parse(apiBaseUrl);
    final segments = uri.pathSegments;
    final isApiV1 =
        segments.length >= 2 && segments[0] == 'api' && segments[1] == 'v1';
    if (isApiV1) {
      return uri
          .replace(pathSegments: [])
          .toString()
          .replaceAll(RegExp(r'/$'), '');
    }
    return uri
        .replace(pathSegments: [])
        .toString()
        .replaceAll(RegExp(r'/$'), '');
  }

  static String get websiteBaseUrl => websiteBaseUrlFor(baseUrl);

  // Override at launch: --dart-define=STRIPE_PUBLISHABLE_KEY=pk_test_...
  static const String stripePublishableKey = String.fromEnvironment(
    'STRIPE_PUBLISHABLE_KEY',
    defaultValue: '',
  );

  // Override at launch: --dart-define=TRANSACTION_LIVE_POLL_SECONDS=3
  static const int transactionLivePollSeconds = int.fromEnvironment(
    'TRANSACTION_LIVE_POLL_SECONDS',
    defaultValue: 3,
  );

  // Override at launch: --dart-define=HOME_REFRESH_POLL_SECONDS=30
  static const int homeRefreshPollSeconds = int.fromEnvironment(
    'HOME_REFRESH_POLL_SECONDS',
    defaultValue: 30,
  );
}
