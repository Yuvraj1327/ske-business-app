import 'package:flutter/material.dart';
import '../../../../core/utils/location_helper.dart';
import '../widgets/scan_dialog.dart';
import '../../../../core/widgets/confirm_dialog.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/utils/external_actions.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/permissions/permission_provider.dart';
import '../../../../core/permissions/permission.dart';
import '../../../../core/auth/auth_state.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/errors/failure.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/widgets/app_text_field.dart';
import '../../../../core/widgets/status_badge.dart';
import '../../../salesmen/presentation/providers/salesman_providers.dart' show salesmenListProvider;
import '../../../returns/presentation/providers/return_providers.dart' show alreadyReturnedBySaleItem, saleReturnsProvider;
import '../../../sales/presentation/providers/sale_providers.dart' show saleDetailProvider;
import '../../domain/picklist_models.dart';
import '../providers/picklist_providers.dart';

/// Picklist detail: a clean, column-based list of deliveries (Picklist No,
/// Customer, Invoice, Salesman, Amount Payable) — never the raw Excel.
/// Each pending row lets the Delivery Agent (or Admin) pick Cash / Online /
/// Credit / Cheque (Credit also takes the Salesman who will handle it, Cheque
/// the cheque amount) and confirm it. Once confirmed, a row becomes read-only (the
/// backend disallows re-confirming — see PicklistService.confirm_item),
/// showing its final status instead.
class PicklistDetailScreen extends ConsumerWidget {
  const PicklistDetailScreen({super.key, required this.picklistId});

  final String picklistId;

  static const _steps = [('assigned', 'Assigned'), ('dispatched', 'Out for delivery'), ('delivered', 'Delivered'), ('submitted', 'Accounts in'), ('settled', 'Settled')];

  Color _stageColor(String stage) => switch (stage) {
        'settled' => AppColors.success,
        'assigned' => AppColors.primary,
        _ => AppColors.warning,
      };

  Future<void> _run(BuildContext context, WidgetRef ref, Future<dynamic> Function() action, {String? success}) async {
    final ok = await runAction(context, () async => await action(), success: success);
    if (ok) {
      ref.invalidate(picklistDetailProvider(picklistId));
      ref.invalidate(picklistsListProvider);
    }
  }

  Future<void> _submitAccounts(BuildContext context, WidgetRef ref) async {
    await showFormDialog(
      context,
      title: 'Submit my accounts',
      intro: 'Optionally count the notes and coins you are handing over. The office checks everything and settles it.',
      submitLabel: 'Submit',
      fields: [for (final d in const [500, 200, 100, 50, 20, 10, 5, 2, 1]) FieldSpec(key: 'd$d', label: '₹$d × ', kind: FieldKind.number)],
      onSubmit: (v) async {
        try {
          final counts = <String, int>{
            for (final d in const [500, 200, 100, 50, 20, 10, 5, 2, 1])
              if ((int.tryParse('${v['d$d']}'.split('.').first) ?? 0) > 0) '$d': int.parse('${v['d$d']}'.split('.').first),
          };
          await ref.read(picklistRepositoryProvider).submitAccounts(picklistId, denominations: counts.isEmpty ? null : counts);
          ref.invalidate(picklistDetailProvider(picklistId));
          ref.invalidate(picklistsListProvider);
          return null;
        } catch (e) {
          return e is Failure ? e.message : e.toString();
        }
      },
    );
  }

