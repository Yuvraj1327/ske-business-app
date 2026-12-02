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

final payrollMonthProvider = StateProvider.autoDispose<DateTime>((ref) => DateTime(DateTime.now().year, DateTime.now().month));

final employeesProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/payroll/employees', queryParameters: {'include_inactive': true});
  return dlist(r.data);
});

final salaryRowsProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final month = ref.watch(payrollMonthProvider);
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/payroll/attendance', queryParameters: {'month': isoMonth(month)});
  return dlist(r.data);
});

final advancesProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/payroll/advances');
  return dlist(r.data);
});

final recurringProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/payroll/recurring');
  return dlist(r.data);
});

final dueProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/payroll/due');
  return dlist(r.data);
});

final agentsForPayrollProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/agents');
  return dlist(r.data);
});

const _payModes = [FieldOption('cash', 'Cash'), FieldOption('upi', 'UPI'), FieldOption('bank', 'Bank')];
const _weekdays = [FieldOption('-1', 'No weekly off'), FieldOption('0', 'Sunday'), FieldOption('1', 'Monday'), FieldOption('2', 'Tuesday'), FieldOption('3', 'Wednesday'), FieldOption('4', 'Thursday'), FieldOption('5', 'Friday'), FieldOption('6', 'Saturday')];

Future<String?> _guard(Future<void> Function() fn) async {
  try {
    await fn();
    return null;
  } catch (e) {
    return (e as dynamic).message?.toString() ?? e.toString();
  }
}

/// Staff, attendance-based salary, advances and monthly fixed expenses.
class PayrollScreen extends ConsumerStatefulWidget {
  const PayrollScreen({super.key});

  @override
  ConsumerState<PayrollScreen> createState() => _PayrollScreenState();
}

class _PayrollScreenState extends ConsumerState<PayrollScreen> {
  String _tab = 'attendance';

  ApiClient get _api => ref.read(apiClientProvider);

  void _refreshAll() {
    ref.invalidate(employeesProvider);
    ref.invalidate(salaryRowsProvider);
    ref.invalidate(advancesProvider);
    ref.invalidate(recurringProvider);
    ref.invalidate(dueProvider);
  }

  // -------------------------------------------------------------- staff
  Future<void> _staffForm([Map<String, dynamic>? e]) async {
    final agents = ref.read(agentsForPayrollProvider).valueOrNull ?? const [];
    await showFormDialog(
      context,
      title: e == null ? 'Add staff' : 'Edit staff',
      fields: [
        FieldSpec(key: 'name', label: 'Name', required: true, initialText: e?['name'] as String?),
        FieldSpec(key: 'job', label: 'Role / job (optional)', initialText: e?['job_title'] as String?),
        FieldSpec(key: 'phone', label: 'Phone (optional)', initialText: e?['phone'] as String?),
        FieldSpec(key: 'salary', label: 'Monthly salary', kind: FieldKind.number, required: true, initialText: e == null ? '' : dnum(e['monthly_salary']).toStringAsFixed(2)),
        FieldSpec(key: 'mode', label: 'Paid by', kind: FieldKind.select, initialValue: (e?['pay_mode'] as String?) ?? 'cash', options: _payModes),
        FieldSpec(key: 'att', label: 'Salary by attendance', kind: FieldKind.toggle, initialBool: e?['by_attendance'] == true, helper: 'Off: the fixed salary is added to Expenses automatically every month.'),
        FieldSpec(key: 'off', label: 'Weekly off', kind: FieldKind.select, initialValue: '${e?['weekly_off'] ?? 0}', options: _weekdays, visibleWhen: (v) => v['att'] == true),
        if (agents.isNotEmpty)
          FieldSpec(
            key: 'agent',
            label: 'Commission on delivery agent',
            kind: FieldKind.select,
            initialValue: e?['agent_user_id'] as String?,
            options: [for (final a in agents) FieldOption(a['agent_id'] as String, a['agent_name'] as String)],
            visibleWhen: (v) => v['att'] == true,
            helper: 'Optional: earn a % of what this agent delivers.',
          ),
        FieldSpec(key: 'comm', label: 'Commission %', kind: FieldKind.number, initialText: e == null ? '0' : '${e['commission_pct']}', visibleWhen: (v) => v['att'] == true),
        if (e != null) FieldSpec(key: 'active', label: 'Active', kind: FieldKind.toggle, initialBool: e['is_active'] == true),
      ],
      onSubmit: (v) => _guard(() async {
        final body = {
          'name': v['name'],
          if ('${v['job']}'.isNotEmpty) 'job_title': v['job'],
          if ('${v['phone']}'.isNotEmpty) 'phone': v['phone'],
          'monthly_salary': double.parse('${v['salary']}').toStringAsFixed(2),
          'pay_mode': v['mode'] ?? 'cash',
          'by_attendance': v['att'] == true,
          'weekly_off': int.tryParse('${v['off']}') ?? 0,
          'commission_pct': (double.tryParse('${v['comm']}') ?? 0).toStringAsFixed(2),
          if (v['att'] == true && v['agent'] != null) 'agent_user_id': v['agent'],
          'is_active': e == null ? true : v['active'] == true,
        };
        e == null ? await _api.post('/payroll/employees', data: body) : await _api.put('/payroll/employees/${e['id']}', data: body);
        _refreshAll();
      }),
    );
  }

