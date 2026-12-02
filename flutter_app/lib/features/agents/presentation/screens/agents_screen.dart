import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/permissions/permission.dart';
import '../../../../core/permissions/permission_provider.dart';
import '../../../../core/utils/external_actions.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../../core/widgets/status_badge.dart';
import '../../../documents/presentation/document_actions.dart';

final agentAccountsProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/agents');
  return dlist(r.data);
});

final agentLocationsProvider = FutureProvider.autoDispose<Map<String, Map<String, dynamic>>>((ref) async {
  try {
    final r = await ref.watch(apiClientProvider).get<List<dynamic>>('/agents/locations');
    return {for (final l in dlist(r.data)) l['agent_id'] as String: l};
  } catch (_) {
    return {}; // no agents.track permission: the screen simply omits locations
  }
});

final agentLedgerProvider = FutureProvider.autoDispose.family<Map<String, dynamic>, String>((ref, agentId) async {
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/agents/$agentId/ledger');
  return Map<String, dynamic>.from(r.data!);
});

String agoText(DateTime t) {
  final m = DateTime.now().difference(t).inMinutes;
  if (m < 1) return 'just now';
  if (m < 60) return '$m min ago';
  if (m < 1440) return '${(m / 60).round()} h ago';
  return '${(m / 1440).round()} d ago';
}

/// Delivery agents: shortage account, recoveries, WhatsApp and live location.
class AgentsScreen extends ConsumerWidget {
  const AgentsScreen({super.key});

  Future<void> _recovery(BuildContext context, WidgetRef ref, Map<String, dynamic> a) async {
    await showFormDialog(
      context,
      title: 'Record recovery from ${a['agent_name']}',
      intro: 'Due from this agent: ${Formatters.currency(dnum(a['balance_due']))}',
      fields: [
        const FieldSpec(key: 'amount', label: 'Amount received', kind: FieldKind.number, required: true, allowZero: false),
        FieldSpec(key: 'date', label: 'Date', kind: FieldKind.date, initialDate: DateTime.now()),
        const FieldSpec(key: 'note', label: 'Note (optional)', hint: 'Cash, deducted from pay'),
      ],
      onSubmit: (v) async {
        try {
          await ref.read(apiClientProvider).post('/agents/${a['agent_id']}/recovery', data: {
            'amount': double.parse('${v['amount']}').toStringAsFixed(2),
            if (v['date'] != null) 'entry_date': isoDate(v['date'] as DateTime),
            if ('${v['note']}'.isNotEmpty) 'note': v['note'],
          });
          ref.invalidate(agentAccountsProvider);
          ref.invalidate(agentLedgerProvider(a['agent_id'] as String));
          return null;
        } catch (e) {
          return (e as dynamic).message?.toString() ?? e.toString();
        }
      },
    );
  }

