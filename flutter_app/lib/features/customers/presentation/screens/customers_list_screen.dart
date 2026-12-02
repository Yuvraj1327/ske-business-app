import 'package:flutter/material.dart';
import '../../../documents/presentation/document_actions.dart';
import '../../../../core/utils/formatters.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/errors/failure.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/error_view.dart';
import '../../../../core/widgets/loading_view.dart';
import '../../../../core/widgets/status_badge.dart';
import '../providers/customer_providers.dart';
import '../widgets/customer_form_dialog.dart';

class CustomersListScreen extends ConsumerStatefulWidget {
  const CustomersListScreen({super.key});

  @override
  ConsumerState<CustomersListScreen> createState() => _CustomersListScreenState();
}

class _CustomersListScreenState extends ConsumerState<CustomersListScreen> {
  final _searchController = TextEditingController();

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  /// Lists everyone who owes money with a one-tap WhatsApp balance message each.
  Future<void> _sendBalances(BuildContext context) async {
    final owing = await ref.read(customerRepositoryProvider).listCustomers(pageSize: 100, outstandingOnly: true);
    if (!context.mounted) return;
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text('Send balances (${owing.total})'),
        content: SizedBox(
          width: 440,
          height: 420,
          child: owing.items.isEmpty
              ? const Center(child: Text('Nobody owes anything right now.'))
              : ListView(
                  children: [
                    for (final c in owing.items)
                      ListTile(
                        dense: true,
                        title: Text(c.name),
                        subtitle: Text(c.phone ?? 'no phone saved'),
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(Formatters.currency(c.outstanding ?? 0), style: const TextStyle(fontWeight: FontWeight.w600)),
                            IconButton(icon: const Icon(Icons.chat_outlined), onPressed: () => whatsappCustomerBalance(context, ref, c.id)),
                          ],
                        ),
                      ),
                  ],
                ),
        ),
        actions: [TextButton(onPressed: () => Navigator.of(dialogContext).pop(), child: const Text('Close'))],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final customersAsync = ref.watch(customersListProvider);
    final filter = ref.watch(customersFilterProvider);

    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Expanded(
                child: Text('Customers', style: AppTextStyles.heading1, overflow: TextOverflow.ellipsis),
              ),
              const SizedBox(width: 12),
              OutlinedButton.icon(
                icon: const Icon(Icons.chat_outlined, size: 18),
                label: const Text('Send balances'),
                onPressed: () => _sendBalances(context),
              ),
              const SizedBox(width: 8),
              ElevatedButton.icon(
                icon: const Icon(Icons.person_add_alt_1, size: 18),
                label: const Text('Add Customer'),
                onPressed: () => showCustomerFormDialog(context),
              ),
            ],
          ),
          const SizedBox(height: 16),
          TextField(
            controller: _searchController,
            decoration: const InputDecoration(hintText: 'Search by name or phone...', prefixIcon: Icon(Icons.search)),
            onSubmitted: (value) {
              ref.read(customersFilterProvider.notifier).state = filter.copyWith(search: value, page: 1);
            },
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            children: [
              for (final (key, label) in const [('all', 'All'), ('outstanding', 'With outstanding'), ('credit', 'Credit customers')])
                ChoiceChip(
                  label: Text(label),
                  selected: filter.view == key,
                  onSelected: (_) => ref.read(customersFilterProvider.notifier).state = filter.copyWith(view: key, page: 1),
                ),
            ],
          ),
          const SizedBox(height: 8),
          Expanded(
            child: customersAsync.when(
              loading: () => const LoadingView(),
              error: (e, _) => ErrorView(
                failure: e is Failure ? e : Failure.unknown(e.toString()),
                onRetry: () => ref.invalidate(customersListProvider),
              ),
              data: (page) {
                if (page.items.isEmpty) {
                  return const EmptyStateView(message: 'No customers found.', icon: Icons.people_outline);
                }
                return Column(
                  children: [
                    Expanded(
                      child: ListView.separated(
                        itemCount: page.items.length,
                        separatorBuilder: (_, __) => const Divider(height: 1),
                        itemBuilder: (context, index) {
                          final customer = page.items[index];
                          return ListTile(
                            title: Text(customer.name, overflow: TextOverflow.ellipsis),
                            subtitle: Text(
                              [
                                if (customer.externalCode != null) customer.externalCode!,
                                customer.phone ?? customer.email ?? '—',
                                if (customer.route != null) customer.route!,
                                if (!customer.isCredit) 'Cash customer',
                              ].join(' · '),
                              overflow: TextOverflow.ellipsis,
                            ),
                            trailing: Column(
                              mainAxisAlignment: MainAxisAlignment.center,
                              crossAxisAlignment: CrossAxisAlignment.end,
                              children: [
                                if ((customer.outstanding ?? 0) > 0) ...[
                                  Text(Formatters.currency(customer.outstanding!), style: AppTextStyles.body.copyWith(color: AppColors.warning, fontWeight: FontWeight.w600)),
                                  Text(customer.overCreditLimit ? 'over credit limit' : 'outstanding', style: AppTextStyles.caption.copyWith(color: customer.overCreditLimit ? AppColors.error : null)),
                                ] else
                                  StatusBadge(
                                    label: customer.isActive ? 'Active' : 'Inactive',
                                    color: customer.isActive ? AppColors.success : AppColors.statusCancelled,
                                  ),
                              ],
                            ),
                            onTap: () => context.push('/customers/${customer.id}'),
                          );
                        },
                      ),
                    ),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            '${page.total} customer(s) · Page ${page.page} of ${page.totalPages}',
                            style: AppTextStyles.caption,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            IconButton(
                              icon: const Icon(Icons.chevron_left),
                              onPressed: page.page > 1
                                  ? () => ref.read(customersFilterProvider.notifier).state =
                                      filter.copyWith(page: page.page - 1)
                                  : null,
                            ),
                            IconButton(
                              icon: const Icon(Icons.chevron_right),
                              onPressed: page.hasNextPage
                                  ? () => ref.read(customersFilterProvider.notifier).state =
                                      filter.copyWith(page: page.page + 1)
                                  : null,
                            ),
                          ],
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
