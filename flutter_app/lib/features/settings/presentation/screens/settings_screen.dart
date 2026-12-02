import 'package:flutter/material.dart';
import '../../../documents/presentation/document_actions.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/utils/file_download/export_result.dart';
import '../../../../core/utils/external_actions.dart';
import '../../../../core/permissions/permission.dart';
import '../../../../core/errors/failure.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/shell/company_logo_mark.dart';
import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/theme/theme_mode_provider.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/widgets/confirm_dialog.dart';
import '../widgets/reset_data_dialog.dart';

/// Settings — available to both Admin and Salesman/Delivery Agent alike
/// (not permission gated, since it's account-level rather than a business
/// feature). Covers account details, theme, terms, basic app info, and
/// logout.
class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});

  Future<void> _changePassword(BuildContext context, WidgetRef ref) async {
    await showFormDialog(
      context,
      title: 'Change password',
      submitLabel: 'Change password',
      fields: const [
        FieldSpec(key: 'current', label: 'Current password', kind: FieldKind.password, required: true),
        FieldSpec(key: 'next', label: 'New password', kind: FieldKind.password, required: true),
        FieldSpec(key: 'again', label: 'Repeat new password', kind: FieldKind.password, required: true),
      ],
      onSubmit: (v) async {
        final next = '${v['next']}';
        if (next.length < 6) return 'The new password must be at least 6 characters.';
        if (next != '${v['again']}') return 'The two new passwords do not match.';
        try {
          await ref.read(authRepositoryProvider).changePassword(currentPassword: '${v['current']}', newPassword: next);
          if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Password changed.')));
          return null;
        } on Failure catch (f) {
          return f.message;
        }
      },
    );
  }

  Future<void> _businessDetails(BuildContext context, WidgetRef ref) async {
    final current = await ref.read(businessSettingsProvider.future).catchError((_) => <String, dynamic>{});
    if (!context.mounted) return;
    String v(String k) => (current[k] as String?) ?? '';
    await showFormDialog(
      context,
      title: 'Business details',
      intro: 'Shown on receipts, WhatsApp messages and the "scan to pay" QR.',
      fields: [
        FieldSpec(key: 'business_name', label: 'Business name', required: true, initialText: v('business_name').isEmpty ? 'Sai Krishna Enterprises' : v('business_name')),
        FieldSpec(key: 'short_name', label: 'Short name (for messages)', initialText: v('short_name').isEmpty ? 'SK Enterprises' : v('short_name')),
        FieldSpec(key: 'upi_id', label: 'UPI ID', initialText: v('upi_id'), hint: 'name@bank'),
        FieldSpec(key: 'gpay_number', label: 'G Pay / PhonePe number', initialText: v('gpay_number')),
        FieldSpec(key: 'bank_name', label: 'Bank', initialText: v('bank_name')),
        FieldSpec(key: 'account_number', label: 'Account number', initialText: v('account_number')),
        FieldSpec(key: 'ifsc', label: 'IFSC', initialText: v('ifsc')),
        FieldSpec(key: 'address', label: 'Address', kind: FieldKind.multiline, initialText: v('address')),
        FieldSpec(key: 'gstin', label: 'GSTIN', initialText: v('gstin')),
      ],
      onSubmit: (values) async {
        try {
          await ref.read(apiClientProvider).put('/settings/business', data: {for (final e in values.entries) e.key: '${e.value}'});
          ref.invalidate(businessSettingsProvider);
          return null;
        } catch (e) {
          return e is Failure ? e.message : e.toString();
        }
      },
    );
  }

  Future<void> _generalSettings(BuildContext context, WidgetRef ref) async {
    final r = await ref.read(apiClientProvider).get<Map<String, dynamic>>('/settings/general').catchError((_) => throw Failure.unknown());
    if (!context.mounted) return;
    await showFormDialog(
      context,
      title: 'Recent transactions',
      intro: 'How many recent transactions appear in WhatsApp balance messages.',
      fields: [FieldSpec(key: 'n', label: 'Number of transactions (1-25)', kind: FieldKind.number, required: true, allowZero: false, initialText: '${r.data!['tx_count']}')],
      onSubmit: (v) async {
        try {
          await ref.read(apiClientProvider).put('/settings/general', data: {'tx_count': (int.tryParse('${v['n']}'.split('.').first) ?? 5).clamp(1, 25)});
          return null;
        } catch (e) {
          return e is Failure ? e.message : e.toString();
        }
      },
    );
  }

  Future<void> _confirmLogout(BuildContext context, WidgetRef ref) async {
    final confirmed = await showConfirmDialog(
      context,
      title: 'Log out?',
      message: 'You\'ll need to sign in again to access your account.',
      confirmLabel: 'Log Out',
    );
    if (confirmed) {
      await ref.read(authRepositoryProvider).signOut();
    }
  }

  void _showTermsDialog(BuildContext context) {
    showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Terms & Conditions'),
        content: const SingleChildScrollView(
          child: Text(
            'This is placeholder Terms & Conditions text for Sai Krishna '
            'Enterprises\' internal business management app. Replace this '
            'with your actual terms before distributing the app beyond '
            'internal testing.\n\n'
            'In summary: this app is for authorized staff use only, to '
            'manage customers, sales, payments, and related business '
            'records. Access is controlled by the roles and permissions '
            'configured by your administrator.',
            style: TextStyle(height: 1.5),
          ),
        ),
        actions: [TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Close'))],
      ),
    );
  }

  String _themeModeLabel(ThemeMode mode) {
    switch (mode) {
      case ThemeMode.light:
        return 'Light';
      case ThemeMode.dark:
        return 'Dark';
      case ThemeMode.system:
        return 'System';
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final user = ref.watch(currentUserProvider).valueOrNull;
    final themeMode = ref.watch(themeModeProvider);

    return SingleChildScrollView(
      padding: const EdgeInsets.all(20),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 640),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Row(
              children: [
                CompanyLogoMark(size: 40),
                SizedBox(width: 12),
                Text('Settings', style: AppTextStyles.heading1),
              ],
            ),
            const SizedBox(height: 20),
            _SettingsSection(
              title: 'Account Details',
              child: user == null
                  ? const Padding(padding: EdgeInsets.all(16), child: LinearProgressIndicator())
                  : Column(
                      children: [
                        _infoRow('Name', user.fullName),
                        _infoRow('Role', Formatters.roleLabel(user.roleName)),
                        _infoRow('Status', user.isActive ? 'Active' : 'Inactive'),
                        _infoRow('Permissions granted', '${user.permissions.length}'),
                      ],
                    ),
            ),
            const SizedBox(height: 16),
            _SettingsSection(
              title: 'Appearance',
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text('Theme', style: AppTextStyles.bodySecondary),
                    const SizedBox(height: 10),
                    SegmentedButton<ThemeMode>(
                      segments: const [
                        ButtonSegment(value: ThemeMode.light, icon: Icon(Icons.light_mode_outlined), label: Text('Light')),
                        ButtonSegment(value: ThemeMode.dark, icon: Icon(Icons.dark_mode_outlined), label: Text('Dark')),
                        ButtonSegment(value: ThemeMode.system, icon: Icon(Icons.brightness_auto_outlined), label: Text('System')),
                      ],
                      selected: {themeMode},
                      onSelectionChanged: (selection) => ref.read(themeModeProvider.notifier).setThemeMode(selection.first),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      'Currently using: ${_themeModeLabel(themeMode)}. This choice is saved on this device.',
                      style: AppTextStyles.caption,
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 16),
            _SettingsSection(
              title: 'Security',
              child: ListTile(
                leading: const Icon(Icons.lock_reset_outlined),
                title: const Text('Change password'),
                trailing: const Icon(Icons.chevron_right, size: 20),
                onTap: () => _changePassword(context, ref),
              ),
            ),
            if (user != null && (user.isAdmin || user.hasPermission(Permission.settingsManage) || user.hasPermission(Permission.backupExport))) ...[
              const SizedBox(height: 16),
              _SettingsSection(
                title: 'Business',
                child: Column(
                  children: [
                    if (user.isAdmin || user.hasPermission(Permission.settingsManage)) ...[
                      ListTile(
                        leading: const Icon(Icons.storefront_outlined),
                        title: const Text('Business details'),
                        subtitle: const Text('UPI / bank details shown on receipts and the payment QR'),
                        trailing: const Icon(Icons.chevron_right, size: 20),
                        onTap: () => _businessDetails(context, ref),
                      ),
                      const Divider(height: 1),
                      ListTile(
                        leading: const Icon(Icons.history_toggle_off_outlined),
                        title: const Text('Recent transactions in messages'),
                        subtitle: const Text('How many show in WhatsApp statements'),
                        trailing: const Icon(Icons.chevron_right, size: 20),
                        onTap: () => _generalSettings(context, ref),
                      ),
                    ],
                    if (user.isAdmin || user.hasPermission(Permission.backupExport)) ...[
                      const Divider(height: 1),
                      ListTile(
                        leading: const Icon(Icons.download_for_offline_outlined),
                        title: const Text('Download all data (Excel)'),
                        subtitle: const Text('Backup of customers, sales, payments, expenses, ledger and more'),
                        trailing: const Icon(Icons.chevron_right, size: 20),
                        onTap: () => downloadFromApi(context, ref.read(apiClientProvider), '/admin/backup',
                            fileName: 'ske-backup-${isoDate(DateTime.now())}.xlsx', mimeType: xlsxMimeType),
                      ),
                    ],
                  ],
                ),
              ),
            ],
            const SizedBox(height: 16),
            _SettingsSection(
              title: 'App',
              child: Column(
                children: [
                  ListTile(
                    leading: const Icon(Icons.description_outlined),
                    title: const Text('Terms & Conditions'),
                    trailing: const Icon(Icons.chevron_right, size: 20),
                    onTap: () => _showTermsDialog(context),
                  ),
                  const Divider(height: 1),
                  const ListTile(
                    leading: Icon(Icons.info_outline),
                    title: Text('App Version'),
                    trailing: Text('1.0.0', style: AppTextStyles.bodySecondary),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 16),
            if (user?.isAdmin ?? false) ...[
              _SettingsSection(
                title: 'Danger Zone',
                child: ListTile(
                  leading: const Icon(Icons.delete_forever_outlined, color: AppColors.error),
                  title: const Text('Reset Data', style: TextStyle(color: AppColors.error, fontWeight: FontWeight.w600)),
                  subtitle: const Text('Permanently clear customers, sales, payments, and imports'),
                  trailing: const Icon(Icons.chevron_right, size: 20),
                  onTap: () => showResetDataDialog(context),
                ),
              ),
              const SizedBox(height: 16),
            ],
            _SettingsSection(
              child: ListTile(
                leading: const Icon(Icons.logout, color: AppColors.error),
                title: const Text('Log Out', style: TextStyle(color: AppColors.error, fontWeight: FontWeight.w600)),
                onTap: () => _confirmLogout(context, ref),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _infoRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          Text(label, style: AppTextStyles.bodySecondary),
          Text(value, style: AppTextStyles.body.copyWith(fontWeight: FontWeight.w600)),
        ],
      ),
    );
  }
}

class _SettingsSection extends StatelessWidget {
  const _SettingsSection({this.title, required this.child});

  final String? title;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (title != null) ...[
          Padding(
            padding: const EdgeInsets.only(left: 4, bottom: 8),
            child: Text(title!, style: AppTextStyles.heading3),
          ),
        ],
        Card(child: child),
      ],
    );
  }
}
