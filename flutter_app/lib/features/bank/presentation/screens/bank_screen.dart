import 'package:dio/dio.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/network/api_client.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/confirm_dialog.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/widgets/status_badge.dart';

// ---------------------------------------------------------------------------
// providers (maps straight from the API: /bank/*)
// ---------------------------------------------------------------------------
final bankAccountsProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/bank/accounts');
  return dlist(r.data);
});

final selectedBankAccountProvider = StateProvider.autoDispose<String?>((ref) => null);

final bankLedgerProvider = FutureProvider.autoDispose.family<Map<String, dynamic>, String>((ref, accountId) async {
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/bank/accounts/$accountId/ledger');
  return Map<String, dynamic>.from(r.data!);
});

final cashCountsProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/bank/cash-counts');
  return dlist(r.data);
});

const _denoms = [500, 200, 100, 50, 20, 10, 5, 2, 1];

/// Bank & ledger: cash book, bank books, contra / charge / interest entries,
/// cash count and statement reconciliation.
class BankScreen extends ConsumerStatefulWidget {
  const BankScreen({super.key});

  @override
  ConsumerState<BankScreen> createState() => _BankScreenState();
}

class _BankScreenState extends ConsumerState<BankScreen> {
  String _tab = 'recon'; // recon | ledger (bank accounts only)
  String _show = 'all'; // all | un | cl
  Map<String, dynamic>? _statement; // last uploaded + matched statement
  bool _busy = false;

  ApiClient get _api => ref.read(apiClientProvider);

  void _refresh(String accountId) {
    ref.invalidate(bankAccountsProvider);
    ref.invalidate(bankLedgerProvider(accountId));
  }

  Future<String?> _guard(Future<void> Function() fn) async {
    try {
      await fn();
      return null;
    } catch (e) {
      return (e as dynamic).message?.toString() ?? e.toString();
    }
  }

  // ---- account management ----
  Future<void> _addAccount() async {
    await showFormDialog(
      context,
      title: 'Add bank account',
      fields: const [
        FieldSpec(key: 'name', label: 'Account name', required: true, hint: 'e.g. Bank of Baroda current'),
        FieldSpec(key: 'opening', label: 'Opening balance', kind: FieldKind.number, initialText: '0'),
      ],
      onSubmit: (v) => _guard(() async {
        await _api.post('/bank/accounts', data: {'name': v['name'], 'opening_balance': (double.tryParse('${v['opening']}') ?? 0).toStringAsFixed(2)});
        ref.invalidate(bankAccountsProvider);
      }),
    );
  }

  Future<void> _editAccount(Map<String, dynamic> a) async {
    await showFormDialog(
      context,
      title: 'Edit ${a['name']}',
      fields: [
        FieldSpec(key: 'name', label: 'Account name', required: true, initialText: a['name'] as String),
        FieldSpec(key: 'opening', label: 'Opening balance', kind: FieldKind.number, initialText: dnum(a['opening_balance']).toStringAsFixed(2)),
      ],
      onSubmit: (v) => _guard(() async {
        await _api.patch('/bank/accounts/${a['id']}', data: {'name': v['name'], 'opening_balance': (double.tryParse('${v['opening']}') ?? 0).toStringAsFixed(2)});
        ref.invalidate(bankAccountsProvider);
        ref.invalidate(bankLedgerProvider(a['id'] as String));
      }),
    );
  }