  Future<void> _settle(BuildContext context, WidgetRef ref, PicklistDetail p) async {
    final cash = p.items.where((i) => i.status == 'cash').fold<double>(0, (t, i) => t + i.amountPayable);
    final online = p.items.where((i) => i.status == 'online').fold<double>(0, (t, i) => t + i.amountPayable);
    final cheque = p.items.where((i) => i.status == 'cheque').fold<double>(0, (t, i) => t + i.chequeAmount);
    await showFormDialog(
      context,
      title: 'Settle ${p.picklistNo}',
      intro: 'Enter what ${p.deliveryAgentName} actually handed over. Anything short is charged to the agent\'s account.',
      submitLabel: 'Settle',
      fields: [
        FieldSpec(key: 'cash', label: 'Cash handed over', kind: FieldKind.number, initialText: cash.toStringAsFixed(2), helper: 'Expected ${Formatters.currency(cash)}'),
        FieldSpec(key: 'online', label: 'Online / UPI received', kind: FieldKind.number, initialText: online.toStringAsFixed(2), helper: 'Expected ${Formatters.currency(online)}'),
        FieldSpec(key: 'cheque', label: 'Cheques handed over', kind: FieldKind.number, initialText: cheque.toStringAsFixed(2), helper: 'Expected ${Formatters.currency(cheque)}'),
        const FieldSpec(key: 'ref', label: 'UPI reference (optional)', helper: 'UTR of the agent\'s UPI transfer; used to match your bank statement.'),
        const FieldSpec(key: 'stock', label: 'Stock shortage (value)', kind: FieldKind.number, initialText: '0'),
        const FieldSpec(key: 'assign', label: 'Charge any shortage to the agent', kind: FieldKind.toggle, initialBool: true),
        const FieldSpec(key: 'note', label: 'Note (optional)'),
      ],
      onSubmit: (v) async {
        try {
          await ref.read(picklistRepositoryProvider).settle(picklistId, {
            'handed_cash': (double.tryParse('${v['cash']}') ?? 0).toStringAsFixed(2),
            'handed_online': (double.tryParse('${v['online']}') ?? 0).toStringAsFixed(2),
            'handed_cheque': (double.tryParse('${v['cheque']}') ?? 0).toStringAsFixed(2),
            if ('${v['ref']}'.isNotEmpty) 'upi_reference': v['ref'],
            'stock_shortage': (double.tryParse('${v['stock']}') ?? 0).toStringAsFixed(2),
            'assign_to_agent': v['assign'] == true,
            if ('${v['note']}'.isNotEmpty) 'note': v['note'],
          });
          ref.invalidate(picklistDetailProvider(picklistId));
          ref.invalidate(picklistsListProvider);
          return null;
        } catch (e) {
          return e is Failure ? e.message : e.toString();
        }
      },
    );
  }

  Widget _stepper(String stage) {
    final cur = _steps.indexWhere((s) => s.$1 == stage);
    return Row(
      children: [
        for (var i = 0; i < _steps.length; i++)
          Expanded(
            child: Column(
              children: [
                CircleAvatar(
                  radius: 13,
                  backgroundColor: i < cur || stage == 'settled' ? AppColors.success : (i == cur ? AppColors.primary : Colors.grey.shade300),
                  child: i < cur || stage == 'settled'
                      ? const Icon(Icons.check, size: 15, color: Colors.white)
                      : Text('${i + 1}', style: TextStyle(fontSize: 12, color: i == cur ? Colors.white : Colors.black54)),
                ),
                const SizedBox(height: 4),
                Text(_steps[i].$2, textAlign: TextAlign.center, style: TextStyle(fontSize: 11, fontWeight: i == cur ? FontWeight.w700 : FontWeight.w400)),
              ],
            ),
          ),
      ],
    );
  }

