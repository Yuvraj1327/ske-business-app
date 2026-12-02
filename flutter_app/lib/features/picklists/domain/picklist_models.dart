import 'package:equatable/equatable.dart';

class PicklistCounts extends Equatable {
  final int total;
  final int pending;
  final int cash;
  final int online;
  final int credit;
  final int cheque;
  final int held;

  const PicklistCounts({
    required this.total,
    required this.pending,
    required this.cash,
    required this.online,
    required this.credit,
    this.cheque = 0,
    this.held = 0,
  });

  factory PicklistCounts.fromJson(Map<String, dynamic> json) {
    return PicklistCounts(
      total: json['total'] as int,
      pending: json['pending'] as int,
      cash: json['cash'] as int,
      online: json['online'] as int,
      credit: json['credit'] as int,
      cheque: json['cheque'] as int? ?? 0,
      held: json['held'] as int? ?? 0,
    );
  }

  @override
  List<Object?> get props => [total, pending, cash, online, credit, cheque, held];
}

class Picklist extends Equatable {
  final String id;
  final String picklistNo;
  final String deliveryAgentId;
  final String deliveryAgentName;
  final String? psrRoute;
  final double totalAmount;
  // Totals saved on this picklist's rows per collection mode — what a
  // Settlement Sheet with this Pick Sheet No. starts its amounts from.
  final double cashTotal;
  final double onlineTotal;
  final double creditTotal;
  final double chequeTotal; // sum of the cheque amounts entered
  final DateTime createdAt;
  final PicklistCounts counts;

  /// assigned | dispatched | delivered | submitted | settled
  final String stage;
  final DateTime? deliveryDate;
  final String? warehouse;
  final String? carriedFromId;
  final String? carriedToId;
  final Map<String, dynamic>? settlement;

  const Picklist({
    required this.id,
    required this.picklistNo,
    required this.deliveryAgentId,
    required this.deliveryAgentName,
    this.psrRoute,
    required this.totalAmount,
    this.cashTotal = 0,
    this.onlineTotal = 0,
    this.creditTotal = 0,
    this.chequeTotal = 0,
    required this.createdAt,
    required this.counts,
    this.stage = 'dispatched',
    this.deliveryDate,
    this.warehouse,
    this.carriedFromId,
    this.carriedToId,
    this.settlement,
  });

  factory Picklist.fromJson(Map<String, dynamic> json) {
    return Picklist(
      id: json['id'] as String,
      picklistNo: json['picklist_no'] as String,
      deliveryAgentId: json['delivery_agent_id'] as String,
      deliveryAgentName: json['delivery_agent_name'] as String,
      psrRoute: json['psr_route'] as String?,
      totalAmount: double.parse(json['total_amount'] as String),
      cashTotal: double.parse(json['cash_total'] as String? ?? '0'),
      onlineTotal: double.parse(json['online_total'] as String? ?? '0'),
      creditTotal: double.parse(json['credit_total'] as String? ?? '0'),
      chequeTotal: double.parse(json['cheque_total'] as String? ?? '0'),
      createdAt: DateTime.parse(json['created_at'] as String),
      counts: PicklistCounts.fromJson(json['counts'] as Map<String, dynamic>),
      stage: (json['stage'] as String?) ?? 'dispatched',
      deliveryDate: json['delivery_date'] != null ? DateTime.parse(json['delivery_date'] as String) : null,
      warehouse: json['warehouse'] as String?,
      carriedFromId: json['carried_from_id'] as String?,
      carriedToId: json['carried_to_id'] as String?,
      settlement: json['settlement'] == null ? null : Map<String, dynamic>.from(json['settlement'] as Map),
    );
  }

  @override
  List<Object?> get props =>
      [id, picklistNo, deliveryAgentId, deliveryAgentName, psrRoute, totalAmount, cashTotal, onlineTotal, creditTotal, chequeTotal, createdAt, counts, stage, deliveryDate, warehouse, carriedFromId, carriedToId, settlement];
}

class PicklistItem extends Equatable {
  final String id;
  final int rowNo;
  final String invoiceNumber;
  final String? customerCode;
  final String customerName;
  final String? salesmanLabel;
  final double amountPayable;
  final String? customerId;
  final String? saleId;
  final String status; // pending | cash | online | credit | cheque
  final double chequeAmount; // only non-zero when status == 'cheque'
  final String? creditSalesmanId; // Salesman chosen to handle a Credit row
  final String? creditSalesmanName;
  final DateTime? collectedAt;
  final bool isHeld;
  final bool isCarried;
  final double invoiceAmount;
  final double creditNote;
  final String? salesRoute;
  final DateTime? deliveredAt;
  final double? deliveredLat;
  final double? deliveredLng;

