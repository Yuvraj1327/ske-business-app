import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/widgets/async_view.dart';
import '../../../../core/widgets/empty_state_view.dart';

class AuditQuery {
  const AuditQuery({this.search = '', this.page = 1});
  final String search;
  final int page;
}

final auditQueryProvider = StateProvider.autoDispose<AuditQuery>((ref) => const AuditQuery());

final auditLogProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final q = ref.watch(auditQueryProvider);
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/audit', queryParameters: {
    'page': q.page,
    'page_size': 50,
    if (q.search.isNotEmpty) 'search': q.search,
  });
  return Map<String, dynamic>.from(r.data!);
});

/// Activity log: who did what, newest first (admin only, read-only).
class AuditScreen extends ConsumerWidget {
  const AuditScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(auditLogProvider);
    final q = ref.watch(auditQueryProvider);
    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('Activity log', style: AppTextStyles.heading1),
          const Text('Who did what. Newest first.', style: AppTextStyles.bodySecondary),
          const SizedBox(height: 12),
          TextField(
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search activity or person'),
            onSubmitted: (v) => ref.read(auditQueryProvider.notifier).state = AuditQuery(search: v.trim()),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: AsyncView<Map<String, dynamic>>(
              value: async,
              onRetry: () => ref.invalidate(auditLogProvider),
              builder: (page) {
                final items = dlist(page['items']);
                if (items.isEmpty) return const EmptyStateView(message: 'Nothing logged yet.', icon: Icons.list_alt_outlined);
                return Column(
                  children: [
                    Expanded(
                      child: ListView.separated(
                        itemCount: items.length,
                        separatorBuilder: (_, __) => const Divider(height: 1),
                        itemBuilder: (context, i) {
                          final e = items[i];
                          return ListTile(
                            dense: true,
                            title: Text(e['message'] as String? ?? e['action'] as String),
                            subtitle: Text('${e['user_name'] ?? 'System'} · ${Formatters.dateTime(DateTime.parse(e['created_at'] as String).toLocal())}'),
                          );
                        },
                      ),
                    ),
                    Row(
                      children: [
                        Expanded(child: Text('${page['total']} entries · Page ${page['page']} of ${page['total_pages']}', style: AppTextStyles.caption)),
                        IconButton(icon: const Icon(Icons.chevron_left), onPressed: q.page > 1 ? () => ref.read(auditQueryProvider.notifier).state = AuditQuery(search: q.search, page: q.page - 1) : null),
                        IconButton(icon: const Icon(Icons.chevron_right), onPressed: q.page < inum(page['total_pages']) ? () => ref.read(auditQueryProvider.notifier).state = AuditQuery(search: q.search, page: q.page + 1) : null),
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