  Widget _settlementCard(BuildContext context, Map<String, dynamic> z) {
    Widget row(String label, double expected, double handed) {
      final diff = expected - handed;
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 2),
        child: Row(
          children: [
            Expanded(child: Text(label)),
            Text('${Formatters.currency(handed)} of ${Formatters.currency(expected)}${diff > 0.004 ? ' · short ${Formatters.currency(diff)}' : (diff < -0.004 ? ' · excess ${Formatters.currency(-diff)}' : '')}'),
          ],
        ),
      );
    }

    final shortage = dnum(z['shortage_total']);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Expanded(child: Text('Handover', style: AppTextStyles.heading3)),
                StatusBadge(label: shortage > 0 ? 'Short ${Formatters.currency(shortage)}' : 'Matched', color: shortage > 0 ? AppColors.error : AppColors.success),
              ],
            ),
            const SizedBox(height: 6),
            row('Cash', dnum(z['expected_cash']), dnum(z['handed_cash'])),
            row('Online', dnum(z['expected_online']), dnum(z['handed_online'])),
            row('Cheques', dnum(z['expected_cheque']), dnum(z['handed_cheque'])),
            if (dnum(z['stock_shortage']) > 0) Text('Stock shortage ${Formatters.currency(dnum(z['stock_shortage']))}'),
            if (z['upi_reference'] != null) Text('UPI reference: ${z['upi_reference']}', style: AppTextStyles.caption),
            if (z['assigned_to_agent'] == true && shortage > 0) const Text('Charged to the agent\'s account.', style: AppTextStyles.caption),
            if (z['note'] != null) Text('${z['note']}', style: AppTextStyles.caption),
            Text('Settled ${Formatters.dateTime(DateTime.parse(z['settled_at'] as String).toLocal())}${z['settled_by_name'] != null ? ' by ${z['settled_by_name']}' : ''}', style: AppTextStyles.caption),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final detailAsync = ref.watch(picklistDetailProvider(picklistId));
    final canManage = ref.watch(hasPermissionProvider(Permission.picklistsManage));
    final canSettle = ref.watch(hasPermissionProvider(Permission.picklistsSettle));
    final repo = ref.read(picklistRepositoryProvider);

    return Padding(
      padding: const EdgeInsets.all(20),
      child: AsyncView<PicklistDetail>(
        value: detailAsync,
        onRetry: () => ref.invalidate(picklistDetailProvider(picklistId)),
        builder: (picklist) {
          final stage = picklist.stage;
          final pending = picklist.items.where((i) => i.status == 'pending' && !i.isHeld).length;
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(child: Text(picklist.picklistNo, style: AppTextStyles.heading1)),
                  StatusBadge(label: {'assigned': 'Assigned', 'dispatched': 'Out for delivery', 'delivered': 'Delivered', 'submitted': 'Accounts submitted', 'settled': 'Settled'}[stage] ?? stage, color: _stageColor(stage)),
                ],
              ),
              const SizedBox(height: 2),
              Text(
                '${picklist.deliveryAgentName}${picklist.psrRoute != null ? ' · ${picklist.psrRoute}' : ''}'
                '${picklist.deliveryDate != null ? ' · ${Formatters.date(picklist.deliveryDate!)}' : ''}'
                '${picklist.warehouse != null ? ' · ${picklist.warehouse}' : ''}',
                style: AppTextStyles.bodySecondary,
              ),
              const SizedBox(height: 4),
              Text('Total: ${Formatters.currency(picklist.totalAmount)}', style: AppTextStyles.amount),
              const SizedBox(height: 12),
              Expanded(
                child: ListView(
                  children: [
                    _stepper(stage),
                    const SizedBox(height: 12),
                    if (picklist.carriedFromId != null)
                      Card(
                        color: AppColors.warning.withOpacity(0.10),
                        child: ListTile(
                          leading: const Icon(Icons.redo_outlined),
                          title: const Text('Carried over from the previous day'),
                          subtitle: const Text('These customers were held and are delivered today.'),
                          onTap: () => context.push('/picklists/${picklist.carriedFromId}'),
                        ),
                      ),
                    if (picklist.carriedToId != null)
                      Card(
                        child: ListTile(
                          leading: const Icon(Icons.redo_outlined),
                          title: const Text('Held items were carried to the next picklist'),
                          trailing: const Icon(Icons.chevron_right),
                          onTap: () => context.push('/picklists/${picklist.carriedToId}'),
                        ),
                      ),
                    // ---- stage action panel ----
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            if (stage == 'assigned') ...[
                              const Text('Step 2 · Dispatch the stock', style: AppTextStyles.heading3),
                              const SizedBox(height: 6),
                              Text('Stock for ${picklist.items.length} invoice(s) goes to ${picklist.deliveryAgentName}. After dispatch the agent can record deliveries.'),
                              const SizedBox(height: 10),
                              if (canManage)
                                FilledButton(onPressed: () => _run(context, ref, () => repo.dispatch(picklistId), success: 'Dispatched.'), child: const Text('Dispatch to agent'))
                              else
                                const Text('Waiting for the office to dispatch this picklist.', style: AppTextStyles.bodySecondary),
                            ],
                            if (stage == 'dispatched') ...[
                              const Text('Step 3 · Deliver to customers', style: AppTextStyles.heading3),
                              const SizedBox(height: 6),
                              Text(pending == 0
                                  ? 'Every delivery is recorded. Finish the round to continue.'
                                  : '$pending delivery(ies) still to record. If a customer can\'t be served today, put it on Hold — it is carried to the next picklist.'),
                              const SizedBox(height: 10),
                              Wrap(
                                spacing: 8,
                                runSpacing: 8,
                                children: [
                                  OutlinedButton.icon(
                                    icon: const Icon(Icons.qr_code_scanner, size: 18),
                                    label: const Text('Scan bill QR'),
                                    onPressed: () => showScanBillDialog(context, picklistId),
                                  ),
                                  FilledButton(
                                    onPressed: pending == 0 ? () => _run(context, ref, () => repo.finishDeliveries(picklistId), success: 'Deliveries finished.') : null,
                                    child: const Text('Finish deliveries'),
                                  ),
                                ],
                              ),
                            ],
                            if (stage == 'delivered') ...[
                              const Text('Step 4 · Settle accounts', style: AppTextStyles.heading3),
                              const SizedBox(height: 6),
                              Text(canSettle
                                  ? 'Deliveries are finished. Enter what the agent handed over and settle. ${picklist.deliveryAgentName} can also submit their accounts for you to check.'
                                  : 'Deliveries are finished. Submit your accounts so the office can settle them.'),
                              const SizedBox(height: 10),
                              Wrap(spacing: 8, runSpacing: 8, children: [
                                OutlinedButton(onPressed: () => _submitAccounts(context, ref), child: const Text('Submit my accounts')),
                                if (canSettle) FilledButton(onPressed: () => _settle(context, ref, picklist), child: const Text('Settle')),
                              ]),
                            ],
                            if (stage == 'submitted') ...[
                              const Text('Step 5 · Check and settle', style: AppTextStyles.heading3),
                              const SizedBox(height: 6),
                              Text(canSettle ? 'The agent submitted their accounts. Check what you received and settle.' : 'Your accounts are submitted. The office will check them and settle.'),
                              const SizedBox(height: 10),
                              if (canSettle) FilledButton(onPressed: () => _settle(context, ref, picklist), child: const Text('Settle')),
                            ],
                            if (stage == 'settled') ...[
                              const Text('Settled', style: AppTextStyles.heading3),
                              if (canSettle) ...[
                                const SizedBox(height: 8),
                                OutlinedButton(
                                  onPressed: () async {
                                    if (!await showConfirmDialog(context, title: 'Undo this settlement?', message: 'The handover record and any shortage charged to the agent are removed.', confirmLabel: 'Undo settlement')) return;
                                    if (!context.mounted) return;
                                    await _run(context, ref, () => repo.undoSettle(picklistId), success: 'Settlement undone.');
                                  },
                                  child: const Text('Undo settlement'),
                                ),
                              ],
                            ],
                            if (canManage) ...[
                              const SizedBox(height: 10),
                              TextButton.icon(
                                icon: const Icon(Icons.print_outlined, size: 18),
                                label: const Text('Print QR labels for bills'),
                                onPressed: () => downloadFromApi(context, ref.read(apiClientProvider), '/picklists/$picklistId/qr-labels',
                                    fileName: 'qr-labels-${picklist.picklistNo}.pdf', mimeType: pdfMimeType),
                              ),
                            ],
                          ],
                        ),
                      ),
                    ),
                    if (picklist.settlement != null) _settlementCard(context, picklist.settlement!),
                    const SizedBox(height: 4),
                    for (final item in picklist.items) ...[
                      _PicklistItemCard(picklistId: picklistId, item: item, stage: stage),
                      const SizedBox(height: 10),
                    ],
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}

