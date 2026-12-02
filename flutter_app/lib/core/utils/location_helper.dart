import 'package:geolocator/geolocator.dart';

typedef GeoFix = ({double lat, double lng, int accuracy});

/// Best-effort current position: never throws and never blocks for long. Returns
/// null when location is switched off, permission is denied or it times out
/// (the delivery is still recorded, just without a map stamp).
Future<GeoFix?> currentPosition({Duration timeout = const Duration(seconds: 6)}) async {
  try {
    if (!await Geolocator.isLocationServiceEnabled()) return null;
    var permission = await Geolocator.checkPermission();
    if (permission == LocationPermission.denied) permission = await Geolocator.requestPermission();
    if (permission == LocationPermission.denied || permission == LocationPermission.deniedForever) return null;
    final pos = await Geolocator.getCurrentPosition(
      locationSettings: LocationSettings(accuracy: LocationAccuracy.high, timeLimit: timeout),
    );
    return (lat: pos.latitude, lng: pos.longitude, accuracy: pos.accuracy.round());
  } catch (_) {
    return null;
  }
}
