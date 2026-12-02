/// Small helpers for reading the backend's JSON (money arrives as strings).
double dnum(dynamic v) => v == null ? 0 : (v is num ? v.toDouble() : double.tryParse(v.toString()) ?? 0);

int inum(dynamic v) => v == null ? 0 : (v is int ? v : (v is num ? v.toInt() : int.tryParse(v.toString()) ?? 0));

String? dstr(dynamic v) => v?.toString();

DateTime? ddate(dynamic v) => v == null ? null : DateTime.tryParse(v.toString());

List<Map<String, dynamic>> dlist(dynamic v) =>
    (v as List? ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();

/// `yyyy-MM-dd` for query strings / request bodies.
String isoDate(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

/// `yyyy-MM` for month pickers.
String isoMonth(DateTime d) => '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}';