  // ---- contra / charge / interest ----
  Future<void> _addEntry(List<Map<String, dynamic>> accounts, String current) async {
    final opts = [for (final a in accounts) FieldOption(a['id'] as String, a['name'] as String)];
    await showFormDialog(
      context,
      title: 'Contra / bank entry',
      fields: [
        const FieldSpec(
          key: 'kind',
          label: 'Type',
          kind: FieldKind.select,
          initialValue: 'contra',
          options: [
            FieldOption('contra', 'Contra (move money between accounts)'),
            FieldOption('charge', 'Bank charges'),
            FieldOption('interest', 'Interest received'),
          ],
        ),
        FieldSpec(key: 'from', label: 'From account', kind: FieldKind.select, options: opts, initialValue: current, visibleWhen: (v) => v['kind'] == 'contra' || v['kind'] == 'charge'),
        FieldSpec(key: 'to', label: 'To account', kind: FieldKind.select, options: opts, initialValue: opts.length > 1 ? opts.firstWhere((o) => o.value != current).value : null, visibleWhen: (v) => v['kind'] == 'contra' || v['kind'] == 'interest'),
        const FieldSpec(key: 'amount', label: 'Amount', kind: FieldKind.number, required: true, allowZero: false),
        FieldSpec(key: 'date', label: 'Date', kind: FieldKind.date, initialDate: DateTime.now(), required: true),
        const FieldSpec(key: 'ref', label: 'Reference (optional)'),
        const FieldSpec(key: 'note', label: 'Note (optional)'),
      ],
      onSubmit: (v) => _guard(() async {
        final kind = v['kind'] as String;
        await _api.post('/bank/entries', data: {
          'kind': kind,
          if (kind != 'interest') 'from_account_id': v['from'],
          if (kind != 'charge') 'to_account_id': v['to'],
          'amount': double.parse('${v['amount']}').toStringAsFixed(2),
          'entry_date': isoDate(v['date'] as DateTime),
          if ('${v['ref']}'.isNotEmpty) 'reference': v['ref'],
          if ('${v['note']}'.isNotEmpty) 'note': v['note'],
        });
        ref.invalidate(bankAccountsProvider);
        ref.invalidate(bankLedgerProvider(current));
        for (final a in accounts) {
          ref.invalidate(bankLedgerProvider(a['id'] as String));
        }
      }),
    );
  }

  // ---- cash count ----
  Future<void> _countCash(String cashAccountId) async {
    await showFormDialog(
      context,
      title: 'Count cash',
      intro: 'Enter how many notes and coins of each kind you have. The total is compared with the cash book.',
      submitLabel: 'Save count',
      fields: [
        for (final d in _denoms) FieldSpec(key: 'd$d', label: '₹$d × ', kind: FieldKind.number, initialText: ''),
        const FieldSpec(key: 'note', label: 'Note (optional)'),
      ],
      onSubmit: (v) => _guard(() async {
        final counts = <String, int>{
          for (final d in _denoms)
            if ((int.tryParse('${v['d$d']}'.split('.').first) ?? 0) > 0) '$d': int.parse('${v['d$d']}'.split('.').first),
        };
        await _api.post('/bank/cash-counts', data: {'denominations': counts, if ('${v['note']}'.isNotEmpty) 'note': v['note']});
        ref.invalidate(cashCountsProvider);
        ref.invalidate(bankLedgerProvider(cashAccountId));
      }),
    );
  }

  // ---- reconciliation ----
  Future<void> _toggleMark(String accountId, String key, bool tick) async {
    await runAction(context, () async {
      await _api.post('/bank/accounts/$accountId/reconcile', data: {if (tick) 'cleared_keys': [key] else 'uncleared_keys': [key]});
    });
    _refresh(accountId);
  }

  Future<void> _bulkMark(String accountId, List<String> keys, bool tick) async {
    await runAction(context, () async {
      await _api.post('/bank/accounts/$accountId/reconcile', data: {if (tick) 'cleared_keys': keys else 'uncleared_keys': keys});
    });
    _refresh(accountId);
  }

  Future<void> _saveStatementBalance(String accountId, double? current) async {
    await showFormDialog(
      context,
      title: 'Statement closing balance',
      fields: [
        FieldSpec(key: 'bal', label: 'Closing balance on the statement', kind: FieldKind.number, required: true, initialText: current?.toStringAsFixed(2) ?? ''),
        FieldSpec(key: 'date', label: 'Statement date', kind: FieldKind.date, initialDate: DateTime.now()),
      ],
      onSubmit: (v) => _guard(() async {
        await _api.post('/bank/accounts/$accountId/reconcile', data: {
          'statement_balance': double.parse('${v['bal']}').toStringAsFixed(2),
          if (v['date'] != null) 'statement_date': isoDate(v['date'] as DateTime),
        });
        _refresh(accountId);
      }),
    );
  }

