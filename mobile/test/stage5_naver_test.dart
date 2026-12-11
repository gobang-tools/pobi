import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/web_session_page.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _Stage5Api extends FakeApi {
  _Stage5Api(
    super.memory, {
    this.sitesPayload,
    this.openResult,
    this.briefingPayload,
    this.actCompleter,
  });

  final List<Json>? sitesPayload;
  final Json? openResult;
  final Json? briefingPayload;
  final Completer<Json>? actCompleter;

  final List<(String method, String path, Json? body)> webCalls = [];

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    webCalls.add((method, path, body));
    if (path == '/v1/web-session/sites') {
      return {
        'sites': sitesPayload ?? const <Json>[],
        'ttl_days': 14,
      };
    }
    if (path == '/v1/web-session/progress') {
      return {
        'active': true,
        'step': 2,
        'max_steps': 4,
        'phase': 'acting',
        'host': 'msearch.shopping.naver.com',
        'detail': '최저가 판매처 확인 중',
      };
    }
    if (path == '/v1/web-session/back_tab') {
      return {
        'backed': true,
        'host': 'msearch.shopping.naver.com',
        'title': '네이버 쇼핑 : 무향 세제',
        'excerpt': '가격비교 목록으로 돌아왔어요.',
        'gate': null,
        'has_back_tab': false,
        'buttons': const <Json>[],
        'inputs': const <Json>[],
        'snapshot_id': 'parent-snap',
      };
    }
    if (path == '/v1/web-session/open' || path == '/v1/web-session/observe') {
      return openResult ??
          {
            'host': 'm.place.naver.com',
            'title': '준오헤어 강남점',
            'excerpt': '네이버 예약 안내',
            'gate': null,
            'has_back_tab': false,
            'buttons': const <Json>[],
            'inputs': const <Json>[],
            'snapshot_id': 'open-snap',
          };
    }
    if (path == '/v1/web-session/act') {
      if (actCompleter != null) {
        return actCompleter!.future;
      }
      return {
        'acted': '완료',
        'observation': openResult ??
            {
              'host': 'm.place.naver.com',
              'title': '완료 화면',
              'excerpt': '확인 완료',
              'gate': null,
              'buttons': const <Json>[],
              'inputs': const <Json>[],
              'snapshot_id': 'act-snap',
            },
      };
    }
    if (path == '/v1/briefing/today') {
      return briefingPayload ??
          {
            'date': '2026-12-04',
            'enabled': true,
            'dismissed': false,
            'bus': {
              'origin': '강릉',
              'destination': '서울',
              'weekday': '금요일',
              'date': '2026-12-04',
              'time': '18:00',
            },
            'watches': {'watching': 1, 'ready_for_approval': 0, 'attention_needed': 0},
            'urgent_ready': const <Json>[],
            'conflicts': const <Json>[],
            'lines': const ['단골 버스: 2026-12-04(금요일) 18:00 강릉→서울'],
          };
    }
    if (path == '/v1/memory/prefs') {
      return {
        'prefs': {
          'assistant_tone': 'polite',
          'assistant_name': '포비',
          'session_ttl_days': 14,
        },
        'next_bus': {
          'origin': '강릉',
          'destination': '서울',
          'weekday': '금요일',
          'date': '2026-12-04',
          'time': '18:00',
        },
      };
    }
    if (path == '/v1/chat/status' || path == '/v1/chat/gemini/status' || path == '/v1/chat/openclaw/status') {
      return {'connected': false};
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  testWidgets(
    'collapsed presets cap at 6 even with 8 loggedIn, grouped on expand, and Naver cards + back_tab + fallback work',
    (t) async {
      final mapCalls = <Object?>[];
      const channel = MethodChannel('pobi/private');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'openNaverMap') {
          mapCalls.add(call.arguments);
          return true;
        }
        return false;
      });
      addTearDown(
        () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(channel, null),
      );

      final fakeSites = [
        for (final entry in const [
          ('catchtable', '캐치테이블', true),
          ('naver_booking', '네이버 예약·플레이스', true),
          ('naver_shopping', '네이버 쇼핑·가격비교', true),
          ('naver_search', '네이버 검색·정보', true),
          ('korail', '코레일 예매', true),
          ('srt', 'SRT 예매', true),
          ('coupang', '쿠팡', true),
          ('11st', '11번가', true),
          ('gmarket', 'G마켓', false),
          ('kurly', '컬리', false),
        ])
          {'id': entry.$1, 'label': entry.$2, 'custom': false, 'logged_in': entry.$3},
      ];

      final store = Memory();
      final api = _Stage5Api(
        store,
        sitesPayload: fakeSites,
        openResult: {
          'host': 'www.coupang.com',
          'title': 'Access Denied',
          'excerpt': 'Access Denied Reference #18.abc.123',
          'gate': 'captcha',
          'anti_bot_vendor': 'coupang',
          'has_back_tab': true,
          'parent_host': 'msearch.shopping.naver.com',
          'fallback_vendors': [
            {
              'vendor': '스마트스토어',
              'price_krw': 11900,
              'shipping_fee_krw': 0,
              'effective_total_krw': 11900,
              'npay_points_krw': 590,
              'delivery_badge': '무료배송',
            },
          ],
          'naver_booking_analysis': {
            'venue': '준오헤어 강남점',
            'branch': '강남점',
            'selected_date': '2026-12-06',
            'selected_time': '14:00',
            'staff_or_seat': '김디자이너',
            'npay_badge': true,
            'deposit_required': false,
            'status': 'pre_confirm',
            'summary': '예약 확정 직전 확인',
          },
          'naver_shopping_analysis': {
            'sponsored_filtered_count': 2,
            'offers': [
              {
                'vendor': '스마트스토어',
                'price_krw': 11900,
                'shipping_fee_krw': 0,
                'effective_total_krw': 11900,
                'npay_points_krw': 590,
                'delivery_badge': '무료배송',
                'is_sponsored': false,
              },
            ],
          },
          'buttons': const <Json>[],
          'inputs': const <Json>[],
          'snapshot_id': 'coupang-block-snap',
        },
      );
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);

      final font = await screenFont(t);
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            initialSite: 'naver_shopping',
          ),
        ),
      );
      await t.pumpAndSettle();

      // Strictly <= 6 ChoiceChips in collapsed mode even when 8 sites are loggedIn.
      expect(find.byType(ChoiceChip).evaluate().length, lessThanOrEqualTo(6));
      expect(find.byKey(const ValueKey('toggle-all-sites-chip')), findsOneWidget);

      // Expanding shows 4 Korean category headings.
      await t.tap(find.byKey(const ValueKey('toggle-all-sites-chip')));
      await t.pumpAndSettle();
      expect(find.text('네이버·포털'), findsOneWidget);
      expect(find.text('장보기·커머스'), findsOneWidget);

      // Opening observation shows Naver cards, Coupang fallback CTA, back_tab & openNaverMap button.
      final openBtn = find.text('맥 전용 Chrome에서 열기');
      await t.ensureVisible(openBtn);
      await t.tap(openBtn);
      await t.pumpAndSettle();

      await t.scrollUntilVisible(find.byKey(const ValueKey('coupang-fallback-card')), 200);
      expect(find.byKey(const ValueKey('coupang-fallback-card')), findsOneWidget);
      await t.scrollUntilVisible(find.byKey(const ValueKey('naver-booking-card')), 200);
      expect(find.byKey(const ValueKey('naver-booking-card')), findsOneWidget);
      await t.scrollUntilVisible(find.byKey(const ValueKey('naver-shopping-card')), 200);
      expect(find.byKey(const ValueKey('naver-shopping-card')), findsOneWidget);
      expect(find.textContaining('광고 2건 제외'), findsOneWidget);

      await t.ensureVisible(find.byKey(const ValueKey('naver-map-open-btn')));
      await t.tap(find.byKey(const ValueKey('naver-map-open-btn')));
      await t.pumpAndSettle();
      expect(mapCalls, isNotEmpty);

      await t.scrollUntilVisible(find.byKey(const ValueKey('web-session-back-tab-btn')), -200);
      expect(find.byKey(const ValueKey('web-session-back-tab-btn')), findsOneWidget);
      // A stopped run adds the phone handoff button above, so bring the button out from under the app bar.
      await t.ensureVisible(find.byKey(const ValueKey('web-session-back-tab-btn')));
      await t.pumpAndSettle();
      expect(find.byKey(const ValueKey('web-session-phone-handoff')), findsOneWidget);
      await t.tap(find.byKey(const ValueKey('web-session-back-tab-btn')));
      await t.pumpAndSettle();
      expect(api.webCalls.any((c) => c.$2 == '/v1/web-session/back_tab'), isTrue);
    },
  );

  testWidgets(
    'PobiChatPage routes hair/nail Naver booking & shopping while showing urgent banner even when briefing dismissed',
    (t) async {
      final store = Memory();
      final api = _Stage5Api(
        store,
        briefingPayload: {
          'date': '2026-12-04',
          'enabled': true,
          'dismissed': true,
          'bus': {
            'origin': '강릉',
            'destination': '서울',
            'weekday': '금요일',
            'date': '2026-12-04',
            'time': '18:00',
          },
          'watches': {'watching': 1, 'ready_for_approval': 1, 'attention_needed': 0},
          'urgent_ready': [
            {
              'id': 'w1',
              'site': 'kobus',
              'title': '금요일 18:00 강릉→서울 우등 좌석 확보',
              'date': '2026-12-04',
              'time': '18:00',
              'detail': '승인 대기 중',
            },
          ],
          'conflicts': [
            {
              'gap_minutes': 50,
              'message': '일정 충돌 경고 (50분 간격): 17:10 KTX ↔ 18:00 단골 버스',
            },
          ],
          'lines': const ['단골 버스: 2026-12-04(금요일) 18:00 강릉→서울'],
        },
      );
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);

      final reviews = <(String, String)>[];
      final font = await screenFont(t);
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(
            desk: desk,
            onReview: (k, p) async => reviews.add((k, p)),
            onPortfolio: () async {},
          ),
        ),
      );
      await t.pumpAndSettle();

      // Urgent ready_for_approval banner stays visible even though briefing.dismissed == true!
      expect(find.byKey(const ValueKey('urgent-ready-banner')), findsOneWidget);
      expect(find.textContaining('충돌 경고'), findsOneWidget);

      // Shopping query containing "헤어" must NOT hijack into naver_booking!
      await t.enterText(find.byType(TextField), '헤어 드라이기 최저가 비교해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('포비 · 네이버 예약·플레이스'), findsNothing);
      expect(find.textContaining('"헤어 드라이기'), findsNothing);

      // Event query mentioning Naver search must keep EventChatCards rather than naver_search!
      await t.enterText(find.byType(TextField), '네이버에서 이벤트 검색해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('포비 · 네이버 검색·정보'), findsNothing);
      expect(find.text('포비 · 예약·응모'), findsOneWidget);

      // Non-restaurant Naver booking routes to web_session naver_booking, NOT EventChatCards!
      await t.enterText(find.byType(TextField), '강남 미용실 네이버 예약해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('포비 · 네이버 예약·플레이스'), findsOneWidget);
      expect(find.textContaining('"강남 미용실"'), findsOneWidget);
      expect(find.text('예약·응모 카드'), findsNothing);

      // Naver shopping routes to naver_shopping, NOT naver_popular product review!
      await t.enterText(find.byType(TextField), '네이버 쇼핑에서 무향 세제 최저가 찾아줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('포비 · 네이버 쇼핑·가격비교'), findsOneWidget);
      expect(reviews, isEmpty);
    },
  );

  testWidgets(
    'WebSessionPage polls 1s progress banner during slow auto_loop without blocking',
    (t) async {
      final actDone = Completer<Json>();
      final store = Memory();
      final api = _Stage5Api(store, actCompleter: actDone);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            initialSite: 'naver_shopping',
          ),
        ),
      );
      await t.pumpAndSettle();

      await t.tap(find.text('맥 전용 Chrome에서 열기'));
      await t.pumpAndSettle();

      await t.enterText(find.byKey(const ValueKey('web-session-goal')), '최저가 비교');
      await t.pump();
      await t.tap(find.text('확정 직전까지 AI 자동 진행'));
      await t.pump();
      await t.pump(const Duration(seconds: 1, milliseconds: 50));

      expect(find.byKey(const ValueKey('web-session-progress-banner')), findsOneWidget);
      expect(find.textContaining('최저가 판매처 확인 중'), findsOneWidget);
      expect(api.webCalls.any((c) => c.$2 == '/v1/web-session/progress'), isTrue);

      actDone.complete({
        'acted': '완료',
        'observation': {
          'host': 'msearch.shopping.naver.com',
          'title': '완료',
          'excerpt': '비교 완료',
          'gate': null,
          'buttons': const <Json>[],
          'inputs': const <Json>[],
          'snapshot_id': 'done-snap',
        },
      });
      await t.pumpAndSettle();
      expect(find.byKey(const ValueKey('web-session-progress-banner')), findsNothing);
    },
  );
}
