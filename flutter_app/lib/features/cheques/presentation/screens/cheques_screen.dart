import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/permissions/permission.dart';
import '../../../../core/permissions/permission_provider.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/confirm_dialog.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/widgets/status_badge.dart';
import '../../../payments/domain/payment_models.dart';
import '../../../payments/presentation/providers/payment_providers.dart';
import '../../data/cheque_repository.dart';

final chequeRepositoryProvider = Provider<ChequeRepository>((ref) => ChequeRepository(ref.watch(apiClientProvider)));

class ChequeQuery {
  const ChequeQuery({this.status = 'all', this.search = '', this.page = 1});
  final String status;
  final String search;
  final int page;
  ChequeQuery copyWith({String? status, String? search, int? page}) =>
      ChequeQuery(status: status ?? this.status, search: search ?? this.search, page: page ?? this.page);
}

final chequeQueryProvider = StateProvider.autoDispose<ChequeQuery>((ref) => const ChequeQuery());

final chequesProvider = FutureProvider.autoDispose<ChequePage>((ref) {
  final q = ref.watch(chequeQueryProvider);
  return ref.watch(chequeRepositoryProvider).list(status: q.status, search: q.search, page: q.page);
});

/// Cheque register: in hand, post-dated, deposited, cleared and bounced.
class ChequesScreen extends ConsumerWidget {
  const ChequesScreen({super.key});

  static const _filters = [
    ('all', 'All'),
    ('received', 'In hand'),
    ('pdc', 'Post-dated'),
    ('deposited', 'Deposited'),
    ('cleared', 'Cleared'),
    ('bounced', 'Bounced'),
  ];

  Color _color(String s) => switch (s) {
        'cleared' => AppColors.success,
        'bounced' => AppColors.error,
        'deposited' => AppColors.primary,
        _ => AppColors.warning,
      };

  Future<void> _deposit(BuildContext context, WidgetRef ref, Payment p) async {
    final accounts = await ref.read(apiClientProvider).get<List<dynamic>>('/bank/accounts').then((r) => r.data!.cast<Map>()).catchError((_) => <Map>[]);
    final banks = accounts.where((a) => a['kind'] == 'bank').toList();
    if (!context.mounted) return;
    await showFormDialog(
      context,
      title: 'Deposit cheque #${p.chequeDetail?.chequeNumber}',
      submitLabel: 'Mark deposited',
      fields: [
        if (banks.isNotEmpty)
          FieldSpec(
            key: 'account',
            label: 'Deposited into',
            kind: FieldKind.select,
            initialValue: banks.first['id'] as String,
            options: [for (final b in banks) FieldOption(b['id'] as String, b['name'] as String)],
          ),
        FieldSpec(key: 'date', label: 'Deposit date', kind: FieldKind.date, initialDate: DateTime.now()),
      ],
      onSubmit: (v) async {
        try {
          await ref.read(chequeRepositoryProvider).deposit(p.id, accountId: v['account'] as String?, date: v['date'] as DateTime?);
          ref.invalidate(chequesProvider);
          ref.invalidate(paymentsListProvider);
          return null;
        } catch (e) {
          return (e as dynamic).message?.toString() ?? e.toString();
        }
      },
    );
  }

  Future<void> _clear(BuildContext context, WidgetRef ref, Payment p) async {
    final ok = await showConfirmDialog(
      context,
      title: 'Mark cheque as cleared?',
      message: 'The money is received: it is applied to the customer\'s bills and posted to the bank book.',
      confirmLabel: 'Mark cleared',
      isDestructive: false,
    );
    if (!ok || !context.mounted) return;
    if (await runAction(context, () => ref.read(chequeRepositoryProvider).clear(p.id), success: 'Cheque cleared.')) {
      ref.invalidate(chequesProvider);
      ref.invalidate(paymentsListProvider);
    }
  }

