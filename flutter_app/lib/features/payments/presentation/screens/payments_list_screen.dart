import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/errors/failure.dart';
import '../../../../core/permissions/permission.dart';
import '../../../../core/permissions/permission_provider.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/widgets/status_badge.dart';
import '../../../documents/presentation/document_actions.dart';
import '../../domain/payment_models.dart';
import '../providers/payment_providers.dart';

class PaymentsListScreen extends ConsumerWidget {
  const PaymentsListScreen({super.key});

  static const _filters = <(String?, String)>[
    (null, 'All'),
    ('awaiting_approval', 'Awaiting approval'),
    ('cleared', 'Cleared'),
    ('pending', 'Cheques pending'),
    ('rejected', 'Rejected'),
    ('bounced', 'Bounced'),
  ];

  Color _statusColor(String status) => switch (status) {
        'cleared' => AppColors.success,
        'pending' || 'awaiting_approval' => AppColors.warning,
        'rejected' || 'bounced' => AppColors.error,
        _ => AppColors.statusCancelled,
      };

  String _statusLabel(String status) => switch (status) {
        'awaiting_approval' => 'Awaiting approval',
        'pending' => 'Pending',
        _ => Formatters.roleLabel(status),
      };

  Future<void> _approve(BuildContext context, WidgetRef ref, Payment p) async {
    final ok = await runAction(context, () async {
      final success = await ref.read(paymentMutationControllerProvider.notifier).approve(p.id);
      if (!success) throw ref.read(paymentMutationControllerProvider).error as Object;
    }, success: 'Collection approved.');
    if (ok) ref.invalidate(paymentsListProvider);
  }

  Future<void> _reject(BuildContext context, WidgetRef ref, Payment p) async {
    await showFormDialog(
      context,
      title: 'Reject this collection?',
      intro: '${p.customerName} · ${Formatters.currency(p.amount)}. Nothing will be applied to the customer\'s account.',
      submitLabel: 'Reject',
      fields: const [FieldSpec(key: 'note', label: 'Reason (optional)')],
      onSubmit: (v) async {
        final ok = await ref.read(paymentMutationControllerProvider.notifier).reject(p.id, note: v['note'] as String?);
        if (ok) return null;
        final err = ref.read(paymentMutationControllerProvider).error;
        return err is Failure ? err.message : 'Could not reject.';
      },
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final paymentsAsync = ref.watch(paymentsListProvider);
    final filter = ref.watch(paymentsFilterProvider);
    final canApprove = ref.watch(hasPermissionProvider(Permission.paymentsApprove));
    final canManageCheques = ref.watch(hasPermissionProvider(Permission.paymentsManageChequeStatus));
    final pending = canApprove ? ref.watch(pendingApprovalCountProvider).valueOrNull ?? 0 : 0;

    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Expanded(child: Text('Payments', style: AppTextStyles.heading1, overflow: TextOverflow.ellipsis)),
              IconButton(
                icon: const Icon(Icons.qr_code_2_outlined),
                tooltip: 'Show payment QR',
                onPressed: () => showPayQrDialog(context),
              ),
              if (canManageCheques)
                TextButton.icon(onPressed: () => context.push('/cheques'), icon: const Icon(Icons.edit_note_outlined, size: 18), label: const Text('Cheques')),
              const SizedBox(width: 8),
              ElevatedButton.icon(
                icon: const Icon(Icons.add, size: 18),
                label: const Text('Record Payment'),
                onPressed: () => context.push('/payments/new'),
              ),
            ],
          ),
          if (pending > 0) ...[
            const SizedBox(height: 12),
            Card(
              color: AppColors.warning.withOpacity(0.12),
              child: ListTile(
                leading: const Icon(Icons.pending_actions_outlined, color: AppColors.warning),
                title: Text('$pending collection${pending == 1 ? '' : 's'} waiting for your approval'),
                subtitle: const Text('Approve each one once you have received the money.'),
                trailing: TextButton(
                  onPressed: () => ref.read(paymentsFilterProvider.notifier).state = filter.copyWith(status: 'awaiting_approval', page: 1),
                  child: const Text('Review'),
                ),
              ),
            ),
          ],
          const SizedBox(height: 8),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                for (final (value, label) in _filters)
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ChoiceChip(
                      label: Text(label),
                      selected: filter.status == value,
                      onSelected: (_) => ref.read(paymentsFilterProvider.notifier).state =
                          value == null ? filter.copyWith(clearStatus: true, page: 1) : filter.copyWith(status: value, page: 1),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: AsyncView(
              value: paymentsAsync,
              onRetry: () => ref.invalidate(paymentsListProvider),
              builder: (page) {
                if (page.items.isEmpty) {
                  return const EmptyStateView(message: 'No payments here yet.', icon: Icons.payments_outlined);
                }
                return Column(
                  children: [
                    Expanded(
                      child: ListView.separated(
                        itemCount: page.items.length,
                        separatorBuilder: (_, __) => const Divider(height: 1),
                        itemBuilder: (context, index) {
                          final payment = page.items[index];
                          final awaiting = payment.status == 'awaiting_approval';
                          return InkWell(
                            onTap: awaiting
                                ? null
                                : () => showPaymentActions(context, ref, paymentId: payment.id, customerId: payment.customerId, amount: payment.amount),
                            child: Padding(
                              padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 4),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(child: Text(payment.customerName, style: AppTextStyles.heading3, overflow: TextOverflow.ellipsis)),
                                      Text(
                                        Formatters.currency(payment.amount),
                                        style: AppTextStyles.body.copyWith(
                                          decoration: payment.status == 'rejected' || payment.status == 'bounced' ? TextDecoration.lineThrough : null,
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      StatusBadge(label: _statusLabel(payment.status), color: _statusColor(payment.status)),
                                    ],
                                  ),
                                  const SizedBox(height: 4),
                                  Text(
                                    '${payment.paymentMethod.replaceAll('_', ' ').toUpperCase()} · ${Formatters.date(payment.paymentDate)}'
                                    '${payment.chequeDetail != null ? ' · Cheque #${payment.chequeDetail!.chequeNumber}' : ''}'
                                    '${payment.receivedByName != null ? ' · by ${payment.receivedByName}' : ''}'
                                    '${payment.bills.isNotEmpty ? ' · ${payment.bills.map((b) => b.invoiceNumber ?? 'bill').join(', ')}' : ''}',
                                    style: AppTextStyles.bodySecondary,
                                  ),
                                  if (payment.approvalNote != null) Text('Note: ${payment.approvalNote}', style: AppTextStyles.caption),
                                  if (awaiting && canApprove)
                                    Padding(
                                      padding: const EdgeInsets.only(top: 8),
                                      child: Wrap(
                                        spacing: 8,
                                        children: [
                                          FilledButton(onPressed: () => _approve(context, ref, payment), child: const Text('Approve')),
                                          OutlinedButton(onPressed: () => _reject(context, ref, payment), child: const Text('Reject')),
                                        ],
                                      ),
                                    ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: Text('${page.total} payment(s) · Page ${page.page} of ${page.totalPages}', style: AppTextStyles.caption, overflow: TextOverflow.ellipsis),
                        ),
                        IconButton(
                          icon: const Icon(Icons.chevron_left),
                          onPressed: page.page > 1 ? () => ref.read(paymentsFilterProvider.notifier).state = filter.copyWith(page: page.page - 1) : null,
                        ),
                        IconButton(
                          icon: const Icon(Icons.chevron_right),
                          onPressed: page.hasNextPage ? () => ref.read(paymentsFilterProvider.notifier).state = filter.copyWith(page: page.page + 1) : null,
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
