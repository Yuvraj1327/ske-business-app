import 'package:dio/dio.dart';

import '../../../core/network/api_client.dart';
import '../../../shared_models/page.dart';
import '../domain/import_models.dart';

class ImportRepository {
  ImportRepository(this._apiClient);

  final ApiClient _apiClient;

  /// Uploads the file and returns immediately with a 'queued' job — actual
  /// parsing happens server-side in a background task. Poll [getJob] for
  /// progress, or just re-fetch [listJobs]. `deliveryAgentId` is required
  /// (validated server-side) when `entityType == 'picklists'`.
  Future<ImportJob> uploadFile({
    required String entityType,
    required List<int> fileBytes,
    required String fileName,
    String? deliveryAgentId,
    bool dispatchNow = true,
    Map<String, dynamic>? extraFields,
  }) async {
    final formData = FormData.fromMap({
      'entity_type': entityType,
      'file': MultipartFile.fromBytes(fileBytes, filename: fileName),
      if (deliveryAgentId != null) 'delivery_agent_id': deliveryAgentId,
      'dispatch_now': dispatchNow.toString(),
      if (extraFields != null) ...extraFields,
    });
    final response = await _apiClient.post<Map<String, dynamic>>('/imports/upload', data: formData);
    return ImportJob.fromJson(response.data!);
  }

  Future<Page<ImportJob>> listJobs({int page = 1, int pageSize = 20}) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/imports', queryParameters: {'page': page, 'page_size': pageSize});
    return Page.fromJson(response.data!, ImportJob.fromJson);
  }

  Future<ImportJob> getJob(String jobId) async {
    final response = await _apiClient.get<Map<String, dynamic>>('/imports/$jobId');
    return ImportJob.fromJson(response.data!);
  }

  Future<Page<ImportJobRow>> getJobRows(String jobId, {String? status}) async {
    final response = await _apiClient.get<Map<String, dynamic>>(
      '/imports/$jobId/rows',
      queryParameters: {'page_size': 100, if (status != null) 'status': status},
    );
    return Page.fromJson(response.data!, ImportJobRow.fromJson);
  }

  /// Deletes only the history/log entry — never the business data (customers,
  /// sales, picklists, ...) that import created. See the backend's
  /// ImportService.delete_job docstring for the exact behavior.
  Future<void> deleteJob(String jobId) async {
    await _apiClient.delete('/imports/$jobId');
  }

  /// Reads an item-level Excel file and suggests how its columns map to
  /// customer / product / quantity / rate. Nothing is saved.
  Future<Map<String, dynamic>> previewItemList(List<int> bytes, String fileName, {String? sheet}) async {
    final response = await _apiClient.post<Map<String, dynamic>>(
      '/imports/picklist-preview',
      data: FormData.fromMap({'file': MultipartFile.fromBytes(bytes, filename: fileName), if (sheet != null) 'sheet': sheet}),
    );
    return Map<String, dynamic>.from(response.data!);
  }
}
