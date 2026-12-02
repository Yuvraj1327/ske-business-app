import 'package:flutter/material.dart';

import '../errors/failure.dart';
import '../utils/formatters.dart';
import 'app_button.dart';
import 'app_text_field.dart';

enum FieldKind { text, multiline, number, date, select, toggle, password }

class FieldOption {
  const FieldOption(this.value, this.label);
  final String value;
  final String label;
}

/// One input in a [showFormDialog]. Values come back keyed by [key]:
/// text/multiline/number/password -> String, date -> DateTime?, select ->
/// String?, toggle -> bool.
class FieldSpec {
  const FieldSpec({
    required this.key,
    required this.label,
    this.kind = FieldKind.text,
    this.required = false,
    this.hint,
    this.initialText,
    this.initialDate,
    this.initialBool = false,
    this.initialValue,
    this.options = const [],
    this.allowZero = true,
    this.visibleWhen,
    this.helper,
  });

  final String key;
  final String label;
  final FieldKind kind;
  final bool required;
  final String? hint;
  final String? initialText;
  final DateTime? initialDate;
  final bool initialBool;
  final String? initialValue;
  final List<FieldOption> options;
  final bool allowZero;
  final String? helper;

  /// Hide this field unless the predicate (given current values) is true.
  final bool Function(Map<String, dynamic> values)? visibleWhen;
}

/// A generic form dialog built from [FieldSpec]s. [onSubmit] performs the API
/// call and returns an error message (shown in the dialog) or null on success,
/// in which case the dialog closes and returns the submitted values.
Future<Map<String, dynamic>?> showFormDialog(
  BuildContext context, {
  required String title,
  required List<FieldSpec> fields,
  required Future<String?> Function(Map<String, dynamic> values) onSubmit,
  String submitLabel = 'Save',
  String? intro,
}) {
  return showDialog<Map<String, dynamic>>(
    context: context,
    builder: (_) => _FormDialog(title: title, fields: fields, onSubmit: onSubmit, submitLabel: submitLabel, intro: intro),
  );
}

class _FormDialog extends StatefulWidget {
  const _FormDialog({required this.title, required this.fields, required this.onSubmit, required this.submitLabel, this.intro});

  final String title;
  final List<FieldSpec> fields;
  final Future<String?> Function(Map<String, dynamic>) onSubmit;
  final String submitLabel;
  final String? intro;

  @override
  State<_FormDialog> createState() => _FormDialogState();
}

