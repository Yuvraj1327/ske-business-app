import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/errors/failure.dart';
import '../../../../core/utils/json_helpers.dart';
import '../../../../core/widgets/form_dialog.dart';
import '../../../picklists/presentation/providers/picklist_providers.dart';
import '../providers/import_providers.dart';

/// Item-level picklist import: an Excel file with one line per customer and
/// product (Customer, Product, Qty, optional Rate). Columns are detected
/// automatically and can be changed before importing. Each customer's lines
/// become one invoice and one delivery on the new picklist.
class ItemListImportCard extends ConsumerWidget {
  const ItemListImportCard({super.key});

  Future<void> _start(BuildContext context, WidgetRef ref) async {
    final picked = await FilePicker.platform.pickFiles(type: FileType.custom, allowedExtensions: ['xlsx'], withData: true);
    if (picked == null || picked.files.isEmpty || picked.files.first.bytes == null) return;
    final file = picked.files.first;
    final repo = ref.read(importRepositoryProvider);

    Map<String, dynamic> preview;
    try {
      preview = await repo.previewItemList(file.bytes!, file.name);
      final sheets = (preview['sheets'] as List).cast<String>();
      if (sheets.length > 1 && context.mounted) {
        String? chosen;
        await showFormDialog(
          context,
          title: 'Which sheet?',
          intro: 'This workbook has ${sheets.length} sheets.',
          submitLabel: 'Use this sheet',
          fields: [FieldSpec(key: 'sheet', label: 'Sheet', kind: FieldKind.select, required: true, initialValue: preview['sheet'] as String, options: [for (final s in sheets) FieldOption(s, s)])],
          onSubmit: (v) async {
            chosen = v['sheet'] as String?;
            return null;
          },
        );
        if (chosen == null) return;
        if (chosen != preview['sheet']) preview = await repo.previewItemList(file.bytes!, file.name, sheet: chosen);
      }
    } on Failure catch (f) {
      if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(f.message), backgroundColor: Theme.of(context).colorScheme.error));
      return;
    }
    if (!context.mounted) return;

    final columns = dlist(preview['columns']);
    final mapping = Map<String, dynamic>.from(preview['mapping'] as Map);
    final agents = await ref.read(deliveryAgentsProvider.future).catchError((_) => []);
    if (!context.mounted) return;
    final colOptions = [for (final c in columns) FieldOption('${c['index']}', c['label'] as String)];
    final rows = (preview['preview_rows'] as List).take(3).map((r) => (r as List).join(' | ')).join('\n');

    await showFormDialog(
      context,
      title: 'Import ${file.name}',
      intro: '${preview['total_rows']} rows read from "${preview['sheet']}". First rows:\n$rows',
      submitLabel: 'Import picklist',
      fields: [
        FieldSpec(key: 'agent', label: 'Delivery agent', kind: FieldKind.select, required: true, options: [for (final a in agents) FieldOption(a.id, a.fullName)]),
        FieldSpec(key: 'name', label: 'Picklist name', required: true, initialText: 'Route ${DateTime.now().day}/${DateTime.now().month}'),
        FieldSpec(key: 'header', label: 'First row has column headings', kind: FieldKind.toggle, initialBool: preview['has_header'] == true),
        FieldSpec(key: 'code', label: 'Customer column', kind: FieldKind.select, required: true, initialValue: '${mapping['code']}', options: colOptions),
        FieldSpec(
          key: 'by',
          label: 'Match customers by',
          kind: FieldKind.select,
          initialValue: mapping['by'] as String,
          options: const [FieldOption('code', 'Customer code'), FieldOption('name', 'Customer name')],
          helper: 'Customers not found are added automatically.',
        ),
        FieldSpec(key: 'product', label: 'Product column', kind: FieldKind.select, required: true, initialValue: '${mapping['product']}', options: colOptions),
        FieldSpec(key: 'qty', label: 'Quantity column', kind: FieldKind.select, required: true, initialValue: '${mapping['qty']}', options: colOptions),
        FieldSpec(
          key: 'rate',
          label: 'Rate column (optional)',
          kind: FieldKind.select,
          initialValue: '${mapping['rate']}',
          options: [const FieldOption('-1', 'None (use the product price)'), ...colOptions],
        ),
        const FieldSpec(key: 'dispatch', label: 'Dispatch to the agent now', kind: FieldKind.toggle, initialBool: true),
      ],
      onSubmit: (v) async {
        try {
          final job = await ref.read(importRepositoryProvider).uploadFile(
            entityType: 'picklists_generic',
            fileBytes: file.bytes!,
            fileName: file.name,
            deliveryAgentId: v['agent'] as String?,
            dispatchNow: v['dispatch'] == true,
            extraFields: {
              'mapping': jsonEncode({
                'code': int.parse('${v['code']}'),
                'product': int.parse('${v['product']}'),
                'qty': int.parse('${v['qty']}'),
                'rate': int.parse('${v['rate'] ?? -1}'),
                'by': v['by'] ?? 'code',
              }),
              'sheet': preview['sheet'],
              'has_header': (v['header'] == true).toString(),
              'picklist_name': v['name'],
            },
          );
          ref.invalidate(importJobsListProvider);
          if (context.mounted) {
            ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Import started for ${job.fileName} — see Import History.')));
          }
          return null;
        } on Failure catch (f) {
          return f.message;
        }
      },
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('Item List Import', style: AppTextStyles.heading3),
            const SizedBox(height: 8),
            const Text(
              'For an Excel file with one line per customer and product (Customer, Product, Qty, Rate). Columns are detected '
              'automatically and can be changed. Each customer\'s lines become one invoice and one delivery.',
              style: AppTextStyles.caption,
            ),
            const SizedBox(height: 12),
            ElevatedButton.icon(
              icon: const Icon(Icons.upload_file, size: 18),
              label: const Text('Choose .xlsx file'),
              onPressed: () => _start(context, ref),
            ),
          ],
        ),
      ),
    );
  }
}
