import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../core/errors/failure.dart';
import '../../../../core/utils/validators.dart';
import '../../../../core/widgets/app_button.dart';
import '../../../../core/widgets/app_text_field.dart';
import '../../domain/customer_models.dart';
import '../../../salesmen/presentation/providers/salesman_providers.dart';
import '../providers/customer_providers.dart';

Future<bool?> showCustomerFormDialog(BuildContext context, {Customer? existingCustomer}) {
  return showDialog<bool>(
    context: context,
    builder: (_) => _CustomerFormDialog(existingCustomer: existingCustomer),
  );
}

class _CustomerFormDialog extends ConsumerStatefulWidget {
  const _CustomerFormDialog({this.existingCustomer});

  final Customer? existingCustomer;

  @override
  ConsumerState<_CustomerFormDialog> createState() => _CustomerFormDialogState();
}

class _CustomerFormDialogState extends ConsumerState<_CustomerFormDialog> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _nameController;
  late final TextEditingController _phoneController;
  late final TextEditingController _emailController;
  late final TextEditingController _addressController;
  late final TextEditingController _gstController;
  late final TextEditingController _codeController;
  late final TextEditingController _routeController;
  late final TextEditingController _categoryController;
  late final TextEditingController _limitController;
  late final TextEditingController _openingController;
  bool _isCredit = true;
  String? _salesmanId;

  bool get _isEditing => widget.existingCustomer != null;

  @override
  void initState() {
    super.initState();
    final c = widget.existingCustomer;
    _nameController = TextEditingController(text: c?.name ?? '');
    _phoneController = TextEditingController(text: c?.phone ?? '');
    _emailController = TextEditingController(text: c?.email ?? '');
    _addressController = TextEditingController(text: c?.address ?? '');
    _gstController = TextEditingController(text: c?.gstNumber ?? '');
    _codeController = TextEditingController(text: c?.externalCode ?? '');
    _routeController = TextEditingController(text: c?.route ?? '');
    _categoryController = TextEditingController(text: c?.category ?? '');
    _limitController = TextEditingController(text: c != null && c.creditLimit > 0 ? c.creditLimit.toStringAsFixed(2) : '');
    _openingController = TextEditingController(text: c != null && c.openingBalance > 0 ? c.openingBalance.toStringAsFixed(2) : '');
    _isCredit = c?.isCredit ?? true;
    _salesmanId = c?.assignedSalesmanId;
  }

  @override
  void dispose() {
    _nameController.dispose();
    _phoneController.dispose();
    _emailController.dispose();
    _addressController.dispose();
    _gstController.dispose();
    _codeController.dispose();
    _routeController.dispose();
    _categoryController.dispose();
    _limitController.dispose();
    _openingController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;

    final controller = ref.read(customerMutationControllerProvider.notifier);
    String? t(TextEditingController c) => c.text.trim().isEmpty ? null : c.text.trim();
    final extra = <String, dynamic>{
      if (t(_codeController) != null) 'external_code': t(_codeController),
      if (t(_routeController) != null) 'route': t(_routeController),
      if (t(_categoryController) != null) 'category': t(_categoryController),
      'credit_limit': (double.tryParse(_limitController.text.trim()) ?? 0).toStringAsFixed(2),
      'opening_balance': (double.tryParse(_openingController.text.trim()) ?? 0).toStringAsFixed(2),
      'is_credit': _isCredit,
      if (_salesmanId != null) 'assigned_salesman_id': _salesmanId,
    };
    final success = _isEditing
        ? await controller.updateCustomer(
            id: widget.existingCustomer!.id,
            name: _nameController.text.trim(),
            phone: _phoneController.text.trim(),
            email: _emailController.text.trim(),
            address: _addressController.text.trim(),
            gstNumber: _gstController.text.trim(),
            extra: extra,
          )
        : await controller.createCustomer(
            name: _nameController.text.trim(),
            phone: _phoneController.text.trim().isEmpty ? null : _phoneController.text.trim(),
            email: _emailController.text.trim().isEmpty ? null : _emailController.text.trim(),
            address: _addressController.text.trim().isEmpty ? null : _addressController.text.trim(),
            gstNumber: _gstController.text.trim().isEmpty ? null : _gstController.text.trim(),
            extra: extra,
          );

    if (!mounted) return;
    if (success) {
      Navigator.of(context).pop(true);
    } else {
      final state = ref.read(customerMutationControllerProvider);
      final failure = state.hasError ? state.error as Failure : Failure.unknown();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(failure.message), backgroundColor: Theme.of(context).colorScheme.error),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final mutationState = ref.watch(customerMutationControllerProvider);
    final isSubmitting = mutationState.isLoading;

    return AlertDialog(
      title: Text(_isEditing ? 'Edit Customer' : 'Add Customer'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 420),
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                AppTextField(
                  label: 'Name',
                  controller: _nameController,
                  validator: (v) => Validators.required(v, fieldName: 'Name'),
                  enabled: !isSubmitting,
                ),
                const SizedBox(height: 14),
                AppTextField(
                  label: 'Phone',
                  controller: _phoneController,
                  keyboardType: TextInputType.phone,
                  validator: Validators.phone,
                  enabled: !isSubmitting,
                ),
                const SizedBox(height: 14),
                AppTextField(
                  label: 'Email (optional)',
                  controller: _emailController,
                  keyboardType: TextInputType.emailAddress,
                  enabled: !isSubmitting,
                ),
                const SizedBox(height: 14),
                AppTextField(
                  label: 'Address (optional)',
                  controller: _addressController,
                  maxLines: 2,
                  enabled: !isSubmitting,
                ),
                const SizedBox(height: 14),
                AppTextField(
                  label: 'GST Number (optional)',
                  controller: _gstController,
                  enabled: !isSubmitting,
                ),
                const SizedBox(height: 14),
                AppTextField(label: 'Customer code (optional)', controller: _codeController, enabled: !isSubmitting),
                const SizedBox(height: 14),
                Row(
                  children: [
                    Expanded(child: AppTextField(label: 'Route / area', controller: _routeController, enabled: !isSubmitting)),
                    const SizedBox(width: 12),
                    Expanded(child: AppTextField(label: 'Outlet type', controller: _categoryController, hintText: 'Kirana, Hotel…', enabled: !isSubmitting)),
                  ],
                ),
                const SizedBox(height: 14),
                Row(
                  children: [
                    Expanded(
                      child: AppTextField(
                        label: 'Credit limit',
                        controller: _limitController,
                        keyboardType: const TextInputType.numberWithOptions(decimal: true),
                        enabled: !isSubmitting,
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: AppTextField(
                        label: 'Opening balance',
                        controller: _openingController,
                        keyboardType: const TextInputType.numberWithOptions(decimal: true),
                        enabled: !isSubmitting,
                      ),
                    ),
                  ],
                ),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Credit customer (pays later)'),
                  value: _isCredit,
                  onChanged: isSubmitting ? null : (v) => setState(() => _isCredit = v),
                ),
                Consumer(
                  builder: (context, ref, _) {
                    final salesmen = ref.watch(salesmenListProvider).valueOrNull;
                    if (salesmen == null || salesmen.isEmpty) return const SizedBox.shrink();
                    return Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('Salesman', style: Theme.of(context).textTheme.labelLarge),
                        const SizedBox(height: 6),
                        DropdownButtonFormField<String>(
                          value: salesmen.any((s) => s.id == _salesmanId) ? _salesmanId : null,
                          isExpanded: true,
                          hint: const Text('Unassigned'),
                          items: salesmen.map((s) => DropdownMenuItem(value: s.id, child: Text(s.fullName))).toList(),
                          onChanged: isSubmitting ? null : (v) => setState(() => _salesmanId = v),
                        ),
                      ],
                    );
                  },
                ),
              ],
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: isSubmitting ? null : () => Navigator.of(context).pop(false),
          child: const Text('Cancel'),
        ),
        AppButton(
          label: _isEditing ? 'Save Changes' : 'Create Customer',
          isLoading: isSubmitting,
          expand: false,
          onPressed: _submit,
        ),
      ],
    );
  }
}
