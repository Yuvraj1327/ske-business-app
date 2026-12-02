import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../../../../core/errors/failure.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/location_helper.dart';
import '../providers/picklist_providers.dart';

/// Scan the QR printed on a bill (or type its number) to stamp that delivery
/// with the time and place. The collection mode (cash / online / credit /
/// cheque) is still chosen on the delivery row afterwards.
Future<void> showScanBillDialog(BuildContext context, String picklistId) {
  return showDialog<void>(context: context, builder: (_) => _ScanDialog(picklistId: picklistId));
}

class _ScanDialog extends ConsumerStatefulWidget {
  const _ScanDialog({required this.picklistId});
  final String picklistId;

  @override
  ConsumerState<_ScanDialog> createState() => _ScanDialogState();
}

class _ScanDialogState extends ConsumerState<_ScanDialog> {
  final _manual = TextEditingController();
  final _controller = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  String _message = 'Point the camera at the QR on the bill.';
  bool _bad = false;
  bool _busy = false;
  String _last = '';
  DateTime _lastAt = DateTime.fromMillisecondsSinceEpoch(0);

  @override
  void dispose() {
    _manual.dispose();
    _controller.dispose();
    super.dispose();
  }

  Future<void> _handle(String code) async {
    final now = DateTime.now();
    if (_busy || (code == _last && now.difference(_lastAt).inSeconds < 3)) return;
    _last = code;
    _lastAt = now;
    setState(() => _busy = true);
    try {
      final fix = await currentPosition(timeout: const Duration(seconds: 3));
      final (already, item) = await ref
          .read(picklistRepositoryProvider)
          .scan(widget.picklistId, code, lat: fix?.lat, lng: fix?.lng, accuracy: fix?.accuracy);
      ref.invalidate(picklistDetailProvider(widget.picklistId));
      if (!mounted) return;
      setState(() {
        _bad = false;
        _message = already
            ? '${item.invoiceNumber} · ${item.customerName} was already marked delivered.'
            : 'Delivered: ${item.invoiceNumber} · ${item.customerName} · ${Formatters.currency(item.amountPayable)}. Now choose Cash / Online / Credit / Cheque on its row.';
      });
    } on Failure catch (f) {
      if (mounted) setState(() {
            _bad = true;
            _message = f.message;
          });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Scan bill QR'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 380),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: SizedBox(
                  height: 220,
                  child: MobileScanner(
                    controller: _controller,
                    onDetect: (capture) {
                      final raw = capture.barcodes.map((b) => b.rawValue).whereType<String>().firstOrNull;
                      if (raw != null) _handle(raw);
                    },
                    errorBuilder: (context, error) => const Center(
                      child: Padding(padding: EdgeInsets.all(16), child: Text('Camera is not available here. Type the bill number below instead.', textAlign: TextAlign.center)),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Text(_message, style: TextStyle(color: _bad ? Theme.of(context).colorScheme.error : null)),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(child: TextField(controller: _manual, decoration: const InputDecoration(hintText: 'Or type the bill number'))),
                  const SizedBox(width: 8),
                  FilledButton(
                    onPressed: _busy ? null : () {
                      final v = _manual.text.trim();
                      if (v.isNotEmpty) {
                        _handle(v);
                        _manual.clear();
                      }
                    },
                    child: const Text('Mark'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
      actions: [TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Done'))],
    );
  }
}
