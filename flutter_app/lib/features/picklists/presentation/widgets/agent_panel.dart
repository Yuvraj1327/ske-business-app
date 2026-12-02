import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:geolocator/geolocator.dart';

import '../../../../app/theme/app_colors.dart';
import '../../../../app/theme/app_text_styles.dart';
import '../../../../core/auth/auth_state.dart';
import '../../../../core/utils/formatters.dart';
import '../../../../core/utils/json_helpers.dart';

final myAgentAccountProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final r = await ref.watch(apiClientProvider).get<Map<String, dynamic>>('/agents/me/account');
  return Map<String, dynamic>.from(r.data!);
});

/// Delivery-agent extras on the Picklists list: "Your balance" (shortage
/// account) and an opt-in "Share my location" switch. Location is only sent
/// while the switch is on and the app is open.
class AgentPanel extends ConsumerStatefulWidget {
  const AgentPanel({super.key});

  @override
  ConsumerState<AgentPanel> createState() => _AgentPanelState();
}

class _AgentPanelState extends ConsumerState<AgentPanel> {
  StreamSubscription<Position>? _sub;
  bool _sharing = false;
  String? _error;
  DateTime? _lastSent;
  Position? _lastPos;

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }

  Future<void> _toggle(bool on) async {
    if (!on) {
      await _sub?.cancel();
      _sub = null;
      try {
        await ref.read(apiClientProvider).delete('/agents/me/location');
      } catch (_) {}
      setState(() => _sharing = false);
      return;
    }
    try {
      if (!await Geolocator.isLocationServiceEnabled()) throw 'Location is switched off on this device.';
      var permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.denied) permission = await Geolocator.requestPermission();
      if (permission == LocationPermission.denied || permission == LocationPermission.deniedForever) {
        throw 'Location permission is blocked. Allow location for this app in your phone settings.';
      }
      _sub = Geolocator.getPositionStream(locationSettings: const LocationSettings(accuracy: LocationAccuracy.high, distanceFilter: 50)).listen(_send, onError: (_) {});
      final first = await Geolocator.getCurrentPosition();
      await _send(first);
      setState(() {
        _sharing = true;
        _error = null;
      });
    } catch (e) {
      setState(() {
        _sharing = false;
        _error = e.toString();
      });
    }
  }

  Future<void> _send(Position pos) async {
    final now = DateTime.now();
    // Don't flood the server: at most once every 2 minutes unless moved 100 m.
    if (_lastSent != null && now.difference(_lastSent!).inSeconds < 120 && _lastPos != null && Geolocator.distanceBetween(_lastPos!.latitude, _lastPos!.longitude, pos.latitude, pos.longitude) < 100) return;
    _lastSent = now;
    _lastPos = pos;
    try {
      await ref.read(apiClientProvider).post('/agents/me/location', data: {'lat': pos.latitude, 'lng': pos.longitude, 'accuracy': pos.accuracy.round()});
      if (mounted) setState(() {});
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final account = ref.watch(myAgentAccountProvider).valueOrNull;
    final due = account == null ? 0.0 : dnum(account['balance_due']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Card(
          child: SwitchListTile(
            secondary: const Icon(Icons.my_location_outlined),
            title: const Text('Share my location'),
            subtitle: Text(_error ?? (_sharing ? 'On. Your manager can see where you are while this app is open.${_lastSent != null ? ' Last sent ${Formatters.dateTime(_lastSent!)}.' : ''}' : 'Off. Turn on so the office can see you on the map.')),
            value: _sharing,
            onChanged: _toggle,
          ),
        ),
        if (account != null)
          Card(
            child: ListTile(
              leading: Icon(Icons.account_balance_wallet_outlined, color: due > 0 ? AppColors.error : AppColors.success),
              title: Text(due > 0 ? 'You owe the office ${Formatters.currency(due)}' : (due < 0 ? 'The office owes you ${Formatters.currency(-due)}' : 'Nothing due')),
              subtitle: const Text('Shortage assigned to you after settlements, less what you have paid back.', style: AppTextStyles.caption),
            ),
          ),
      ],
    );
  }
}
