import 'package:equatable/equatable.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../../core/auth/auth_state.dart';
import '../../../../core/errors/failure.dart';
import '../../../../shared_models/page.dart';
import '../../data/payment_repository.dart';
import '../../domain/payment_models.dart';

final paymentRepositoryProvider = Provider<PaymentRepository>((ref) {
  return PaymentRepository(ref.watch(apiClientProvider));
});

class PaymentsFilter extends Equatable {
  final String? customerId;
  final String? status;
  final int page;

  const PaymentsFilter({this.customerId, this.status, this.page = 1});

  PaymentsFilter copyWith({String? customerId, String? status, bool clearStatus = false, int? page}) => PaymentsFilter(
        customerId: customerId ?? this.customerId,
        status: clearStatus ? null : (status ?? this.status),
        page: page ?? this.page,
      );

  @override
  List<Object?> get props => [customerId, status, page];
}

final paymentsFilterProvider = StateProvider.autoDispose<PaymentsFilter>((ref) => const PaymentsFilter());

final paymentsListProvider = FutureProvider.autoDispose<Page<Payment>>((ref) {
  final filter = ref.watch(paymentsFilterProvider);
  final repo = ref.watch(paymentRepositoryProvider);
  return repo.listPayments(page: filter.page, customerId: filter.customerId, status: filter.status);
});

/// Payments for a single customer's detail page (Payment History tab).
final customerPaymentsProvider = FutureProvider.autoDispose.family<Page<Payment>, String>((ref, customerId) {
  return ref.watch(paymentRepositoryProvider).listPayments(customerId: customerId, pageSize: 50);
});

/// Pending cheques awaiting clear/bounce — used by the Cheque Tracker view.
final pendingChequesProvider = FutureProvider.autoDispose<Page<Payment>>((ref) {
  return ref.watch(paymentRepositoryProvider).listPayments(paymentMethod: 'cheque', status: 'pending', pageSize: 50);
});

class PaymentMutationController extends AsyncNotifier<void> {
  @override
  Future<void> build() async {}

  Future<Payment?> createPayment({
    required String customerId,
    String? saleId,
    required double amount,
    required String paymentMethod,
    String? notes,
    String? chequeNumber,
    DateTime? chequeDate,
    String? bankName,
    List<Map<String, dynamic>>? bills,
    bool autoAllocate = false,
  }) async {
    state = const AsyncLoading();
    try {
      final payment = await ref.read(paymentRepositoryProvider).createPayment(
            customerId: customerId,
            saleId: saleId,
            amount: amount,
            paymentMethod: paymentMethod,
            notes: notes,
            chequeNumber: chequeNumber,
            chequeDate: chequeDate,
            bankName: bankName,
            bills: bills,
            autoAllocate: autoAllocate,
          );
      ref.invalidate(paymentsListProvider);
      ref.invalidate(pendingChequesProvider);
      state = const AsyncData(null);
      return payment;
    } on Failure catch (f) {
      state = AsyncError(f, StackTrace.current);
      return null;
    } catch (e) {
      state = AsyncError(Failure.unknown(e.toString()), StackTrace.current);
      return null;
    }
  }

  Future<bool> approve(String paymentId) => _simple(() => ref.read(paymentRepositoryProvider).approve(paymentId));

  Future<bool> reject(String paymentId, {String? note}) =>
      _simple(() => ref.read(paymentRepositoryProvider).reject(paymentId, note: note));

  Future<bool> _simple(Future<dynamic> Function() action) async {
    state = const AsyncLoading();
    try {
      await action();
      ref.invalidate(paymentsListProvider);
      ref.invalidate(pendingChequesProvider);
      ref.invalidate(pendingApprovalCountProvider);
      state = const AsyncData(null);
      return true;
    } on Failure catch (f) {
      state = AsyncError(f, StackTrace.current);
      return false;
    } catch (e) {
      state = AsyncError(Failure.unknown(e.toString()), StackTrace.current);
      return false;
    }
  }

  Future<bool> updateChequeStatus(String paymentId, String status) async {
    state = const AsyncLoading();
    try {
      await ref.read(paymentRepositoryProvider).updateChequeStatus(paymentId, status);
      ref.invalidate(paymentsListProvider);
      ref.invalidate(pendingChequesProvider);
      state = const AsyncData(null);
      return true;
    } on Failure catch (f) {
      state = AsyncError(f, StackTrace.current);
      return false;
    } catch (e) {
      state = AsyncError(Failure.unknown(e.toString()), StackTrace.current);
      return false;
    }
  }
}

/// Number of salesman collections waiting for approval (approvers only).
final pendingApprovalCountProvider = FutureProvider.autoDispose<int>((ref) {
  return ref.watch(paymentRepositoryProvider).pendingApprovalCount();
});

final paymentMutationControllerProvider = AsyncNotifierProvider<PaymentMutationController, void>(
  PaymentMutationController.new,
);