  Future<void> _uploadStatement(String accountId) async {
    final picked = await FilePicker.platform.pickFiles(type: FileType.custom, allowedExtensions: ['xlsx', 'csv'], withData: true);
    if (picked == null || picked.files.isEmpty || picked.files.first.bytes == null) return;
    final file = picked.files.first;
    if (!mounted) return;
    setState(() => _busy = true);
    await runAction(context, () async {
      final r = await _api.post<Map<String, dynamic>>(
        '/bank/accounts/$accountId/statement',
        data: FormData.fromMap({'file': MultipartFile.fromBytes(file.bytes!, filename: file.name)}),
      );
      setState(() => _statement = Map<String, dynamic>.from(r.data!));
    });
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _applyMatches(String accountId) async {
    final st = _statement;
    if (st == null) return;
    final keys = <String>{for (final l in dlist(st['lines'])) ...(l['matched_keys'] as List).cast<String>()}.toList();
    final bal = st['closing_balance'] == null ? null : dnum(st['closing_balance']);
    await runAction(context, () async {
      await _api.post('/bank/accounts/$accountId/reconcile', data: {
        'cleared_keys': keys,
        if (bal != null) 'statement_balance': bal.toStringAsFixed(2),
      });
    }, success: 'Ticked ${keys.length} matched line(s).');
    setState(() => _statement = null);
    _refresh(accountId);
  }

  Future<void> _recordLine(String accountId, Map<String, dynamic> line) async {
    final amount = dnum(line['credit']) > 0 ? dnum(line['credit']) : dnum(line['debit']);
    final inward = dnum(line['credit']) > 0;
    final customers = await _api.get<Map<String, dynamic>>('/customers', queryParameters: {'page_size': 100}).then((r) => dlist(r.data!['items'])).catchError((_) => <Map<String, dynamic>>[]);
    final cats = await _api.get<List<dynamic>>('/expenses/categories').then((r) => dlist(r.data)).catchError((_) => <Map<String, dynamic>>[]);
    if (!mounted) return;
    await showFormDialog(
      context,
      title: 'Record statement line',
      intro: '${line['description']} · ${Formatters.currency(amount)} ${inward ? 'credited' : 'debited'}',
      fields: [
        FieldSpec(
          key: 'kind',
          label: 'Record as',
          kind: FieldKind.select,
          initialValue: inward ? 'receipt' : 'charge',
          options: inward
              ? const [FieldOption('receipt', 'Customer receipt'), FieldOption('interest', 'Interest received')]
              : const [FieldOption('charge', 'Bank charges'), FieldOption('expense', 'Expense')],
        ),
        FieldSpec(key: 'customer', label: 'Customer', kind: FieldKind.select, options: [for (final c in customers) FieldOption(c['id'] as String, c['name'] as String)], visibleWhen: (v) => v['kind'] == 'receipt'),
        FieldSpec(key: 'cat', label: 'Category', kind: FieldKind.select, options: [for (final c in cats) FieldOption(c['id'] as String, c['name'] as String)], visibleWhen: (v) => v['kind'] == 'expense'),
        FieldSpec(key: 'note', label: 'Note (optional)', initialText: line['description'] as String?),
      ],
      onSubmit: (v) => _guard(() async {
        final kind = v['kind'] as String;
        if (kind == 'receipt' && v['customer'] == null) throw Exception('Choose the customer.');
        if (kind == 'expense' && v['cat'] == null) throw Exception('Choose a category.');
        await _api.post('/bank/accounts/$accountId/record-line', data: {
          'kind': kind,
          'amount': amount.toStringAsFixed(2),
          if (line['line_date'] != null) 'line_date': line['line_date'],
          if ('${line['reference']}'.isNotEmpty) 'reference': line['reference'],
          if ('${v['note']}'.isNotEmpty) 'note': v['note'],
          if (kind == 'receipt') 'customer_id': v['customer'],
          if (kind == 'expense') 'category_id': v['cat'],
        });
        _refresh(accountId);
      }),
    );
  }

  @override
  Widget build(BuildContext context) {
    final accountsAsync = ref.watch(bankAccountsProvider);
    return Padding(
      padding: const EdgeInsets.all(20),
      child: AsyncView<List<Map<String, dynamic>>>(
        value: accountsAsync,
        onRetry: () => ref.invalidate(bankAccountsProvider),
        builder: (accounts) {
          if (accounts.isEmpty) return const EmptyStateView(message: 'No accounts yet.');
          final selected = ref.watch(selectedBankAccountProvider);
          final current = accounts.firstWhere((a) => a['id'] == selected, orElse: () => accounts.firstWhere((a) => a['kind'] == 'bank', orElse: () => accounts.first));
          final id = current['id'] as String;
          final isCash = current['kind'] == 'cash';
          final ledgerAsync = ref.watch(bankLedgerProvider(id));
          return ListView(
            children: [
              Row(
                children: [
                  const Expanded(child: Text('Bank & Ledger', style: AppTextStyles.heading1)),
                  OutlinedButton.icon(icon: const Icon(Icons.add, size: 18), label: const Text('Add bank'), onPressed: _addAccount),
                  const SizedBox(width: 8),
                  ElevatedButton.icon(icon: const Icon(Icons.swap_horiz, size: 18), label: const Text('Contra / entry'), onPressed: () => _addEntry(accounts, id)),
                ],
              ),
              const Text('Cash book, bank books, contra entries and statement reconciliation', style: AppTextStyles.bodySecondary),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final a in accounts)
                    ChoiceChip(
                      label: Text('${a['name']} · ${Formatters.currency(dnum(a['book_balance']))}'),
                      selected: a['id'] == id,
                      onSelected: (_) {
                        ref.read(selectedBankAccountProvider.notifier).state = a['id'] as String;
                        setState(() => _statement = null);
                      },
                    ),
                ],
              ),
              const SizedBox(height: 12),
              if (isCash) _cashCountCard(id),
              if (!isCash)
                SegmentedButton<String>(
                  segments: const [ButtonSegment(value: 'recon', label: Text('Reconcile')), ButtonSegment(value: 'ledger', label: Text('Ledger'))],
                  selected: {_tab},
                  onSelectionChanged: (s) => setState(() => _tab = s.first),
                ),
              const SizedBox(height: 12),
              AsyncView<Map<String, dynamic>>(
                value: ledgerAsync,
                onRetry: () => ref.invalidate(bankLedgerProvider(id)),
                builder: (ledger) => (isCash || _tab == 'ledger') ? _ledgerView(ledger, id) : _reconView(ledger, id),
              ),
              const SizedBox(height: 16),
              Card(
                child: ListTile(
                  title: Text(current['name'] as String),
                  subtitle: Text('Opening ${Formatters.currency(dnum(current['opening_balance']))}'),
                  trailing: TextButton(onPressed: () => _editAccount(current), child: const Text('Edit')),
                ),
              ),
            ],
          );
        },
      ),
    );
  }

  Widget _cashCountCard(String cashId) {
    final counts = ref.watch(cashCountsProvider);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Expanded(child: Text('Cash count', style: AppTextStyles.heading3)),
                FilledButton(onPressed: () => _countCash(cashId), child: const Text('Count cash')),
              ],
            ),
            counts.maybeWhen(
              data: (list) => list.isEmpty
                  ? const Padding(padding: EdgeInsets.only(top: 6), child: Text('Count the notes and coins in the till to check them against the cash book.', style: AppTextStyles.caption))
                  : Column(
                      children: [
                        for (final c in list.take(5))
                          ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text(Formatters.currency(dnum(c['total']))),
                            subtitle: Text('${Formatters.date(DateTime.parse(c['count_date'] as String))} · by ${c['counted_by_name'] ?? ''}'),
                            trailing: StatusBadge(
                              label: dnum(c['difference']).abs() < 0.005 ? 'Matched books' : '${dnum(c['difference']) > 0 ? 'Excess' : 'Short'} ${Formatters.currency(dnum(c['difference']).abs())}',
                              color: dnum(c['difference']).abs() < 0.005 ? AppColors.success : AppColors.error,
                            ),
                          ),
                      ],
                    ),
              orElse: () => const SizedBox.shrink(),
            ),
          ],
        ),
      ),
    );
  }

  Widget _stat(String label, String value, {Color? color}) => Expanded(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: AppTextStyles.caption),
            Text(value, style: AppTextStyles.heading3.copyWith(color: color)),
          ],
        ),
      );

  Widget _ledgerView(Map<String, dynamic> ledger, String accountId) {
    final acct = ledger['account'] as Map<String, dynamic>;
    final lines = dlist(ledger['lines']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Row(
              children: [
                _stat('Opening', Formatters.currency(dnum(acct['opening_balance']))),
                _stat('Money in', Formatters.currency(dnum(ledger['total_in'])), color: AppColors.success),
                _stat('Money out', Formatters.currency(dnum(ledger['total_out'])), color: AppColors.error),
                _stat('Balance', Formatters.currency(dnum(acct['book_balance']))),
              ],
            ),
          ),
        ),
        const SizedBox(height: 8),
        if (lines.isEmpty)
          const EmptyStateView(message: 'No entries yet. Receipts, expenses and contra entries for this account appear here.')
        else
          for (final l in lines)
            ListTile(
              dense: true,
              title: Text(l['label'] as String, overflow: TextOverflow.ellipsis),
              subtitle: Text('${Formatters.date(DateTime.parse(l['entry_date'] as String))} · ${l['sub']}', overflow: TextOverflow.ellipsis),
              trailing: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Text(
                        dnum(l['money_in']) > 0 ? '+${Formatters.currency(dnum(l['money_in']))}' : '−${Formatters.currency(dnum(l['money_out']))}',
                        style: TextStyle(color: dnum(l['money_in']) > 0 ? AppColors.success : AppColors.error, fontWeight: FontWeight.w600),
                      ),
                      Text('bal ${Formatters.currency(dnum(l['balance']))}', style: AppTextStyles.caption),
                    ],
                  ),
                  if (l['entry_id'] != null)
                    IconButton(
                      icon: const Icon(Icons.delete_outline, size: 20, color: AppColors.error),
                      tooltip: 'Remove entry',
                      onPressed: () async {
                        if (!await showConfirmDialog(context, title: 'Remove this entry?', message: 'It will disappear from both accounts it touched.', confirmLabel: 'Remove')) return;
                        if (!mounted) return;
                        await runAction(context, () => _api.delete('/bank/entries/${l['entry_id']}'));
                        ref.invalidate(bankAccountsProvider);
                        for (final a in ref.read(bankAccountsProvider).valueOrNull ?? const []) {
                          ref.invalidate(bankLedgerProvider(a['id'] as String));
                        }
                      },
                    ),
                ],
              ),
            ),
      ],
    );
  }

  Widget _reconView(Map<String, dynamic> ledger, String accountId) {
    final acct = ledger['account'] as Map<String, dynamic>;
    final lines = dlist(ledger['lines']);
    final diff = ledger['difference'] == null ? null : dnum(ledger['difference']);
    final ok = diff != null && diff.abs() < 0.005;
    final shown = lines.where((l) => _show == 'all' || (_show == 'un' ? l['reconciled'] != true : l['reconciled'] == true)).toList();
    final st = _statement;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Expanded(child: Text('Bank statement', style: AppTextStyles.heading3)),
                    if (st != null) TextButton(onPressed: () => setState(() => _statement = null), child: const Text('Remove')),
                  ],
                ),
                if (st == null) ...[
                  const Text('Upload the statement (.xlsx or .csv). Lines are matched to your entries by reference and amount.', style: AppTextStyles.caption),
                  const SizedBox(height: 8),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: ElevatedButton.icon(
                      icon: const Icon(Icons.upload_file, size: 18),
                      label: Text(_busy ? 'Reading…' : 'Upload statement'),
                      onPressed: _busy ? null : () => _uploadStatement(accountId),
                    ),
                  ),
                ] else ...[
                  Text('${(st['lines'] as List).length} statement lines · ${st['matched']} matched with your entries'
                      '${st['closing_balance'] != null ? ' · closing ${Formatters.currency(dnum(st['closing_balance']))}' : ''}'),
                  const SizedBox(height: 8),
                  FilledButton(
                    onPressed: (st['matched'] as int) > 0 || st['closing_balance'] != null ? () => _applyMatches(accountId) : null,
                    child: Text('Tick ${st['matched']} matched line(s)'),
                  ),
                  if ((st['unmatched_lines'] as List).isNotEmpty) ...[
                    const Divider(height: 24),
                    const Text('On the statement, not in your books', style: AppTextStyles.heading3),
                    for (final l in dlist(st['unmatched_lines']))
                      ListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        title: Text('${l['description']}', overflow: TextOverflow.ellipsis),
                        subtitle: Text('${l['line_date'] ?? ''} ${l['reference']}'),
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(dnum(l['credit']) > 0 ? '+${Formatters.currency(dnum(l['credit']))}' : '−${Formatters.currency(dnum(l['debit']))}'),
                            TextButton(onPressed: () => _recordLine(accountId, l), child: const Text('Record')),
                          ],
                        ),
                      ),
                  ],
                  if ((st['book_only'] as List).isNotEmpty) ...[
                    const Divider(height: 24),
                    const Text('In your books, not on the statement', style: AppTextStyles.heading3),
                    const Text('Usually cheques not yet cleared.', style: AppTextStyles.caption),
                    for (final l in dlist(st['book_only']).take(30))
                      ListTile(dense: true, contentPadding: EdgeInsets.zero, title: Text(l['label'] as String), subtitle: Text('${l['sub']}'),
                          trailing: Text(dnum(l['money_in']) > 0 ? '+${Formatters.currency(dnum(l['money_in']))}' : '−${Formatters.currency(dnum(l['money_out']))}')),
                  ],
                ],
              ],
            ),
          ),
        ),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(child: Text('Reconciliation · ${acct['name']}', style: AppTextStyles.heading3)),
                    if (diff != null) StatusBadge(label: ok ? 'Reconciled' : 'Difference ${Formatters.currency(diff.abs())}', color: ok ? AppColors.success : AppColors.warning),
                  ],
                ),
                const SizedBox(height: 8),
                _kv('Balance as per your books', Formatters.currency(dnum(acct['book_balance']))),
                _kv('Less: deposits not on the statement yet', '−${Formatters.currency(dnum(ledger['unreconciled_in']))}'),
                _kv('Add: payments not on the statement yet', '+${Formatters.currency(dnum(ledger['unreconciled_out']))}'),
                const Divider(),
                _kv('Should match the bank statement', Formatters.currency(dnum(ledger['expected_statement_balance'])), bold: true),
                _kv('Statement closing balance', acct['statement_balance'] == null ? 'not entered' : Formatters.currency(dnum(acct['statement_balance']))),
                if (diff != null) _kv('Difference', ok ? 'Nil' : Formatters.currency(diff), bold: true),
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton(onPressed: () => _saveStatementBalance(accountId, acct['statement_balance'] == null ? null : dnum(acct['statement_balance'])), child: const Text('Enter statement balance')),
                ),
              ],
            ),
          ),
        ),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Expanded(child: Text('Tick what is on the statement', style: AppTextStyles.heading3)),
                    TextButton(onPressed: () => _bulkMark(accountId, [for (final l in lines) if (l['reconciled'] != true) l['key'] as String], true), child: const Text('Tick all')),
                    TextButton(onPressed: () => _bulkMark(accountId, [for (final l in lines) if (l['reconciled'] == true) l['key'] as String], false), child: const Text('Clear all')),
                  ],
                ),
                Wrap(
                  spacing: 8,
                  children: [
                    for (final (k, label) in const [('all', 'All'), ('un', 'Not on statement'), ('cl', 'On statement')])
                      ChoiceChip(label: Text(label), selected: _show == k, onSelected: (_) => setState(() => _show = k)),
                  ],
                ),
                if (shown.isEmpty)
                  const Padding(padding: EdgeInsets.all(12), child: Text('Nothing here.', style: AppTextStyles.bodySecondary))
                else
                  for (final l in shown)
                    CheckboxListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      controlAffinity: ListTileControlAffinity.leading,
                      value: l['reconciled'] == true,
                      onChanged: (v) => _toggleMark(accountId, l['key'] as String, v ?? false),
                      title: Text(l['label'] as String, overflow: TextOverflow.ellipsis),
                      subtitle: Text('${Formatters.date(DateTime.parse(l['entry_date'] as String))} · ${l['sub']}', overflow: TextOverflow.ellipsis),
                      secondary: Text(
                        dnum(l['money_in']) > 0 ? '+${Formatters.currency(dnum(l['money_in']))}' : '−${Formatters.currency(dnum(l['money_out']))}',
                        style: TextStyle(color: dnum(l['money_in']) > 0 ? AppColors.success : AppColors.error, fontWeight: FontWeight.w600),
                      ),
                    ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _kv(String k, String v, {bool bold = false}) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 3),
        child: Row(
          children: [
            Expanded(child: Text(k)),
            Text(v, style: TextStyle(fontWeight: bold ? FontWeight.w700 : FontWeight.w500)),
          ],
        ),
      );
}