class _FormDialogState extends State<_FormDialog> {
  final _formKey = GlobalKey<FormState>();
  late final Map<String, TextEditingController> _controllers;
  late final Map<String, dynamic> _values;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _controllers = {};
    _values = {};
    for (final f in widget.fields) {
      switch (f.kind) {
        case FieldKind.date:
          _values[f.key] = f.initialDate;
        case FieldKind.select:
          _values[f.key] = f.initialValue;
        case FieldKind.toggle:
          _values[f.key] = f.initialBool;
        default:
          _controllers[f.key] = TextEditingController(text: f.initialText ?? '');
          _values[f.key] = f.initialText ?? '';
      }
    }
  }

  @override
  void dispose() {
    for (final c in _controllers.values) {
      c.dispose();
    }
    super.dispose();
  }

  Map<String, dynamic> _collect() {
    final out = Map<String, dynamic>.from(_values);
    for (final e in _controllers.entries) {
      out[e.key] = e.value.text.trim();
    }
    return out;
  }

  String? _validate(FieldSpec f, String? v) {
    final text = (v ?? '').trim();
    if (text.isEmpty) return f.required ? '${f.label} is required' : null;
    if (f.kind == FieldKind.number) {
      final n = double.tryParse(text.replaceAll(',', ''));
      if (n == null) return 'Enter a valid number';
      if (n < 0 || (!f.allowZero && n == 0)) return f.allowZero ? 'Cannot be negative' : 'Must be greater than 0';
    }
    return null;
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    final values = _collect();
    for (final f in widget.fields) {
      final visible = f.visibleWhen?.call(values) ?? true;
      if (visible && f.required && (f.kind == FieldKind.select && (values[f.key] == null || values[f.key] == ''))) {
        setState(() => _error = 'Select ${f.label.toLowerCase()}.');
        return;
      }
      if (visible && f.required && f.kind == FieldKind.date && values[f.key] == null) {
        setState(() => _error = 'Pick ${f.label.toLowerCase()}.');
        return;
      }
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    String? error;
    try {
      error = await widget.onSubmit(values);
    } on Failure catch (f) {
      error = f.message;
    } catch (e) {
      error = Failure.unknown(e.toString()).message;
    }
    if (!mounted) return;
    if (error == null) {
      Navigator.of(context).pop(values);
    } else {
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  Widget _field(FieldSpec f) {
    switch (f.kind) {
      case FieldKind.date:
        final d = _values[f.key] as DateTime?;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(f.label, style: Theme.of(context).textTheme.labelLarge),
            const SizedBox(height: 6),
            OutlinedButton.icon(
              icon: const Icon(Icons.calendar_today_outlined, size: 18),
              label: Text(d == null ? 'Pick a date' : Formatters.date(d)),
              onPressed: _busy
                  ? null
                  : () async {
                      final picked = await showDatePicker(
                        context: context,
                        initialDate: d ?? DateTime.now(),
                        firstDate: DateTime(2020),
                        lastDate: DateTime.now().add(const Duration(days: 365 * 3)),
                      );
                      if (picked != null) setState(() => _values[f.key] = picked);
                    },
            ),
          ],
        );
      case FieldKind.select:
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(f.label, style: Theme.of(context).textTheme.labelLarge),
            const SizedBox(height: 6),
            DropdownButtonFormField<String>(
              value: f.options.any((o) => o.value == _values[f.key]) ? _values[f.key] as String? : null,
              isExpanded: true,
              hint: Text(f.hint ?? 'Select'),
              items: f.options.map((o) => DropdownMenuItem(value: o.value, child: Text(o.label, overflow: TextOverflow.ellipsis))).toList(),
              onChanged: _busy ? null : (v) => setState(() => _values[f.key] = v),
            ),
          ],
        );
      case FieldKind.toggle:
        return SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(f.label),
          subtitle: f.helper == null ? null : Text(f.helper!),
          value: _values[f.key] as bool,
          onChanged: _busy ? null : (v) => setState(() => _values[f.key] = v),
        );
      default:
        return AppTextField(
          label: f.label,
          controller: _controllers[f.key],
          hintText: f.hint,
          enabled: !_busy,
          obscureText: f.kind == FieldKind.password,
          maxLines: f.kind == FieldKind.multiline ? 3 : 1,
          keyboardType: f.kind == FieldKind.number ? const TextInputType.numberWithOptions(decimal: true) : null,
          validator: (v) => _validate(f, v),
          onChanged: (_) => setState(() {}),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final current = _collect();
    return AlertDialog(
      title: Text(widget.title),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 440),
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (widget.intro != null) ...[
                  Text(widget.intro!, style: Theme.of(context).textTheme.bodyMedium),
                  const SizedBox(height: 12),
                ],
                for (final f in widget.fields)
                  if (f.visibleWhen?.call(current) ?? true) ...[
                    _field(f),
                    if (f.helper != null && f.kind != FieldKind.toggle)
                      Padding(padding: const EdgeInsets.only(top: 4), child: Text(f.helper!, style: Theme.of(context).textTheme.bodySmall)),
                    const SizedBox(height: 14),
                  ],
                if (_error != null)
                  Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ),
          ),
        ),
      ),
      actions: [
        TextButton(onPressed: _busy ? null : () => Navigator.of(context).pop(), child: const Text('Cancel')),
        AppButton(label: widget.submitLabel, isLoading: _busy, expand: false, onPressed: _submit),
      ],
    );
  }
}
