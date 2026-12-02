import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/shell/company_logo_mark.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/errors/failure.dart';
import '../../../../core/utils/validators.dart';
import '../../../../core/widgets/app_button.dart';
import '../../../../core/widgets/app_text_field.dart';

/// Self sign-up. The account waits for an admin to assign a role.
class SignupScreen extends ConsumerStatefulWidget {
  const SignupScreen({super.key});

  @override
  ConsumerState<SignupScreen> createState() => _SignupScreenState();
}

class _SignupScreenState extends ConsumerState<SignupScreen> {
  final _formKey = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _email = TextEditingController();
  final _password = TextEditingController();
  bool _busy = false;

  @override
  void dispose() {
    _name.dispose();
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    setState(() => _busy = true);
    try {
      await ref.read(authRepositoryProvider).signUp(fullName: _name.text.trim(), email: _email.text.trim(), password: _password.text);
      ref.invalidate(currentUserProvider);
    } on Failure catch (f) {
      if (!mounted) return;
      final info = f.code == 'CONFIRM_EMAIL';
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(f.message), backgroundColor: info ? null : Theme.of(context).colorScheme.error));
      if (info) context.go('/login');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Card(
                child: Padding(
                  padding: const EdgeInsets.all(32),
                  child: Form(
                    key: _formKey,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        const Center(child: CompanyLogoMark(size: 56)),
                        const SizedBox(height: 20),
                        const Text('Create account', textAlign: TextAlign.center, style: AppTextStyles.heading1),
                        const SizedBox(height: 4),
                        const Text('The owner will give you access after you sign up.', textAlign: TextAlign.center, style: AppTextStyles.bodySecondary),
                        const SizedBox(height: 24),
                        AppTextField(label: 'Your name', controller: _name, enabled: !_busy, validator: (v) => Validators.required(v, fieldName: 'Name')),
                        const SizedBox(height: 14),
                        AppTextField(label: 'Email', controller: _email, enabled: !_busy, keyboardType: TextInputType.emailAddress, validator: Validators.email),
                        const SizedBox(height: 14),
                        AppTextField(label: 'Password', controller: _password, enabled: !_busy, obscureText: true, validator: Validators.password),
                        const SizedBox(height: 24),
                        AppButton(label: 'Create account', isLoading: _busy, onPressed: _submit),
                        TextButton(onPressed: _busy ? null : () => context.go('/login'), child: const Text('I already have an account')),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
