import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'widget_test.dart' show FakeApi, Memory, paired;

class _Api extends FakeApi {
  _Api(super.memory);
  final keys = <String>[];
  bool drop = true;
  bool deleted = false;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path != '/v1/shop-comparisons') {
      return super.call(origin, method, path, token: token, body: body);
    }
    expect(method, 'POST');
    expect(body!.keys, ['request_key']);
    keys.add(body['request_key'] as String);
    if (deleted) throw const Problem('삭제된 작업', 410);
    if (drop) throw const SocketException('lost reply');
    return {
      'coupang': '00000000-0000-4000-8000-000000000001',
      'toss': '00000000-0000-4000-8000-000000000002',
    };
  }
}

void main() {
  test('deletion clears the durable retry and surfaces its status', () async {
    final memory = Memory(), api = _Api(memory)..deleted = true;
    final desk = await paired(memory, api);
    await expectLater(
      desk.createShopComparison(Desk.key()),
      throwsA(isA<Problem>().having((e) => e.status, 'status', 410)),
    );
    expect(desk.pendingShopComparisonKey, isNull);
  });
  test(
    'an interrupted two-store request reuses its key across restart',
    () async {
      final memory = Memory(), api = _Api(memory);
      final desk = await paired(memory, api);
      final key = Desk.key();
      await expectLater(
        desk.createShopComparison(key),
        throwsA(isA<Problem>()),
      );
      final restarted = Desk(api, memory);
      expect(await restarted.start(), true);
      expect(restarted.pendingShopComparisonKey, key);
      api.drop = false;
      final pair = await restarted.createShopComparison(Desk.key());
      expect(api.keys, [key, key]);
      expect(pair.coupang, isNot(pair.toss));
      final reopened = Desk(api, memory);
      expect(await reopened.start(), true);
      expect(reopened.pendingShopComparisonKey, isNull);
      expect(reopened.lastShopComparison, pair);
    },
  );
}
