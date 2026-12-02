import 'package:equatable/equatable.dart';

class ChequeDetail extends Equatable {
  final String chequeNumber;
  final DateTime chequeDate;
  final String bankName;
  final DateTime? clearedDate;

  /// received | deposited | cleared | bounced (cheque register lifecycle)
  final String chequeStatus;
  final DateTime? depositDate;
  final String? depositAccountName;
  final DateTime? bounceDate;
  final String? bounceNote;
  final double bounceFee;
  final bool isPostDated;

  const ChequeDetail({
    required this.chequeNumber,
    required this.chequeDate,
    required this.bankName,
    this.clearedDate,
    this.chequeStatus = 'received',
    this.depositDate,
    this.depositAccountName,
    this.bounceDate,
    this.bounceNote,
    this.bounceFee = 0,
    this.isPostDated = false,
  });

  factory ChequeDetail.fromJson(Map<String, dynamic> json) {
    return ChequeDetail(
      chequeNumber: json['cheque_number'] as String,
      chequeDate: DateTime.parse(json['cheque_date'] as String),
      bankName: json['bank_name'] as String,
      clearedDate: json['cleared_date'] != null ? DateTime.parse(json['cleared_date'] as String) : null,
      chequeStatus: (json['cheque_status'] as String?) ?? 'received',
      depositDate: json['deposit_date'] != null ? DateTime.parse(json['deposit_date'] as String) : null,
      depositAccountName: json['deposit_account_name'] as String?,
      bounceDate: json['bounce_date'] != null ? DateTime.parse(json['bounce_date'] as String) : null,
      bounceNote: json['bounce_note'] as String?,
      bounceFee: double.tryParse('${json['bounce_fee'] ?? 0}') ?? 0,
      isPostDated: (json['is_post_dated'] as bool?) ?? false,
    );
  }

  @override
  List<Object?> get props =>
      [chequeNumber, chequeDate, bankName, clearedDate, chequeStatus, depositDate, depositAccountName, bounceDate, bounceNote, bounceFee, isPostDated];
}

/// One invoice a payment was applied to (pay-against-bills).
class PaymentBill extends Equatable {
  final String saleId;
  final String? invoiceNumber;
  final double amount;

  const PaymentBill({required this.saleId, this.invoiceNumber, required this.amount});

  factory PaymentBill.fromJson(Map<String, dynamic> json) => PaymentBill(
        saleId: json['sale_id'] as String,
        invoiceNumber: json['invoice_number'] as String?,
        amount: double.parse(json['amount'] as String),
      );

  @override
  List<Object?> get props => [saleId, invoiceNumber, amount];
}

class Payment extends Equatable {
  final String id;
  final String customerId;
  final String customerName;
  final String? saleId;
  final double amount;
  final String paymentMethod; // cash | upi | bank_transfer | cheque
  final DateTime paymentDate;
  /// pending (cheque not yet cleared) | cleared | cancelled | awaiting_approval | rejected | bounced
  final String status;
  final String? notes;
  final ChequeDetail? chequeDetail;
  final String? receivedByName;
  final String? approvedByName;
  final String? approvalNote;
  final List<PaymentBill> bills;

  const Payment({
    required this.id,
    required this.customerId,
    required this.customerName,
    this.saleId,
    required this.amount,
    required this.paymentMethod,
    required this.paymentDate,
    required this.status,
    this.notes,
    this.chequeDetail,
    this.receivedByName,
    this.approvedByName,
    this.approvalNote,
    this.bills = const [],
  });

  factory Payment.fromJson(Map<String, dynamic> json) {
    return Payment(
      id: json['id'] as String,
      customerId: json['customer_id'] as String,
      customerName: json['customer_name'] as String,
      saleId: json['sale_id'] as String?,
      amount: double.parse(json['amount'] as String),
      paymentMethod: json['payment_method'] as String,
      paymentDate: DateTime.parse(json['payment_date'] as String),
      status: json['status'] as String,
      notes: json['notes'] as String?,
      chequeDetail: json['cheque_detail'] != null ? ChequeDetail.fromJson(json['cheque_detail'] as Map<String, dynamic>) : null,
      receivedByName: json['received_by_name'] as String?,
      approvedByName: json['approved_by_name'] as String?,
      approvalNote: json['approval_note'] as String?,
      bills: ((json['bills'] as List?) ?? const []).map((e) => PaymentBill.fromJson(e as Map<String, dynamic>)).toList(),
    );
  }

  @override
  List<Object?> get props =>
      [id, customerId, customerName, saleId, amount, paymentMethod, paymentDate, status, notes, chequeDetail, receivedByName, approvedByName, approvalNote, bills];
}