  Future<void> _ledger(BuildContext context, WidgetRef ref, Map<String, dynamic> a) async {
    await showDialog<void>(
      context: context,
      builder: (_) => Consumer(
        builder: (context, ref, _) {
          final async = ref.watch(agentLedgerProvider(a['agent_id'] as String));
          return AlertDialog(
            title: Text('${a['agent_name']} · account'),
            content: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 440, maxHeight: 420),
              child: AsyncView<Map<String, dynamic>>(
                value: async,
                builder: (d) {
                  final entries = dlist(d['entries']);
                  final due = dnum(d['balance_due']);
                  return ListView(
                    shrinkWrap: true,
                    children: [
                      Text(due > 0 ? 'Owes the office ${Formatters.currency(due)}' : (due < 0 ? 'Office owes ${Formatters.currency(-due)}' : 'Nothing due'), style: AppTextStyles.heading3),
                      Text('Shortage ${Formatters.currency(dnum(d['shortage_total']))} · recovered ${Formatters.currency(dnum(d['recovery_total']))}', style: AppTextStyles.caption),
                      const Divider(),
                      if (entries.isEmpty) const Text('No shortage entries. Shortages assigned while settling a picklist are listed here.'),
                      for (final e in entries)
                        ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text(e['kind'] == 'shortage' ? 'Shortage' : 'Recovery'),
                          subtitle: Text('${Formatters.date(DateTime.parse(e['entry_date'] as String))}${e['picklist_no'] != null ? ' · ${e['picklist_no']}' : ''}${e['note'] != null ? ' · ${e['note']}' : ''}'),
                          trailing: Text('${e['kind'] == 'shortage' ? '' : '−'}${Formatters.currency(dnum(e['amount']))}', style: TextStyle(color: e['kind'] == 'shortage' ? AppColors.error : AppColors.success, fontWeight: FontWeight.w600)),
                        ),
                    ],
                  );
                },
              ),
            ),
            actions: [TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Close'))],
          );
        },
      ),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final accounts = ref.watch(agentAccountsProvider);
    final locations = ref.watch(agentLocationsProvider).valueOrNull ?? const {};
    final canSettle = ref.watch(hasPermissionProvider(Permission.picklistsSettle));
    final canTrack = ref.watch(hasPermissionProvider(Permission.agentsTrack));
    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Expanded(child: Text('Delivery agents', style: AppTextStyles.heading1)),
              IconButton(icon: const Icon(Icons.refresh), tooltip: 'Refresh', onPressed: () {
                ref.invalidate(agentAccountsProvider);
                ref.invalidate(agentLocationsProvider);
              }),
            ],
          ),
          const Text('Shortage accounts, recoveries and where your agents are', style: AppTextStyles.bodySecondary),
          const SizedBox(height: 12),
          Expanded(
            child: AsyncView<List<Map<String, dynamic>>>(
              value: accounts,
              onRetry: () => ref.invalidate(agentAccountsProvider),
              builder: (list) {
                if (list.isEmpty) return const EmptyStateView(message: 'No delivery agents yet. Create users with the Delivery Agent role.', icon: Icons.local_shipping_outlined);
                return ListView(
                  children: [
                    for (final a in list)
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(14),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                children: [
                                  Expanded(child: Text(a['agent_name'] as String, style: AppTextStyles.heading3)),
                                  if (canTrack) _locationBadge(locations[a['agent_id']]),
                                ],
                              ),
                              Text('${a['picklists']} picklists · ${a['items_delivered']} of ${a['items_total']} items recorded', style: AppTextStyles.bodySecondary),
                              const SizedBox(height: 6),
                              Text(
                                dnum(a['balance_due']) > 0
                                    ? 'Owes the office ${Formatters.currency(dnum(a['balance_due']))}'
                                    : (dnum(a['balance_due']) < 0 ? 'Office owes ${Formatters.currency(-dnum(a['balance_due']))}' : 'Nothing due'),
                                style: TextStyle(fontWeight: FontWeight.w600, color: dnum(a['balance_due']) > 0 ? AppColors.error : AppColors.success),
                              ),
                              const SizedBox(height: 8),
                              Wrap(
                                spacing: 8,
                                runSpacing: 8,
                                children: [
                                  OutlinedButton(onPressed: () => _ledger(context, ref, a), child: const Text('Account')),
                                  if (canSettle && dnum(a['balance_due']) > 0) FilledButton(onPressed: () => _recovery(context, ref, a), child: const Text('Record recovery')),
                                  OutlinedButton.icon(
                                    icon: const Icon(Icons.chat_outlined, size: 18),
                                    label: const Text('WhatsApp'),
                                    onPressed: () => whatsappUserMessage(context, ref, 'agent', a['agent_id'] as String),
                                  ),
                                  if (canTrack && locations[a['agent_id']]?['lat'] != null)
                                    OutlinedButton.icon(
                                      icon: const Icon(Icons.map_outlined, size: 18),
                                      label: const Text('Map'),
                                      onPressed: () => openMap(context, (locations[a['agent_id']]!['lat'] as num).toDouble(), (locations[a['agent_id']]!['lng'] as num).toDouble()),
                                    ),
                                ],
                              ),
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
      ),
    );
  }

  Widget _locationBadge(Map<String, dynamic>? loc) {
    if (loc == null || loc['lat'] == null) return const StatusBadge(label: 'Not sharing', color: AppColors.statusCancelled);
    final when = DateTime.tryParse('${loc['updated_at']}')?.toLocal();
    return StatusBadge(label: '${loc['is_live'] == true ? 'Live' : 'Last seen'} · ${when == null ? '' : agoText(when)}', color: loc['is_live'] == true ? AppColors.success : AppColors.warning);
  }
}
