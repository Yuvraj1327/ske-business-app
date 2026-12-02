import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/utils/external_actions.dart';
import '../../../../core/utils/file_download/export_result.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../documents/presentation/document_actions.dart';
import '../providers/report_providers.dart';

class OutletFilter {
  const OutletFilter({this.search = '', this.sort = 'sales', this.route, this.category, this.salesmanId});
  final String search;
  final String sort;
  final String? route;
  final String? category;
  final String? salesmanId;

  OutletFilter copyWith({String? search, String? sort, String? route, String? category, String? salesmanId, bool clearRoute = false, bool clearCategory = false, bool clearSalesman = false}) => OutletFilter(
        search: search ?? this.search,
        sort: sort ?? this.sort,
        route: clearRoute ? null : (route ?? this.route),
        category: clearCategory ? null : (category ?? this.category),
        salesmanId: clearSalesman ? null : (salesmanId ?? this.salesmanId),
      );

  Map<String, dynamic> toQuery(String range) => {
        'range': range,
        'sort': sort,
        if (search.isNotEmpty) 'search': search,
        if (route != null) 'route': route,
        if (category != null) 'category': category,
        if (salesmanId != null) 'salesman_id': salesmanId,
      };
}

final outletFilterProvider = StateProvider.autoDispose<OutletFilter>((ref) => const OutletFilter());

final outletSalesProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final range = ref.watch(reportRangeProvider);
  final filter = ref.watch(outletFilterProvider);
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/reports/outlet-sales', queryParameters: filter.toQuery(range));
  return Map<String, dynamic>.from(r.data!);
});

final creditBySalesmanProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/reports/credit-by-salesman');
  return Map<String, dynamic>.from(r.data!);
});

