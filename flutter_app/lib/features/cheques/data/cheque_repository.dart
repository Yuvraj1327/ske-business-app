import '../../../core/network/api_client.dart';
import '../../../core/utils/json_helpers.dart';
import '../../payments/domain/payment_models.dart';

class ChequeSummary {
  const ChequeSummary(this.counts, this.amounts);
  final Map<String, int> counts;
  final Map<String, double> amounts;
}

class ChequePage {
  const ChequePage({required this.items, required this.total, required this.page, required this.totalPages, required this.summary});
  final List<Payment> items;
  final int total;
  final int page;
  final int totalPages;
  final ChequeSummary summary;
  bool get hasNextPage => page < totalPages;
}

class ChequeRepository {
  ChequeRepository(this._api);
  final ApiClient _api;

  Future<ChequePage> list({String status = 'all', String? search, int page = 1}) async {
    final r = await _api.get<Map<String, dynamic>>('/cheques', queryParameters: {
      'status': status,
      'page': page,
      'page_size': 30,
      if (search != null && search.isNotEmpty) 'search': search,
    });
    final d = r.data!;
    final s = d['summary'] as Map<String, dynamic>;
    const keys = ['received', 'deposited', 'cleared', 'bounced'];
    return ChequePage(
      items: dlist(d['items']).map(Payment.fromJson).toList(),
      total: inum(d['total']),
      page: inum(d['page']),
      totalPages: inum(d['total_pages']),
      summary: ChequeSummary(
        {for (final k in keys) k: inum(s['${k}_count'])},
        {for (final k in keys) k: dnum(s['${k}_amount'])},
      ),
    );
  }

  Future<void> deposit(String paymentId, {String? accountId, DateTime? date}) => _api.post(
        '/cheques/$paymentId/deposit',
        data: {if (accountId != null) 'account_id': accountId, if (date != null) 'deposit_date': isoDate(date)},
      );

  Future<void> clear(String paymentId, {DateTime? date}) =>
      _api.post('/cheques/$paymentId/clear', data: {if (date != null) 'cleared_date': isoDate(date)});

  Future<void> bounce(String paymentId, {DateTime? date, String? note, double fee = 0}) => _api.post(
        '/cheques/$paymentId/bounce',
        data: {
          if (date != null) 'bounce_date': isoDate(date),
          if (note != null && note.isNotEmpty) 'note': note,
          'fee': fee.toStringAsFixed(2),
        },
      );
}