  Future<void> _bounce(BuildContext context, WidgetRef ref, Payment p) async {
    await showFormDialog(
      context,
      title: 'Cheque bounced',
      intro: '${p.customerName} · #${p.chequeDetail?.chequeNumber} · ${Formatters.currency(p.amount)}. '
          'This amount goes back on the customer\'s balance.',
      submitLabel: 'Mark bounced',
      fields: [
        FieldSpec(key: 'date', label: 'Date returned', kind: FieldKind.date, initialDate: DateTime.now(), required: true),
        const FieldSpec(key: 'note', label: 'Reason (optional)', hint: 'Insufficient funds, signature mismatch…'),
        const FieldSpec(key: 'fee', label: 'Bank return charges (optional)', kind: FieldKind.number, initialText: '0'),
      ],
      onSubmit: (v) async {
        try {
          await ref.read(chequeRepositoryProvider).bounce(p.id,
              date: v['date'] as DateTime?, note: v['note'] as String?, fee: double.tryParse('${v['fee']}') ?? 0);
          ref.invalidate(chequesProvider);
          ref.invalidate(paymentsListProvider);
          return null;
        } catch (e) {
          return (e as dynamic).message?.toString() ?? e.toString();
        }
      },
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(chequesProvider);
    final query = ref.watch(chequeQueryProvider);
    final canManage = ref.watch(hasPermissionProvider(Permission.paymentsManageChequeStatus));
    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('Cheques', style: AppTextStyles.heading1),
          const Text('In hand, deposited, cleared and bounced', style: AppTextStyles.bodySecondary),
          const SizedBox(height: 12),
          async.maybeWhen(
            data: (page) => Wrap(
              spacing: 10,
              runSpacing: 10,
              children: [
                for (final (key, label) in const [('received', 'In hand'), ('deposited', 'Deposited'), ('cleared', 'Cleared'), ('bounced', 'Bounced')])
                  _SummaryChip(label: label, count: page.summary.counts[key] ?? 0, amount: page.summary.amounts[key] ?? 0, color: _color(key)),
              ],
            ),
            orElse: () => const SizedBox.shrink(),
          ),
          const SizedBox(height: 12),
          TextField(
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search customer, cheque no. or bank'),
            onSubmitted: (v) => ref.read(chequeQueryProvider.notifier).state = query.copyWith(search: v.trim(), page: 1),
          ),
          const SizedBox(height: 8),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                for (final (key, label) in _filters)
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ChoiceChip(
                      label: Text(label),
                      selected: query.status == key,
                      onSelected: (_) => ref.read(chequeQueryProvider.notifier).state = query.copyWith(status: key, page: 1),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: AsyncView<ChequePage>(
              value: async,
              onRetry: () => ref.invalidate(chequesProvider),
              builder: (page) {
                if (page.items.isEmpty) {
                  return const EmptyStateView(message: 'No cheques here yet.', icon: Icons.payments_outlined);
                }
                return Column(
                  children: [
                    Expanded(
                      child: ListView.separated(
                        itemCount: page.items.length,
                        separatorBuilder: (_, __) => const Divider(height: 1),
                        itemBuilder: (context, i) {
                          final p = page.items[i];
                          final c = p.chequeDetail!;
                          return Padding(
                            padding: const EdgeInsets.symmetric(vertical: 10),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Row(
                                  children: [
                                    Expanded(child: Text(p.customerName, style: AppTextStyles.heading3, overflow: TextOverflow.ellipsis)),
                                    Text(Formatters.currency(p.amount), style: AppTextStyles.amount),
                                  ],
                                ),
                                const SizedBox(height: 4),
                                Wrap(
                                  spacing: 8,
                                  crossAxisAlignment: WrapCrossAlignment.center,
                                  children: [
                                    StatusBadge(label: c.chequeStatus == 'received' ? 'In hand' : Formatters.roleLabel(c.chequeStatus), color: _color(c.chequeStatus)),
                                    if (c.isPostDated) const StatusBadge(label: 'Post-dated', color: AppColors.warning),
                                    Text('#${c.chequeNumber} · ${c.bankName} · dated ${Formatters.date(c.chequeDate)}', style: AppTextStyles.caption),
                                  ],
                                ),
                                if (c.depositDate != null)
                                  Text(
                                    'Deposited ${Formatters.date(c.depositDate!)}${c.depositAccountName != null ? ' to ${c.depositAccountName}' : ''}'
                                    '${c.clearedDate != null ? ' · cleared ${Formatters.date(c.clearedDate!)}' : ''}',
                                    style: AppTextStyles.caption,
                                  ),
                                if (c.bounceDate != null)
                                  Text(
                                    'Returned ${Formatters.date(c.bounceDate!)}${c.bounceNote != null ? ' · ${c.bounceNote}' : ''}'
                                    '${c.bounceFee > 0 ? ' · charges ${Formatters.currency(c.bounceFee)}' : ''}',
                                    style: AppTextStyles.caption.copyWith(color: AppColors.error),
                                  ),
                                if (canManage && (c.chequeStatus == 'received' || c.chequeStatus == 'deposited'))
                                  Padding(
                                    padding: const EdgeInsets.only(top: 8),
                                    child: Wrap(
                                      spacing: 8,
                                      children: [
                                        if (c.chequeStatus == 'received')
                                          FilledButton.tonal(onPressed: () => _deposit(context, ref, p), child: const Text('Deposit')),
                                        FilledButton(onPressed: () => _clear(context, ref, p), child: const Text('Cleared')),
                                        OutlinedButton(onPressed: () => _bounce(context, ref, p), child: const Text('Bounced')),
                                      ],
                                    ),
                                  ),
                                if (canManage && c.chequeStatus == 'cleared')
                                  Padding(
                                    padding: const EdgeInsets.only(top: 8),
                                    child: OutlinedButton(onPressed: () => _bounce(context, ref, p), child: const Text('Bounced after clearing')),
                                  ),
                              ],
                            ),
                          );
                        },
                      ),
                    ),
                    Row(
                      children: [
                        Expanded(child: Text('${page.total} cheque(s) · Page ${page.page} of ${page.totalPages}', style: AppTextStyles.caption)),
                        IconButton(
                          icon: const Icon(Icons.chevron_left),
                          onPressed: page.page > 1 ? () => ref.read(chequeQueryProvider.notifier).state = query.copyWith(page: page.page - 1) : null,
                        ),
                        IconButton(
                          icon: const Icon(Icons.chevron_right),
                          onPressed: page.hasNextPage ? () => ref.read(chequeQueryProvider.notifier).state = query.copyWith(page: page.page + 1) : null,
                        ),
                      ],
                    ),
                  ],
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _SummaryChip extends StatelessWidget {
  const _SummaryChip({required this.label, required this.count, required this.amount, required this.color});
  final String label;
  final int count;
  final double amount;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(color: color.withOpacity(0.10), borderRadius: BorderRadius.circular(12)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: AppTextStyles.caption),
          Text(Formatters.currency(amount), style: AppTextStyles.heading3.copyWith(color: color)),
          Text('$count cheque${count == 1 ? '' : 's'}', style: AppTextStyles.caption),
        ],
      ),
    );
  }
}
