import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/popular_products.dart';
import 'package:pobi_mobile/shopping_interests.dart';
import 'package:pobi_mobile/shopping_rankings.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('pobi/shopping');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  String? disk;
  late List<MethodCall> calls;
  bool failWrites = false;
  setUp(() {
    disk = null;
    calls = [];
    failWrites = false;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'readShoppingInterests') return disk;
      if (call.method == 'writeShoppingInterests') {
        if (failWrites) throw PlatformException(code: 'storage');
        disk = call.arguments as String;
        return null;
      }
      throw MissingPluginException(call.method);
    });
  });
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  Future<void> home(WidgetTester tester, ShoppingCatalog catalog) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: PopularProductsEntry(
              key: UniqueKey(),
              interests: ShoppingInterests(),
              catalog: catalog,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  ShoppingList sample(ShoppingStore store) => store == ShoppingStore.naver
      ? (
          basisDate: '11.24.',
          items: [(name: '캠핑 의자', rank: 2), (name: '블루투스 스피커', rank: 3)],
        )
      : (basisDate: null, items: [(name: '캠핑 랜턴', rank: null)]);

  Future<void> tap(WidgetTester tester, Finder control) async {
    await tester.ensureVisible(control);
    await tester.tap(control);
    await tester.pumpAndSettle();
  }

  testWidgets(
    'saved home exposes separate accessibility actions for rankings, keyword and removal',
    (tester) async {
      final catalog = ShoppingCatalog(fetch: (store) async => sample(store));
      await tester.pumpWidget(
        MaterialApp(
          theme: ThemeData(platform: TargetPlatform.iOS),
          home: Scaffold(
            body: ListView(
              children: [
                PopularProductsEntry(
                  interests: ShoppingInterests(),
                  catalog: catalog,
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tap(tester, find.text('인기 상품'));
      await tap(tester, find.byTooltip('캠핑 의자 저장'));
      await tap(tester, find.byType(BackButton));

      final rankings = find.semantics.byLabel(
        RegExp(r'^인기 상품\n네이버 스마트스토어 · 쿠팡 베스트 어워즈$'),
      );
      final keyword = find.semantics.byLabel(RegExp(r'^관심어 추가$'));
      final remove = find.semantics.byPredicate(
        (n) => n.label == '캠핑 의자 저장 해제' || n.tooltip == '캠핑 의자 저장 해제',
      );
      for (final control in [rankings, keyword, remove]) {
        expect(control, findsOne);
        expect(control.evaluate().single.flagsCollection.isButton, isTrue);
      }
      expect({
        for (final control in [rankings, keyword, remove])
          control.evaluate().single.id,
      }, hasLength(3));
      tester.semantics.tap(rankings);
      await tester.pumpAndSettle();
      expect(find.text('네이버플러스 스토어 · 많이 구매한 BEST'), findsOneWidget);
      await tap(tester, find.byType(BackButton));
      tester.semantics.tap(keyword);
      await tester.pumpAndSettle();
      expect(find.byType(TextField), findsOneWidget);
      await tap(tester, find.text('취소'));
      tester.semantics.tap(remove);
      await tester.pumpAndSettle();
      expect(find.text('캠핑 의자'), findsNothing);
    },
  );

  testWidgets(
    'saves both source rows, shows names offline after restart and can remove one',
    (tester) async {
      final catalog = ShoppingCatalog(fetch: (store) async => sample(store));
      await home(tester, catalog);
      expect(find.text('내 관심 상품'), findsOneWidget);
      await tap(tester, find.text('인기 상품'));
      await tap(tester, find.byTooltip('캠핑 의자 저장'));
      expect(find.byTooltip('캠핑 의자 저장 해제'), findsOneWidget);
      await tap(tester, find.text('쿠팡'));
      await tap(tester, find.byTooltip('캠핑 랜턴 저장'));
      await tap(tester, find.byType(BackButton));
      expect(find.text('캠핑 의자'), findsOneWidget);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
      expect(find.text('블루투스 스피커'), findsNothing);
      final offline = ShoppingCatalog(
        fetch: (_) async => fail('saved products must not fetch'),
      );
      await home(tester, offline);
      expect(find.text('캠핑 의자'), findsOneWidget);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
      await tap(tester, find.byTooltip('캠핑 의자 저장 해제'));
      await home(tester, offline);
      expect(find.text('캠핑 의자'), findsNothing);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
    },
  );

  testWidgets(
    'keyword stays on device and matches two source catalogs, including partial failure on refresh',
    (tester) async {
      var fetches = 0;
      var offlineNaver = false;
      final catalog = ShoppingCatalog(
        fetch: (store) async {
          fetches++;
          return offlineNaver && store == ShoppingStore.naver
              ? null
              : sample(store);
        },
      );
      await home(tester, catalog);
      expect(fetches, 0);
      await tap(tester, find.byTooltip('관심어 추가'));
      await tester.enterText(find.byType(TextField), '  캠핑  ');
      await tester.pump();
      await tap(tester, find.text('추가'));
      expect(fetches, 2);
      expect(find.text('캠핑 의자'), findsOneWidget);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
      expect(find.text('블루투스 스피커'), findsNothing);
      final profile = jsonDecode(disk!) as Map<String, dynamic>;
      expect(profile['keywords'], ['캠핑']);
      expect(profile['products'], isEmpty);
      offlineNaver = true;
      await tap(tester, find.byTooltip('관심어 결과 새로고침'));
      expect(fetches, 4);
      expect(find.text('캠핑 의자'), findsNothing);
      expect(find.textContaining('네이버 목록을 불러오지 못했어요.'), findsOneWidget);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
      await tap(tester, find.byTooltip('캠핑 랜턴 저장'));
      await home(tester, catalog);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
      expect(find.text('캠핑'), findsOneWidget);
      final chip = tester.widget<InputChip>(find.byType(InputChip));
      chip.onDeleted!();
      await tester.pumpAndSettle();
      expect(find.text('캠핑'), findsNothing);
      expect(find.text('캠핑 랜턴'), findsOneWidget);
    },
  );

  testWidgets('home uses a newer ranking after refreshing on the store tab', (
    tester,
  ) async {
    disk = '{"version":1,"keywords":["캠핑"],"products":[]}';
    var newer = false;
    final catalog = ShoppingCatalog(
      fetch: (store) async {
        if (newer && store == ShoppingStore.naver) {
          return (items: [(name: '캠핑 텐트', rank: 1)], basisDate: '11.25.');
        }
        return sample(store);
      },
    );
    await home(tester, catalog);
    expect(find.text('캠핑 의자'), findsOneWidget);
    await tap(tester, find.text('인기 상품'));
    newer = true;
    await tap(tester, find.byTooltip('목록 새로고침'));
    await tap(tester, find.byType(BackButton));
    expect(find.text('캠핑 텐트'), findsOneWidget);
    expect(find.text('캠핑 의자'), findsNothing);
  });

  test(
    'a failed read blocks overwriting data and a failed write preserves the previous state',
    () async {
      disk = '{"version":2,"keywords":[],"products":[]}';
      final interests = ShoppingInterests();
      await interests.read();
      expect(interests.ready, isFalse);
      expect(await interests.addKeyword('사과'), isFalse);
      expect(calls.where((c) => c.method == 'writeShoppingInterests'), isEmpty);
      disk = null;
      await interests.read();
      expect(await interests.addKeyword(' USB '), isTrue);
      expect(await interests.addKeyword('usb'), isTrue);
      expect(interests.keywords, ['USB']);
      final oldDisk = disk;
      failWrites = true;
      expect(await interests.removeKeyword('USB'), isFalse);
      expect(disk, oldDisk);
      expect(interests.keywords, ['USB']);
    },
  );

  test(
    'ranking and home share an in-flight fetch, with manual retry after a failure',
    () async {
      final received = <Completer<ShoppingList?>>[];
      final catalog = ShoppingCatalog(
        fetch: (_) {
          received.add(Completer());
          return received.last.future;
        },
      );
      final first = catalog.load(ShoppingStore.naver);
      final second = catalog.load(ShoppingStore.naver, refresh: true);
      expect(received, hasLength(1));
      received.single.complete(null);
      expect(await first, isNull);
      expect(await second, isNull);
      final again = catalog.load(ShoppingStore.naver, refresh: true);
      received.last.complete(sample(ShoppingStore.naver));
      expect((await again)?.items.length, 2);
      expect(
        (await catalog.load(ShoppingStore.naver))?.items.first.name,
        '캠핑 의자',
      );
      expect(received, hasLength(2));
    },
  );
}
