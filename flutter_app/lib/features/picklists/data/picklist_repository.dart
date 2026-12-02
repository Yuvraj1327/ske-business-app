import '../../../core/network/api_client.dart';
import '../../../shared_models/page.dart';
import '../domain/picklist_models.dart';

class PicklistRepository {
  PicklistRepository(this._apiClient);

  final ApiClient _apiClient;

  Future<Page<Picklist>> listPicklists({int page = 1, int pageSize = 20}) async {
    final response = await _apiClient.get<Map<String, dynamic>>(
      '/picklists',
      queryParameters: {'page': page, 'page_size': pageSize},
    );
    return Page.fromJson(response.data!, Picklist.fromJson);
  }

  Future<PicklistDetail> getPicklist(String id) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/picklists/$id');
    return PicklistDetail.fromJson(response.data!);
  }

  /// [chequeAmount] is required by the backend when [status] is 'cheque',
  /// [salesmanId] when it is 'credit'.
  Future<PicklistItem> confirmItem(
    String itemId,
    String status, {
    double? chequeAmount,
    String? salesmanId,
    double? lat,
    double? lng,
    int? accuracy,
  }) async {
    final response = await _apiClient.patch<Map<String, dynamic>>(
      '/picklists/items/$itemId/confirm',
      data: {
        'status': status,
        if (chequeAmount != null) 'cheque_amount': chequeAmount.toStringAsFixed(2),
        if (salesmanId != null) 'salesman_id': salesmanId,
        if (lat != null && lng != null) ...{'lat': lat, 'lng': lng, if (accuracy != null) 'accuracy': accuracy},
      },
    );
    return PicklistItem.fromJson(response.data!);
  }

  // ---- delivery stages (see backend DeliveryService) ----
  Future<PicklistDetail> _stage(String id, String action, [Map<String, dynamic>? body]) async {
    final response = await _apiClient.post<Map<String, dynamic>>('/picklists/$id/$action', data: body ?? {});
    return PicklistDetail.fromJson(response.data!);
  }

  Future<PicklistDetail> dispatch(String id) => _stage(id, 'dispatch');
  Future<PicklistDetail> finishDeliveries(String id) => _stage(id, 'finish-deliveries');
  Future<PicklistDetail> submitAccounts(String id, {Map<String, int>? denominations}) =>
      _stage(id, 'submit-accounts', {if (denominations != null) 'denominations': denominations});
  Future<PicklistDetail> settle(String id, Map<String, dynamic> body) => _stage(id, 'settle', body);
  Future<PicklistDetail> undoSettle(String id) => _stage(id, 'undo-settle');

  Future<PicklistItem> setHold(String itemId, bool hold) async {
    final response = await _apiClient.patch<Map<String, dynamic>>('/picklists/items/$itemId/hold', data: {'hold': hold});
    return PicklistItem.fromJson(response.data!);
  }

  /// Bill QR scan (or a typed invoice number). Returns (alreadyDelivered, item).
  Future<(bool, PicklistItem)> scan(String picklistId, String code, {double? lat, double? lng, int? accuracy}) async {
    final response = await _apiClient.post<Map<String, dynamic>>(
      '/picklists/$picklistId/scan',
      data: {'code': code, if (lat != null && lng != null) ...{'lat': lat, 'lng': lng, if (accuracy != null) 'accuracy': accuracy}},
    );
    return (response.data!['already_delivered'] as bool, PicklistItem.fromJson(response.data!['item'] as Map<String, dynamic>));
  }
}
