import 'package:flutter/material.dart';
import 'package:sign_in_with_apple/sign_in_with_apple.dart';

import '../models/auth_models.dart';
import '../services/api_client.dart';
import '../theme.dart';
import '../widgets/google_g_icon.dart';
import '../widgets/social_link_code_dialog.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({
    super.key,
    required this.onLogin,
    required this.busy,
    this.embedded = false,
    this.onClose,
    this.onBiometricLogin,
    this.showBiometricLogin = false,
    this.onOpenRegister,
    this.onOpenPasswordReset,
    this.onRegistered,
    this.onGoogleSignIn,
    this.onAppleSignIn,
    this.onVerifySocialLink,
    this.onResendSocialLink,
  });

  final Future<void> Function(String login, String password) onLogin;
  final bool busy;
  final bool embedded;
  final VoidCallback? onClose;
  final Future<void> Function()? onBiometricLogin;
  final bool showBiometricLogin;
  final Future<AuthSession?> Function()? onOpenRegister;
  final Future<void> Function()? onOpenPasswordReset;
  final Future<void> Function(AuthSession session)? onRegistered;
  final Future<AuthSession> Function()? onGoogleSignIn;
  final Future<AuthSession> Function()? onAppleSignIn;
  final Future<AuthSession> Function(String challengeId, String code)?
  onVerifySocialLink;
  final Future<void> Function(String challengeId)? onResendSocialLink;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _formKey = GlobalKey<FormState>();
  final _loginController = TextEditingController();
  final _passwordController = TextEditingController();
  bool _passwordVisible = false;
  String? _error;
  bool _serverUnavailable = false;
  bool _autoBiometricAttempted = false;
  bool _googleBusy = false;
  bool _appleBusy = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _maybeAutoLaunchBiometricLogin();
    });
  }

  @override
  void dispose() {
    _loginController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  Future<void> _maybeAutoLaunchBiometricLogin() async {
    if (!mounted || _autoBiometricAttempted) {
      return;
    }
    if (!widget.showBiometricLogin ||
        widget.onBiometricLogin == null ||
        widget.busy) {
      return;
    }

    _autoBiometricAttempted = true;
    await widget.onBiometricLogin!();
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate() || widget.busy) {
      return;
    }

    setState(() {
      _error = null;
      _serverUnavailable = false;
    });

    try {
      await widget.onLogin(
        _loginController.text.trim(),
        _passwordController.text,
      );
    } catch (e) {
      setState(() {
        _serverUnavailable = isNetworkError(e);
        _error = _serverUnavailable
            ? 'Cannot contact Rentalution servers'
            : e.toString();
      });
    }
  }

  Future<void> _submitGoogle() async {
    final signIn = widget.onGoogleSignIn;
    if (signIn == null || widget.busy || _googleBusy) return;
    setState(() {
      _error = null;
      _googleBusy = true;
    });
    try {
      final session = await signIn();
      await widget.onRegistered?.call(session);
    } catch (e) {
      final handled = await _handleSocialLinkError(e, 'Google');
      if (!handled && mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _googleBusy = false);
    }
  }

  Future<void> _submitApple() async {
    final signIn = widget.onAppleSignIn;
    if (signIn == null || widget.busy || _appleBusy) return;
    setState(() {
      _error = null;
      _appleBusy = true;
    });
    try {
      final session = await signIn();
      await widget.onRegistered?.call(session);
    } catch (e) {
      final handled = await _handleSocialLinkError(e, 'Apple');
      if (!handled && mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _appleBusy = false);
    }
  }

  Future<bool> _handleSocialLinkError(Object error, String provider) async {
    if (error is! ApiException ||
        error.statusCode != 409 ||
        error.data?['social_link_required'] != true) {
      return false;
    }
    final challengeId = error.data?['challenge_id']?.toString();
    final verify = widget.onVerifySocialLink;
    final resend = widget.onResendSocialLink;
    if (challengeId == null || verify == null || resend == null || !mounted) {
      return false;
    }
    final session = await showSocialLinkCodeDialog(
      context: context,
      provider: provider,
      challengeId: challengeId,
      maskedEmail: error.data?['masked_email']?.toString() ?? 'your email',
      onVerify: (code) => verify(challengeId, code),
      onResend: () => resend(challengeId),
    );
    if (session != null) await widget.onRegistered?.call(session);
    return true;
  }

  Future<void> _openRegister() async {
    final onOpenRegister = widget.onOpenRegister;
    if (onOpenRegister == null || widget.busy) {
      return;
    }

    final session = await onOpenRegister();
    if (session == null) {
      return;
    }

    final onRegistered = widget.onRegistered;
    if (onRegistered != null) {
      await onRegistered(session);
    }

    if (!mounted) {
      return;
    }
    if (widget.onClose != null) {
      widget.onClose!();
    } else {
      Navigator.of(context).pop();
    }
  }

  Future<void> _openPasswordReset() async {
    final onOpenPasswordReset = widget.onOpenPasswordReset;
    if (onOpenPasswordReset == null || widget.busy) {
      return;
    }
    await onOpenPasswordReset();
  }

  @override
  Widget build(BuildContext context) {
    final content = SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Card(
        elevation: 8,
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Form(
            key: _formKey,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    const Spacer(),
                    IconButton(
                      onPressed: widget.onClose,
                      icon: const Icon(Icons.close),
                      tooltip: 'Close',
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                TextFormField(
                  controller: _loginController,
                  textInputAction: TextInputAction.next,
                  decoration: const InputDecoration(
                    labelText: 'Email or username',
                  ),
                  validator: (value) {
                    if (value == null || value.trim().isEmpty) {
                      return 'Enter your email or username';
                    }
                    return null;
                  },
                ),
                const SizedBox(height: 14),
                TextFormField(
                  controller: _passwordController,
                  obscureText: !_passwordVisible,
                  decoration: InputDecoration(
                    labelText: 'Password',
                    suffixIcon: IconButton(
                      onPressed: () {
                        setState(() {
                          _passwordVisible = !_passwordVisible;
                        });
                      },
                      icon: Icon(
                        _passwordVisible
                            ? Icons.visibility_off
                            : Icons.visibility,
                      ),
                      tooltip: _passwordVisible
                          ? 'Hide password'
                          : 'Show password',
                    ),
                  ),
                  onFieldSubmitted: (_) => _submit(),
                  validator: (value) {
                    if (value == null || value.isEmpty) {
                      return 'Enter your password';
                    }
                    return null;
                  },
                ),
                if (_error != null) ...[
                  const SizedBox(height: 12),
                  if (_serverUnavailable)
                    Card(
                      margin: EdgeInsets.zero,
                      color: Theme.of(context).colorScheme.surface,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(18),
                        side: BorderSide(
                          color: RentalutionPalette.brandTeal.withOpacity(0.28),
                        ),
                      ),
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Center(
                              child: ConstrainedBox(
                                constraints: const BoxConstraints(
                                  maxWidth: 180,
                                  maxHeight: 140,
                                ),
                                child: Image.asset(
                                  'assets/images/server-not-available-mobile.png',
                                  fit: BoxFit.contain,
                                  filterQuality: FilterQuality.medium,
                                  semanticLabel:
                                      'Server connection unavailable',
                                ),
                              ),
                            ),
                            const SizedBox(height: 10),
                            Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Container(
                                  width: 44,
                                  height: 44,
                                  decoration: BoxDecoration(
                                    color: RentalutionPalette.brandTeal
                                        .withOpacity(0.12),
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
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        _error!,
                                        style: Theme.of(context)
                                            .textTheme
                                            .titleSmall
                                            ?.copyWith(
                                              fontWeight: FontWeight.w800,
                                            ),
                                      ),
                                      const SizedBox(height: 3),
                                      Text(
                                        'Check your connection and try again.',
                                        style: Theme.of(
                                          context,
                                        ).textTheme.bodySmall,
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
                              onPressed: widget.busy ? null : _submit,
                              icon: const Icon(Icons.refresh),
                              label: const Text('Retry'),
                            ),
                          ],
                        ),
                      ),
                    )
                  else
                    Text(_error!, style: const TextStyle(color: Colors.red)),
                ],
                const SizedBox(height: 20),
                FilledButton(
                  style: FilledButton.styleFrom(
                    backgroundColor: RentalutionPalette.accentCoral,
                  ),
                  onPressed: widget.busy ? null : _submit,
                  child: widget.busy
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Text('Sign in'),
                ),
                if (widget.onGoogleSignIn != null) ...[
                  const SizedBox(height: 10),
                  OutlinedButton.icon(
                    onPressed: widget.busy || _googleBusy || _appleBusy
                        ? null
                        : _submitGoogle,
                    icon: const GoogleGIcon(),
                    label: Text(
                      _googleBusy ? 'Connecting…' : 'Continue with Google',
                    ),
                  ),
                ],
                if (widget.onAppleSignIn != null) ...[
                  const SizedBox(height: 10),
                  SizedBox(
                    height: 48,
                    child: SignInWithAppleButton(
                      onPressed: _appleBusy || _googleBusy || widget.busy
                          ? null
                          : _submitApple,
                      style: SignInWithAppleButtonStyle.black,
                      text: _appleBusy ? 'Signing in' : 'Continue with Apple',
                      borderRadius: const BorderRadius.all(Radius.circular(8)),
                    ),
                  ),
                ],
                const SizedBox(height: 10),
                TextButton(
                  onPressed: widget.busy ? null : _openRegister,
                  child: const Text('Create account'),
                ),
                TextButton(
                  onPressed: widget.busy ? null : _openPasswordReset,
                  child: const Text('Forgot password?'),
                ),
                if (widget.showBiometricLogin &&
                    widget.onBiometricLogin != null) ...[
                  const SizedBox(height: 10),
                  OutlinedButton.icon(
                    onPressed: widget.busy ? null : widget.onBiometricLogin,
                    icon: const Icon(Icons.fingerprint),
                    label: const Text('Use Face ID / Fingerprint'),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );

    if (widget.embedded) {
      return Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: content,
        ),
      );
    }

    return Scaffold(
      body: Container(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: rentalutionBackgroundGradient(Theme.of(context).brightness),
          ),
        ),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 560),
            child: content,
          ),
        ),
      ),
    );
  }
}