/// Outlet sales: sales, collection and outstanding for each outlet.
class OutletSalesView extends ConsumerWidget {
  const OutletSalesView({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(outletSalesProvider);
    final filter = ref.watch(outletFilterProvider);
    final range = ref.watch(reportRangeProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: TextField(
                decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search outlet, code or route'),
                onSubmitted: (v) => ref.read(outletFilterProvider.notifier).state = filter.copyWith(search: v.trim()),
              ),
            ),
            const SizedBox(width: 8),
            OutlinedButton.icon(
              icon: const Icon(Icons.download_outlined, size: 18),
              label: const Text('Download'),
              onPressed: () => downloadFromApi(context, ref.read(apiClientProvider), '/reports/outlet-sales/export',
                  fileName: 'outlet-sales.xlsx', mimeType: xlsxMimeType, query: filter.toQuery(range)),
            ),
          ],
        ),
        const SizedBox(height: 8),
        async.maybeWhen(
          data: (d) => Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if ((d['routes'] as List).isNotEmpty)
                _drop(context, 'Route / area', filter.route, (d['routes'] as List).cast<String>(), (v) => ref.read(outletFilterProvider.notifier).state = v == null ? filter.copyWith(clearRoute: true) : filter.copyWith(route: v)),
              if ((d['categories'] as List).isNotEmpty)
                _drop(context, 'Outlet type', filter.category, (d['categories'] as List).cast<String>(), (v) => ref.read(outletFilterProvider.notifier).state = v == null ? filter.copyWith(clearCategory: true) : filter.copyWith(category: v)),
              for (final (k, label) in const [('sales', 'Highest sales'), ('low', 'Lowest sales'), ('out', 'Most outstanding'), ('name', 'Name')])
                ChoiceChip(label: Text(label), selected: filter.sort == k, onSelected: (_) => ref.read(outletFilterProvider.notifier).state = filter.copyWith(sort: k)),
            ],
          ),
          orElse: () => const SizedBox.shrink(),
        ),
        const SizedBox(height: 8),
        Expanded(
          child: AsyncView<Map<String, dynamic>>(
            value: async,
            onRetry: () => ref.invalidate(outletSalesProvider),
            builder: (d) {
              final rows = dlist(d['rows']);
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(12),
                      child: Row(
                        children: [
                          for (final (label, key) in const [('Net sales', 'total_net'), ('Collected', 'total_collected'), ('Outstanding', 'total_outstanding')])
                            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [Text(label, style: AppTextStyles.caption), Text(Formatters.currency(dnum(d[key])), style: AppTextStyles.heading3)])),
                          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [const Text('Outlets', style: AppTextStyles.caption), Text('${d['active_outlets']} of ${d['outlets']} billed', style: AppTextStyles.heading3)])),
                        ],
                      ),
                    ),
                  ),
                  Expanded(
                    child: rows.isEmpty
                        ? const EmptyStateView(message: 'No outlets match.')
                        : ListView.separated(
                            itemCount: rows.length,
                            separatorBuilder: (_, __) => const Divider(height: 1),
                            itemBuilder: (context, i) {
                              final r = rows[i];
                              return ListTile(
                                title: Text('${filter.sort == 'sales' && inum(r['bills']) > 0 ? '${i + 1}. ' : ''}${r['name']}'),
                                subtitle: Text(
                                  '${r['code'] ?? ''}${r['route'] != null ? ' · ${r['route']}' : ''}${r['salesman_name'] != null ? ' · ${r['salesman_name']}' : ''}\n'
                                  '${r['bills']} bills · collected ${Formatters.currency(dnum(r['collected']))}'
                                  '${dnum(r['deductions']) > 0 ? ' · returns/discounts ${Formatters.currency(dnum(r['deductions']))}' : ''}'
                                  '${r['last_bill'] != null ? ' · last bill ${Formatters.date(DateTime.parse(r['last_bill'] as String))}' : ''}',
                                ),
                                isThreeLine: true,
                                trailing: Column(
                                  mainAxisAlignment: MainAxisAlignment.center,
                                  crossAxisAlignment: CrossAxisAlignment.end,
                                  children: [
                                    Text(Formatters.currency(dnum(r['net'])), style: AppTextStyles.body.copyWith(fontWeight: FontWeight.w600)),
                                    Text('${r['share_pct']}% share', style: AppTextStyles.caption),
                                    if (dnum(r['outstanding']) > 0) Text('owes ${Formatters.currency(dnum(r['outstanding']))}', style: AppTextStyles.caption.copyWith(color: AppColors.warning)),
                                  ],
                                ),
                                onTap: () => context.push('/customers/${r['customer_id']}'),
                              );
                            },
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

  Widget _drop(BuildContext context, String hint, String? value, List<String> options, void Function(String?) onChanged) {
    return SizedBox(
      width: 190,
      child: DropdownButtonFormField<String?>(
        value: value,
        isExpanded: true,
        decoration: InputDecoration(labelText: hint, isDense: true),
        items: [DropdownMenuItem<String?>(value: null, child: Text('All')), for (final o in options) DropdownMenuItem<String?>(value: o, child: Text(o, overflow: TextOverflow.ellipsis))],
        onChanged: onChanged,
      ),
    );
  }
}

/// Credit given, received and still open for each salesman.
class CreditBySalesmanView extends ConsumerWidget {
  const CreditBySalesmanView({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(creditBySalesmanProvider);
    return AsyncView<Map<String, dynamic>>(
      value: async,
      onRetry: () => ref.invalidate(creditBySalesmanProvider),
      builder: (d) {
        final rows = dlist(d['rows']);
        if (rows.isEmpty) return const EmptyStateView(message: 'No salesmen yet.');
        return ListView(
          children: [
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Row(
                  children: [
                    for (final (label, key) in const [('Credit given', 'total_given'), ('Received', 'total_received'), ('Still open', 'total_open')])
                      Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [Text(label, style: AppTextStyles.caption), Text(Formatters.currency(dnum(d[key])), style: AppTextStyles.heading3)])),
                  ],
                ),
              ),
            ),
            for (final r in rows)
              ListTile(
                title: Text(r['salesman_name'] as String),
                subtitle: Text('${r['credit_entries']} credit entries · given ${Formatters.currency(dnum(r['given']))} · received ${Formatters.currency(dnum(r['received']))}\n'
                    '${r['customers']} customers · their total outstanding ${Formatters.currency(dnum(r['customer_outstanding']))}'),
                isThreeLine: true,
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(Formatters.currency(dnum(r['open'])), style: TextStyle(fontWeight: FontWeight.w700, color: dnum(r['open']) > 0 ? AppColors.warning : AppColors.success)),
                    if (r['salesman_id'] != null)
                      IconButton(icon: const Icon(Icons.chat_outlined), tooltip: 'Send on WhatsApp', onPressed: () => whatsappUserMessage(context, ref, 'salesman', r['salesman_id'] as String)),
                  ],
                ),
              ),
            const Padding(padding: EdgeInsets.all(8), child: Text('A customer\'s payments are applied to their oldest bills first.', style: AppTextStyles.caption)),
          ],
        );
      },
    );
  }
}
