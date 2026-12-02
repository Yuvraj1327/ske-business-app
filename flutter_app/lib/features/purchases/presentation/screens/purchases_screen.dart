import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/confirm_dialog.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/widgets/status_badge.dart';

final purchaseSummaryProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/purchases/summary');
  return Map<String, dynamic>.from(r.data!);
});

final supplierDetailProvider = FutureProvider.autoDispose.family<Map<String, dynamic>, String>((ref, id) async {
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/purchases/suppliers/$id');
  return Map<String, dynamic>.from(r.data!);
});

const _modes = [FieldOption('cash', 'Cash'), FieldOption('upi', 'UPI'), FieldOption('bank', 'Bank'), FieldOption('cheque', 'Cheque')];

Future<String?> _guard(Future<void> Function() fn) async {
  try {
    await fn();
    return null;
  } catch (e) {
    return (e as dynamic).message?.toString() ?? e.toString();
  }
}

Future<void> showSupplierForm(BuildContext context, WidgetRef ref, {Map<String, dynamic>? supplier}) {
  return showFormDialog(
    context,
    title: supplier == null ? 'Add supplier' : 'Edit supplier',
    fields: [
      FieldSpec(key: 'name', label: 'Supplier name', required: true, initialText: supplier?['name'] as String?),
      FieldSpec(key: 'phone', label: 'Phone (optional)', initialText: supplier?['phone'] as String?),
      FieldSpec(
        key: 'opening',
        label: 'Amount you already owe them',
        kind: FieldKind.number,
        initialText: supplier == null ? '' : dnum(supplier['opening_balance']).toStringAsFixed(2),
        helper: 'Opening balance, if you start the ledger with dues pending.',
      ),
      if (supplier != null) FieldSpec(key: 'active', label: 'Active', kind: FieldKind.toggle, initialBool: supplier['is_active'] == true),
    ],
    onSubmit: (v) => _guard(() async {
      final body = {
        'name': v['name'],
        if ('${v['phone']}'.isNotEmpty) 'phone': v['phone'],
        'opening_balance': (double.tryParse('${v['opening']}') ?? 0).toStringAsFixed(2),
        'is_active': supplier == null ? true : v['active'] == true,
      };
      final api = ref.read(apiClientProvider);
      supplier == null ? await api.post('/purchases/suppliers', data: body) : await api.put('/purchases/suppliers/${supplier['id']}', data: body);
      ref.invalidate(purchaseSummaryProvider);
      if (supplier != null) ref.invalidate(supplierDetailProvider(supplier['id'] as String));
    }),
  );
}

Future<void> showPurchaseForm(BuildContext context, WidgetRef ref, List<Map<String, dynamic>> suppliers, {String? supplierId}) {
  if (suppliers.isEmpty) {
    return showDialog(context: context, builder: (_) => const AlertDialog(title: Text('Add a supplier first'), content: Text('Add the supplier you bought from, then record the bill.')));
  }
  return showFormDialog(
    context,
    title: 'Add purchase bill',
    fields: [
      FieldSpec(key: 'supplier', label: 'Supplier', kind: FieldKind.select, required: true, initialValue: supplierId, options: [for (final s in suppliers) FieldOption(s['id'] as String, s['name'] as String)]),
      FieldSpec(key: 'date', label: 'Date', kind: FieldKind.date, initialDate: DateTime.now(), required: true),
      const FieldSpec(key: 'bill', label: 'Bill number'),
      const FieldSpec(key: 'amount', label: 'Bill amount', kind: FieldKind.number, required: true, allowZero: false),
      const FieldSpec(key: 'paid', label: 'Paid now (optional)', kind: FieldKind.number, helper: 'Leave empty if bought on credit.'),
      const FieldSpec(key: 'mode', label: 'Paid by', kind: FieldKind.select, initialValue: 'cash', options: _modes),
      const FieldSpec(key: 'note', label: 'Note (optional)'),
    ],
    onSubmit: (v) => _guard(() async {
      await ref.read(apiClientProvider).post('/purchases/bills', data: {
        'supplier_id': v['supplier'],
        'purchase_date': isoDate(v['date'] as DateTime),
        if ('${v['bill']}'.isNotEmpty) 'bill_number': v['bill'],
        'amount': double.parse('${v['amount']}').toStringAsFixed(2),
        'paid_now': (double.tryParse('${v['paid']}') ?? 0).toStringAsFixed(2),
        'mode': v['mode'] ?? 'cash',
        if ('${v['note']}'.isNotEmpty) 'note': v['note'],
      });
      ref.invalidate(purchaseSummaryProvider);
      ref.invalidate(supplierDetailProvider(v['supplier'] as String));
    }),
  );
}

