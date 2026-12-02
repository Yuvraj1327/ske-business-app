import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../errors/failure.dart';
import 'error_view.dart';
import 'loading_view.dart';

/// Renders an [AsyncValue] with the app's standard loading / error states so
/// every screen handles them the same way.
class AsyncView<T> extends StatelessWidget {
  const AsyncView({super.key, required this.value, required this.builder, this.onRetry});

  final AsyncValue<T> value;
  final Widget Function(T data) builder;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    return value.when(
      loading: () => const LoadingView(),
      error: (e, _) => ErrorView(failure: e is Failure ? e : Failure.unknown(e.toString()), onRetry: onRetry),
      data: builder,
    );
  }
}

/// Runs an API action, then shows a success / error snackbar. Returns true on
/// success. Keeps screens free of repeated try/catch + snackbar code.
Future<bool> runAction(BuildContext context, Future<void> Function() action, {String? success}) async {
  final messenger = ScaffoldMessenger.of(context);
  final errorColor = Theme.of(context).colorScheme.error;
  try {
    await action();
    if (success != null) messenger.showSnackBar(SnackBar(content: Text(success)));
    return true;
  } on Failure catch (f) {
    messenger.showSnackBar(SnackBar(content: Text(f.message), backgroundColor: errorColor));
  } catch (e) {
    messenger.showSnackBar(SnackBar(content: Text(Failure.unknown(e.toString()).message), backgroundColor: errorColor));
  }
  return false;
}
