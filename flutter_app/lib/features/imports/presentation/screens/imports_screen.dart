import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/utils/external_actions.dart';
import '../../../../core/utils/file_download/export_result.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/errors/failure.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/widgets/confirm_dialog.dart';
import '../../../../core/widgets/empty_state_view.dart';
import '../../../../core/widgets/error_view.dart';
import '../../../../core/widgets/loading_view.dart';
import '../../../../core/widgets/status_badge.dart';
import '../../../picklists/presentation/providers/picklist_providers.dart';
import '../../domain/import_models.dart';
import '../providers/import_providers.dart';
import '../widgets/item_list_import_card.dart';

/// Excel Import screen — currently Picklist-only (Customers/Products import
/// options were removed from this screen per request; the backend still
/// supports those entity types unchanged, only this screen's UI was
/// narrowed). A Delivery Agent must be selected first — that's who the
/// resulting deliveries get assigned to.
class ImportsScreen extends ConsumerStatefulWidget {
  const ImportsScreen({super.key});

  @override
  ConsumerState<ImportsScreen> createState() => _ImportsScreenState();
}

class _ImportsScreenState extends ConsumerState<ImportsScreen> {
  static const _entityType = 'picklists';
  String? _selectedDeliveryAgentId;
  bool _dispatchNow = true;