  const PicklistItem({
    required this.id,
    required this.rowNo,
    required this.invoiceNumber,
    this.customerCode,
    required this.customerName,
    this.salesmanLabel,
    required this.amountPayable,
    this.customerId,
    this.saleId,
    required this.status,
    this.chequeAmount = 0,
    this.creditSalesmanId,
    this.creditSalesmanName,
    this.collectedAt,
    this.isHeld = false,
    this.isCarried = false,
    this.invoiceAmount = 0,
    this.creditNote = 0,
    this.salesRoute,
    this.deliveredAt,
    this.deliveredLat,
    this.deliveredLng,
  });

  factory PicklistItem.fromJson(Map<String, dynamic> json) {
    return PicklistItem(
      id: json['id'] as String,
      rowNo: json['row_no'] as int,
      invoiceNumber: json['invoice_number'] as String,
      customerCode: json['customer_code'] as String?,
      customerName: json['customer_name'] as String,
      salesmanLabel: json['salesman_label'] as String?,
      amountPayable: double.parse(json['amount_payable'] as String),
      customerId: json['customer_id'] as String?,
      saleId: json['sale_id'] as String?,
      status: json['status'] as String,
      chequeAmount: double.parse(json['cheque_amount'] as String? ?? '0'),
      creditSalesmanId: json['credit_salesman_id'] as String?,
      creditSalesmanName: json['credit_salesman_name'] as String?,
      collectedAt: json['collected_at'] != null ? DateTime.parse(json['collected_at'] as String) : null,
      isHeld: json['is_held'] as bool? ?? false,
      isCarried: json['is_carried'] as bool? ?? false,
      invoiceAmount: double.tryParse('${json['invoice_amount'] ?? 0}') ?? 0,
      creditNote: double.tryParse('${json['credit_note'] ?? 0}') ?? 0,
      salesRoute: json['sales_route'] as String?,
      deliveredAt: json['delivered_at'] != null ? DateTime.parse(json['delivered_at'] as String) : null,
      deliveredLat: (json['delivered_lat'] as num?)?.toDouble(),
      deliveredLng: (json['delivered_lng'] as num?)?.toDouble(),
    );
  }

  @override
  List<Object?> get props => [
        id,
        rowNo,
        invoiceNumber,
        customerCode,
        customerName,
        salesmanLabel,
        amountPayable,
        customerId,
        saleId,
        status,
        chequeAmount,
        creditSalesmanId,
        creditSalesmanName,
        collectedAt,
        isHeld,
        isCarried,
        invoiceAmount,
        creditNote,
        salesRoute,
        deliveredAt,
        deliveredLat,
        deliveredLng,
      ];
}

class PicklistDetail extends Picklist {
  final List<PicklistItem> items;

  const PicklistDetail({
    required super.id,
    required super.picklistNo,
    required super.deliveryAgentId,
    required super.deliveryAgentName,
    super.psrRoute,
    required super.totalAmount,
    super.cashTotal,
    super.onlineTotal,
    super.creditTotal,
    super.chequeTotal,
    required super.createdAt,
    required super.counts,
    super.stage,
    super.deliveryDate,
    super.warehouse,
    super.carriedFromId,
    super.carriedToId,
    super.settlement,
    required this.items,
  });

  factory PicklistDetail.fromJson(Map<String, dynamic> json) {
    final base = Picklist.fromJson(json);
    return PicklistDetail(
      id: base.id,
      picklistNo: base.picklistNo,
      deliveryAgentId: base.deliveryAgentId,
      deliveryAgentName: base.deliveryAgentName,
      psrRoute: base.psrRoute,
      totalAmount: base.totalAmount,
      cashTotal: base.cashTotal,
      onlineTotal: base.onlineTotal,
      creditTotal: base.creditTotal,
      chequeTotal: base.chequeTotal,
      createdAt: base.createdAt,
      counts: base.counts,
      stage: base.stage,
      deliveryDate: base.deliveryDate,
      warehouse: base.warehouse,
      carriedFromId: base.carriedFromId,
      carriedToId: base.carriedToId,
      settlement: base.settlement,
      items: (json['items'] as List).map((e) => PicklistItem.fromJson(e as Map<String, dynamic>)).toList(),
    );
  }
}