  // --------------------------------------------------------- attendance
  Future<void> _mark(Map<String, dynamic> row, int day) async {
    final cur = (row['days'] as Map)[day.toString().padLeft(2, '0')] as String? ?? '';
    final choice = await showModalBottomSheet<String>(
      context: context,
      builder: (_) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (final (v, label) in const [('P', 'Present'), ('H', 'Half day'), ('A', 'Absent'), ('L', 'Paid leave'), ('', 'Clear')])
              ListTile(title: Text(label), selected: cur == v, onTap: () => Navigator.of(context).pop(v)),
          ],
        ),
      ),
    );
    if (choice == null || !mounted) return;
    await runAction(context, () async {
      await _api.put('/payroll/attendance', data: {'employee_id': row['employee_id'], 'month': row['month'], 'day': day, 'status': choice});
    });
    ref.invalidate(salaryRowsProvider);
  }

  Future<void> _markAllToday() async {
    await runAction(context, () async {
      await _api.post('/payroll/attendance/bulk', data: {'day': isoDate(DateTime.now()), 'status': 'P', 'only_unmarked': true});
    }, success: 'Everyone not yet marked today is now present.');
    ref.invalidate(salaryRowsProvider);
  }

  Future<void> _paySalary(Map<String, dynamic> row) async {
    final ok = await showConfirmDialog(
      context,
      title: 'Pay ${row['name']}?',
      message: 'Net pay ${Formatters.currency(dnum(row['net']))} for ${row['month']} '
          '(basic ${Formatters.currency(dnum(row['basic']))}'
          '${dnum(row['commission']) > 0 ? ' + commission ${Formatters.currency(dnum(row['commission']))}' : ''}'
          '${dnum(row['advance_deduction']) > 0 ? ' − advance ${Formatters.currency(dnum(row['advance_deduction']))}' : ''}). '
          'It is added to Expenses as Salaries.',
      confirmLabel: 'Pay salary',
      isDestructive: false,
    );
    if (!ok || !mounted) return;
    await runAction(context, () async {
      await _api.post('/payroll/payruns', data: {'employee_id': row['employee_id'], 'month': row['month']});
    }, success: 'Salary paid.');
    _refreshAll();
  }

  Future<void> _undoPay(Map<String, dynamic> row) async {
    if (!await showConfirmDialog(context, title: 'Undo this salary payment?', message: 'The expense and any advance recovery are reversed.', confirmLabel: 'Undo')) return;
    if (!mounted) return;
    await runAction(context, () => _api.delete('/payroll/payruns/${row['payrun_id']}'), success: 'Pay run undone.');
    _refreshAll();
  }

  // ----------------------------------------------------------- advances
  Future<void> _advanceForm() async {
    final emps = (ref.read(employeesProvider).valueOrNull ?? const []).where((e) => e['is_active'] == true).toList();
    if (emps.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Add staff first.')));
      return;
    }
    await showFormDialog(
      context,
      title: 'Give advance',
      fields: [
        FieldSpec(key: 'emp', label: 'Staff', kind: FieldKind.select, required: true, options: [for (final e in emps) FieldOption(e['id'] as String, e['name'] as String)]),
        const FieldSpec(key: 'amount', label: 'Advance amount', kind: FieldKind.number, required: true, allowZero: false),
        const FieldSpec(key: 'per', label: 'Recover per month (0 = all at once)', kind: FieldKind.number, initialText: '0'),
        FieldSpec(key: 'date', label: 'Date', kind: FieldKind.date, initialDate: DateTime.now(), required: true),
        const FieldSpec(key: 'mode', label: 'Paid by', kind: FieldKind.select, initialValue: 'cash', options: _payModes),
        const FieldSpec(key: 'note', label: 'Note (optional)'),
      ],
      onSubmit: (v) => _guard(() async {
        await _api.post('/payroll/advances', data: {
          'employee_id': v['emp'],
          'amount': double.parse('${v['amount']}').toStringAsFixed(2),
          'per_month': (double.tryParse('${v['per']}') ?? 0).toStringAsFixed(2),
          'advance_date': isoDate(v['date'] as DateTime),
          'pay_mode': v['mode'] ?? 'cash',
          if ('${v['note']}'.isNotEmpty) 'note': v['note'],
        });
        _refreshAll();
      }),
    );
  }

  // ---------------------------------------------------------- recurring
  Future<void> _recurringForm([Map<String, dynamic>? r]) async {
    final cats = await _api.get<List<dynamic>>('/expenses/categories').then((x) => dlist(x.data)).catchError((_) => <Map<String, dynamic>>[]);
    if (!mounted) return;
    await showFormDialog(
      context,
      title: r == null ? 'Add monthly expense' : 'Edit monthly expense',
      fields: [
        FieldSpec(key: 'cat', label: 'Category', kind: FieldKind.select, required: true, initialValue: r?['category_id'] as String?, options: [for (final c in cats) FieldOption(c['id'] as String, c['name'] as String)]),
        FieldSpec(key: 'amount', label: 'Amount every month', kind: FieldKind.number, required: true, allowZero: false, initialText: r == null ? '' : dnum(r['amount']).toStringAsFixed(2)),
        FieldSpec(key: 'day', label: 'Day of month (1-28)', kind: FieldKind.number, initialText: '${r?['day_of_month'] ?? 1}'),
        FieldSpec(key: 'mode', label: 'Paid by', kind: FieldKind.select, initialValue: (r?['pay_mode'] as String?) ?? 'cash', options: _payModes),
        FieldSpec(key: 'note', label: 'Note (optional)', initialText: r?['note'] as String?, hint: 'e.g. Shop rent'),
      ],
      onSubmit: (v) => _guard(() async {
        final body = {
          'category_id': v['cat'],
          'amount': double.parse('${v['amount']}').toStringAsFixed(2),
          'day_of_month': (int.tryParse('${v['day']}'.split('.').first) ?? 1).clamp(1, 28),
          'pay_mode': v['mode'] ?? 'cash',
          if ('${v['note']}'.isNotEmpty) 'note': v['note'],
        };
        r == null ? await _api.post('/payroll/recurring', data: body) : await _api.put('/payroll/recurring/${r['id']}', data: body);
        _refreshAll();
      }),
    );
  }

  Future<void> _postDue() async {
    await runAction(context, () async {
      final res = await _api.post<Map<String, dynamic>>('/payroll/due/post');
      final n = inum(res.data!['posted']);
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(n == 0 ? 'Nothing was due.' : 'Posted $n entr${n == 1 ? 'y' : 'ies'} to Expenses.')));
    });
    _refreshAll();
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('Staff & Salary', style: AppTextStyles.heading1),
          const Text('Attendance-based pay, advances and monthly fixed costs. Everything lands in Expenses.', style: AppTextStyles.bodySecondary),
          const SizedBox(height: 12),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'attendance', label: Text('Attendance & pay')),
                ButtonSegment(value: 'staff', label: Text('Staff')),
                ButtonSegment(value: 'advances', label: Text('Advances')),
                ButtonSegment(value: 'monthly', label: Text('Monthly expenses')),
              ],
              selected: {_tab},
              onSelectionChanged: (s) => setState(() => _tab = s.first),
            ),
          ),
          const SizedBox(height: 12),
          Expanded(child: switch (_tab) { 'staff' => _staffTab(), 'advances' => _advancesTab(), 'monthly' => _monthlyTab(), _ => _attendanceTab() }),
        ],
      ),
    );
  }

  Widget _attendanceTab() {
    final month = ref.watch(payrollMonthProvider);
    final async = ref.watch(salaryRowsProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            IconButton(icon: const Icon(Icons.chevron_left), onPressed: () => ref.read(payrollMonthProvider.notifier).state = DateTime(month.year, month.month - 1)),
            Text(Formatters.date(month).substring(3), style: AppTextStyles.heading3),
            IconButton(icon: const Icon(Icons.chevron_right), onPressed: () => ref.read(payrollMonthProvider.notifier).state = DateTime(month.year, month.month + 1)),
            const Spacer(),
            OutlinedButton(onPressed: _markAllToday, child: const Text('Mark all present today')),
          ],
        ),
        Expanded(
          child: AsyncView<List<Map<String, dynamic>>>(
            value: async,
            onRetry: () => ref.invalidate(salaryRowsProvider),
            builder: (rows) {
              if (rows.isEmpty) {
                return const EmptyStateView(message: 'No staff paid by attendance yet. Add staff and switch on "Salary by attendance".', icon: Icons.groups_outlined);
              }
              return ListView(
                children: [
                  for (final row in rows)
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                Expanded(child: Text('${row['name']}${row['job_title'] != null ? ' · ${row['job_title']}' : ''}', style: AppTextStyles.heading3)),
                                if (row['paid'] == true) const StatusBadge(label: 'Paid', color: AppColors.success),
                              ],
                            ),
                            const SizedBox(height: 6),
                            Text(
                              'Present ${row['present']} · Half ${row['half']} · Absent ${row['absent']} · Leave ${row['leave']} · Weekly off ${row['weekly_off']}'
                              '${inum(row['unmarked']) > 0 ? ' · Unmarked ${row['unmarked']}' : ''}',
                              style: AppTextStyles.caption,
                            ),
                            const SizedBox(height: 8),
                            Wrap(
                              spacing: 4,
                              runSpacing: 4,
                              children: [
                                for (var d = 1; d <= inum(row['days_in_month']); d++)
                                  _DayChip(
                                    day: d,
                                    status: ((row['days'] as Map)[d.toString().padLeft(2, '0')] as String?) ?? '',
                                    onTap: row['paid'] == true ? null : () => _mark(row, d),
                                  ),
                              ],
                            ),
                            const Divider(height: 20),
                            _line('Basic (${row['paid_days']} paid days of ${row['days_in_month']})', Formatters.currency(dnum(row['basic']))),
                            if (dnum(row['commission']) > 0) _line('Commission on ${Formatters.currency(dnum(row['commission_base']))}', Formatters.currency(dnum(row['commission']))),
                            if (dnum(row['advance_deduction']) > 0) _line('Advance recovery', '−${Formatters.currency(dnum(row['advance_deduction']))}'),
                            _line('Net pay', Formatters.currency(dnum(row['net'])), bold: true),
                            const SizedBox(height: 6),
                            if (row['paid'] == true)
                              OutlinedButton(onPressed: () => _undoPay(row), child: const Text('Undo payment'))
                            else
                              FilledButton(onPressed: () => _paySalary(row), child: const Text('Pay salary')),
                          ],
                        ),
                      ),
                    ),
                ],
              );
            },
          ),
        ),
      ],
    );
  }

  Widget _line(String k, String v, {bool bold = false}) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 2),
        child: Row(children: [Expanded(child: Text(k)), Text(v, style: TextStyle(fontWeight: bold ? FontWeight.w700 : FontWeight.w500))]),
      );

  Widget _staffTab() {
    final async = ref.watch(employeesProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Align(alignment: Alignment.centerRight, child: ElevatedButton.icon(icon: const Icon(Icons.add, size: 18), label: const Text('Add staff'), onPressed: () => _staffForm())),
        Expanded(
          child: AsyncView<List<Map<String, dynamic>>>(
            value: async,
            onRetry: () => ref.invalidate(employeesProvider),
            builder: (list) => list.isEmpty
                ? const EmptyStateView(message: 'No staff yet.', icon: Icons.groups_outlined)
                : ListView(
                    children: [
                      for (final e in list)
                        ListTile(
                          title: Text('${e['name']}${e['is_active'] == true ? '' : ' (inactive)'}'),
                          subtitle: Text('${e['job_title'] ?? 'Staff'} · ${Formatters.currency(dnum(e['monthly_salary']))}/month · ${e['by_attendance'] == true ? 'by attendance' : 'fixed salary'}'
                              '${dnum(e['advance_balance']) > 0 ? ' · advance due ${Formatters.currency(dnum(e['advance_balance']))}' : ''}'),
                          trailing: IconButton(
                            icon: const Icon(Icons.delete_outline, color: AppColors.error),
                            onPressed: () async {
                              if (!await showConfirmDialog(context, title: 'Delete ${e['name']}?', message: 'Staff with salary history must be marked inactive instead.', confirmLabel: 'Delete')) return;
                              if (!mounted) return;
                              await runAction(context, () => _api.delete('/payroll/employees/${e['id']}'));
                              _refreshAll();
                            },
                          ),
                          onTap: () => _staffForm(e),
                        ),
                    ],
                  ),
          ),
        ),
      ],
    );
  }

  Widget _advancesTab() {
    final async = ref.watch(advancesProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Align(alignment: Alignment.centerRight, child: ElevatedButton.icon(icon: const Icon(Icons.add, size: 18), label: const Text('Give advance'), onPressed: _advanceForm)),
        Expanded(
          child: AsyncView<List<Map<String, dynamic>>>(
            value: async,
            onRetry: () => ref.invalidate(advancesProvider),
            builder: (list) => list.isEmpty
                ? const EmptyStateView(message: 'No advances given.', icon: Icons.account_balance_wallet_outlined)
                : ListView(
                    children: [
                      for (final a in list)
                        ListTile(
                          title: Text('${a['employee_name']} · ${Formatters.currency(dnum(a['amount']))}'),
                          subtitle: Text('${Formatters.date(DateTime.parse(a['advance_date'] as String))} · recovers ${dnum(a['per_month']) > 0 ? '${Formatters.currency(dnum(a['per_month']))}/month' : 'in one go'}'
                              ' · left ${Formatters.currency(dnum(a['left']))}${a['note'] != null ? ' · ${a['note']}' : ''}'),
                          trailing: IconButton(
                            icon: const Icon(Icons.delete_outline, color: AppColors.error),
                            onPressed: () async {
                              if (!await showConfirmDialog(context, title: 'Remove this advance?', message: 'Only advances nothing has been recovered from can be removed.', confirmLabel: 'Remove')) return;
                              if (!mounted) return;
                              await runAction(context, () => _api.delete('/payroll/advances/${a['id']}'));
                              _refreshAll();
                            },
                          ),
                        ),
                    ],
                  ),
          ),
        ),
      ],
    );
  }

  Widget _monthlyTab() {
    final due = ref.watch(dueProvider);
    final rec = ref.watch(recurringProvider);
    return ListView(
      children: [
        due.maybeWhen(
          data: (list) => list.isEmpty
              ? const SizedBox.shrink()
              : Card(
                  color: AppColors.warning.withOpacity(0.10),
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('${list.length} monthly entr${list.length == 1 ? 'y is' : 'ies are'} due', style: AppTextStyles.heading3),
                        for (final d in list.take(8)) Text('• ${d['title']} — ${Formatters.currency(dnum(d['amount']))}${d['after_advance'] != null ? ' (${Formatters.currency(dnum(d['after_advance']))} after advance)' : ''}', style: AppTextStyles.caption),
                        const SizedBox(height: 8),
                        FilledButton(onPressed: _postDue, child: const Text('Post to Expenses')),
                      ],
                    ),
                  ),
                ),
          orElse: () => const SizedBox.shrink(),
        ),
        Row(
          children: [
            const Expanded(child: Text('Other monthly expenses', style: AppTextStyles.heading3)),
            ElevatedButton.icon(icon: const Icon(Icons.add, size: 18), label: const Text('Add'), onPressed: () => _recurringForm()),
          ],
        ),
        AsyncView<List<Map<String, dynamic>>>(
          value: rec,
          onRetry: () => ref.invalidate(recurringProvider),
          builder: (list) => list.isEmpty
              ? const EmptyStateView(message: 'Rent, electricity or any fixed cost you pay every month can be added here.', icon: Icons.event_repeat_outlined)
              : Column(
                  children: [
                    for (final r in list)
                      ListTile(
                        title: Text('${r['note'] ?? r['category_name']} · ${Formatters.currency(dnum(r['amount']))}'),
                        subtitle: Text('${r['category_name']} · day ${r['day_of_month']} each month · ${r['pay_mode']}${r['is_active'] == true ? '' : ' · paused'}'),
                        trailing: IconButton(
                          icon: const Icon(Icons.delete_outline, color: AppColors.error),
                          onPressed: () async {
                            if (!await showConfirmDialog(context, title: 'Remove this monthly expense?', message: 'Entries already posted stay in Expenses.', confirmLabel: 'Remove')) return;
                            if (!mounted) return;
                            await runAction(context, () => _api.delete('/payroll/recurring/${r['id']}'));
                            _refreshAll();
                          },
                        ),
                        onTap: () => _recurringForm(r),
                      ),
                  ],
                ),
        ),
      ],
    );
  }
}

class _DayChip extends StatelessWidget {
  const _DayChip({required this.day, required this.status, this.onTap});
  final int day;
  final String status;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final color = switch (status) { 'P' => AppColors.success, 'H' => AppColors.warning, 'A' => AppColors.error, 'L' => AppColors.primary, _ => Colors.grey };
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        width: 38,
        padding: const EdgeInsets.symmetric(vertical: 4),
        decoration: BoxDecoration(color: color.withOpacity(status.isEmpty ? 0.08 : 0.18), borderRadius: BorderRadius.circular(8)),
        child: Column(children: [Text('$day', style: const TextStyle(fontSize: 11)), Text(status.isEmpty ? '·' : status, style: TextStyle(fontWeight: FontWeight.w700, color: color))]),
      ),
    );
  }
}
