import 'package:flutter/material.dart';

import '../models/auth_models.dart';
import '../services/auth_repository.dart';

class SocialProfileOnboardingScreen extends StatefulWidget {
  const SocialProfileOnboardingScreen({
    super.key,
    required this.authRepository,
    required this.session,
  });

  final AuthRepository authRepository;
  final AuthSession session;

  @override
  State<SocialProfileOnboardingScreen> createState() =>
      _SocialProfileOnboardingScreenState();
}

class _SocialProfileOnboardingScreenState
    extends State<SocialProfileOnboardingScreen> {
  final _formKey = GlobalKey<FormState>();
  final _firstName = TextEditingController();
  final _lastName = TextEditingController();
  final _dob = TextEditingController();
  final _mobile = TextEditingController();
  final _address1 = TextEditingController();
  final _address2 = TextEditingController();
  final _town = TextEditingController();
  final _county = TextEditingController();
  final _postcode = TextEditingController();
  final _code = TextEditingController();
  bool _profileSaved = false;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _firstName.text = widget.session.user.firstName;
    _lastName.text = widget.session.user.lastName;
  }

  @override
  void dispose() {
    for (final controller in [
      _firstName,
      _lastName,
      _dob,
      _mobile,
      _address1,
      _address2,
      _town,
      _county,
      _postcode,
      _code,
    ]) {
      controller.dispose();
    }
    super.dispose();
  }

  Future<void> _pickDate() async {
    final today = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: DateTime(today.year - 25),
      firstDate: DateTime(today.year - 100),
      lastDate: DateTime(today.year - 18, today.month, today.day),
    );
    if (picked != null) {
      _dob.text =
          '${picked.year.toString().padLeft(4, '0')}-'
          '${picked.month.toString().padLeft(2, '0')}-'
          '${picked.day.toString().padLeft(2, '0')}';
    }
  }

  Future<void> _continue() async {
    if (_busy) return;
    if (!_profileSaved && !_formKey.currentState!.validate()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (!_profileSaved) {
        await widget.authRepository.completeSocialProfile(
          accessToken: widget.session.accessToken,
          profile: {
            'first_name': _firstName.text.trim(),
            'last_name': _lastName.text.trim(),
            'date_of_birth': _dob.text,
            'mobile_number': _mobile.text.trim(),
            'address_line_1': _address1.text.trim(),
            'address_line_2': _address2.text.trim(),
            'town': _town.text.trim(),
            'county': _county.text.trim(),
            'postcode': _postcode.text.trim().toUpperCase(),
          },
        );
        _profileSaved = true;
      }
      final alreadyVerified = await widget.authRepository
          .sendSocialMobileVerification(
            accessToken: widget.session.accessToken,
          );
      if (alreadyVerified) {
        final session = await widget.authRepository.restoreSession();
        if (mounted && session != null) Navigator.of(context).pop(session);
      }
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _verifyCode() async {
    if (_busy || _code.text.trim().isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.authRepository.checkSocialMobileVerification(
        accessToken: widget.session.accessToken,
        code: _code.text.trim(),
      );
      final session = await widget.authRepository.restoreSession();
      if (mounted && session != null) Navigator.of(context).pop(session);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String? _required(String? value) =>
      value == null || value.trim().isEmpty ? 'Required' : null;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Complete your profile')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            Text(
              _profileSaved
                  ? 'Enter the verification code we sent to your mobile.'
                  : 'A few details are needed before you can use Rentalution.',
              style: Theme.of(context).textTheme.bodyLarge,
            ),
            const SizedBox(height: 16),
            if (!_profileSaved) ...[
              Form(
                key: _formKey,
                child: Column(
                  children: [
                    _field(_firstName, 'First name'),
                    _field(_lastName, 'Last name'),
                    TextFormField(
                      controller: _dob,
                      readOnly: true,
                      onTap: _pickDate,
                      decoration: const InputDecoration(
                        labelText: 'Date of birth',
                        suffixIcon: Icon(Icons.calendar_month_outlined),
                      ),
                      validator: _required,
                    ),
                    _field(
                      _mobile,
                      'UK mobile number',
                      keyboard: TextInputType.phone,
                    ),
                    _field(_address1, 'Address line 1'),
                    _field(_address2, 'Address line 2', required: false),
                    _field(_town, 'Town / city'),
                    _field(_county, 'County', required: false),
                    _field(_postcode, 'Postcode'),
                  ],
                ),
              ),
            ] else ...[
              TextField(
                controller: _code,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'SMS code'),
              ),
            ],
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(_error!, style: const TextStyle(color: Colors.red)),
            ],
            const SizedBox(height: 20),
            FilledButton(
              onPressed: _busy
                  ? null
                  : (_profileSaved ? _verifyCode : _continue),
              child: _busy
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : Text(_profileSaved ? 'Verify mobile' : 'Continue'),
            ),
            if (_profileSaved)
              TextButton(
                onPressed: _busy ? null : _continue,
                child: const Text('Resend code'),
              ),
          ],
        ),
      ),
    );
  }

  Widget _field(
    TextEditingController controller,
    String label, {
    bool required = true,
    TextInputType? keyboard,
  }) => TextFormField(
    controller: controller,
    keyboardType: keyboard,
    textCapitalization: label == 'Postcode'
        ? TextCapitalization.characters
        : TextCapitalization.words,
    decoration: InputDecoration(labelText: label),
    validator: required ? _required : null,
  );
}
