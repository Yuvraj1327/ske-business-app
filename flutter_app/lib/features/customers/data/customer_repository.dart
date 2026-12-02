import '../../../core/network/api_client.dart';
import '../../../shared_models/page.dart';
import '../domain/customer_models.dart';

class CustomerRepository {
  CustomerRepository(this._apiClient);

  final ApiClient _apiClient;

  Future<Page<Customer>> listCustomers({
    int page = 1,
    int pageSize = 20,
    String? search,
    bool? isActive,
    bool outstandingOnly = false,
    bool creditOnly = false,
  }) async {
    final response = await _apiClient.get<Map<String, dynamic>>(
      '/customers',
      queryParameters: {
        'page': page,
        'page_size': pageSize,
        if (search != null && search.isNotEmpty) 'search': search,
        if (isActive != null) 'is_active': isActive,
        if (outstandingOnly) 'outstanding_only': true,
        if (creditOnly) 'credit_only': true,
      },
    );
    return Page.fromJson(response.data!, Customer.fromJson);
  }

  Future<Customer> getCustomer(String id) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/customers/$id');
    return Customer.fromJson(response.data!);
  }

  /// Settlement Sheet's "Customer Code" search + autofill. Throws a
  /// [Failure] with code 'NOT_FOUND' (mapped from the backend's 404 — see
  /// api/v1/customers.py::lookup_customer_by_code) when no customer has
  /// this code; callers use that specifically to offer "create a new
  /// customer with this code" rather than treating it as a generic error.
  Future<Customer> lookupByCode(String externalCode) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/customers/lookup/$externalCode');
    return Customer.fromJson(response.data!);
  }

  /// Settlement Sheet's "Customer Code" search, relaxed to match on just
  /// the end of the code (e.g. the last 6 digits) instead of requiring the
  /// full code — see api/v1/customers.py::search_customers_by_code. A full
  /// code still matches (it's just the extreme case of a suffix match), so
  /// this covers both.
  Future<List<Customer>> searchByCode(String code) async {
    final response = await _apiClient.get<List<dynamic>>(
      '/customers/search-by-code',
      queryParameters: {'code': code},
    );
    return response.data!.map((e) => Customer.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<Customer> createCustomer({
    required String name,
    String? phone,
    String? email,
    String? address,
    String? gstNumber,
    String? externalCode,
    String? assignedSalesmanId,
    Map<String, dynamic>? extra,
  }) async {
    final response = await _apiClient.post<Map<String, dynamic>>(
      '/customers',
      data: {
        'name': name,
        if (phone != null && phone.isNotEmpty) 'phone': phone,
        if (email != null && email.isNotEmpty) 'email': email,
        if (address != null && address.isNotEmpty) 'address': address,
        if (gstNumber != null && gstNumber.isNotEmpty) 'gst_number': gstNumber,
        if (externalCode != null && externalCode.isNotEmpty) 'external_code': externalCode,
        if (assignedSalesmanId != null) 'assigned_salesman_id': assignedSalesmanId,
        if (extra != null) ...extra,
      },
    );
    return Customer.fromJson(response.data!);
  }

  Future<Customer> updateCustomer({
    required String id,
    String? name,
    String? phone,
    String? email,
    String? address,
    String? gstNumber,
    bool? isActive,
    Map<String, dynamic>? extra,
  }) async {
    final response = await _apiClient.patch<Map<String, dynamic>>(
      '/customers/$id',
      data: {
        if (name != null) 'name': name,
        if (phone != null) 'phone': phone,
        if (email != null) 'email': email,
        if (address != null) 'address': address,
        if (gstNumber != null) 'gst_number': gstNumber,
        if (isActive != null) 'is_active': isActive,
        if (extra != null) ...extra,
      },
    );
    return Customer.fromJson(response.data!);
  }

  Future<CustomerOutstanding> getOutstanding(String id) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/customers/$id/outstanding');
    return CustomerOutstanding.fromJson(response.data!);
  }

  Future<CustomerLedger> getLedger(String id) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/customers/$id/ledger');
    return CustomerLedger.fromJson(response.data!);
  }

  /// Bills and sales to this outlet for each of the last 6 months.
  Future<List<Map<String, dynamic>>> salesByMonth(String id) async {
    final response = await _apiClient.get<List<dynamic>>('/customers/$id/sales-by-month');
    return response.data!.map((e) => Map<String, dynamic>.from(e as Map)).toList();
  }
}
