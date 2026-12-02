import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:qr_flutter/qr_flutter.dart';

import '../../../app/theme/app_text_styles.dart';
import '../../../core/auth/auth_state.dart';
import '../../../core/utils/external_actions.dart';
import '../../../core/utils/formatters.dart';
import '../../../core/widgets/async_view.dart';

/// Business details used on receipts and the "scan to pay" card
/// (Settings -> Business details).
final businessSettingsProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final response = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/settings/business');
  return Map<String, dynamic>.from(response.data!);
});

Future<void> downloadSaleReceipt(BuildContext context, WidgetRef ref, String saleId, {String? label}) =>
    downloadFromApi(context, ref.read(apiClientProvider), '/receipts/sale/$saleId',
        fileName: 'invoice-${label ?? saleId.substring(0, 8)}.pdf', mimeType: pdfMimeType);

Future<void> downloadPaymentReceipt(BuildContext context, WidgetRef ref, String paymentId) =>
    downloadFromApi(context, ref.read(apiClientProvider), '/receipts/payment/$paymentId',
        fileName: 'receipt-${paymentId.substring(0, 8)}.pdf', mimeType: pdfMimeType);

/// Opens WhatsApp with the customer's balance statement (last N transactions).
Future<void> whatsappCustomerBalance(BuildContext context, WidgetRef ref, String customerId) async {
  final api = ref.read(apiClientProvider);
  Map<String, dynamic>? message;
  await runAction(context, () async {
    message = Map<String, dynamic>.from((await api.get<Map<String, dynamic>>('/messages/customer/$customerId')).data!);
  });
  if (message != null && context.mounted) {
    await openWhatsApp(context, phone: message!['phone'] as String?, text: message!['text'] as String);
  }
}

Future<void> whatsappPaymentReceipt(BuildContext context, WidgetRef ref, String paymentId) async {
  final api = ref.read(apiClientProvider);
  Map<String, dynamic>? message;
  await runAction(context, () async {
    message = Map<String, dynamic>.from((await api.get<Map<String, dynamic>>('/messages/payment/$paymentId')).data!);
  });
  if (message != null && context.mounted) {
    await openWhatsApp(context, phone: message!['phone'] as String?, text: message!['text'] as String);
  }
}

Future<void> whatsappUserMessage(BuildContext context, WidgetRef ref, String kind, String userId) async {
  final api = ref.read(apiClientProvider);
  Map<String, dynamic>? message;
  await runAction(context, () async {
    message = Map<String, dynamic>.from((await api.get<Map<String, dynamic>>('/messages/$kind/$userId')).data!);
  });
  if (message != null && context.mounted) {
    await openWhatsApp(context, phone: message!['phone'] as String?, text: message!['text'] as String);
  }
}

/// "Scan to pay" card: a UPI QR built from the saved business details, with
/// the bank lines underneath, to show the customer on the phone.
Future<void> showPayQrDialog(BuildContext context, {double? amount}) {
  return showDialog<void>(context: context, builder: (_) => _PayQrDialog(amount: amount));
}

class _PayQrDialog extends ConsumerWidget {
  const _PayQrDialog({this.amount});
  final double? amount;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final business = ref.watch(businessSettingsProvider);
    return AlertDialog(
      title: const Text('Scan to pay'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 360),
        child: AsyncView<Map<String, dynamic>>(
          value: business,
          onRetry: () => ref.invalidate(businessSettingsProvider),
          builder: (b) {
            final upi = (b['upi_id'] as String?) ?? '';
            final name = (b['business_name'] as String?) ?? '';
            final amt = amount != null && amount! > 0 ? '&am=${amount!.toStringAsFixed(2)}' : '';
            final uri = 'upi://pay?pa=${Uri.encodeComponent(upi)}&pn=${Uri.encodeComponent(name)}&cu=INR$amt';
            final lines = <String>[
              'Pay to $name',
              if (upi.isNotEmpty) 'UPI ID: $upi',
              if (((b['gpay_number'] as String?) ?? '').isNotEmpty) 'G Pay / PhonePe: ${b['gpay_number']}',
              if (((b['account_number'] as String?) ?? '').isNotEmpty)
                'Bank: ${b['bank_name'] ?? ''} · A/c ${b['account_number']} · IFSC ${b['ifsc'] ?? ''}',
            ];
            return SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (upi.isEmpty)
                    const Text('Add the UPI ID under Settings -> Business details to show a payment QR.')
                  else ...[
                    Container(
                      color: Colors.white,
                      padding: const EdgeInsets.all(12),
                      child: QrImageView(data: uri, size: 220),
                    ),
                    if (amount != null && amount! > 0)
                      Padding(padding: const EdgeInsets.only(top: 8), child: Text(Formatters.currency(amount!), style: AppTextStyles.amount)),
                  ],
                  const SizedBox(height: 12),
                  for (final l in lines) Text(l, textAlign: TextAlign.center, style: AppTextStyles.bodySecondary),
                ],
              ),
            );
          },
        ),
      ),
      actions: [TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Close'))],
    );
  }
}

/// Bottom sheet with every receipt / share action for one payment.
Future<void> showPaymentActions(BuildContext context, WidgetRef ref, {required String paymentId, required String customerId, double? amount}) {
  return showModalBottomSheet<void>(
    context: context,
    builder: (sheetContext) => SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ListTile(
            leading: const Icon(Icons.picture_as_pdf_outlined),
            title: const Text('Download receipt (PDF)'),
            onTap: () {
              Navigator.of(sheetContext).pop();
              downloadPaymentReceipt(context, ref, paymentId);
            },
          ),
          ListTile(
            leading: const Icon(Icons.chat_outlined),
            title: const Text('Send receipt on WhatsApp'),
            onTap: () {
              Navigator.of(sheetContext).pop();
              whatsappPaymentReceipt(context, ref, paymentId);
            },
          ),
          ListTile(
            leading: const Icon(Icons.qr_code_2_outlined),
            title: const Text('Show payment QR'),
            onTap: () {
              Navigator.of(sheetContext).pop();
              showPayQrDialog(context);
            },
          ),
        ],
      ),
    ),
  );
}
