import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/shell/company_logo_mark.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/widgets/app_button.dart';

/// Shown to a self-signed-up user until an admin assigns them a role.
class PendingAccessScreen extends ConsumerWidget {
  const PendingAccessScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final user = ref.watch(currentUserProvider).valueOrNull;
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
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Center(child: CompanyLogoMark(size: 56)),
                      const SizedBox(height: 20),
                      const Text('Waiting for access', textAlign: TextAlign.center, style: AppTextStyles.heading1),
                      const SizedBox(height: 12),
                      Text(
                        'Hello ${user?.fullName ?? 'there'}. Your account is created, but the owner has not given you a role yet. '
                        'Ask them to open Users and set your role, then tap Check again.',
                        textAlign: TextAlign.center,
                        style: AppTextStyles.bodySecondary,
                      ),
                      const SizedBox(height: 24),
                      AppButton(label: 'Check again', onPressed: () => ref.invalidate(currentUserProvider)),
                      const SizedBox(height: 8),
                      TextButton(onPressed: () => ref.read(authRepositoryProvider).signOut(), child: const Text('Sign out')),
                    ],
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
