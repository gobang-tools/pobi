import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/main.dart';
import 'package:pobi_mobile/repurchase.dart';

import 'widget_test.dart'
    show FakeApi, Memory, paired, screenFont, screenshot, openInbox;

const _item = {
  'key': 'test-item',
  'name': '세제',
  'product_name': '세제',
  'state': 'suggested',
  'option': '무향 본품 1L × 2',
  'quantity': 1,
  'count': 2,
  'last_quantity': 1,
  'last_paid': 19800,
  'last_store': 'coupang',
  'last_date': '2026-11-22',
};

class _Api extends FakeApi {
  _Api(super.memory);
  List<Json> owner = [],
      sample = [
        {..._item},
      ];
  final draft = {
    'id': 'sample-preview',
    'title': '예시 · 무향 세제',
    'scope': '11월 27일 · 예시 주문서로 계산한 금액',
    'reel': '쿠팡 18,000원, 네이버 17,500원. 네이버 쪽이 500원 더 저렴해요.',
    'blog': '무향 세제 두 통의 가격을 비교했어요. 쿠팡은 배송비가 없고, 네이버는 배송비 500원이 붙어요.',
    'sample': true,
  };
  bool saved = false;
  String? url;
  bool fail = false;
  final repurchase = <(String, Json?)>[];
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (!path.startsWith('/v1/repurchase/')) {
      return super.call(origin, method, path, token: token, body: body);
    }
    repurchase.add((path, body));
    if (fail) throw const Problem('맥이 응답하지 않아요.');
    final isSample = path.contains('/sample/'),
        rows = isSample ? sample : owner;
    if (path.endsWith('/save-draft')) {
      expect(isSample, true);
      expect(body, {'id': draft['id']});
      saved = true;
      return {'saved': true};
    }
    if (path.endsWith('/drafts')) {
      return {
        'drafts': [if (isSample && saved) draft],
      };
    }
    if (path.endsWith('/overview')) {
      return {
        'sample': isSample,
        'items': rows.map((r) => {...r}).toList(),
        'history': [
          for (final row in rows)
            {
              ...row,
              'date': row['last_date'],
              'paid': row['last_paid'],
              'store': 'coupang',
            },
        ],
      };
    }
    if (path.endsWith('/clear')) {
      rows.clear();
      return {'cleared': true};
    }
    final item = rows.singleWhere((r) => r['key'] == body!['key']);
    if (path.endsWith('/configure')) {
      final action = body!['action'];
      item['state'] = ['hide', 'delete'].contains(action) ? 'hidden' : 'pinned';
      if (action == 'edit') item.addAll(body);
      return {'saved': true};
    }
    return {
      'creator_preview': isSample ? draft : null,
      'summary': '비교한 두 곳 중 네이버 A스토어 쪽이 500원 더 저렴해요.',
      'item': {...item},
      'offers': [
        {
          'store': 'coupang',
          'seller': '쿠팡',
          'total': 18000,
          'detail': '상품 21,000원 · 쿠폰 할인 3,000원 · 배송비 0원',
          'checked_at': '2026-11-27T03:00:00Z',
        },
        {
          'store': 'naver',
          'seller': '네이버 A스토어',
          'total': 17500,
          'detail': '상품 20,000원 · 쿠폰 할인 3,000원 · 배송비 500원',
          'checked_at': '2026-11-27T03:00:00Z',
          if (url != null) 'product_url': url,
        },
      ],
    };
  }
}

Future<void> _tap(WidgetTester t, Finder finder) async {
  if (finder.evaluate().isEmpty) {
    await t.scrollUntilVisible(
      finder,
      200,
      scrollable: find.byType(Scrollable).last,
    );
  }
  await t.ensureVisible(finder);
  await t.pumpAndSettle();
  await t.tap(finder);
  await t.pumpAndSettle();
}