Future<void> showSupplierPaymentForm(BuildContext context, WidgetRef ref, List<Map<String, dynamic>> suppliers, {String? supplierId}) {
  if (suppliers.isEmpty) {
    return showDialog(context: context, builder: (_) => const AlertDialog(title: Text('Add a supplier first'), content: Text('Add the supplier you are paying, then record the payment.')));
  }
  return showFormDialog(
    context,
    title: 'Pay supplier',
    fields: [
      FieldSpec(key: 'supplier', label: 'Supplier', kind: FieldKind.select, required: true, initialValue: supplierId, options: [for (final s in suppliers) FieldOption(s['id'] as String, s['name'] as String)]),
      FieldSpec(key: 'date', label: 'Date', kind: FieldKind.date, initialDate: DateTime.now(), required: true),
      const FieldSpec(key: 'amount', label: 'Amount', kind: FieldKind.number, required: true, allowZero: false),
      const FieldSpec(key: 'mode', label: 'Paid by', kind: FieldKind.select, initialValue: 'bank', options: _modes),
      const FieldSpec(key: 'ref', label: 'Reference / cheque no.', helper: 'Used to match your bank statement.'),
      const FieldSpec(key: 'note', label: 'Note (optional)'),
    ],
    onSubmit: (v) => _guard(() async {
      await ref.read(apiClientProvider).post('/purchases/payments', data: {
        'supplier_id': v['supplier'],
        'payment_date': isoDate(v['date'] as DateTime),
        'amount': double.parse('${v['amount']}').toStringAsFixed(2),
        'mode': v['mode'] ?? 'bank',
        if ('${v['ref']}'.isNotEmpty) 'reference': v['ref'],
        if ('${v['note']}'.isNotEmpty) 'note': v['note'],
      });
      ref.invalidate(purchaseSummaryProvider);
      ref.invalidate(supplierDetailProvider(v['supplier'] as String));
    }),
  );
}

/// Purchases: bills from suppliers, payments to them and what is owed.
class PurchasesScreen extends ConsumerWidget {
  const PurchasesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(purchaseSummaryProvider);
    return Padding(
      padding: const EdgeInsets.all(20),
      child: AsyncView<Map<String, dynamic>>(
        value: async,
        onRetry: () => ref.invalidate(purchaseSummaryProvider),
        builder: (data) {
          final suppliers = dlist(data['suppliers']);
          final recent = dlist(data['recent']);
          return ListView(
            children: [
              Wrap(
                spacing: 8,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  const Text('Purchases', style: AppTextStyles.heading1),
                  OutlinedButton(onPressed: () => showSupplierForm(context, ref), child: const Text('Add supplier')),
                  OutlinedButton(onPressed: () => showSupplierPaymentForm(context, ref, suppliers), child: const Text('Pay supplier')),
                  ElevatedButton.icon(icon: const Icon(Icons.add, size: 18), label: const Text('Purchase bill'), onPressed: () => showPurchaseForm(context, ref, suppliers)),
                ],
              ),
              const Text('Bills from suppliers and what you owe them', style: AppTextStyles.bodySecondary),
              const SizedBox(height: 12),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(14),
                  child: Row(
                    children: [
                      for (final (label, key, color) in <(String, String, Color?)>[('Purchases this month', 'purchases_this_month', null), ('Paid this month', 'paid_this_month', AppColors.success), ('You owe', 'total_due', AppColors.warning)])
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [Text(label, style: AppTextStyles.caption), Text(Formatters.currency(dnum(data[key])), style: AppTextStyles.heading3.copyWith(color: color))],
                          ),
                        ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 8),
              const Text('Suppliers', style: AppTextStyles.heading3),
              if (suppliers.isEmpty)
                const EmptyStateView(message: 'No suppliers yet. Add the companies you buy stock from.', icon: Icons.storefront_outlined)
              else
                for (final s in suppliers)
                  ListTile(
                    title: Text(s['name'] as String),
                    subtitle: Text('${s['bills']} bills${s['phone'] != null ? ' · ${s['phone']}' : ''}'),
                    trailing: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        Text(Formatters.currency(dnum(s['balance'])), style: TextStyle(fontWeight: FontWeight.w600, color: dnum(s['balance']) > 0 ? AppColors.warning : AppColors.success)),
                        Text(dnum(s['balance']) > 0 ? 'you owe' : 'settled', style: AppTextStyles.caption),
                      ],
                    ),
                    onTap: () => context.push('/purchases/${s['id']}'),
                  ),
              if (recent.isNotEmpty) ...[
                const SizedBox(height: 16),
                const Text('Recent purchase bills', style: AppTextStyles.heading3),
                for (final r in recent)
                  ListTile(
                    dense: true,
                    title: Text(r['title'] as String),
                    subtitle: Text('${r['entry_date'] != null ? Formatters.date(DateTime.parse(r['entry_date'] as String)) : ''}${r['note'] != null ? ' · ${r['note']}' : ''}'),
                    trailing: Text(Formatters.currency(dnum(r['amount']))),
                  ),
              ],
            ],
          );
        },
      ),
    );
  }
}