  /// Customer master import: Excel/CSV with Code, Name, Phone, Area, Route,
  /// Type, GSTIN, Credit limit, Salesman, Credit customer, Opening balance.
  /// Existing customers (matched by code, else name) are updated.
  Future<void> _uploadCustomers() async {
    final result = await FilePicker.platform.pickFiles(type: FileType.custom, allowedExtensions: ['xlsx'], withData: true);
    if (result == null || result.files.isEmpty || result.files.first.bytes == null) return;
    final file = result.files.first;
    final job = await ref.read(importMutationControllerProvider.notifier).uploadFile(
          entityType: 'customers',
          fileBytes: file.bytes!,
          fileName: file.name,
        );
    if (!mounted) return;
    if (job != null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Customer import started — see Import History for the result.')));
    } else {
      final state = ref.read(importMutationControllerProvider);
      final failure = state.hasError ? state.error as Failure : Failure.unknown();
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(failure.message), backgroundColor: Theme.of(context).colorScheme.error));
    }
  }

  Future<void> _downloadCustomerTemplate() => downloadFromApi(
        context,
        ref.read(apiClientProvider),
        '/imports/template/customers',
        fileName: 'customer-master-template.xlsx',
        mimeType: xlsxMimeType,
      );

  Future<void> _pickAndUpload() async {

    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['xlsx'],
      withData: true,
    );
    if (result == null || result.files.isEmpty) return;

    final file = result.files.first;
    if (file.bytes == null) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Could not read the selected file.')));
      return;
    }

    final job = await ref.read(importMutationControllerProvider.notifier).uploadFile(
          entityType: _entityType,
          fileBytes: file.bytes!,
          fileName: file.name,
          deliveryAgentId: _selectedDeliveryAgentId,
          dispatchNow: _dispatchNow,
        );

    if (!mounted) return;
    if (job != null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Upload started — processing in the background.')));
      setState(() => _selectedDeliveryAgentId = null);
    } else {
      final state = ref.read(importMutationControllerProvider);
      final failure = state.hasError ? state.error as Failure : Failure.unknown();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(failure.message), backgroundColor: Theme.of(context).colorScheme.error),
      );
    }
  }

  Future<void> _showFailedRows(ImportJob job) async {
    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      builder: (context) => DraggableScrollableSheet(
        initialChildSize: 0.6,
        expand: false,
        builder: (context, scrollController) {
          return Consumer(
            builder: (context, ref, _) {
              final rowsAsync = ref.watch(importJobRowsProvider(job.id));
              return Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text('Failed Rows — ${job.fileName}', style: AppTextStyles.heading3),
                    const Divider(),
                    Expanded(
                      child: rowsAsync.when(
                        loading: () => const LoadingView(),
                        error: (e, _) => ErrorView(failure: e is Failure ? e : Failure.unknown(e.toString())),
                        data: (page) {
                          if (page.items.isEmpty) {
                            return const EmptyStateView(message: 'No failed rows.', icon: Icons.check_circle_outline);
                          }
                          return ListView.builder(
                            controller: scrollController,
                            itemCount: page.items.length,
                            itemBuilder: (context, i) {
                              final row = page.items[i];
                              return ListTile(
                                dense: true,
                                leading: Text('Row ${row.rowNumber}'),
                                title: Text(row.errorMessage ?? 'Unknown error', style: const TextStyle(color: AppColors.error)),
                              );
                            },
                          );
                        },
                      ),
                    ),
                  ],
                ),
              );
            },
          );
        },
      ),
    );
  }

  Color _statusColor(String status) {
    switch (status) {
      case 'completed':
        return AppColors.success;
      case 'failed':
        return AppColors.error;
      case 'processing':
        return AppColors.warning;
      default:
        return AppColors.info;
    }
  }

  Future<void> _confirmDeleteJob(ImportJob job) async {
    final confirmed = await showConfirmDialog(
      context,
      title: 'Delete this import record?',
      message: 'This removes "${job.fileName}" from Import History only — any customers, sales, or '
          'picklists it already created are NOT affected. This cannot be undone.',
      confirmLabel: 'Delete',
    );
    if (!confirmed) return;

    final success = await ref.read(importMutationControllerProvider.notifier).deleteJob(job.id);
    if (!mounted) return;
    if (success) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Import record deleted.')));
    } else {
      final state = ref.read(importMutationControllerProvider);
      final failure = state.hasError ? state.error as Failure : Failure.unknown();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(failure.message), backgroundColor: Theme.of(context).colorScheme.error),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final jobsAsync = ref.watch(importJobsListProvider);
    final mutationState = ref.watch(importMutationControllerProvider);

    return Padding(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('Excel Import', style: AppTextStyles.heading1),
          const SizedBox(height: 16),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('Delivery Picklist Import', style: AppTextStyles.heading3),
                  const SizedBox(height: 8),
                  const Text(
                    'Accepts the picklist file exactly as exported: Picklist No / Delivery rep / Delivery date / '
                    'Warehouse / PSR Route header, then Invoice Number, Customer Code, Customer Name, '
                    'Sales Route, Delivery Route, Invoice Amount, Credit Note and Amount Payable columns. '
                    'Customers are matched by code (or created), and the delivery rep in the file is matched '
                    'to a delivery agent when you leave the agent unselected.',
                    style: AppTextStyles.caption,
                  ),
                  const SizedBox(height: 14),
                  const Text('Delivery Agent', style: AppTextStyles.bodySecondary),
                  const SizedBox(height: 6),
                  Consumer(
                    builder: (context, ref, _) {
                      final agentsAsync = ref.watch(deliveryAgentsProvider);
                      return agentsAsync.when(
                        loading: () => const LinearProgressIndicator(),
                        error: (e, _) => const Text('Could not load delivery agents'),
                        data: (agents) {
                          if (agents.isEmpty) {
                            return const Text(
                              'No delivery agents found. Create one from Users first.',
                              style: AppTextStyles.caption,
                            );
                          }
                          return DropdownButtonFormField<String>(
                            value: _selectedDeliveryAgentId,
                            hint: const Text('Auto-detect from the file, or select an agent'),
                            items: agents.map((a) => DropdownMenuItem(value: a.id, child: Text(a.fullName))).toList(),
                            onChanged: (v) => setState(() => _selectedDeliveryAgentId = v),
                          );
                        },
                      );
                    },
                  ),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Dispatch to the agent now'),
                    subtitle: const Text('Off: the picklist waits as "Assigned" until you dispatch it from its page.'),
                    value: _dispatchNow,
                    onChanged: (v) => setState(() => _dispatchNow = v),
                  ),
                  const SizedBox(height: 4),
                  ElevatedButton.icon(
                    icon: const Icon(Icons.upload_file, size: 18),
                    label: Text(mutationState.isLoading ? 'Uploading...' : 'Choose .xlsx File'),
                    onPressed: mutationState.isLoading ? null : _pickAndUpload,
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          const ItemListImportCard(),
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('Customer Master Import', style: AppTextStyles.heading3),
                  const SizedBox(height: 8),
                  const Text(
                    'One customer per row: Code, Name, Phone, Area, Route, Type, Address, GSTIN, Credit limit, '
                    'Salesman, Credit customer (Yes/No) and Opening balance. Only Name is required. Existing '
                    'customers are matched by code (or name) and updated; new ones are added.',
                    style: AppTextStyles.caption,
                  ),
                  const SizedBox(height: 12),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      OutlinedButton.icon(
                        icon: const Icon(Icons.download_outlined, size: 18),
                        label: const Text('Download template'),
                        onPressed: _downloadCustomerTemplate,
                      ),
                      ElevatedButton.icon(
                        icon: const Icon(Icons.upload_file, size: 18),
                        label: const Text('Import customers (.xlsx)'),
                        onPressed: mutationState.isLoading ? null : _uploadCustomers,
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 20),
          const Text('Import History', style: AppTextStyles.heading3),
          const SizedBox(height: 8),
          Expanded(
            child: jobsAsync.when(
              loading: () => const LoadingView(),
              error: (e, _) => ErrorView(
                failure: e is Failure ? e : Failure.unknown(e.toString()),
                onRetry: () => ref.invalidate(importJobsListProvider),
              ),
              data: (page) {
                if (page.items.isEmpty) {
                  return const EmptyStateView(message: 'No imports yet.', icon: Icons.upload_file_outlined);
                }
                return ListView.separated(
                  itemCount: page.items.length,
                  separatorBuilder: (_, __) => const Divider(height: 1),
                  itemBuilder: (context, i) {
                    final job = page.items[i];
                    return ListTile(
                      title: Text(job.fileName),
                      subtitle: Text(
                        '${job.entityType} · ${Formatters.dateTime(job.createdAt)}'
                        '${job.totalRows != null ? ' · ${job.successRows}/${job.totalRows} succeeded' : ''}',
                      ),
                      trailing: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          StatusBadge(label: job.status, color: _statusColor(job.status)),
                          IconButton(
                            icon: const Icon(Icons.delete_outline, size: 20),
                            color: AppColors.error,
                            tooltip: 'Delete this import record',
                            onPressed: () => _confirmDeleteJob(job),
                          ),
                        ],
                      ),
                      onTap: job.failedRows > 0 ? () => _showFailedRows(job) : null,
                    );
                  },
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}
