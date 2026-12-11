import 'package:flutter/widgets.dart';

/// Nothing to show: this server never makes the app wait for a shared Chrome.
List<Widget> browserTurnNote({
  required int? position,
  required bool cancelled,
  required VoidCallback onCancel,
}) =>
    const [];