class _PicklistItemCard extends ConsumerStatefulWidget {
  const _PicklistItemCard({required this.picklistId, required this.item, required this.stage});

  final String picklistId;
  final PicklistItem item;
  final String stage;

  @override
  ConsumerState<_PicklistItemCard> createState() => _PicklistItemCardState();
}

class _PicklistItemCardState extends ConsumerState<_PicklistItemCard> {
  String? _selectedStatus;
  String? _selectedSalesmanId;
  late final TextEditingController _chequeAmountController =
      TextEditingController(text: widget.item.amountPayable.toStringAsFixed(2));

  @override
  void dispose() {
    _chequeAmountController.dispose();
    super.dispose();
  }

  Color _statusColor(String status) {
    switch (status) {
      case 'cash':
      case 'online':
      case 'cheque':
        return AppColors.success;
      case 'credit':
        return AppColors.error;
      default:
        return AppColors.warning;
    }
  }

  Future<void> _confirm() async {
    if (_selectedStatus == null) return;

    double? chequeAmount;
    if (_selectedStatus == 'cheque') {
      chequeAmount = double.tryParse(_chequeAmountController.text.trim());
      final error = chequeAmount == null || chequeAmount <= 0
          ? 'Enter the cheque amount.'
          : chequeAmount > widget.item.amountPayable
              ? 'Cheque amount cannot exceed ${Formatters.currency(widget.item.amountPayable)}.'
              : null;
      if (error != null) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(error), backgroundColor: Theme.of(context).colorScheme.error),
        );
        return;
      }
    }

    String? salesmanId;
    if (_selectedStatus == 'credit') {
      salesmanId = _selectedSalesmanId;
      if (salesmanId == null) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: const Text('Select the salesman who will handle this credit.'),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
        return;
      }
    }

    // Stamp where the delivery happened (best effort; skipped if location is off).
    final fix = await currentPosition(timeout: const Duration(seconds: 4));
    final success = await ref.read(picklistMutationControllerProvider.notifier).confirmItem(
          widget.picklistId,
          widget.item.id,
          _selectedStatus!,
          chequeAmount: chequeAmount,
          salesmanId: salesmanId,
          lat: fix?.lat,
          lng: fix?.lng,
          accuracy: fix?.accuracy,
        );

    if (!mounted) return;
    if (!success) {
      final state = ref.read(picklistMutationControllerProvider);
      final failure = state.hasError ? state.error as Failure : Failure.unknown();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(failure.message), backgroundColor: Theme.of(context).colorScheme.error),
      );
    }
  }

  /// Return actions reuse the existing Sales Return screen for this row's
  /// sale; only the pre-filled reason / quantities differ.
  Widget _returnOption(String label, {required String reason, bool full = false}) {
    return OutlinedButton(
      onPressed: () => _openReturn(reason: reason, full: full),
      child: Text(label),
    );
  }

  /// Warns instead of opening the return screen when every line of the sale
  /// has already been fully returned. If that can't be determined (e.g. a
  /// failed request) the screen opens as before — the backend still enforces
  /// the real limit.
  Future<void> _openReturn({required String reason, required bool full}) async {
    final saleId = widget.item.saleId!;
    final messenger = ScaffoldMessenger.of(context);
    var fullyReturned = false;
    try {
      final sale = await ref.read(saleDetailProvider(saleId).future);
      final returns = await ref.read(saleReturnsProvider(saleId).future);
      final returned = alreadyReturnedBySaleItem(returns.items);
      fullyReturned =
          sale.items.isNotEmpty && sale.items.every((i) => i.quantity - (returned[i.id] ?? 0) <= 0);
    } catch (_) {
      // Fall through and open the return screen.
    }
    if (!mounted) return;
    if (fullyReturned) {
      messenger.showSnackBar(
        const SnackBar(content: Text('This invoice has already been fully returned. No more quantity can be returned.')),
      );
      return;
    }
    context.push(
      Uri(path: '/sales/$saleId/return', queryParameters: {'reason': reason, if (full) 'full': '1'}).toString(),
    );
  }

  /// Active salesmen from the existing GET /salesmen; the Delivery Agent
  /// picks who will handle this Credit/Udhaar customer.
  Widget _buildSalesmanDropdown() {
    final salesmenAsync = ref.watch(salesmenListProvider);
    return salesmenAsync.when(
      loading: () => const LinearProgressIndicator(),
      error: (e, _) => Row(
        children: [
          Expanded(child: Text('Could not load salesmen: ${e is Failure ? e.message : e}')),
          TextButton(onPressed: () => ref.invalidate(salesmenListProvider), child: const Text('Retry')),
        ],
      ),
      data: (salesmen) => DropdownButtonFormField<String>(
        value: salesmen.any((s) => s.id == _selectedSalesmanId) ? _selectedSalesmanId : null,
        isExpanded: true,
        decoration: const InputDecoration(labelText: 'Salesman'),
        items: salesmen.map((s) => DropdownMenuItem(value: s.id, child: Text(s.fullName))).toList(),
        onChanged: (v) => setState(() => _selectedSalesmanId = v),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final item = widget.item;
    final mutationState = ref.watch(picklistMutationControllerProvider);
    final isPending = item.status == 'pending';
    final canAct = widget.stage == 'dispatched';

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(item.customerName, style: AppTextStyles.heading3, maxLines: 1, overflow: TextOverflow.ellipsis),
                ),
                Text(Formatters.currency(item.amountPayable), style: AppTextStyles.amount),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              'Invoice ${item.invoiceNumber}${item.salesmanLabel != null ? ' · ${item.salesmanLabel}' : ''}',
              style: AppTextStyles.bodySecondary,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
            const SizedBox(height: 12),
            if (item.deliveredAt != null || item.isHeld || item.isCarried)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Wrap(
                  spacing: 8,
                  children: [
                    if (item.deliveredAt != null) StatusBadge(label: 'Delivered ${Formatters.dateTime(item.deliveredAt!.toLocal())}', color: AppColors.success),
                    if (item.isHeld) const StatusBadge(label: 'On hold', color: AppColors.warning),
                    if (item.isCarried) const StatusBadge(label: 'Carried over', color: AppColors.warning),
                    if (item.deliveredLat != null && item.deliveredLng != null)
                      ActionChip(
                        avatar: const Icon(Icons.place_outlined, size: 16),
                        label: const Text('Map'),
                        onPressed: () => openMap(context, item.deliveredLat!, item.deliveredLng!),
                      ),
                  ],
                ),
              ),
            if (isPending && !canAct)
              Text(
                widget.stage == 'assigned' ? 'Waiting for dispatch.' : 'Deliveries on this picklist are closed.',
                style: AppTextStyles.bodySecondary,
              ),
            if (isPending && canAct) ...[
              SegmentedButton<String>(
                segments: const [
                  ButtonSegment(value: 'cash', label: Text('Cash')),
                  ButtonSegment(value: 'online', label: Text('Online')),
                  ButtonSegment(value: 'credit', label: Text('Credit')),
                  ButtonSegment(value: 'cheque', label: Text('Cheque')),
                ],
                selected: _selectedStatus == null ? const {} : {_selectedStatus!},
                emptySelectionAllowed: true,
                onSelectionChanged: (s) => setState(() => _selectedStatus = s.isEmpty ? null : s.first),
              ),
              if (_selectedStatus == 'credit') ...[
                const SizedBox(height: 10),
                _buildSalesmanDropdown(),
              ],
              if (_selectedStatus == 'cheque') ...[
                const SizedBox(height: 10),
                AppTextField(
                  label: 'Cheque Amount',
                  controller: _chequeAmountController,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                ),
              ],
              const SizedBox(height: 10),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: _selectedStatus == null || mutationState.isLoading ? null : _confirm,
                  child: mutationState.isLoading
                      ? const SizedBox(height: 18, width: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                      : const Text('Save / Confirm'),
                ),
              ),
              if (item.saleId != null) ...[
                const SizedBox(height: 10),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    _returnOption('Full Return', reason: 'Full return', full: true),
                    _returnOption('Partial Return', reason: 'Partial return'),
                    _returnOption('Damaged', reason: 'Damaged'),
                    _returnOption('Wrong Item', reason: 'Wrong item'),
                  ],
                ),
              ],
              const SizedBox(height: 6),
              TextButton.icon(
                icon: Icon(item.isHeld ? Icons.play_arrow_outlined : Icons.pause_circle_outline, size: 18),
                label: Text(item.isHeld ? 'Release hold' : 'Hold (can\'t deliver today)'),
                onPressed: () async {
                  final ok = await runAction(context, () => ref.read(picklistRepositoryProvider).setHold(item.id, !item.isHeld));
                  if (ok) ref.invalidate(picklistDetailProvider(widget.picklistId));
                },
              ),
            ] else if (!isPending) ...[
              Align(
                alignment: Alignment.centerLeft,
                child: StatusBadge(
                  label: item.status == 'cheque'
                      ? 'cheque · ${Formatters.currency(item.chequeAmount)}'
                      : item.status,
                  color: _statusColor(item.status),
                ),
              ),
              if (item.status == 'credit' && item.creditSalesmanName != null) ...[
                const SizedBox(height: 6),
                Text('Salesman: ${item.creditSalesmanName}', style: AppTextStyles.bodySecondary),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
