import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/utils/formatters.dart';
import '../../domain/dashboard_summary.dart';

/// Approval banner, cash position, 7-day sales-vs-collected chart and the
/// customers with the highest outstanding — all from GET /dashboard/summary.
class DashboardExtras extends StatelessWidget {
  const DashboardExtras({super.key, required this.summary});

  final DashboardSummary summary;

  @override
  Widget build(BuildContext context) {
    final maxValue = summary.last7Days.fold<double>(1, (m, d) => [m, d.sales, d.collected].reduce((a, b) => a > b ? a : b));
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (summary.pendingApprovals > 0) ...[
          const SizedBox(height: 12),
          Card(
            color: AppColors.warning.withOpacity(0.12),
            child: ListTile(
              leading: const Icon(Icons.pending_actions_outlined, color: AppColors.warning),
              title: Text('${summary.pendingApprovals} salesman collection${summary.pendingApprovals == 1 ? '' : 's'} waiting for approval'),
              subtitle: const Text('Tap to review and approve.'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => context.go('/payments'),
            ),
          ),
        ],
        if (!summary.scoped) ...[
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      const Expanded(child: Text('Cash position', style: AppTextStyles.heading3)),
                      Text('cash only, this period', style: AppTextStyles.caption),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      _stat('Cash in', summary.cashIn, AppColors.success),
                      _stat('Cash out', summary.cashOut, AppColors.error),
                      _stat('Net', summary.cashIn - summary.cashOut, (summary.cashIn - summary.cashOut) >= 0 ? AppColors.success : AppColors.error),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ],
        if (!summary.scoped && (summary.returnsTotal > 0 || summary.discountTotal > 0 || summary.shortageTotal > 0)) ...[
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(children: const [Expanded(child: Text('Deductions', style: AppTextStyles.heading3)), Text('returns, discounts and agent shortage', style: AppTextStyles.caption)]),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      _stat('Sales returns', summary.returnsTotal, AppColors.warning),
                      _stat('Discounts', summary.discountTotal, AppColors.warning),
                      _stat('Agent shortage', summary.shortageTotal, summary.shortageTotal > 0 ? AppColors.error : AppColors.success),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ],
        if (!summary.scoped && summary.deliveriesTotal > 0) ...[
          const SizedBox(height: 12),
          Card(
            child: ListTile(
              onTap: () => context.go('/picklists'),
              title: const Text('Deliveries', style: AppTextStyles.heading3),
              subtitle: Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('${summary.deliveriesDone} of ${summary.deliveriesTotal} items recorded · ${summary.picklistsCount} picklist${summary.picklistsCount == 1 ? '' : 's'}'),
                    const SizedBox(height: 6),
                    LinearProgressIndicator(value: summary.deliveriesTotal == 0 ? 0 : summary.deliveriesDone / summary.deliveriesTotal, minHeight: 6, borderRadius: BorderRadius.circular(4)),
                  ],
                ),
              ),
              trailing: const Icon(Icons.chevron_right),
            ),
          ),
        ],
        if (summary.last7Days.isNotEmpty) ...[
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      const Expanded(child: Text('Last 7 days', style: AppTextStyles.heading3)),
                      const Icon(Icons.circle, size: 10, color: AppColors.primary),
                      const Text(' Sales  ', style: AppTextStyles.caption),
                      const Icon(Icons.circle, size: 10, color: AppColors.success),
                      const Text(' Collected', style: AppTextStyles.caption),
                    ],
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    height: 120,
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        for (final d in summary.last7Days)
                          Expanded(
                            child: Tooltip(
                              message: '${Formatters.date(d.day)}\nSales ${Formatters.currency(d.sales)}\nCollected ${Formatters.currency(d.collected)}',
                              child: Column(
                                mainAxisAlignment: MainAxisAlignment.end,
                                children: [
                                  Expanded(
                                    child: Row(
                                      crossAxisAlignment: CrossAxisAlignment.end,
                                      mainAxisAlignment: MainAxisAlignment.center,
                                      children: [
                                        _bar(d.sales / maxValue, AppColors.primary),
                                        const SizedBox(width: 3),
                                        _bar(d.collected / maxValue, AppColors.success),
                                      ],
                                    ),
                                  ),
                                  const SizedBox(height: 4),
                                  Text(const ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][d.day.weekday - 1], style: AppTextStyles.caption),
                                ],
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text('Tallest bar: ${Formatters.currency(maxValue == 1 ? 0 : maxValue)}', style: AppTextStyles.caption),
                ],
              ),
            ),
          ),
        ],
        if (summary.topOutstanding.isNotEmpty) ...[
          const SizedBox(height: 12),
          Card(
            clipBehavior: Clip.antiAlias,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Padding(padding: EdgeInsets.fromLTRB(14, 14, 14, 4), child: Text('Highest outstanding', style: AppTextStyles.heading3)),
                for (final c in summary.topOutstanding)
                  ListTile(
                    dense: true,
                    title: Text(c.name, overflow: TextOverflow.ellipsis),
                    subtitle: c.code == null ? null : Text(c.code!),
                    trailing: Text(Formatters.currency(c.outstanding), style: AppTextStyles.body.copyWith(color: AppColors.warning, fontWeight: FontWeight.w600)),
                    onTap: () => context.push('/customers/${c.customerId}'),
                  ),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _bar(double fraction, Color color) => Container(
        width: 10,
        height: 100 * fraction.clamp(0.02, 1.0),
        decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(3)),
      );

  Widget _stat(String label, double value, Color color) => Expanded(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [Text(label, style: AppTextStyles.caption), Text(Formatters.currency(value), style: AppTextStyles.heading3.copyWith(color: color))],
        ),
      );
}