void main() {
  late Memory memory;
  late _Api api;
  late Desk desk;
  setUp(() async {
    memory = Memory();
    api = _Api(memory);
    desk = await paired(memory, api);
  });

  Future<void> page(WidgetTester t) async {
    final font = await screenFont(t);
    await t.pumpWidget(
      MaterialApp(
        theme: pobiTheme(font: font),
        home: RepaintBoundary(
          key: const ValueKey('screen'),
          child: RepurchasePage(desk: desk),
        ),
      ),
    );
    await t.pumpAndSettle();
  }

  testWidgets(
    'save a preview then reopen the sample from the creator library',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(410, 860);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetPhysicalSize);
      final font = await screenFont(t);
      await t.pumpWidget(
        RepaintBoundary(
          key: const ValueKey('screen'),
          child: PobiApp(desk: desk, font: font),
        ),
      );
      await t.pumpAndSettle();
      await openInbox(t);
      await _tap(t, find.text(repurchaseTitle));
      await _tap(t, find.text('예시 구매 기록 보기'));
      await _tap(t, find.text('가격 비교'));
      await _tap(t, find.text('이 가격으로 글 만들기'));
      expect(api.saved, false);
      await _tap(t, find.text('내 맥에 저장하기'));
      expect(find.text('내 맥에 저장했어요'), findsOneWidget);
      await screenshot(t, 'creator-draft');
      for (var i = 0; i < 3; i++) {
        await t.tap(find.byType(BackButton).first);
        await t.pumpAndSettle();
      }
      await _tap(t, find.text('콘텐츠 보관함'));
      expect(find.text('아직 저장한 글이 없어요.'), findsOneWidget);
      await screenshot(t, 'creator-library');
      await _tap(t, find.text('예시'));
      await _tap(t, find.text('예시 · 무향 세제'));
      expect(find.text('내 맥에 저장했어요'), findsOneWidget);
    },
  );

  testWidgets(
    'owner starts empty; sample opt-in, compare, configure and source deletion stay isolated',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(410, 860);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetPhysicalSize);
      api.url = 'https://smartstore.naver.com/sample/products/357';
      await page(t);
      expect(find.text('저장된 구매 기록이 없어요.'), findsOneWidget);
      expect(api.repurchase.map((r) => r.$1), [
        '/v1/repurchase/owner/overview',
      ]);
      await _tap(t, find.text('예시 구매 기록 보기'));
      expect(find.text('예시 · $repurchaseTitle'), findsOneWidget);
      await screenshot(t, 'repurchase-sample');
      await _tap(t, find.text('가격 비교'));
      expect(find.text('예시 · 다시 살 때 가격'), findsOneWidget);
      expect(find.text('17,500원'), findsOneWidget);
      expect(find.textContaining('네이버 A스토어 쪽이 500원 더 저렴'), findsOneWidget);
      expect(find.textContaining('에서 상품 열기'), findsNothing);
      await screenshot(t, 'repurchase-comparison');
      await t.tap(find.byType(BackButton));
      await t.pumpAndSettle();
      await _tap(t, find.text('고정'));
      await _tap(t, find.text('수정'));
      await t.enterText(
        find.widgetWithText(TextFormField, '바로가기 이름'),
        '우리집 세제',
      );
      await t.enterText(
        find.widgetWithText(TextFormField, '배송비 포함 예산 (선택)'),
        '19000',
      );
      await _tap(t, find.text('저장'));
      expect(find.text('우리집 세제'), findsOneWidget);
      await _tap(t, find.text('쿠팡'));
      await _tap(t, find.text('쿠팡 구매 기록 삭제'));
      await _tap(t, find.text('취소'));
      expect(api.sample, hasLength(1));
      await _tap(t, find.text('쿠팡 구매 기록 삭제'));
      await _tap(t, find.widgetWithText(FilledButton, '삭제'));
      expect(api.sample, isEmpty);
      expect(
        api.repurchase.skip(1).every((r) => r.$1.contains('/sample/')),
        isTrue,
      );
      await _tap(t, find.text('내 구매 기록으로 돌아가기'));
      expect(find.text('저장된 구매 기록이 없어요.'), findsOneWidget);
    },
  );

  testWidgets(
    'home shortcut and a chat request open the same saved option; returning never records a purchase',
    (t) async {
      api.owner.add({..._item, 'name': '우리집 세제', 'state': 'pinned'});
      await t.pumpWidget(PobiApp(desk: desk));
      await t.pumpAndSettle();
      await openInbox(t);
      await _tap(t, find.text('우리집 세제 다시 사기'));
      expect(find.text('다시 살 때 가격'), findsOneWidget);
      await t.tap(find.byType(BackButton));
      await t.pumpAndSettle();
      await t.tap(find.byType(BackButton));
      await t.pumpAndSettle();
      await _tap(t, find.text('포비와 채팅'));
      await t.enterText(find.byType(TextField), '지난번 우리집 세제 다시 사기');
      await _tap(t, find.byTooltip('메시지 보내기'));
      expect(find.text('다시 살 때 가격'), findsOneWidget);
      expect(
        api.repurchase
            .where((r) => r.$1.endsWith('/compare'))
            .map((r) => r.$2?['key']),
        ['test-item', 'test-item'],
      );
      expect(
        api.repurchase.every(
          (r) => !r.$1.contains('/sample/') && !r.$1.endsWith('/configure'),
        ),
        isTrue,
      );
    },
  );

  testWidgets(
    'price retry retains owner selection; native transfer accepts exact merchant URL only',
    (t) async {
      const channel = MethodChannel('pobi/private');
      final calls = <MethodCall>[];
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      api.owner.add({..._item});
      await page(t);
      api.fail = true;
      await _tap(t, find.text('가격 비교'));
      expect(find.text('맥이 응답하지 않아요.'), findsOneWidget);
      api.fail = false;
      api.url =
          'https://smartstore.naver.com/sample/products/357?returnTo=other';
      await _tap(t, find.byTooltip('다시 조회'));
      expect(find.textContaining('에서 상품 열기'), findsNothing);
      api.url = 'https://smartstore.naver.com/sample/products/357';
      await _tap(t, find.byTooltip('다시 조회'));
      await _tap(t, find.text('네이버 스마트스토어에서 상품 열기'));
      final ids = api.repurchase
          .where((r) => r.$1.endsWith('/compare'))
          .map((r) => r.$2?['request_id'])
          .toList();
      expect(ids, hasLength(3));
      expect(ids[0], isA<String>());
      expect(ids[1], ids[0]);
      expect(ids[2], isNot(ids[1]));
      expect(calls.single.method, 'openRepurchaseProduct');
      expect(calls.single.arguments, api.url);
      expect(api.owner.single['count'], 2);
      expect(api.repurchase.every((r) => !r.$1.endsWith('/configure')), isTrue);
    },
  );
}
