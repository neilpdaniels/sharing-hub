import 'package:flutter/material.dart';

import '../models/auth_models.dart';

Future<AuthSession?> showSocialLinkCodeDialog({
  required BuildContext context,
  required String provider,
  required String challengeId,
  required String maskedEmail,
  required Future<AuthSession> Function(String code) onVerify,
  required Future<void> Function() onResend,
}) {
  return showDialog<AuthSession>(
    context: context,
    barrierDismissible: false,
    builder: (_) => _SocialLinkCodeDialog(
      provider: provider,
      challengeId: challengeId,
      maskedEmail: maskedEmail,
      onVerify: onVerify,
      onResend: onResend,
    ),
  );
}

class _SocialLinkCodeDialog extends StatefulWidget {
  const _SocialLinkCodeDialog({
    required this.provider,
    required this.challengeId,
    required this.maskedEmail,
    required this.onVerify,
    required this.onResend,
  });

  final String provider;
  final String challengeId;
  final String maskedEmail;
  final Future<AuthSession> Function(String code) onVerify;
  final Future<void> Function() onResend;

  @override
  State<_SocialLinkCodeDialog> createState() => _SocialLinkCodeDialogState();
}

class _SocialLinkCodeDialogState extends State<_SocialLinkCodeDialog> {
  final _codeController = TextEditingController();
  String? _error;
  String? _info;
  bool _busy = false;

  @override
  void dispose() {
    _codeController.dispose();
    super.dispose();
  }

  Future<void> _verify() async {
    final code = _codeController.text.trim();
    if (!RegExp(r'^\d{6}$').hasMatch(code)) {
      setState(() => _error = 'Enter the six-digit code from your email.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final session = await widget.onVerify(code);
      if (mounted) Navigator.of(context).pop(session);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _resend() async {
    setState(() {
      _busy = true;
      _error = null;
      _info = null;
    });
    try {
      await widget.onResend();
      if (mounted) setState(() => _info = 'A new code has been sent.');
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Link ${widget.provider} sign-in'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            'A Rentalution account already uses ${widget.maskedEmail}. '
            'Enter the six-digit code sent there to link ${widget.provider}.',
          ),
          const SizedBox(height: 16),
          TextField(
            controller: _codeController,
            autofocus: true,
            enabled: !_busy,
            keyboardType: TextInputType.number,
            textInputAction: TextInputAction.done,
            maxLength: 6,
            autofillHints: const [AutofillHints.oneTimeCode],
            onSubmitted: (_) => _verify(),
            decoration: const InputDecoration(
              labelText: 'Email code',
              counterText: '',
            ),
          ),
          if (_error != null) ...[
            const SizedBox(height: 8),
            Text(
              _error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ],
          if (_info != null) ...[
            const SizedBox(height: 8),
            Text(
              _info!,
              style: TextStyle(color: Theme.of(context).colorScheme.primary),
            ),
          ],
        ],
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.of(context).pop(),
          child: const Text('Cancel'),
        ),
        TextButton(
          onPressed: _busy ? null : _resend,
          child: const Text('Resend code'),
        ),
        FilledButton(
          onPressed: _busy ? null : _verify,
          child: _busy
              ? const SizedBox.square(
                  dimension: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('Verify'),
        ),
      ],
    );
  }
}
