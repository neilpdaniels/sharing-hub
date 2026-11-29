import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:cached_network_image/cached_network_image.dart';

import '../models/auth_models.dart';
import '../models/account_models.dart';
import '../models/catalog_models.dart';
import '../models/order_models.dart';
import '../models/transaction_models.dart';
import '../config.dart';
import '../theme.dart';
import '../services/account_repository.dart';
import '../services/auth_repository.dart';
import '../services/catalog_repository.dart';
import '../services/friends_repository.dart';
import '../services/location_service.dart';
import '../services/order_repository.dart';
import '../services/transaction_repository.dart';
import '../services/push_notification_service.dart';
import 'account_details_screen.dart';
import 'favourites_screen.dart';
import 'login_screen.dart';
import 'inbox_screen.dart';
import 'my_orders_screen.dart';
import 'friends_screen.dart';
import 'my_rentalution_screen.dart';
import 'my_transactions_screen.dart';
import 'notification_settings_screen.dart';
import 'kyc_screen.dart';
import 'payment_methods_screen.dart';
import 'product_detail_screen.dart';
import 'listing_form_screen.dart';
import 'register_screen.dart';
import 'transaction_detail_screen.dart';
import 'legal_acceptance_screen.dart';
import '../widgets/rentalution_app_bar_logo.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({
    super.key,
    required this.session,
    required this.privacyNoticeAccepted,
    required this.onAcceptPrivacyNotice,
    required this.transactions,
    required this.loading,
    required this.onRefresh,
    required this.onLogout,
    required this.onOpenTransaction,
    required this.onLogin,
    required this.onBiometricLogin,
    required this.showBiometricLogin,
    required this.biometricAvailable,
    required this.biometricEnabled,
    required this.onBiometricToggle,
    required this.onOpenPasswordReset,
    required this.isDarkMode,
    required this.themeMode,
    required this.onThemeModeChanged,
    required this.authRepository,
    required this.onRegistered,
    required this.authBusy,
    required this.accessToken,
    required this.accountRepository,
    required this.orderRepository,
    required this.catalogRepository,
    required this.friendsRepository,
    required this.transactionRepository,
    required this.notificationPreferences,
    required this.onUpdateNotificationPreferences,
    this.onOpenDevServerSettings,
  });

  final bool privacyNoticeAccepted;
  final Future<void> Function() onAcceptPrivacyNotice;
  final AuthSession? session;
  final List<TransactionSummary> transactions;
  final bool loading;
  final Future<void> Function()? onRefresh;
  final Future<void> Function()? onLogout;
  final Future<void> Function(TransactionSummary tx)? onOpenTransaction;
  final Future<void> Function(String login, String password)? onLogin;
  final Future<void> Function()? onBiometricLogin;
  final bool showBiometricLogin;
  final bool biometricAvailable;
  final bool biometricEnabled;
  final Future<void> Function(bool enabled)? onBiometricToggle;
  final Future<void> Function()? onOpenPasswordReset;
  final bool isDarkMode;
  final ThemeMode themeMode;
  final Future<void> Function(bool? isDark)? onThemeModeChanged;
  final AuthRepository authRepository;
  final Future<void> Function(AuthSession session)? onRegistered;
  final bool authBusy;
  final String? accessToken;
  final AccountRepository accountRepository;
  final OrderRepository orderRepository;
  final CatalogRepository catalogRepository;
  final FriendsRepository friendsRepository;
  final TransactionRepository transactionRepository;
  final NotificationPreferences notificationPreferences;
  final Future<void> Function(NotificationPreferences preferences)?
  onUpdateNotificationPreferences;
  final VoidCallback? onOpenDevServerSettings;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> with WidgetsBindingObserver {
  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();
  int _selectedIndex = 0;
  double _navBarOpacity = 1.0;
  final TextEditingController _searchController = TextEditingController();
  final TextEditingController _searchLocationController =
      TextEditingController();
  final TextEditingController _browseLocationController =
      TextEditingController();
  String? _browseLocationQueryOverride;
  String? _searchLocationQueryOverride;
  bool _initialLocationResolved = false;
  Timer? _searchSuggestionDebounce;
  Timer? _homeRefreshTimer;
  bool _homeRefreshInFlight = false;
  bool _appInForeground = true;
  int _searchSuggestionRequestId = 0;
  int? _expandedHomeBenefitIndex;

  List<CategorySummary> _categories = const [];
  List<CategorySummary> _categoryTrail = const [];
  List<CategorySummary> _allCategories = const [];
  List<ProductSummary> _browseProducts = const [];
  List<ProductSummary> _searchResults = const [];
  List<ProductSummary> _searchSuggestions = const [];
  List<CategorySummary> _searchCategorySuggestions = const [];
  List<OrderSummary> _orders = const [];
  List<OrderSummary> _favouriteOrders = const [];
  List<InboxMessage> _inboxMessages = const [];
  List<ServiceFeeBand> _serviceFeeBands = const [];
  bool _longTermRentalsEnabled = false;
  int _maxRentalDays = 30;

  String? _selectedCategorySlug;
  int? _selectedDistance;
  String _browseSortBy = 'az';
  String _searchSortBy = 'nearest';
  Map<String, String> _browseAttributeFilters = const {};
  Map<String, String> _searchAttributeFilters = const {};
  bool _includeZeroListings = true;

  bool _categoriesLoading = true;
  bool _categoriesUnavailable = false;
  bool _browseLoading = false;
  String? _browsePendingCategorySlug;
  bool _searchLoading = false;
  bool _searchUnavailable = false;
  bool _ordersLoading = false;
  bool _favouritesLoading = false;
  bool _inboxLoading = false;
  bool _locating = false;
  bool _serviceFeeLoading = false;
  bool _serviceFeeUnavailable = false;

  // Detail page navigation state
  String?
  _detailPageType; // 'product', 'orders', 'transactions', 'inbox', 'account', 'payment', 'favourites', 'notification-settings'
  String? _selectedProductSlug;
  String? _selectedTransactionReference;
  int? _postLoginReturnIndex;
  String? _postLoginReturnDetailPageType;
  String? _postLoginReturnProductSlug;
  String? _postLoginReturnTransactionReference;

  bool get _isAuthenticated {
    final token = widget.accessToken;
    return widget.session != null && token != null && token.isNotEmpty;
  }

  static const _openBookingStatuses = {
    'RENQ',
    'RAGR',
    'RDAYAWV',
    'RONG',
    'RRTDAYAWV',
    'RRTDPEND',
  };

  int get _openBookingsCount => widget.transactions
      .where((tx) => _openBookingStatuses.contains(tx.status))
      .length;

  int get _browseTabIndex => 1;

  int get _searchTabIndex => _isAuthenticated ? 3 : 2;

  int get _loginTabIndex => 3;

  int _mapTabIndexAfterLogin(int index) {
    // The unauthenticated menu has Login at index 3, while the authenticated
    // menu has Search at index 3 and My Rentalution at index 2.
    switch (index) {
      case 0:
      case 1:
        return index;
      case 2:
        return _searchTabIndex;
      case 3:
      default:
        return 0;
    }
  }

  void _rememberPostLoginDestination() {
    if (_isAuthenticated) {
      return;
    }
    _postLoginReturnIndex = _selectedIndex;
    _postLoginReturnDetailPageType = _detailPageType;
    _postLoginReturnProductSlug = _selectedProductSlug;
    _postLoginReturnTransactionReference = _selectedTransactionReference;
  }

  void _clearPostLoginDestination() {
    _postLoginReturnIndex = null;
    _postLoginReturnDetailPageType = null;
    _postLoginReturnProductSlug = null;
    _postLoginReturnTransactionReference = null;
  }

  bool _restorePostLoginDestination() {
    final hasDestination =
        _postLoginReturnIndex != null ||
        _postLoginReturnDetailPageType != null ||
        _postLoginReturnProductSlug != null ||
        _postLoginReturnTransactionReference != null;
    if (!hasDestination) {
      return false;
    }

    final rawIndex = _postLoginReturnIndex;
    _selectedIndex = rawIndex == null ? 0 : _mapTabIndexAfterLogin(rawIndex);
    _detailPageType = _postLoginReturnDetailPageType;
    _selectedProductSlug = _postLoginReturnProductSlug;
    _selectedTransactionReference = _postLoginReturnTransactionReference;
    _clearPostLoginDestination();
    return true;
  }

  bool _restorePreLoginDestination() {
    final hasDestination =
        _postLoginReturnIndex != null ||
        _postLoginReturnDetailPageType != null ||
        _postLoginReturnProductSlug != null ||
        _postLoginReturnTransactionReference != null;
    if (!hasDestination) {
      return false;
    }

    _selectedIndex = _postLoginReturnIndex ?? 0;
    _detailPageType = _postLoginReturnDetailPageType;
    _selectedProductSlug = _postLoginReturnProductSlug;
    _selectedTransactionReference = _postLoginReturnTransactionReference;
    _clearPostLoginDestination();
    return true;
  }

  bool get _showFilterDrawerAction {
    if (_detailPageType != null) {
      return false;
    }
    if (_selectedIndex == _searchTabIndex) {
      return true;
    }
    return _selectedIndex == _browseTabIndex;
  }

  BottomNavigationBarItem _navItem(IconData icon, String label, bool selected) {
    final color = selected ? RentalutionPalette.accentCoral : null;
    return BottomNavigationBarItem(
      icon: Icon(icon, color: color),
      label: label,
    );
  }

  String _backendSortValue(String sortBy) {
    return sortBy;
  }

  CategorySummary? _selectedCategorySummary() {
    final slug = _selectedCategorySlug;
    if (slug == null) {
      return null;
    }
    for (final category in _categories) {
      if (category.slug == slug) {
        return category;
      }
    }
    return null;
  }

  List<CategorySummary> _currentBrowseCategories() => _categories;

  String _browseBreadcrumbLabel() {
    if (_categoryTrail.isEmpty) {
      return 'Browse';
    }
    return [
      'Browse',
      ..._categoryTrail.map((category) => category.title),
    ].join(' / ');
  }

  Widget _buildBrowseBreadcrumb() {
    final items = <Widget>[
      TextButton(
        onPressed: _resetBrowseToTop,
        style: TextButton.styleFrom(
          padding: EdgeInsets.zero,
          minimumSize: Size.zero,
          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
          visualDensity: VisualDensity.compact,
        ),
        child: const Text('Browse'),
      ),
    ];

    for (var i = 0; i < _categoryTrail.length; i++) {
      final category = _categoryTrail[i];
      items.add(
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 2),
          child: Text(
            '/',
            style: Theme.of(
              context,
            ).textTheme.bodySmall?.copyWith(color: Colors.black38),
          ),
        ),
      );
      items.add(
        TextButton(
          onPressed: i == _categoryTrail.length - 1
              ? null
              : () async {
                  final nextTrail = _categoryTrail.sublist(0, i + 1);
                  await _showBrowseCategory(category, trail: nextTrail);
                },
          style: TextButton.styleFrom(
            padding: EdgeInsets.zero,
            minimumSize: Size.zero,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            visualDensity: VisualDensity.compact,
          ),
          child: Text(
            category.title,
            style: TextStyle(
              color: i == _categoryTrail.length - 1
                  ? Colors.black87
                  : RentalutionPalette.brandTeal,
            ),
          ),
        ),
      );
    }

    return Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: items);
  }

  Future<void> _resetBrowseToTop() async {
    final topCategories = await widget.catalogRepository.fetchCategories(
      parentSlug: 'top',
    );
    if (!mounted) {
      return;
    }
    setState(() {
      _categoryTrail = const [];
      _categories = topCategories;
      _selectedCategorySlug = null;
      _browseProducts = const [];
    });
  }

  List<CategoryAttributeDefinition> _selectedCategoryAttributeDefinitions() {
    return _selectedCategorySummary()?.attributeDefinitions ?? const [];
  }

  List<CategoryAttributeDefinition> _filterableCategoryAttributes() {
    return _selectedCategoryAttributeDefinitions()
        .where(
          (definition) =>
              definition.filterable && definition.name.trim().isNotEmpty,
        )
        .toList(growable: false);
  }

  List<CategoryAttributeDefinition> _sortableCategoryAttributes() {
    return _selectedCategoryAttributeDefinitions()
        .where(
          (definition) =>
              definition.sortable && definition.name.trim().isNotEmpty,
        )
        .toList(growable: false);
  }

  String _attributeValueForProduct(
    ProductSummary product,
    CategoryAttributeDefinition definition,
  ) {
    for (final attribute in product.attributes) {
      if (attribute.order == definition.order) {
        return attribute.value.trim();
      }
    }
    switch (definition.order) {
      case 1:
        return product.attributeOneValue.trim();
      case 2:
        return product.attributeTwoValue.trim();
      case 3:
        return product.attributeThreeValue.trim();
      case 4:
        return product.attributeFourValue.trim();
      case 5:
        return product.attributeFiveValue.trim();
      default:
        return '';
    }
  }

  List<String> _attributeOptionsForDefinition(
    CategoryAttributeDefinition definition,
  ) {
    final configured = definition.allowedValues
        .map((value) => value.trim())
        .where((value) => value.isNotEmpty)
        .toList(growable: false);
    if (configured.isNotEmpty) {
      return configured;
    }

    final values = <String>{};
    for (final product in [..._browseProducts, ..._searchResults]) {
      final value = _attributeValueForProduct(product, definition);
      if (value.isNotEmpty) {
        values.add(value);
      }
    }
    final sorted = values.toList(growable: false)..sort();
    return sorted;
  }

  Map<String, String> _activeAttributeFilters(bool isSearchFilters) {
    return isSearchFilters ? _searchAttributeFilters : _browseAttributeFilters;
  }

  void _setActiveAttributeFilter(
    bool isSearchFilters,
    String queryParam,
    String? value,
  ) {
    final nextValue = (value ?? '').trim();
    setState(() {
      final nextFilters = Map<String, String>.from(
        isSearchFilters ? _searchAttributeFilters : _browseAttributeFilters,
      );
      if (nextValue.isEmpty) {
        nextFilters.remove(queryParam);
      } else {
        nextFilters[queryParam] = nextValue;
      }
      if (isSearchFilters) {
        _searchAttributeFilters = nextFilters;
      } else {
        _browseAttributeFilters = nextFilters;
      }
      // Attribute filters should show things the member can rent now. This
      // matches the website and avoids a filtered result containing a product
      // with no live listing.
      if (nextFilters.isNotEmpty) {
        _includeZeroListings = false;
      }
    });
  }

  String _sortLabel(String sortBy) {
    switch (sortBy) {
      case 'nearest':
        return 'Nearest';
      case 'az':
        return 'Name A-Z';
      case 'za':
        return 'Name Z-A';
      case 'newest':
        return 'Newest';
      case 'price_asc':
        return 'Price low';
      case 'price_desc':
        return 'Price high';
      default:
        for (final definition in _sortableCategoryAttributes()) {
          if (sortBy == definition.sortKeyAsc) {
            return '${definition.name} A-Z';
          }
          if (sortBy == definition.sortKeyDesc) {
            return '${definition.name} Z-A';
          }
        }
        return 'Sort';
    }
  }

  String _categoryLabel(String? slug) {
    if (slug == null) {
      return 'All categories';
    }
    for (final category in _categories) {
      if (category.slug == slug) {
        return category.title;
      }
    }
    return 'Selected category';
  }

  String _searchSortLabel(String sortBy) {
    return _sortLabel(sortBy);
  }

  Future<void> _pickSearchCategory() async {
    if (_searchLoading) {
      return;
    }
    final selected = await showModalBottomSheet<String?>(
      context: context,
      showDragHandle: true,
      builder: (context) {
        return SafeArea(
          child: ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
            children: [
              Text('Category', style: Theme.of(context).textTheme.titleMedium),
              const SizedBox(height: 8),
              RadioListTile<String?>(
                value: null,
                groupValue: _selectedCategorySlug,
                title: const Text('All categories'),
                contentPadding: EdgeInsets.zero,
                onChanged: Navigator.of(context).pop,
              ),
              ..._categories.map(
                (category) => RadioListTile<String?>(
                  value: category.slug,
                  groupValue: _selectedCategorySlug,
                  title: Text(category.title),
                  contentPadding: EdgeInsets.zero,
                  onChanged: Navigator.of(context).pop,
                ),
              ),
            ],
          ),
        );
      },
    );
    if (!mounted || selected == _selectedCategorySlug) {
      return;
    }
    setState(() {
      _selectedCategorySlug = selected;
      _browseAttributeFilters = const {};
      _searchAttributeFilters = const {};
      _browseSortBy = 'az';
      _searchSortBy = 'nearest';
    });
  }

  Future<void> _pickSearchSort() async {
    if (_searchLoading) {
      return;
    }
    final sortOptions = <(String, String)>[
      ('nearest', 'Nearest first'),
      ('az', 'Name (A-Z)'),
      ('za', 'Name (Z-A)'),
      ('price_asc', 'Lowest price'),
      ('price_desc', 'Highest price'),
      ..._sortableCategoryAttributes().expand(
        (definition) => [
          (definition.sortKeyAsc, '${definition.name} (A-Z)'),
          (definition.sortKeyDesc, '${definition.name} (Z-A)'),
        ],
      ),
    ];
    final selected = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (context) {
        return SafeArea(
          child: ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
            children: [
              Text('Sort by', style: Theme.of(context).textTheme.titleMedium),
              const SizedBox(height: 8),
              ...sortOptions.map(
                (option) => RadioListTile<String>(
                  value: option.$1,
                  groupValue: _searchSortBy,
                  title: Text(option.$2),
                  contentPadding: EdgeInsets.zero,
                  onChanged: Navigator.of(context).pop,
                ),
              ),
            ],
          ),
        );
      },
    );
    if (!mounted || selected == null || selected == _searchSortBy) {
      return;
    }
    setState(() {
      _searchSortBy = selected;
    });
  }

  List<ProductSummary> _applyLocalProductSort(
    List<ProductSummary> products,
    String sortBy,
  ) {
    final sorted = List<ProductSummary>.from(products);
    if (sortBy == 'az') {
      sorted.sort(
        (a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()),
      );
      return sorted;
    }
    if (sortBy == 'za') {
      sorted.sort(
        (a, b) => b.name.toLowerCase().compareTo(a.name.toLowerCase()),
      );
      return sorted;
    }
    for (final definition in _sortableCategoryAttributes()) {
      if (sortBy == definition.sortKeyAsc) {
        sorted.sort(
          (a, b) =>
              _attributeValueForProduct(a, definition).toLowerCase().compareTo(
                _attributeValueForProduct(b, definition).toLowerCase(),
              ),
        );
        return sorted;
      }
      if (sortBy == definition.sortKeyDesc) {
        sorted.sort(
          (a, b) =>
              _attributeValueForProduct(b, definition).toLowerCase().compareTo(
                _attributeValueForProduct(a, definition).toLowerCase(),
              ),
        );
        return sorted;
      }
    }
    return sorted;
  }

  String _distanceLabel(int? value) {
    if (value == null) {
      return 'Any';
    }
    return '$value km';
  }

  String _browseDistanceHeading(String locationLabel) {
    if (locationLabel.isEmpty) {
      return 'Location is not set';
    }
    final distance = _selectedDistance;
    final displayLocation = _formatLocationDisplay(locationLabel);
    if (distance == null) {
      return 'Any distance from $displayLocation';
    }
    return '${distance}km from $displayLocation';
  }

  String _formatLocationDisplay(String locationLabel) {
    final trimmed = locationLabel.trim();
    if (trimmed.isEmpty) {
      return trimmed;
    }

    final parts = trimmed.split(RegExp(r'\s+'));
    if (parts.length < 3) {
      return trimmed;
    }

    final postcode = '${parts[parts.length - 2]} ${parts[parts.length - 1]}';
    final postcodePattern = RegExp(r'^[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}$');
    if (!postcodePattern.hasMatch(postcode.toUpperCase())) {
      return trimmed;
    }

    final town = parts.sublist(0, parts.length - 2).join(' ');
    return '$town\n$postcode';
  }

  Future<void> _applyHomeFilters() async {
    Navigator.of(context).pop();
    if (_selectedIndex == _searchTabIndex) {
      await _searchProducts();
      return;
    }
    final categorySlug = _selectedCategorySlug;
    if (categorySlug != null) {
      await _loadBrowseProducts(categorySlug);
    }
  }

  Widget _buildHomeFilterDrawer() {
    final isSearchFilters = _selectedIndex == _searchTabIndex;
    final selectedSort = isSearchFilters ? _searchSortBy : _browseSortBy;
    final activeLocationController = isSearchFilters
        ? _searchLocationController
        : _browseLocationController;
    final activeAttributeFilters = _activeAttributeFilters(isSearchFilters);
    final filterableAttributes = _filterableCategoryAttributes();
    final sortableAttributes = _sortableCategoryAttributes();

    return Drawer(
      child: SafeArea(
        child: ListView(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
          children: [
            Text(
              isSearchFilters ? 'Search sort/filter' : 'Browse sort/filter',
              style: Theme.of(context).textTheme.titleSmall,
            ),
            const SizedBox(height: 4),
            Text('Sort', style: Theme.of(context).textTheme.titleSmall),
            RadioListTile<String>(
              value: 'az',
              groupValue: selectedSort,
              title: const Text('Name (A-Z)'),
              dense: true,
              visualDensity: const VisualDensity(horizontal: -4, vertical: -4),
              contentPadding: EdgeInsets.zero,
              onChanged: (value) {
                if (value == null) {
                  return;
                }
                setState(() {
                  if (isSearchFilters) {
                    _searchSortBy = value;
                  } else {
                    _browseSortBy = value;
                  }
                });
              },
            ),
            RadioListTile<String>(
              value: 'za',
              groupValue: selectedSort,
              title: const Text('Name (Z-A)'),
              dense: true,
              visualDensity: const VisualDensity(horizontal: -4, vertical: -4),
              contentPadding: EdgeInsets.zero,
              onChanged: (value) {
                if (value == null) {
                  return;
                }
                setState(() {
                  if (isSearchFilters) {
                    _searchSortBy = value;
                  } else {
                    _browseSortBy = value;
                  }
                });
              },
            ),
            RadioListTile<String>(
              value: 'nearest',
              groupValue: selectedSort,
              title: const Text('Nearest first'),
              dense: true,
              visualDensity: const VisualDensity(horizontal: -4, vertical: -4),
              contentPadding: EdgeInsets.zero,
              onChanged: (value) {
                if (value == null) {
                  return;
                }
                setState(() {
                  if (isSearchFilters) {
                    _searchSortBy = value;
                  } else {
                    _browseSortBy = value;
                  }
                });
              },
            ),
            RadioListTile<String>(
              value: 'newest',
              groupValue: selectedSort,
              title: const Text('Newest first'),
              dense: true,
              visualDensity: const VisualDensity(horizontal: -4, vertical: -4),
              contentPadding: EdgeInsets.zero,
              onChanged: (value) {
                if (value == null) {
                  return;
                }
                setState(() {
                  if (isSearchFilters) {
                    _searchSortBy = value;
                  } else {
                    _browseSortBy = value;
                  }
                });
              },
            ),
            for (final definition in sortableAttributes) ...[
              RadioListTile<String>(
                value: definition.sortKeyAsc,
                groupValue: selectedSort,
                title: Text('${definition.name} (A-Z)'),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) {
                  if (value == null) {
                    return;
                  }
                  setState(() {
                    if (isSearchFilters) {
                      _searchSortBy = value;
                    } else {
                      _browseSortBy = value;
                    }
                  });
                },
              ),
              RadioListTile<String>(
                value: definition.sortKeyDesc,
                groupValue: selectedSort,
                title: Text('${definition.name} (Z-A)'),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) {
                  if (value == null) {
                    return;
                  }
                  setState(() {
                    if (isSearchFilters) {
                      _searchSortBy = value;
                    } else {
                      _browseSortBy = value;
                    }
                  });
                },
              ),
            ],
            if (!isSearchFilters) ...[
              const SizedBox(height: 2),
              Text('Location', style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: 4),
              TextField(
                controller: _browseLocationController,
                textInputAction: TextInputAction.done,
                decoration: InputDecoration(
                  hintText: 'Town or postcode',
                  prefixIcon: const Icon(Icons.pin_drop_outlined),
                  suffixIcon: _locating
                      ? const Padding(
                          padding: EdgeInsets.all(12),
                          child: SizedBox(
                            width: 18,
                            height: 18,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          ),
                        )
                      : IconButton(
                          onPressed: _browseLoading
                              ? null
                              : _useCurrentLocation,
                          icon: const Icon(Icons.my_location),
                          tooltip: 'Use my location',
                        ),
                  isDense: true,
                ),
                onSubmitted: (_) => _applyHomeFilters(),
                onChanged: (_) {
                  _browseLocationQueryOverride = null;
                },
              ),
            ],
            const SizedBox(height: 4),
            SwitchListTile.adaptive(
              contentPadding: EdgeInsets.zero,
              title: const Text('Hide unlisted products'),
              value: !_includeZeroListings,
              onChanged: (value) {
                setState(() {
                  _includeZeroListings = !value;
                });
              },
            ),
            const SizedBox(height: 4),
            Text('Distance', style: Theme.of(context).textTheme.titleSmall),
            if (activeLocationController.text.trim().isEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Text(
                  isSearchFilters
                      ? 'Set a town or postcode on Search to enable distance filtering.'
                      : 'Set a town or postcode to enable distance filtering.',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              )
            else ...[
              RadioListTile<int?>(
                value: 5,
                groupValue: _selectedDistance,
                title: Text(_distanceLabel(5)),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) => setState(() => _selectedDistance = value),
              ),
              RadioListTile<int?>(
                value: 10,
                groupValue: _selectedDistance,
                title: Text(_distanceLabel(10)),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) => setState(() => _selectedDistance = value),
              ),
              RadioListTile<int?>(
                value: 25,
                groupValue: _selectedDistance,
                title: Text(_distanceLabel(25)),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) => setState(() => _selectedDistance = value),
              ),
              RadioListTile<int?>(
                value: 50,
                groupValue: _selectedDistance,
                title: Text(_distanceLabel(50)),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) => setState(() => _selectedDistance = value),
              ),
              RadioListTile<int?>(
                value: 100,
                groupValue: _selectedDistance,
                title: Text(_distanceLabel(100)),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) => setState(() => _selectedDistance = value),
              ),
              RadioListTile<int?>(
                value: null,
                groupValue: _selectedDistance,
                title: Text(_distanceLabel(null)),
                dense: true,
                visualDensity: const VisualDensity(
                  horizontal: -4,
                  vertical: -4,
                ),
                contentPadding: EdgeInsets.zero,
                onChanged: (value) => setState(() => _selectedDistance = value),
              ),
            ],
            if (filterableAttributes.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text('Attributes', style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: 6),
              for (final definition in filterableAttributes)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: DropdownButtonFormField<String>(
                    value: activeAttributeFilters[definition.queryParam],
                    decoration: InputDecoration(
                      labelText: definition.name,
                      isDense: true,
                    ),
                    items: [
                      DropdownMenuItem<String>(
                        value: '',
                        child: Text('All ${definition.name.toLowerCase()}'),
                      ),
                      ..._attributeOptionsForDefinition(definition).map(
                        (value) => DropdownMenuItem<String>(
                          value: value,
                          child: Text(value),
                        ),
                      ),
                    ],
                    onChanged: (value) => _setActiveAttributeFilter(
                      isSearchFilters,
                      definition.queryParam,
                      value,
                    ),
                  ),
                ),
            ],
            const SizedBox(height: 4),
            FilledButton.icon(
              onPressed: _applyHomeFilters,
              icon: const Icon(Icons.check),
              label: const Text('Apply'),
            ),
          ],
        ),
      ),
    );
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _handlePayoutReturnRoute(
        WidgetsBinding.instance.platformDispatcher.defaultRouteName,
      );
    });
    WidgetsBinding.instance.addObserver(this);
    unawaited(_loadRentalFeatureConfig());
    _loadCategories();
    _resolveInitialLocation();
    if (_isAuthenticated) {
      _loadOrders();
      _loadFavouriteOrders();
      _loadInbox();
    }
  }

  Future<void> _loadRentalFeatureConfig() async {
    try {
      final config = await widget.accountRepository.fetchRentalFeatureConfig();
      if (!mounted) {
        return;
      }
      setState(() {
        _longTermRentalsEnabled = config.longTermRentalsEnabled;
        _maxRentalDays = config.maxRentalDays;
      });
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(() {
        _longTermRentalsEnabled = false;
        _maxRentalDays = 30;
      });
    }
  }

  Future<void> _loadServiceFeeBands() async {
    if (_serviceFeeLoading) {
      return;
    }

    setState(() {
      _serviceFeeLoading = true;
      _serviceFeeUnavailable = false;
    });
    try {
      final bands = await widget.accountRepository.fetchServiceFeeBands();
      if (!mounted) {
        return;
      }
      setState(() {
        _serviceFeeBands = bands;
      });
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(() {
        _serviceFeeUnavailable = true;
      });
    } finally {
      if (mounted) {
        setState(() {
          _serviceFeeLoading = false;
        });
      }
    }
  }

  String _platformFeeDescription() {
    if (_serviceFeeLoading && _serviceFeeBands.isEmpty) {
      return 'Loading the current service fee…';
    }
    if (_serviceFeeUnavailable && _serviceFeeBands.isEmpty) {
      return 'The current fee could not be loaded. The exact service fee is shown in the cost breakdown before you confirm.';
    }
    if (_serviceFeeBands.isEmpty) {
      return 'The exact service fee is shown in the cost breakdown before you confirm.';
    }

    String formatRate(ServiceFeeBand band) {
      if (band.priceStyle == 'P') {
        final rate = band.price == band.price.roundToDouble()
            ? band.price.toStringAsFixed(0)
            : band.price.toStringAsFixed(2).replaceFirst(RegExp(r'0+$'), '');
        return '$rate%';
      }
      return '£${band.price.toStringAsFixed(2)}';
    }

    if (_serviceFeeBands.length == 1) {
      final band = _serviceFeeBands.single;
      final fee = formatRate(band);
      final basis = band.priceStyle == 'P'
          ? 'of the rental and delivery total'
          : 'per completed rental';
      return 'The service fee is $fee $basis, charged only when a rental is completed. The exact amount is shown in the cost breakdown before you confirm.';
    }

    final rules = <String>[];
    for (var index = 0; index < _serviceFeeBands.length; index++) {
      final band = _serviceFeeBands[index];
      final range = index == 0
          ? 'up to £${band.maxPrice.toStringAsFixed(2)}'
          : index == _serviceFeeBands.length - 1
          ? 'over £${_serviceFeeBands[index - 1].maxPrice.toStringAsFixed(2)}'
          : 'over £${_serviceFeeBands[index - 1].maxPrice.toStringAsFixed(2)} up to £${band.maxPrice.toStringAsFixed(2)}';
      rules.add('$range: ${formatRate(band)}');
    }
    return 'The service fee is based on the rental and delivery total: ${rules.join('; ')}. It is charged only when a rental is completed, and the exact amount is shown before you confirm.';
  }

  Future<void> _handlePayoutReturnRoute(String route) async {
    final uri = Uri.tryParse(route);
    final path = uri?.path ?? route;
    if (path != '/app/payouts/return/' && path != '/app/payouts/return') {
      return;
    }
    await _openAccountDetails();
  }

  @override
  Future<bool> didPushRouteInformation(
    RouteInformation routeInformation,
  ) async {
    await _handlePayoutReturnRoute(routeInformation.uri.toString());
    final path = routeInformation.uri.path;
    return path == '/app/payouts/return/' || path == '/app/payouts/return';
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _homeRefreshTimer?.cancel();
    _searchController.dispose();
    _searchLocationController.dispose();
    _browseLocationController.dispose();
    _searchSuggestionDebounce?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _appInForeground = state == AppLifecycleState.resumed;
    if (_appInForeground && _isAuthenticated) {
      _startHomeRefreshPolling();
      unawaited(_refreshHomeData(silent: true));
    } else if (!_appInForeground) {
      _homeRefreshTimer?.cancel();
      _homeRefreshTimer = null;
    }
  }

  void _startHomeRefreshPolling() {
    _homeRefreshTimer?.cancel();
    final seconds = AppConfig.homeRefreshPollSeconds < 10
        ? 10
        : AppConfig.homeRefreshPollSeconds;
    _homeRefreshTimer = Timer.periodic(Duration(seconds: seconds), (_) {
      if (_appInForeground && _isAuthenticated) {
        unawaited(_refreshHomeData(silent: true));
      }
    });
  }

  Future<void> _refreshHomeData({required bool silent}) async {
    if (_homeRefreshInFlight || !_isAuthenticated) {
      return;
    }
    _homeRefreshInFlight = true;
    try {
      final refresh = widget.onRefresh;
      await Future.wait<void>([
        if (refresh != null) refresh().catchError((_) {}),
        _loadOrders(showError: !silent),
        _loadInbox(showError: !silent),
        _loadFavouriteOrders(showError: !silent),
      ]);
    } finally {
      _homeRefreshInFlight = false;
    }
  }

  @override
  void didUpdateWidget(covariant HomeScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    final wasAuthenticated =
        oldWidget.session != null &&
        oldWidget.accessToken != null &&
        oldWidget.accessToken!.isNotEmpty;
    if (wasAuthenticated != _isAuthenticated) {
      setState(() {
        _navBarOpacity = 1.0;
        if (_isAuthenticated) {
          final restored = _restorePostLoginDestination();
          if (!restored) {
            _selectedIndex = 0;
          }
        } else {
          _selectedIndex = 0;
          _clearPostLoginDestination();
        }
      });
      if (_isAuthenticated) {
        _startHomeRefreshPolling();
        _resolveInitialLocation(force: true);
        _loadOrders();
        _loadFavouriteOrders();
        _loadInbox();
      } else {
        _homeRefreshTimer?.cancel();
        _homeRefreshTimer = null;
        setState(() {
          _orders = const [];
          _ordersLoading = false;
          _favouriteOrders = const [];
          _favouritesLoading = false;
          _inboxMessages = const [];
          _inboxLoading = false;
          _searchLocationController.clear();
          _browseLocationController.clear();
          _searchLocationQueryOverride = null;
          _browseLocationQueryOverride = null;
          _initialLocationResolved = false;
        });
      }
    }
  }

  Future<void> _loadCategories() async {
    if (mounted) {
      setState(() {
        _categoriesLoading = true;
        _categoriesUnavailable = false;
      });
    }
    try {
      final topCategories = await widget.catalogRepository.fetchCategories(
        parentSlug: 'top',
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _allCategories = topCategories;
        _categories = topCategories;
        _categoryTrail = const [];
        _selectedCategorySlug = null;
        _browseProducts = const [];
        _categoriesLoading = false;
        _categoriesUnavailable = false;
      });
      unawaited(_preloadAllCategories());
    } catch (e) {
      if (mounted) {
        setState(() {
          _categoriesLoading = false;
          _categoriesUnavailable = true;
        });
      }
    }
  }

  Future<void> _preloadAllCategories() async {
    try {
      final allCategories = await _fetchAllCategories();
      if (!mounted) {
        return;
      }
      setState(() {
        _allCategories = allCategories;
      });
    } catch (_) {
      // Keep the app usable even if the background preload fails.
    }
  }

  Future<List<CategorySummary>> _fetchAllCategories() async {
    final all = await widget.catalogRepository.fetchAllCategories();
    final visited = <String>{};
    final queue = <String>['top'];
    final categories = <CategorySummary>[];
    while (queue.isNotEmpty) {
      final parent = queue.removeAt(0);
      for (final category in all.where(
        (category) => category.parentSlug == parent,
      )) {
        if (visited.add(category.slug)) {
          categories.add(category);
          queue.add(category.slug);
        }
      }
    }
    return categories;
  }

  List<CategorySummary> _descendantCategories(String parentSlug) {
    final childrenByParent = <String, List<CategorySummary>>{};
    for (final category in _allCategories) {
      childrenByParent
          .putIfAbsent(category.parentSlug, () => <CategorySummary>[])
          .add(category);
    }

    final descendants = <CategorySummary>[];
    final visited = <String>{};
    final queue = <CategorySummary>[...?childrenByParent[parentSlug]];

    while (queue.isNotEmpty) {
      final category = queue.removeAt(0);
      if (!visited.add(category.slug)) {
        continue;
      }
      descendants.add(category);
      queue.addAll(
        childrenByParent[category.slug] ?? const <CategorySummary>[],
      );
    }

    return descendants;
  }

  Future<void> _loadBrowseProducts(String categorySlug) async {
    setState(() {
      _browseLoading = true;
      _selectedCategorySlug = categorySlug;
    });

    try {
      final products = await widget.catalogRepository.fetchCategoryProducts(
        categorySlug: categorySlug,
        location: _effectiveBrowseLocation(),
        distanceKm: _selectedDistance,
        sortBy: _backendSortValue(_browseSortBy),
        attributeFilters: _browseAttributeFilters,
        includeZeroListings: _includeZeroListings,
      );
      final sortedProducts = _applyLocalProductSort(products, _browseSortBy);
      if (!mounted) {
        return;
      }
      setState(() {
        _browseProducts = sortedProducts;
      });
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    } finally {
      if (mounted) {
        setState(() {
          _browseLoading = false;
        });
      }
    }
  }

  Future<void> _openBrowseCategory(CategorySummary category) async {
    if (_browseLoading || _browsePendingCategorySlug == category.slug) {
      return;
    }

    setState(() {
      _browsePendingCategorySlug = category.slug;
    });

    try {
      await _showBrowseCategory(category, trail: [..._categoryTrail, category]);
    } finally {
      if (mounted) {
        setState(() {
          if (_browsePendingCategorySlug == category.slug) {
            _browsePendingCategorySlug = null;
          }
        });
      }
    }
  }

  Future<void> _loadBrowseLeafProducts({
    required CategorySummary category,
    required List<CategorySummary> trail,
    List<CategorySummary> directChildren = const [],
  }) async {
    final productsFuture = widget.catalogRepository.fetchCategoryProducts(
      categorySlug: category.slug,
      location: _effectiveBrowseLocation(),
      distanceKm: _selectedDistance,
      sortBy: _backendSortValue(_browseSortBy),
      attributeFilters: _browseAttributeFilters,
      includeZeroListings: _includeZeroListings,
    );
    final products = await productsFuture;
    if (!mounted) {
      return;
    }

    final sortedProducts = _applyLocalProductSort(products, _browseSortBy);
    setState(() {
      _categoryTrail = trail;
      _categories = directChildren;
      _selectedCategorySlug = category.slug;
      _browseProducts = sortedProducts;
    });

    unawaited(
      _prefetchCategoryImages([
        category.thumbnailUrl.isNotEmpty
            ? category.thumbnailUrl
            : category.imageUrl,
        ...directChildren.map(
          (child) => child.thumbnailUrl.isNotEmpty
              ? child.thumbnailUrl
              : child.imageUrl,
        ),
        ...sortedProducts.map(
          (product) => product.thumbnailUrl.isNotEmpty
              ? product.thumbnailUrl
              : product.imageUrl,
        ),
      ]),
    );
  }

  Future<void> _showBrowseCategory(
    CategorySummary category, {
    required List<CategorySummary> trail,
  }) async {
    final directChildrenFuture = widget.catalogRepository.fetchCategories(
      parentSlug: category.slug,
    );
    final directChildren = await directChildrenFuture;
    if (!mounted) {
      return;
    }

    if (directChildren.isNotEmpty) {
      setState(() {
        _categoryTrail = trail;
        _categories = directChildren;
        _selectedCategorySlug = category.slug;
        _browseProducts = const [];
        _browsePendingCategorySlug = null;
      });

      unawaited(
        _prefetchCategoryImages([
          category.thumbnailUrl.isNotEmpty
              ? category.thumbnailUrl
              : category.imageUrl,
          ...directChildren.map(
            (child) => child.thumbnailUrl.isNotEmpty
                ? child.thumbnailUrl
                : child.imageUrl,
          ),
        ]),
      );
      return;
    }

    await _loadBrowseLeafProducts(category: category, trail: trail);
  }

  Future<void> _goBackBrowseCategory() async {
    if (_categoryTrail.isEmpty) {
      return;
    }

    final nextTrail = List<CategorySummary>.from(_categoryTrail)..removeLast();
    final parent = nextTrail.isEmpty ? null : nextTrail.last;
    final categoriesFuture = widget.catalogRepository.fetchCategories(
      parentSlug: parent == null ? 'top' : parent.slug,
    );
    final categories = await categoriesFuture;
    if (!mounted) {
      return;
    }

    if (categories.isNotEmpty) {
      setState(() {
        _categoryTrail = nextTrail;
        _categories = categories;
        _selectedCategorySlug = parent?.slug;
        _browseProducts = const [];
        _browsePendingCategorySlug = null;
      });

      unawaited(
        _prefetchCategoryImages([
          if (parent != null)
            (parent.thumbnailUrl.isNotEmpty
                ? parent.thumbnailUrl
                : parent.imageUrl),
          ...categories.map(
            (child) => child.thumbnailUrl.isNotEmpty
                ? child.thumbnailUrl
                : child.imageUrl,
          ),
        ]),
      );
      return;
    }

    if (parent == null) {
      setState(() {
        _categoryTrail = nextTrail;
        _categories = const [];
        _selectedCategorySlug = null;
        _browseProducts = const [];
        _browsePendingCategorySlug = null;
      });
      return;
    }

    await _loadBrowseLeafProducts(category: parent, trail: nextTrail);
  }

  Future<void> _loadOrders({bool showError = true}) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }

    setState(() {
      _ordersLoading = true;
    });
    try {
      final orders = await widget.orderRepository.fetchMyOrders(
        accessToken: accessToken,
        status: 'active',
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _orders = orders;
      });
    } catch (e) {
      if (mounted && showError) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    } finally {
      if (mounted) {
        setState(() {
          _ordersLoading = false;
        });
      }
    }
  }

  Future<void> _loadInbox({bool showError = true}) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }

    setState(() {
      _inboxLoading = true;
    });
    try {
      final inboxMessages = await widget.transactionRepository.fetchInbox(
        accessToken: accessToken,
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _inboxMessages = inboxMessages;
      });
    } catch (e) {
      if (mounted && showError) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    } finally {
      if (mounted) {
        setState(() {
          _inboxLoading = false;
        });
      }
    }
  }

  Future<void> _loadFavouriteOrders({bool showError = true}) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }

    setState(() {
      _favouritesLoading = true;
    });
    try {
      final orders = await widget.catalogRepository.fetchFavouriteOrders(
        accessToken: accessToken,
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _favouriteOrders = orders;
      });
    } catch (e) {
      if (mounted && showError) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    } finally {
      if (mounted) {
        setState(() {
          _favouritesLoading = false;
        });
      }
    }
  }

  Future<void> _toggleFavouriteOrder(OrderSummary order) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    try {
      final isFavourite = await widget.catalogRepository.toggleFavouriteOrder(
        accessToken: accessToken,
        orderId: order.id,
      );
      if (!mounted) {
        return;
      }
      setState(() {
        if (isFavourite) {
          final exists = _favouriteOrders.any((o) => o.id == order.id);
          if (!exists) {
            _favouriteOrders = [order, ..._favouriteOrders];
          }
        } else {
          _favouriteOrders = _favouriteOrders
              .where((o) => o.id != order.id)
              .toList(growable: false);
        }
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            isFavourite ? 'Added to favourites.' : 'Removed from favourites.',
          ),
        ),
      );
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    }
  }

  Future<void> _searchProducts() async {
    final query = _searchController.text.trim();
    final location = _effectiveSearchLocation();
    final hasFilters =
        _selectedCategorySlug != null ||
        _selectedDistance != null ||
        location.isNotEmpty;
    if (query.isEmpty && !hasFilters) {
      setState(() {
        _searchUnavailable = false;
        _searchResults = const [];
        _searchCategorySuggestions = const [];
      });
      return;
    }

    setState(() {
      _searchLoading = true;
      _searchUnavailable = false;
    });

    try {
      final results = await widget.catalogRepository.searchProducts(
        query: query.isEmpty ? null : query,
        location: location,
        categorySlug: _selectedCategorySlug,
        distanceKm: _selectedDistance,
        sortBy: _backendSortValue(_searchSortBy),
        attributeFilters: _searchAttributeFilters,
        includeZeroListings: _includeZeroListings,
      );
      final sortedResults = _applyLocalProductSort(results, _searchSortBy);
      if (!mounted) {
        return;
      }
      setState(() {
        _searchResults = sortedResults;
        _searchSuggestions = const [];
        _searchCategorySuggestions = _matchSearchCategories(query);
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _searchUnavailable = true;
        });
      }
    } finally {
      if (mounted) {
        setState(() {
          _searchLoading = false;
        });
      }
    }
  }

  void _scheduleSearchSuggestions(String query) {
    _searchSuggestionDebounce?.cancel();
    final trimmed = query.trim();
    if (trimmed.length < 2) {
      setState(() {
        _searchSuggestions = const [];
        _searchCategorySuggestions = const [];
      });
      return;
    }

    _searchSuggestionDebounce = Timer(
      const Duration(milliseconds: 250),
      () async {
        final requestId = ++_searchSuggestionRequestId;
        try {
          final results = await widget.catalogRepository.searchProducts(
            query: trimmed,
            location: _effectiveSearchLocation(),
            categorySlug: _selectedCategorySlug,
            distanceKm: _selectedDistance,
            sortBy: 'name',
            attributeFilters: _searchAttributeFilters,
            includeZeroListings: _includeZeroListings,
          );
          if (!mounted || requestId != _searchSuggestionRequestId) {
            return;
          }
          setState(() {
            _searchSuggestions = results;
            _searchCategorySuggestions = _matchSearchCategories(trimmed);
          });
        } catch (_) {
          if (!mounted || requestId != _searchSuggestionRequestId) {
            return;
          }
          setState(() {
            _searchSuggestions = const [];
            _searchCategorySuggestions = const [];
          });
        }
      },
    );
  }

  List<CategorySummary> _matchSearchCategories(String query) {
    final lowered = query.trim().toLowerCase();
    if (lowered.length < 2) {
      return const [];
    }

    final matches = _allCategories
        .where((category) {
          return category.title.toLowerCase().contains(lowered) ||
              category.description.toLowerCase().contains(lowered);
        })
        .toList(growable: false);

    matches.sort(
      (a, b) => a.title.toLowerCase().compareTo(b.title.toLowerCase()),
    );
    return matches.take(5).toList(growable: false);
  }

  Future<void> _selectSearchSuggestion(ProductSummary product) async {
    _searchController.text = product.name;
    _searchController.selection = TextSelection.collapsed(
      offset: product.name.length,
    );
    setState(() {
      _searchSuggestions = const [];
    });
    await _searchProducts();
  }

  Widget _searchSectionHeader(String title) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Text(
        title,
        style: Theme.of(context).textTheme.titleSmall?.copyWith(
          color: Colors.black54,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }

  Future<void> _selectSearchCategory(CategorySummary category) async {
    await _openBrowseCategory(category);
    if (!mounted) {
      return;
    }
    setState(() {
      _selectedIndex = _browseTabIndex;
    });
  }

  String _effectiveBrowseLocation() {
    final override = _browseLocationQueryOverride;
    if (override != null && override.isNotEmpty) {
      return override;
    }
    return _browseLocationController.text.trim();
  }

  String _effectiveSearchLocation() {
    final override = _searchLocationQueryOverride;
    if (override != null && override.isNotEmpty) {
      return override;
    }
    return _searchLocationController.text.trim();
  }

  Future<void> _resolveInitialLocation({bool force = false}) async {
    if (_initialLocationResolved && !force) {
      return;
    }

    final accessToken = widget.accessToken;
    if (accessToken != null && accessToken.isNotEmpty) {
      try {
        final account = await widget.accountRepository.fetchAccountDetails(
          accessToken: accessToken,
        );
        if (!mounted) {
          return;
        }

        final postcode = account.postcode.trim();
        if (postcode.isNotEmpty) {
          setState(() {
            _browseLocationController.text = postcode;
            _searchLocationController.text = postcode;
            _browseLocationQueryOverride = null;
            _searchLocationQueryOverride = null;
          });
        }
      } catch (_) {
        // Profile location fallback is best-effort only.
      }
    }

    await _useCurrentLocation(silent: true, triggerRefresh: false);
    if (!mounted) {
      return;
    }
    setState(() {
      _initialLocationResolved = true;
    });
  }

  Future<void> _useCurrentLocation({
    bool silent = false,
    bool triggerRefresh = true,
  }) async {
    setState(() {
      _locating = true;
    });

    try {
      final selection = await LocationService.getCurrentLocationSelection();
      if (!mounted) {
        return;
      }
      setState(() {
        _searchLocationController.text = selection.displayLabel;
        _browseLocationController.text = selection.displayLabel;
        _searchLocationQueryOverride = selection.searchQuery;
        _browseLocationQueryOverride = selection.searchQuery;
        _browseSortBy = 'nearest';
        _searchSortBy = 'nearest';
      });

      if (triggerRefresh && _selectedCategorySlug != null) {
        await _loadBrowseProducts(_selectedCategorySlug!);
      }
      if (triggerRefresh && _searchController.text.trim().isNotEmpty) {
        await _searchProducts();
      }

      if (!mounted || silent) {
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Location set to ${selection.displayLabel}.')),
      );
    } catch (e) {
      if (mounted && !silent) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    } finally {
      if (mounted) {
        setState(() {
          _locating = false;
        });
      }
    }
  }

  Future<void> _openProduct(String productSlug) async {
    setState(() {
      _detailPageType = 'product';
      _selectedProductSlug = productSlug;
    });
  }

  Future<void> _amendOrder(
    OrderSummary order,
    Map<String, dynamic> fields,
  ) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    final updated = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => ListingFormScreen(
          accessToken: accessToken,
          orderRepository: widget.orderRepository,
          catalogRepository: widget.catalogRepository,
          accountRepository: widget.accountRepository,
          longTermRentalsEnabled: _longTermRentalsEnabled,
          maxRentalDays: _maxRentalDays,
          existingOrder: order,
        ),
      ),
    );
    if (updated == true) {
      await _loadOrders();
    }
  }

  Future<void> _cancelOrder(OrderSummary order) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    await widget.orderRepository.cancelOrder(
      accessToken: accessToken,
      orderId: order.id,
    );
    await _loadOrders();
  }

  Future<void> _openMyOrders() async {
    setState(() {
      _detailPageType = 'orders';
    });
    await _refreshHomeData(silent: true);
  }

  Future<void> _openOrderListing(OrderSummary order) async {
    await _openProduct(order.productSlug);
  }

  Future<void> _openListMyItem() async {
    await _openListMyItemWithPrefill();
  }

  Future<void> _openListMyItemWithPrefill({
    int? initialProductId,
    String? initialProductName,
  }) async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    String? initialPostcode;
    try {
      final account = await widget.accountRepository.fetchAccountDetails(
        accessToken: accessToken,
      );
      initialPostcode = account.postcode;
    } catch (_) {
      initialPostcode = null;
    }
    final created = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => ListingFormScreen(
          accessToken: accessToken,
          orderRepository: widget.orderRepository,
          catalogRepository: widget.catalogRepository,
          accountRepository: widget.accountRepository,
          longTermRentalsEnabled: _longTermRentalsEnabled,
          maxRentalDays: _maxRentalDays,
          initialProductId: initialProductId,
          initialProductName: initialProductName,
          initialPostcode: initialPostcode,
        ),
      ),
    );
    if (created == true) {
      await _loadOrders();
    }
  }

  Future<void> _openMyTransactions() async {
    setState(() {
      _detailPageType = 'transactions';
    });
    await _refreshHomeData(silent: true);
  }

  Future<void> _openInbox() async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    setState(() {
      _detailPageType = 'inbox';
    });
    await _refreshHomeData(silent: true);
  }

  Future<void> _openFriends() async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    setState(() {
      _detailPageType = 'friends';
    });
  }

  Future<void> _openTransactionByReference(String transactionReference) async {
    setState(() {
      _detailPageType = 'transaction-detail';
      _selectedTransactionReference = transactionReference;
    });
  }

  Future<void> _openAccountDetails() async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    setState(() {
      _detailPageType = 'account';
    });
  }

  Future<void> _openPaymentMethods() async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    setState(() {
      _detailPageType = 'payment';
    });
  }

  Future<void> _openKyc() async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    setState(() {
      _detailPageType = 'kyc';
    });
  }

  Future<void> _openFavourites() async {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return;
    }
    if (_favouriteOrders.isEmpty && !_favouritesLoading) {
      await _loadFavouriteOrders();
    }
    setState(() {
      _detailPageType = 'favourites';
    });
  }

  Future<void> _openNotificationSettings() async {
    setState(() {
      _detailPageType = 'notification-settings';
    });
  }

  void _openLoginTabFromDetail() {
    _rememberPostLoginDestination();
    setState(() {
      _detailPageType = null;
      _selectedProductSlug = null;
      _selectedTransactionReference = null;
      _selectedIndex = _loginTabIndex;
    });
  }

  Future<void> _handleRefresh() async {
    await _loadCategories();
    await _refreshHomeData(silent: false);
  }

  void _closeDetailPage() {
    setState(() {
      _detailPageType = null;
      _selectedProductSlug = null;
      _selectedTransactionReference = null;
    });
  }

  Future<void> _confirmLogout() async {
    final onLogout = widget.onLogout;
    if (onLogout == null) {
      return;
    }

    final shouldLogout = await showDialog<bool>(
      context: context,
      builder: (dialogContext) {
        return AlertDialog(
          title: const Text('Log out?'),
          content: const Text('Do you want to log out of the app now?'),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(dialogContext, true),
              child: const Text('Log out'),
            ),
          ],
        );
      },
    );

    if (shouldLogout == true) {
      await onLogout();
    }
  }

  Future<bool> _onWillPop() async {
    final scaffoldState = _scaffoldKey.currentState;
    if (scaffoldState?.isEndDrawerOpen ?? false) {
      Navigator.of(context).pop();
      return false;
    }

    if (_detailPageType != null) {
      _closeDetailPage();
      return false;
    }

    if (_selectedIndex == _browseTabIndex && _categoryTrail.isNotEmpty) {
      await _goBackBrowseCategory();
      return false;
    }

    if (!_isAuthenticated && _selectedIndex == _loginTabIndex) {
      setState(() {
        final restored = _restorePreLoginDestination();
        if (!restored) {
          _selectedIndex = 0;
        }
      });
      return false;
    }

    if (_selectedIndex != 0) {
      setState(() {
        _selectedIndex = 0;
        _navBarOpacity = 1.0;
      });
      return false;
    }

    return true;
  }

  void _handleBackPress() {
    final scaffoldState = _scaffoldKey.currentState;
    if (scaffoldState?.isEndDrawerOpen ?? false) {
      Navigator.of(context).pop();
      return;
    }

    if (_detailPageType != null) {
      _closeDetailPage();
      return;
    }

    if (_selectedIndex == _browseTabIndex && _categoryTrail.isNotEmpty) {
      unawaited(_goBackBrowseCategory());
      return;
    }

    if (!_isAuthenticated && _selectedIndex == _loginTabIndex) {
      setState(() {
        final restored = _restorePreLoginDestination();
        if (!restored) {
          _selectedIndex = 0;
        }
      });
      return;
    }

    if (_selectedIndex != 0) {
      setState(() {
        _selectedIndex = 0;
        _navBarOpacity = 1.0;
      });
    }
  }

  PopupMenuItem<ThemeMode> _appearanceMenuItem(
    ThemeMode mode,
    String label,
    IconData icon,
  ) => PopupMenuItem<ThemeMode>(
    value: mode,
    child: Row(
      children: [Icon(icon, size: 20), const SizedBox(width: 12), Text(label)],
    ),
  );

  @override
  Widget build(BuildContext context) {
    if (!widget.privacyNoticeAccepted) {
      return LegalAcceptanceScreen(onAccept: widget.onAcceptPrivacyNotice);
    }

    final appLogoAsset = widget.isDarkMode
        ? 'assets/images/logo-rentalution-dark.png'
        : 'assets/images/logo-rentalution.png';

    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, result) {
        if (didPop) {
          return;
        }
        _handleBackPress();
      },
      child: Scaffold(
        key: _scaffoldKey,
        appBar: AppBar(
          title: RentalutionAppBarLogo(assetPath: appLogoAsset),
          actions: [
            IconButton(
              onPressed: _categoriesLoading || widget.loading
                  ? null
                  : _handleRefresh,
              icon: const Icon(Icons.refresh),
              tooltip: 'Refresh',
            ),
            if (widget.onOpenDevServerSettings != null)
              IconButton(
                onPressed: widget.onOpenDevServerSettings,
                icon: const Icon(Icons.settings_ethernet),
                tooltip: 'Development server',
              ),
            PopupMenuButton<ThemeMode>(
              tooltip: 'Appearance',
              initialValue: widget.themeMode,
              onSelected: (mode) => widget.onThemeModeChanged?.call(
                mode == ThemeMode.system ? null : mode == ThemeMode.dark,
              ),
              icon: Icon(
                widget.themeMode == ThemeMode.system
                    ? Icons.brightness_auto
                    : widget.isDarkMode
                    ? Icons.dark_mode
                    : Icons.light_mode,
              ),
              itemBuilder: (context) => [
                _appearanceMenuItem(
                  ThemeMode.system,
                  'System',
                  Icons.brightness_auto,
                ),
                _appearanceMenuItem(ThemeMode.light, 'Light', Icons.light_mode),
                _appearanceMenuItem(ThemeMode.dark, 'Dark', Icons.dark_mode),
              ],
            ),
            if (_showFilterDrawerAction)
              IconButton(
                onPressed: () => _scaffoldKey.currentState?.openEndDrawer(),
                icon: const Icon(Icons.tune),
                tooltip: 'Filters',
              ),
            if (_isAuthenticated)
              IconButton(
                onPressed: _confirmLogout,
                icon: const Icon(Icons.logout),
                tooltip: 'Sign out',
              ),
          ],
        ),
        endDrawer: _showFilterDrawerAction ? _buildHomeFilterDrawer() : null,
        body: NotificationListener<ScrollNotification>(
          onNotification: (notification) {
            if (!Platform.isAndroid) {
              return false;
            }
            if (notification is ScrollUpdateNotification) {
              final delta = notification.scrollDelta ?? 0;
              final metrics = notification.metrics;
              final atTop = metrics.pixels <= metrics.minScrollExtent;
              final atBottom = metrics.pixels >= metrics.maxScrollExtent;
              if ((atTop || atBottom) && _navBarOpacity != 1.0) {
                setState(() => _navBarOpacity = 1.0);
              } else if (delta > 5 && _navBarOpacity != 0.0 && !atTop) {
                setState(() => _navBarOpacity = 0.0);
              }
            }
            return false;
          },
          child: Container(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: rentalutionBackgroundGradient(
                  widget.isDarkMode ? Brightness.dark : Brightness.light,
                ),
              ),
            ),
            child: _buildBody(),
          ),
        ),
        bottomNavigationBar: AnimatedOpacity(
          opacity: Platform.isAndroid ? _navBarOpacity : 1.0,
          duration: const Duration(milliseconds: 250),
          child: BottomNavigationBar(
            currentIndex: _selectedIndex,
            onTap: (index) {
              setState(() {
                if (!_isAuthenticated && index == _loginTabIndex) {
                  _rememberPostLoginDestination();
                }
                // Always dismiss detail overlays before switching tabs.
                _detailPageType = null;
                _selectedProductSlug = null;
                _selectedTransactionReference = null;
                _selectedIndex = index;
                _navBarOpacity = 1.0;
              });
              if (index == _browseTabIndex) {
                _resetBrowseToTop();
              }
            },
            type: BottomNavigationBarType.fixed,
            items: _isAuthenticated
                ? [
                    _navItem(Icons.home_outlined, 'Home', _selectedIndex == 0),
                    _navItem(
                      Icons.explore_outlined,
                      'Browse',
                      _selectedIndex == 1,
                    ),
                    _navItem(
                      Icons.person_outline,
                      'My Rentalution',
                      _selectedIndex == 2,
                    ),
                    _navItem(Icons.search, 'Search', _selectedIndex == 3),
                  ]
                : [
                    _navItem(Icons.home_outlined, 'Home', _selectedIndex == 0),
                    _navItem(
                      Icons.explore_outlined,
                      'Browse',
                      _selectedIndex == 1,
                    ),
                    _navItem(Icons.search, 'Search', _selectedIndex == 2),
                    _navItem(Icons.login, 'Log in', _selectedIndex == 3),
                  ],
          ),
        ),
      ),
    );
  }

  Widget _buildBody() {
    // Show detail pages if a detail page type is set
    if (_detailPageType != null) {
      switch (_detailPageType) {
        case 'product':
          return _buildProductDetailPage(_closeDetailPage);
        case 'orders':
          return _buildOrdersPage(_closeDetailPage);
        case 'transactions':
          return _buildTransactionsPage(_closeDetailPage);
        case 'inbox':
          return _buildInboxPage(_closeDetailPage);
        case 'transaction-detail':
          return _buildTransactionDetailPage(_closeDetailPage);
        case 'account':
          return _buildAccountPage(_closeDetailPage);
        case 'payment':
          return _buildPaymentPage(_closeDetailPage);
        case 'kyc':
          return KycScreen(
            accessToken: widget.accessToken,
            accountRepository: widget.accountRepository,
            onBack: _closeDetailPage,
          );
        case 'favourites':
          return _buildFavouritesPage(_closeDetailPage);
        case 'notification-settings':
          return _buildNotificationSettingsPage(_closeDetailPage);
        case 'friends':
          return FriendsScreen(
            accessToken: widget.accessToken,
            friendsRepository: widget.friendsRepository,
            onBack: _closeDetailPage,
          );
        default:
          return const SizedBox.shrink();
      }
    }

    // Otherwise show tab content
    if (!_isAuthenticated) {
      switch (_selectedIndex) {
        case 0:
          return _buildHomeLanding();
        case 1:
          return _buildBrowse();
        case 2:
          return _buildSearch();
        case 3:
          final onLogin = widget.onLogin;
          if (onLogin == null) {
            return const SizedBox.shrink();
          }
          return LoginScreen(
            busy: widget.authBusy,
            embedded: true,
            onClose: () {
              setState(() {
                final restored = _restorePreLoginDestination();
                if (!restored) {
                  _selectedIndex = 0;
                }
              });
            },
            showBiometricLogin: widget.showBiometricLogin,
            onBiometricLogin: widget.onBiometricLogin,
            onOpenRegister: () async {
              return Navigator.of(context).push<AuthSession>(
                MaterialPageRoute(
                  builder: (_) => RegisterScreen(
                    authRepository: widget.authRepository,
                    enableGoogleSignIn:
                        widget.authRepository.googleSignInAvailable,
                    enableAppleSignIn:
                        widget.authRepository.appleSignInAvailable,
                  ),
                ),
              );
            },
            onGoogleSignIn: widget.authRepository.googleSignInAvailable
                ? widget.authRepository.signInWithGoogle
                : null,
            onAppleSignIn: widget.authRepository.appleSignInAvailable
                ? widget.authRepository.signInWithApple
                : null,
            onVerifySocialLink: (challengeId, code) => widget.authRepository
                .verifySocialLink(challengeId: challengeId, code: code),
            onResendSocialLink: (challengeId) => widget.authRepository
                .resendSocialLinkCode(challengeId: challengeId),
            onRegistered: widget.onRegistered,
            onOpenPasswordReset: () async {
              final onOpenPasswordReset = widget.onOpenPasswordReset;
              if (onOpenPasswordReset == null) {
                return;
              }
              await onOpenPasswordReset();
            },
            onLogin: onLogin,
          );
        default:
          return _buildHomeLanding();
      }
    }

    switch (_selectedIndex) {
      case 0:
        return _buildHomeLanding();
      case 1:
        return _buildBrowse();
      case 2:
        return MyRentalutionScreen(
          onAccountAmend: _openAccountDetails,
          onOpenInbox: _openInbox,
          onOpenFriends: _openFriends,
          onOpenMyOrders: _openMyOrders,
          onOpenListMyItem: _openListMyItem,
          onOpenMyTransactions: _openMyTransactions,
          onOpenFavourites: _openFavourites,
          onOpenPaymentMethods: _openPaymentMethods,
          onOpenKyc: _openKyc,
          onOpenNotificationSettings: _openNotificationSettings,
          openBookingsCount: _openBookingsCount,
          activeListingsCount: _orders.length,
          messagesCount: _inboxMessages.length,
          favouritesCount: _favouriteOrders.length,
          biometricAvailable: widget.biometricAvailable,
          biometricEnabled: widget.biometricEnabled,
          onBiometricToggle: widget.onBiometricToggle == null
              ? null
              : (enabled) {
                  widget.onBiometricToggle!(enabled);
                },
        );
      case 3:
        return _buildSearch();
      default:
        return const SizedBox.shrink();
    }
  }

  Widget _buildNotificationSettingsPage(VoidCallback onClose) {
    final onUpdateNotificationPreferences =
        widget.onUpdateNotificationPreferences;
    if (onUpdateNotificationPreferences == null) {
      return const SizedBox.shrink();
    }

    return NotificationSettingsScreen(
      initialPreferences: widget.notificationPreferences,
      onSave: onUpdateNotificationPreferences,
      onBack: onClose,
    );
  }

  Widget _buildBrowse() {
    final locationLabel = _browseLocationController.text.trim();
    final currentCategories = _currentBrowseCategories();

    if (_selectedCategorySlug == null) {
      return SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(_browseDistanceHeading(locationLabel)),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: OutlinedButton.icon(
                            onPressed: _locating ? null : _useCurrentLocation,
                            icon: const Icon(Icons.my_location),
                            label: const Text('Use my location'),
                          ),
                        ),
                        const SizedBox(width: 8),
                        OutlinedButton.icon(
                          onPressed: () =>
                              _scaffoldKey.currentState?.openEndDrawer(),
                          icon: const Icon(Icons.tune),
                          label: const Text('Filters'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 20),
            _buildCategoryCardsWrap(currentCategories),
          ],
        ),
      );
    }
    return _buildCategoryProducts();
  }

  Widget _buildHomeLanding() {
    if (_categoriesLoading) {
      return const Center(child: CircularProgressIndicator());
    }

    final currentCategories = _currentBrowseCategories();
    final textTheme = Theme.of(context).textTheme;
    const homeBenefits = <({IconData icon, String title, String body})>[
      (
        icon: Icons.handshake_outlined,
        title: 'Borrow',
        body: 'Find useful items nearby for a fraction of buying new.',
      ),
      (
        icon: Icons.savings_outlined,
        title: 'Lend & Earn',
        body:
            'List items you own and earn while they would otherwise sit unused.',
      ),
      (
        icon: Icons.verified_user_outlined,
        title: 'Protected',
        body:
            'Deposit holds, condition evidence and a clear returns flow protect both sides.',
      ),
      (
        icon: Icons.eco_outlined,
        title: 'Reuse',
        body:
            'Sharing reduces production and waste. The most sustainable item is one already made.',
      ),
    ];
    final expandedBenefit = _expandedHomeBenefitIndex == null
        ? null
        : homeBenefits[_expandedHomeBenefitIndex!];

    return SingleChildScrollView(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _sectionTitle('Borrow nearby. Earn from what you own.'),
          const SizedBox(height: 4),
          Text(
            'Rent useful items from neighbours with clear protections built in.',
            style: textTheme.bodyMedium,
          ),
          const SizedBox(height: 16),
          LayoutBuilder(
            builder: (context, constraints) {
              return GridView.count(
                crossAxisCount: constraints.maxWidth >= 760 ? 4 : 2,
                crossAxisSpacing: 8,
                mainAxisSpacing: 8,
                mainAxisExtent: 64,
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                children: List.generate(homeBenefits.length, (index) {
                  final benefit = homeBenefits[index];
                  final isExpanded = _expandedHomeBenefitIndex == index;
                  return _buildHomePill(
                    icon: benefit.icon,
                    title: benefit.title,
                    isExpanded: isExpanded,
                    onTap: () => setState(() {
                      _expandedHomeBenefitIndex = isExpanded ? null : index;
                    }),
                  );
                }),
              );
            },
          ),
          AnimatedSize(
            duration: const Duration(milliseconds: 220),
            curve: Curves.easeInOut,
            alignment: Alignment.topCenter,
            child: expandedBenefit == null
                ? const SizedBox(width: double.infinity)
                : Padding(
                    key: ValueKey(_expandedHomeBenefitIndex),
                    padding: const EdgeInsets.only(top: 8),
                    child: Card(
                      margin: EdgeInsets.zero,
                      child: ListTile(
                        leading: Icon(
                          expandedBenefit.icon,
                          color: RentalutionPalette.brandTeal,
                        ),
                        title: Text(expandedBenefit.title),
                        subtitle: Text(expandedBenefit.body),
                      ),
                    ),
                  ),
          ),
          const SizedBox(height: 18),
          Card(
            margin: EdgeInsets.zero,
            child: ExpansionTile(
              leading: const Icon(Icons.help_outline),
              title: const Text('Common questions'),
              subtitle: const Text('Rentals, deposits and support'),
              children: [
                _buildFaqCard(
                  question: 'Who am I renting from?',
                  answer:
                      'You rent directly from other users nearby. rentalution matches you and handles the transaction structure.',
                ),
                _buildFaqCard(
                  question: 'Is my deposit safe?',
                  answer: _longTermRentalsEnabled
                      ? 'Deposits are handled according to rental length. For longer rentals the deposit is charged and the returned portion is refunded after return.'
                      : 'Deposits are held as card authorisation holds and released after return unless an agreed outcome requires a deduction.',
                ),
                _buildFaqCard(
                  question: 'What if something goes wrong?',
                  answer:
                      'The returns process supports condition evidence and includes a dispute path for fair resolution.',
                ),
                _buildFaqCard(
                  question: 'What does rentalution charge?',
                  answer:
                      'Registration and listing are free. A small percentage fee is charged only on completed rentals.',
                ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          Card(
            margin: EdgeInsets.zero,
            child: ExpansionTile(
              leading: const Icon(Icons.receipt_long_outlined),
              title: const Text('Transparent pricing'),
              subtitle: const Text('Fees and deposit holds'),
              onExpansionChanged: (expanded) {
                if (expanded) {
                  unawaited(_loadServiceFeeBands());
                }
              },
              children: [
                _buildFeeCard(
                  title: 'Free',
                  body:
                      'Accounts are free. Listing items and sending rental enquiries are always free.',
                ),
                _buildFeeCard(
                  title: 'Platform fee',
                  body: _platformFeeDescription(),
                ),
                Card(
                  margin: EdgeInsets.zero,
                  child: ExpansionTile(
                    title: const Text('Deposit handling'),
                    children: [
                      _buildFeeCard(
                        title: 'Short term · up to 6 days',
                        body:
                            'The deposit is held as a card authorisation. After return, it is released unless an agreed return or dispute outcome requires a deduction.',
                      ),
                      _buildFeeCard(
                        title: 'Medium term · 7–30 days',
                        body:
                            'The deposit is held as a card authorisation on a Visa or Mastercard credit card. After return, it is released unless an agreed return or dispute outcome requires a deduction.',
                      ),
                      if (_longTermRentalsEnabled)
                        _buildFeeCard(
                          title: 'Long term · over 30 days',
                          body:
                              'The full deposit is charged rather than held as a card authorisation. Any amount due back is refunded after return. A small additional fee applies because the deposit is charged upfront.',
                        ),
                    ],
                  ),
                ),
                _buildFeeCard(
                  title: 'No hidden fees',
                  body:
                      'Both sides see the full cost breakdown before confirming a rental.',
                ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          _sectionTitle('Browse categories'),
          const SizedBox(height: 10),
          _buildCategoryCardsWrap(currentCategories),
          const SizedBox(height: 22),
          Center(
            child: Image.asset(
              'assets/images/footer-icon.png',
              width: 56,
              height: 56,
              filterQuality: FilterQuality.high,
            ),
          ),
          const SizedBox(height: 8),
        ],
      ),
    );
  }

  Widget _buildHomePill({
    required IconData icon,
    required String title,
    required bool isExpanded,
    required VoidCallback onTap,
  }) {
    return Card(
      margin: EdgeInsets.zero,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
          child: Row(
            children: [
              Icon(icon, color: RentalutionPalette.brandTeal),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  title,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              Icon(
                isExpanded ? Icons.expand_less : Icons.expand_more,
                size: 20,
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildFaqCard({required String question, required String answer}) {
    return ExpansionTile(
      title: Text(question),
      childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      children: [Text(answer, style: Theme.of(context).textTheme.bodyMedium)],
    );
  }

  Widget _buildFeeCard({required String title, required String body}) {
    return ExpansionTile(
      title: Text(title, style: const TextStyle(fontWeight: FontWeight.w700)),
      childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      children: [Text(body, style: Theme.of(context).textTheme.bodyMedium)],
    );
  }

  Widget _buildServerUnavailableCard({
    required String message,
    required VoidCallback? onRetry,
  }) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(
                  maxWidth: 190,
                  maxHeight: 145,
                ),
                child: Image.asset(
                  'assets/images/server-not-available-mobile.png',
                  fit: BoxFit.contain,
                  filterQuality: FilterQuality.medium,
                  semanticLabel: 'Server connection unavailable',
                ),
              ),
            ),
            const SizedBox(height: 10),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 48,
                  height: 48,
                  decoration: BoxDecoration(
                    color: RentalutionPalette.brandTeal.withOpacity(0.12),
                    shape: BoxShape.circle,
                  ),
                  child: const Icon(
                    Icons.cloud_off_outlined,
                    color: RentalutionPalette.brandTeal,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Cannot contact Rentalution servers',
                        style: Theme.of(context).textTheme.titleMedium
                            ?.copyWith(fontWeight: FontWeight.w800),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        message,
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),
            FilledButton.icon(
              style: FilledButton.styleFrom(
                backgroundColor: RentalutionPalette.brandTeal,
              ),
              onPressed: onRetry,
              icon: const Icon(Icons.refresh),
              label: const Text('Retry'),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildCategoryCardsWrap(List<CategorySummary> categories) {
    if (_categoriesUnavailable) {
      return _buildServerUnavailableCard(
        message:
            'Your connection may be offline. Your home information is still available below.',
        onRetry: _categoriesLoading ? null : _loadCategories,
      );
    }

    if (categories.isEmpty) {
      return const Card(
        child: Padding(
          padding: EdgeInsets.all(16),
          child: Text('No categories available yet.'),
        ),
      );
    }

    return LayoutBuilder(
      builder: (context, constraints) {
        final screenWidth = constraints.maxWidth;
        final isLandscape =
            MediaQuery.of(context).orientation == Orientation.landscape;

        final columns = switch (screenWidth) {
          >= 1200 => 4,
          >= 760 => 3,
          _ => 2,
        };

        return GridView.builder(
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
            crossAxisCount: columns,
            crossAxisSpacing: 10,
            mainAxisSpacing: 10,
            childAspectRatio: isLandscape
                ? columns == 3
                      ? 1.4
                      : 1.5
                : 1.0,
          ),
          itemCount: categories.length,
          itemBuilder: (context, index) {
            final cat = categories[index];
            final isPending = _browsePendingCategorySlug == cat.slug;
            return AnimatedScale(
              duration: const Duration(milliseconds: 120),
              scale: isPending ? 0.985 : 1.0,
              child: Stack(
                fit: StackFit.expand,
                children: [
                  Card(
                    elevation: 2,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14),
                      side: const BorderSide(
                        color: Color(0xFF2EC4B6),
                        width: 1.5,
                      ),
                    ),
                    child: InkWell(
                      borderRadius: BorderRadius.circular(14),
                      onTap: isPending ? null : () => _openBrowseCategory(cat),
                      child: LayoutBuilder(
                        builder: (context, cardConstraints) {
                          final imageUrl = cat.thumbnailUrl.isNotEmpty
                              ? cat.thumbnailUrl
                              : cat.imageUrl;
                          final thumbnailHeight =
                              (cardConstraints.maxWidth * 0.4)
                                  .clamp(112.0, 160.0)
                                  .toDouble();

                          return Padding(
                            padding: const EdgeInsets.all(12),
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                if (isLandscape)
                                  SizedBox(
                                    height: thumbnailHeight,
                                    width: double.infinity,
                                    child: _categoryThumb(imageUrl),
                                  )
                                else
                                  Expanded(child: _categoryThumb(imageUrl)),
                                const SizedBox(height: 8),
                                Text(
                                  cat.title,
                                  textAlign: TextAlign.center,
                                  maxLines: 2,
                                  overflow: TextOverflow.ellipsis,
                                  style: Theme.of(context).textTheme.titleSmall,
                                ),
                              ],
                            ),
                          );
                        },
                      ),
                    ),
                  ),
                  if (isPending)
                    Positioned.fill(
                      child: DecoratedBox(
                        decoration: BoxDecoration(
                          color: Colors.white.withOpacity(0.58),
                          borderRadius: BorderRadius.circular(14),
                        ),
                        child: const Center(
                          child: SizedBox(
                            width: 22,
                            height: 22,
                            child: CircularProgressIndicator(strokeWidth: 2.4),
                          ),
                        ),
                      ),
                    ),
                ],
              ),
            );
          },
        );
      },
    );
  }

  Widget _buildCategoryProducts() {
    final selectedCat = _categoryTrail.isNotEmpty
        ? _categoryTrail.last
        : _categories.where((c) => c.slug == _selectedCategorySlug).firstOrNull;
    final locationLabel = _browseLocationController.text.trim();
    final isLandscape =
        MediaQuery.of(context).orientation == Orientation.landscape;
    final heroAspectRatio = isLandscape ? 6.0 : 2.7;

    return CustomScrollView(
      slivers: [
        if (selectedCat != null)
          SliverToBoxAdapter(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(20),
                child: AspectRatio(
                  aspectRatio: heroAspectRatio,
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      _categoryHeroImage(selectedCat.imageUrl),
                      DecoratedBox(
                        decoration: BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [
                              Colors.white.withOpacity(0.12),
                              Colors.white.withOpacity(0.38),
                            ],
                          ),
                        ),
                      ),
                      Positioned(
                        top: 8,
                        left: 8,
                        child: SafeArea(
                          bottom: false,
                          child: IconButton(
                            onPressed: _goBackBrowseCategory,
                            style: IconButton.styleFrom(
                              backgroundColor: Colors.white.withOpacity(0.78),
                              foregroundColor: const Color(0xFF1A2A3F),
                            ),
                            icon: const Icon(Icons.arrow_back),
                            tooltip: 'Back to categories',
                          ),
                        ),
                      ),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(18, 0, 18, 0),
                        child: Align(
                          alignment: Alignment.center,
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(maxWidth: 520),
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              crossAxisAlignment: CrossAxisAlignment.center,
                              children: [
                                Text(
                                  selectedCat.title,
                                  textAlign: TextAlign.center,
                                  maxLines: 2,
                                  overflow: TextOverflow.ellipsis,
                                  style: Theme.of(context)
                                      .textTheme
                                      .headlineMedium
                                      ?.copyWith(
                                        color: const Color(0xFF132644),
                                        fontWeight: FontWeight.w800,
                                        height: 1.02,
                                      ),
                                ),
                                if (selectedCat.description
                                    .trim()
                                    .isNotEmpty) ...[
                                  const SizedBox(height: 8),
                                  Text(
                                    _plainCategoryDescription(
                                      selectedCat.description,
                                    ),
                                    textAlign: TextAlign.center,
                                    maxLines: 3,
                                    overflow: TextOverflow.ellipsis,
                                    style: Theme.of(context)
                                        .textTheme
                                        .bodyMedium
                                        ?.copyWith(
                                          color: const Color(0xFF2F3B46),
                                          height: 1.25,
                                        ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        if (selectedCat != null)
          const SliverToBoxAdapter(child: SizedBox(height: 12)),
        SliverToBoxAdapter(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 0),
            child: Card(
              margin: EdgeInsets.zero,
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _buildBrowseBreadcrumb(),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: Text(_browseDistanceHeading(locationLabel)),
                        ),
                        IconButton(
                          onPressed: _locating ? null : _useCurrentLocation,
                          icon: const Icon(Icons.my_location),
                          tooltip: 'Use my location',
                        ),
                        IconButton(
                          onPressed: () =>
                              _scaffoldKey.currentState?.openEndDrawer(),
                          icon: const Icon(Icons.tune),
                          tooltip: 'Filters',
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
        SliverToBoxAdapter(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(8, 8, 8, 0),
            child: TextButton.icon(
              onPressed: _goBackBrowseCategory,
              icon: const Icon(Icons.arrow_back),
              label: const Text('Up one level'),
            ),
          ),
        ),
        SliverToBoxAdapter(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
            child: Row(
              children: [
                Expanded(
                  child: _sectionTitle(selectedCat?.title ?? 'Items listed'),
                ),
              ],
            ),
          ),
        ),
        if (_browseLoading)
          const SliverFillRemaining(
            child: Center(child: CircularProgressIndicator()),
          )
        else if (_browseProducts.isEmpty && _currentBrowseCategories().isEmpty)
          SliverFillRemaining(
            hasScrollBody: false,
            child: Center(child: Text('No products listed in this category.')),
          )
        else
          SliverPadding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            sliver: SliverLayoutBuilder(
              builder: (context, constraints) {
                final config = _browseProductGridConfig(
                  constraints.crossAxisExtent,
                );

                return SliverGrid(
                  gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                    crossAxisCount: config.columns,
                    crossAxisSpacing: 10,
                    mainAxisSpacing: 10,
                    childAspectRatio: config.childAspectRatio,
                  ),
                  delegate: SliverChildBuilderDelegate((context, index) {
                    final product = _browseProducts[index];
                    final productImage = product.thumbnailUrl.isNotEmpty
                        ? product.thumbnailUrl
                        : product.imageUrl;
                    return Card(
                      child: InkWell(
                        borderRadius: BorderRadius.circular(12),
                        onTap: () => _openProduct(product.slug),
                        child: Padding(
                          padding: const EdgeInsets.all(8),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              SizedBox(
                                height: config.thumbnailSize,
                                child: Center(
                                  child: _productThumb(
                                    productImage,
                                    width: config.thumbnailSize,
                                    height: config.thumbnailSize,
                                  ),
                                ),
                              ),
                              const SizedBox(height: 6),
                              Text(
                                product.name,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: Theme.of(context).textTheme.bodyMedium
                                    ?.copyWith(
                                      fontSize: 13,
                                      fontWeight: FontWeight.w600,
                                    ),
                              ),
                              const SizedBox(height: 4),
                              Text(
                                product.nearestDistanceKm != null
                                    ? '${product.activeOrderCount} listed | ${product.nearestDistanceKm!.toStringAsFixed(1)} km'
                                    : '${product.activeOrderCount} listed',
                                textAlign: TextAlign.center,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: Theme.of(
                                  context,
                                ).textTheme.bodySmall?.copyWith(fontSize: 11),
                              ),
                            ],
                          ),
                        ),
                      ),
                    );
                  }, childCount: _browseProducts.length),
                );
              },
            ),
          ),
        if (_currentBrowseCategories().isNotEmpty) ...[
          SliverToBoxAdapter(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
              child: _buildCategoryCardsWrap(_currentBrowseCategories()),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildSearch() {
    final hasResults = _searchResults.isNotEmpty;
    final searchTerm = _searchController.text.trim();
    final locationTerm = _searchLocationController.text.trim();
    return CustomScrollView(
      slivers: [
        SliverPadding(
          padding: const EdgeInsets.all(16),
          sliver: SliverList(
            delegate: SliverChildListDelegate([
              TextField(
                controller: _searchController,
                textInputAction: TextInputAction.search,
                decoration: InputDecoration(
                  hintText: 'Search items',
                  prefixIcon: const Icon(Icons.search),
                  filled: true,
                  suffixIcon: IconButton(
                    tooltip: 'Search',
                    onPressed: _searchLoading ? null : _searchProducts,
                    icon: _searchLoading
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.arrow_forward),
                  ),
                ),
                onSubmitted: (_) => _searchProducts(),
                onChanged: (value) => _scheduleSearchSuggestions(value),
              ),
              const SizedBox(height: 10),
              TextField(
                controller: _searchLocationController,
                textInputAction: TextInputAction.done,
                decoration: InputDecoration(
                  hintText: 'Town or postcode',
                  prefixIcon: const Icon(Icons.pin_drop_outlined),
                  filled: true,
                  isDense: true,
                  suffixIcon: IconButton(
                    tooltip: 'Use my location',
                    onPressed: _searchLoading ? null : _useCurrentLocation,
                    icon: _locating
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.my_location),
                  ),
                ),
                onSubmitted: (_) => _searchProducts(),
                onChanged: (_) {
                  _searchLocationQueryOverride = null;
                },
              ),
              if (_searchSuggestions.isNotEmpty) ...[
                const SizedBox(height: 10),
                _searchSectionHeader('Products'),
                ..._searchSuggestions
                    .take(5)
                    .map(
                      (product) => Card(
                        elevation: 0,
                        child: ListTile(
                          leading: const Icon(Icons.search),
                          title: Text(product.name),
                          subtitle: Text(product.categoryTitle),
                          onTap: _searchLoading
                              ? null
                              : () => _selectSearchSuggestion(product),
                        ),
                      ),
                    ),
              ],
              if (_searchCategorySuggestions.isNotEmpty) ...[
                const SizedBox(height: 12),
                _searchSectionHeader('Categories'),
                ..._searchCategorySuggestions.map(
                  (category) => Card(
                    elevation: 0,
                    child: ListTile(
                      dense: true,
                      contentPadding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 2,
                      ),
                      leading: SizedBox(
                        width: 44,
                        height: 44,
                        child: _categoryThumb(
                          category.thumbnailUrl.isNotEmpty
                              ? category.thumbnailUrl
                              : category.imageUrl,
                        ),
                      ),
                      title: Text(
                        category.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      subtitle: Text(
                        category.parentSlug.isEmpty
                            ? 'Top level category'
                            : 'Category',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      onTap: _searchLoading
                          ? null
                          : () => _selectSearchCategory(category),
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 12),
              Center(
                child: FilledButton.icon(
                  style: FilledButton.styleFrom(
                    backgroundColor: RentalutionPalette.accentCoral,
                  ),
                  onPressed: _searchLoading ? null : _searchProducts,
                  icon: _searchLoading
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.search),
                  label: const Text('Search'),
                ),
              ),
              const SizedBox(height: 12),
            ]),
          ),
        ),
        if (_searchLoading)
          const SliverFillRemaining(
            child: Center(child: CircularProgressIndicator()),
          )
        else if (_searchUnavailable)
          SliverToBoxAdapter(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
              child: _buildServerUnavailableCard(
                message:
                    'Your connection may be offline. Please try your search again.',
                onRetry: _searchLoading ? null : _searchProducts,
              ),
            ),
          )
        else if (!hasResults)
          SliverFillRemaining(
            hasScrollBody: false,
            child: Center(
              child: Text(
                searchTerm.isEmpty
                    ? 'Search by keyword or location to find listings.'
                    : 'No results found. Try a different search term or location.',
                textAlign: TextAlign.center,
                style: Theme.of(context).textTheme.bodyLarge,
              ),
            ),
          )
        else
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
            sliver: SliverList(
              delegate: SliverChildBuilderDelegate((context, index) {
                final product = _searchResults[index];
                final details = <String>[
                  product.categoryTitle,
                  '${product.activeOrderCount} active listing${product.activeOrderCount == 1 ? '' : 's'}',
                ];
                if (product.nearestDistanceKm != null) {
                  details.add(
                    '${product.nearestDistanceKm!.toStringAsFixed(1)} km away',
                  );
                }
                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Card(
                    child: InkWell(
                      borderRadius: BorderRadius.circular(12),
                      onTap: () => _openProduct(product.slug),
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            _productThumb(
                              product.thumbnailUrl.isNotEmpty
                                  ? product.thumbnailUrl
                                  : product.imageUrl,
                            ),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          product.name,
                                          style: Theme.of(
                                            context,
                                          ).textTheme.titleMedium,
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 6),
                                  Text(
                                    details.join(' • '),
                                    style: Theme.of(
                                      context,
                                    ).textTheme.bodySmall,
                                    maxLines: 2,
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                  if (product.tags.isNotEmpty) ...[
                                    const SizedBox(height: 8),
                                    Wrap(
                                      spacing: 6,
                                      runSpacing: 6,
                                      children: product.tags
                                          .take(3)
                                          .map(_searchMetaChip)
                                          .toList(growable: false),
                                    ),
                                  ],
                                ],
                              ),
                            ),
                            const SizedBox(width: 8),
                            const Icon(Icons.chevron_right),
                          ],
                        ),
                      ),
                    ),
                  ),
                );
              }, childCount: _searchResults.length),
            ),
          ),
      ],
    );
  }

  Widget _searchMetaChip(String label) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(label, style: Theme.of(context).textTheme.labelSmall),
    );
  }

  Widget _sectionTitle(String text) {
    return Text(text, style: Theme.of(context).textTheme.titleLarge);
  }

  Widget _categoryThumb(String imageUrl) {
    final theme = Theme.of(context);
    final placeholderColor =
        theme.cardTheme.color ?? theme.colorScheme.surfaceContainerHighest;
    if (imageUrl.trim().isEmpty) {
      return const Icon(
        Icons.category_outlined,
        size: 48,
        color: Color(0xFF2E7D6B),
      );
    }

    return ClipRRect(
      borderRadius: BorderRadius.circular(10),
      child: Container(
        color: placeholderColor,
        child: CachedNetworkImage(
          imageUrl: imageUrl,
          memCacheWidth: 240,
          memCacheHeight: 240,
          maxWidthDiskCache: 480,
          maxHeightDiskCache: 480,
          imageBuilder: (context, imageProvider) => Image(
            image: imageProvider,
            fit: BoxFit.cover,
            filterQuality: FilterQuality.low,
          ),
          placeholder: (context, url) => const Center(
            child: SizedBox(
              width: 20,
              height: 20,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
          errorWidget: (context, error, stackTrace) {
            return const Icon(
              Icons.category_outlined,
              size: 48,
              color: Color(0xFF2E7D6B),
            );
          },
        ),
      ),
    );
  }

  Future<void> _prefetchCategoryImages(Iterable<String> imageUrls) async {
    final urls = imageUrls
        .where((url) => url.trim().isNotEmpty)
        .toList(growable: false);
    if (urls.isEmpty) {
      return;
    }

    await Future.wait(
      urls.map((imageUrl) async {
        try {
          await precacheImage(NetworkImage(imageUrl), context);
        } catch (_) {
          // Ignore cache failures; the UI fallbacks still apply.
        }
      }),
    );
  }

  String _plainCategoryDescription(String description) {
    final stripped = description
        .replaceAll(RegExp(r'<br\s*/?>', caseSensitive: false), ' ')
        .replaceAll(RegExp(r'<[^>]+>'), ' ')
        .replaceAll(RegExp(r'&nbsp;'), ' ')
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();
    return stripped;
  }

  Widget _categoryHeroImage(String imageUrl) {
    final theme = Theme.of(context);
    final bgColor =
        theme.cardTheme.color ?? theme.colorScheme.surfaceContainerHighest;
    if (imageUrl.trim().isEmpty) {
      return Container(
        color: bgColor,
        alignment: Alignment.center,
        child: const Icon(
          Icons.category_outlined,
          size: 56,
          color: Color(0xFF2E7D6B),
        ),
      );
    }

    return CachedNetworkImage(
      imageUrl: imageUrl,
      memCacheWidth: 1400,
      memCacheHeight: 800,
      maxWidthDiskCache: 1600,
      maxHeightDiskCache: 1200,
      imageBuilder: (context, imageProvider) => Opacity(
        opacity: 0.84,
        child: Image(
          image: imageProvider,
          fit: BoxFit.cover,
          filterQuality: FilterQuality.medium,
        ),
      ),
      placeholder: (context, url) => const ColoredBox(
        color: Color(0xFF294B55),
        child: Center(
          child: SizedBox(
            width: 28,
            height: 28,
            child: CircularProgressIndicator(strokeWidth: 2),
          ),
        ),
      ),
      errorWidget: (context, error, stackTrace) {
        return Container(
          color: bgColor,
          alignment: Alignment.center,
          child: const Icon(
            Icons.category_outlined,
            size: 56,
            color: Color(0xFF2E7D6B),
          ),
        );
      },
    );
  }

  _BrowseProductGridConfig _browseProductGridConfig(double width) {
    if (width >= 1100) {
      return const _BrowseProductGridConfig(
        columns: 4,
        thumbnailSize: 112,
        childAspectRatio: 0.96,
      );
    }
    if (width >= 800) {
      return const _BrowseProductGridConfig(
        columns: 3,
        thumbnailSize: 100,
        childAspectRatio: 0.94,
      );
    }
    if (width >= 560) {
      return const _BrowseProductGridConfig(
        columns: 3,
        thumbnailSize: 92,
        childAspectRatio: 0.92,
      );
    }
    return const _BrowseProductGridConfig(
      columns: 2,
      thumbnailSize: 88,
      childAspectRatio: 0.9,
    );
  }

  Widget _productThumb(
    String imageUrl, {
    double width = 52,
    double height = 52,
  }) {
    if (imageUrl.trim().isEmpty) {
      return Container(
        width: width,
        height: height,
        decoration: BoxDecoration(
          color: const Color(0xFFF0F3F4),
          borderRadius: BorderRadius.circular(8),
        ),
        child: const Icon(Icons.image_not_supported_outlined),
      );
    }

    return ClipRRect(
      borderRadius: BorderRadius.circular(8),
      child: CachedNetworkImage(
        imageUrl: imageUrl,
        width: width,
        height: height,
        memCacheWidth: (width * 2).round(),
        memCacheHeight: (height * 2).round(),
        maxWidthDiskCache: (width * 3).round(),
        maxHeightDiskCache: (height * 3).round(),
        imageBuilder: (context, imageProvider) => Image(
          image: imageProvider,
          width: width,
          height: height,
          fit: BoxFit.cover,
          filterQuality: FilterQuality.low,
        ),
        placeholder: (context, url) => Container(
          width: width,
          height: height,
          color: const Color(0xFFF0F3F4),
          child: const Center(
            child: SizedBox(
              width: 14,
              height: 14,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
        ),
        errorWidget: (context, error, stackTrace) {
          return const SizedBox(
            width: 52,
            height: 52,
            child: Center(child: Icon(Icons.broken_image_outlined)),
          );
        },
      ),
    );
  }

  // Detail page builders
  Widget _buildProductDetailPage(VoidCallback onClose) {
    if (_selectedProductSlug == null) {
      return const SizedBox.shrink();
    }
    return Stack(
      children: [
        ProductDetailScreen(
          productSlug: _selectedProductSlug,
          catalogRepository: widget.catalogRepository,
          transactionRepository: widget.transactionRepository,
          accountRepository: widget.accountRepository,
          longTermRentalsEnabled: _longTermRentalsEnabled,
          maxRentalDays: _maxRentalDays,
          accessToken: widget.accessToken,
          searchLocation: _effectiveSearchLocation(),
          initialDistanceKm: _selectedDistance,
          onOpenListMyItem: (product) => _openListMyItemWithPrefill(
            initialProductId: product.id,
            initialProductName: product.name,
          ),
          onRequireLogin: _openLoginTabFromDetail,
        ),
      ],
    );
  }

  Widget _buildOrdersPage(VoidCallback onClose) {
    return Stack(
      children: [
        MyOrdersScreen(
          orders: _orders,
          loading: _ordersLoading,
          onRefresh: _loadOrders,
          onListMyItem: _openListMyItem,
          onOpenOrder: _openOrderListing,
          onAmendOrder: _amendOrder,
          onCancelOrder: _cancelOrder,
          longTermRentalsEnabled: _longTermRentalsEnabled,
          maxRentalDays: _maxRentalDays,
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildTransactionsPage(VoidCallback onClose) {
    final onRefresh = widget.onRefresh;
    if (onRefresh == null) {
      return const SizedBox.shrink();
    }
    return Stack(
      children: [
        MyTransactionsScreen(
          transactions: widget.transactions,
          loading: widget.loading,
          onRefresh: onRefresh,
          onOpenTransaction: (tx) => _openTransactionByReference(tx.reference),
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildInboxPage(VoidCallback onClose) {
    return Stack(
      children: [
        InboxScreen(
          messages: _inboxMessages,
          loading: _inboxLoading,
          onRefresh: _loadInbox,
          onOpenTransaction: (ref) => _openTransactionByReference(ref),
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildTransactionDetailPage(VoidCallback onClose) {
    final accessToken = widget.accessToken;
    if (accessToken == null ||
        accessToken.isEmpty ||
        _selectedTransactionReference == null) {
      return const SizedBox.shrink();
    }
    return Stack(
      children: [
        TransactionDetailScreen(
          transactionReference: _selectedTransactionReference!,
          accessToken: accessToken,
          repository: widget.transactionRepository,
          friendsRepository: widget.friendsRepository,
          accountRepository: widget.accountRepository,
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildAccountPage(VoidCallback onClose) {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return const SizedBox.shrink();
    }
    return Stack(
      children: [
        AccountDetailsScreen(
          accessToken: accessToken,
          accountRepository: widget.accountRepository,
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildPaymentPage(VoidCallback onClose) {
    final accessToken = widget.accessToken;
    if (accessToken == null || accessToken.isEmpty) {
      return const SizedBox.shrink();
    }
    return Stack(
      children: [
        PaymentMethodsScreen(
          accessToken: accessToken,
          accountRepository: widget.accountRepository,
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildFavouritesPage(VoidCallback onClose) {
    return Stack(
      children: [
        FavouritesScreen(
          orders: _favouriteOrders,
          loading: _favouritesLoading,
          onRefresh: _loadFavouriteOrders,
          onToggleFavourite: _toggleFavouriteOrder,
          onOpenProduct: (slug) async {
            _closeDetailPage();
            await _openProduct(slug);
          },
        ),
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color:
                Theme.of(context).appBarTheme.backgroundColor ??
                Theme.of(context).scaffoldBackgroundColor,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                child: Row(
                  children: [
                    IconButton(
                      icon: const Icon(Icons.arrow_back),
                      onPressed: onClose,
                    ),
                    const Spacer(),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _BrowseProductGridConfig {
  const _BrowseProductGridConfig({
    required this.columns,
    required this.thumbnailSize,
    required this.childAspectRatio,
  });

  final int columns;
  final double thumbnailSize;
  final double childAspectRatio;
}