class SupplierDetailScreen extends ConsumerWidget {
  const SupplierDetailScreen({super.key, required this.supplierId});
  final String supplierId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(supplierDetailProvider(supplierId));
    return Padding(
      padding: const EdgeInsets.all(20),
      child: AsyncView<Map<String, dynamic>>(
        value: async,
        onRetry: () => ref.invalidate(supplierDetailProvider(supplierId)),
        builder: (s) {
          final entries = dlist(s['entries']);
          final all = [s];
          return ListView(
            children: [
              Text(s['name'] as String, style: AppTextStyles.heading1),
              if (s['phone'] != null) Text(s['phone'] as String, style: AppTextStyles.bodySecondary),
              const SizedBox(height: 12),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(14),
                  child: Row(
                    children: [
                      for (final (label, key) in const [('Bought', 'bought'), ('Paid', 'paid'), ('Balance', 'balance')])
                        Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [Text(label, style: AppTextStyles.caption), Text(Formatters.currency(dnum(s[key])), style: AppTextStyles.heading3)])),
                    ],
                  ),
                ),
              ),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  ElevatedButton(onPressed: () => showPurchaseForm(context, ref, all, supplierId: supplierId), child: const Text('Add purchase bill')),
                  OutlinedButton(onPressed: () => showSupplierPaymentForm(context, ref, all, supplierId: supplierId), child: const Text('Pay supplier')),
                  OutlinedButton(onPressed: () => showSupplierForm(context, ref, supplier: s), child: const Text('Edit')),
                  OutlinedButton(
                    onPressed: () async {
                      if (!await showConfirmDialog(context, title: 'Delete supplier?', message: 'Only suppliers without bills or payments can be deleted.', confirmLabel: 'Delete')) return;
                      if (!context.mounted) return;
                      if (await runAction(context, () => ref.read(apiClientProvider).delete('/purchases/suppliers/$supplierId'), success: 'Supplier deleted.')) {
                        ref.invalidate(purchaseSummaryProvider);
                        if (context.mounted) context.pop();
                      }
                    },
                    child: const Text('Delete'),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              const Text('Ledger', style: AppTextStyles.heading3),
              if (entries.isEmpty)
                const EmptyStateView(message: 'No entries yet.')
              else
                for (final e in entries)
                  ListTile(
                    dense: true,
                    title: Text(e['title'] as String),
                    subtitle: Text('${e['entry_date'] != null ? Formatters.date(DateTime.parse(e['entry_date'] as String)) : ''}${e['note'] != null ? ' · ${e['note']}' : ''} · balance ${Formatters.currency(dnum(e['balance']))}'),
                    trailing: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          dnum(e['amount']) < 0 ? '−${Formatters.currency(dnum(e['amount']).abs())}' : Formatters.currency(dnum(e['amount'])),
                          style: TextStyle(fontWeight: FontWeight.w600, color: dnum(e['amount']) < 0 ? AppColors.success : null),
                        ),
                        if (e['kind'] != 'opening')
                          IconButton(
                            icon: const Icon(Icons.delete_outline, size: 20, color: AppColors.error),
                            onPressed: () async {
                              if (!await showConfirmDialog(context, title: 'Remove this entry?', message: 'The supplier balance will be recalculated.', confirmLabel: 'Remove')) return;
                              if (!context.mounted) return;
                              final path = e['kind'] == 'bill' ? '/purchases/bills/${e['entry_id']}' : '/purchases/payments/${e['entry_id']}';
                              if (await runAction(context, () => ref.read(apiClientProvider).delete(path))) {
                                ref.invalidate(supplierDetailProvider(supplierId));
                                ref.invalidate(purchaseSummaryProvider);
                              }
                            },
                          ),
                      ],
                    ),
                  ),
              if (s['is_active'] != true) const Padding(padding: EdgeInsets.only(top: 8), child: StatusBadge(label: 'Inactive', color: AppColors.statusCancelled)),
            ],
          );
        },
      ),
    );
  }
}
