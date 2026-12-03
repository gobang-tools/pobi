import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:pobi_mobile/contest_feed.dart';
import 'package:pobi_mobile/shopping_rankings.dart';

String _short(String value, int limit) {
  final clean = value.replaceAll(RegExp(r'[\x00-\x1f\x7f\s]+'), ' ').trim();
  return String.fromCharCodes(clean.runes.take(limit));
}

String _ref(String value) => sha256.convert(utf8.encode(value)).toString();

Map<String, Object?> shoppingFacts(ShoppingStore store, ShoppingList list) => {
  'source': store.address,
  'basis': store.heading,
  'description': store.description,
  if (list.basisDate != null) 'basisDate': list.basisDate,
  'items': [
    for (final (index, item) in list.items.take(10).indexed)
      {
        'name': _short(item.name, 180),
        'ref': _ref(item.name),
        if (item.rank != null) 'rank': item.rank,
        if (item.rank == null) 'listingOrder': index + 1,
      },
  ],
};

Map<String, Object?> contestFacts(
  List<AiContest> feed,
  DateTime now, {
  Set<String> requested = const {},
}) {
  final active = feed.where((entry) => !entry.isClosed(now)).toList();
  active.sort((a, b) {
    final aDue = a.nextDeadline(now), bDue = b.nextDeadline(now);
    if (aDue == null) return bDue == null ? a.title.compareTo(b.title) : 1;
    return bDue == null ? -1 : aDue.compareTo(bDue);
  });
  final entries = requested.isEmpty
      ? active.take(5)
      : active.where((entry) => requested.contains(_ref(entry.url)));
  return {
    'source': contestDirectory,
    'domesticDirectory': daconDirectory,
    'activeCount': active.length,
    'items': [
      for (final entry in entries)
        {
          'ref': _ref(entry.url),
          'title': _short(entry.title, 160),
          'summary': _short(entry.summary, 180),
          'status': entry.status(now),
          'deadlines': entry.deadlineLines,
          'source': entry.url,
        },
    ],
  };
}

Future<void> main(List<String> args) async {
  if (args.length != 1 || !{'naver', 'coupang', 'contests'}.contains(args[0])) {
    exitCode = 64;
    return;
  }
  try {
    final Map<String, Object?> facts;
    if (args.single == 'contests') {
      final refs = Platform.environment['POBI_CHAT_SELECTION'];
      final requested = refs == null ? <String>{} : refs.split(',').toSet();
      if (requested.length > 3 ||
          requested.any((ref) => !RegExp(r'^[a-f0-9]{64}$').hasMatch(ref))) {
        exitCode = 64;
        return;
      }
      final feed = await loadContestFeed();
      facts = contestFacts(feed, DateTime.now().toUtc(), requested: requested);
    } else {
      final store = ShoppingStore.values.byName(args.single);
      final list = await ShoppingCatalog.shared.load(store);
      if (list == null) throw const FormatException('Unavailable');
      facts = shoppingFacts(store, list);
    }
    final bytes = utf8.encode(jsonEncode(facts));
    if (bytes.length > 16 * 1024) throw const FormatException('Too large');
    stdout.add(bytes);
  } catch (_) {
    exitCode = 69;
  }
}
