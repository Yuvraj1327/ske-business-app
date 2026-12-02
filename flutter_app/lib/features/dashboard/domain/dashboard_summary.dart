import 'package:equatable/equatable.dart';

/// Mirrors GET /dashboard/summary. Money fields arrive as strings (see
/// backend's app/schemas/common.py::money_str) and are parsed to double
/// only for display — the source of truth for the math is always the
/// backend, never recomputed in Flutter.
class DashboardSummary extends Equatable {
  final String rangeKey;
  final DateTime rangeStart;
  final DateTime rangeEnd;
  final int totalCustomers;
  final int salesCount;
  final double salesTotal;
  final double paymentsReceived;
  final double outstandingTotal;
  final double expensesTotal;

  /// True when the figures are limited to the caller's own customers (a salesman).
  final bool scoped;
  final int pendingApprovals;
  final double cashIn;
  final double cashOut;
  final List<DailyPoint> last7Days;
  final List<TopOutstanding> topOutstanding;
  final double returnsTotal;
  final double discountTotal;
  final double shortageTotal;
  final int picklistsCount;
  final int deliveriesTotal;
  final int deliveriesDone;

  const DashboardSummary({
    required this.rangeKey,
    required this.rangeStart,
    required this.rangeEnd,
    required this.totalCustomers,
    required this.salesCount,
    required this.salesTotal,
    required this.paymentsReceived,
    required this.outstandingTotal,
    required this.expensesTotal,
    this.scoped = false,
    this.pendingApprovals = 0,
    this.cashIn = 0,
    this.cashOut = 0,
    this.last7Days = const [],
    this.topOutstanding = const [],
    this.returnsTotal = 0,
    this.discountTotal = 0,
    this.shortageTotal = 0,
    this.picklistsCount = 0,
    this.deliveriesTotal = 0,
    this.deliveriesDone = 0,
  });

  factory DashboardSummary.fromJson(Map<String, dynamic> json) {
    return DashboardSummary(
      rangeKey: json['range_key'] as String,
      rangeStart: DateTime.parse(json['range_start'] as String),
      rangeEnd: DateTime.parse(json['range_end'] as String),
      totalCustomers: json['total_customers'] as int,
      salesCount: json['sales_count'] as int,
      salesTotal: double.parse(json['sales_total'] as String),
      paymentsReceived: double.parse(json['payments_received'] as String),
      outstandingTotal: double.parse(json['outstanding_total'] as String),
      expensesTotal: double.parse(json['expenses_total'] as String),
      scoped: json['scoped'] as bool? ?? false,
      pendingApprovals: json['pending_approvals'] as int? ?? 0,
      cashIn: double.tryParse('${json['cash_in'] ?? 0}') ?? 0,
      cashOut: double.tryParse('${json['cash_out'] ?? 0}') ?? 0,
      last7Days: ((json['last_7_days'] as List?) ?? const [])
          .map((e) => DailyPoint(DateTime.parse(e['day'] as String), double.parse(e['sales'] as String), double.parse(e['collected'] as String)))
          .toList(),
      returnsTotal: double.tryParse('${json['returns_total'] ?? 0}') ?? 0,
      discountTotal: double.tryParse('${json['discount_total'] ?? 0}') ?? 0,
      shortageTotal: double.tryParse('${json['shortage_total'] ?? 0}') ?? 0,
      picklistsCount: json['picklists_count'] as int? ?? 0,
      deliveriesTotal: json['deliveries_total'] as int? ?? 0,
      deliveriesDone: json['deliveries_done'] as int? ?? 0,
      topOutstanding: ((json['top_outstanding'] as List?) ?? const [])
          .map((e) => TopOutstanding(e['customer_id'] as String, e['name'] as String, e['code'] as String?, double.parse(e['outstanding'] as String)))
          .toList(),
    );
  }

  @override
  List<Object?> get props => [
        rangeKey,
        rangeStart,
        rangeEnd,
        totalCustomers,
        salesCount,
        salesTotal,
        paymentsReceived,
        outstandingTotal,
        expensesTotal,
        scoped,
        pendingApprovals,
        cashIn,
        cashOut,
        last7Days,
        topOutstanding,
        returnsTotal,
        discountTotal,
        shortageTotal,
        picklistsCount,
        deliveriesTotal,
        deliveriesDone,
      ];
}

class DailyPoint extends Equatable {
  const DailyPoint(this.day, this.sales, this.collected);
  final DateTime day;
  final double sales;
  final double collected;

  @override
  List<Object?> get props => [day, sales, collected];
}

class TopOutstanding extends Equatable {
  const TopOutstanding(this.customerId, this.name, this.code, this.outstanding);
  final String customerId;
  final String name;
  final String? code;
  final double outstanding;

  @override
  List<Object?> get props => [customerId, name, code, outstanding];
}

enum DashboardDateRange { today, week, month, lastMonth, all, custom }
