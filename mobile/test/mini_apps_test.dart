import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/mini_apps_page.dart';
import 'package:pobi_mobile/pobi_chat.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _MiniAppsApi extends FakeApi {
  _MiniAppsApi(super.memory, {List<Json>? initialApps})
      : apps = List<Json>.from(initialApps ?? const <Json>[]);

  final List<Json> apps;
  final List<(String method, String path, Json? body)> calls = [];

  final List<Json> templates = const [
    {
      'template_id': 'naver_outing_pack',
      'title': '네이버 예약·쇼핑 외출 보드',
      'description': '오늘 예약한 일정과 외출 준비물, 귀가 수단 결정을 한 화면에서 확인해요.',
      'category': 'naver',
      'blocks': [
        {
          'id': 'live_sched',
          'type': 'live_source_bind',
          'title': '다가오는 예약·브리핑',
          'source': 'reservation_ledger',
        },
        {
          'id': 'prep_list',
          'type': 'checklist',
          'title': '외출 전 챙기기',
          'items': ['교통카드/모바일 티켓 확인', '보조배터리'],
        },
      ],
    },
    {
      'template_id': 'dutch_pay_calc',
      'title': '모임 정산·N빵 계산기',
      'description': '총액과 인원수만 넣으면 1인당 부담액과 자투리를 바로 계산해요.',
      'category': 'money',
      'blocks': [
        {
          'id': 'split_main',
          'type': 'split_calc',
          'title': '더치페이 계산',
          'total_krw': 60000,
          'people': 3,
          'labels': ['1번', '2번', '3번'],
        },
        {
          'id': 'pay_checks',
          'type': 'checklist',
          'title': '정산 확인 목록',
          'items': ['영수증 합계 확인', '각자 송금 여부 표시'],
        },
        {
          'id': 'pick_next',
          'type': 'decision_picker',
          'title': '다음 2차 장소',
          'options': ['카페', '노래방'],
        },
        {
          'id': 'expense_log',
          'type': 'tracker_log',
          'title': '지출 메모',
          'unit': '원',
        },
        {
          'id': 'cmp_tbl',
          'type': 'comparison_table',
          'title': '수단 비교',
          'columns': ['수단', '장점'],
          'rows': [
            ['네이버페이', '포인트 적립'],
          ],
        },
        {
          'id': 'live_bus',
          'type': 'live_source_bind',
          'title': '단골 버스 연동',
          'source': 'favorite_bus',
          'live_data': {
            'summary': '2026-12-04(금요일) 18:00 강릉→서울',
            'items': [],
          },
        },
      ],
    },
  ];

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    calls.add((method, path, body));
    if (path == '/v1/mini-apps') {
      return {
        'apps': apps,
        'templates': templates,
        'count': apps.length,
        'max_apps': 32,
        'max_pinned': 2,
      };
    }
    if (path == '/v1/mini-apps/generate') {
      final tid = body?['template_id'] as String?;
      final base = tid != null
          ? templates.firstWhere((t) => t['template_id'] == tid)
          : templates.last;
      final created = <String, dynamic>{
        'id': 'app_gen_${apps.length + 1}',
        'title': body?['prompt'] ?? base['title'],
        'description': base['description'],
        'category': base['category'],
        'pinned': body?['pinned'] == true,
        'blocks': base['blocks'],
        'state': <String, dynamic>{},
      };
      apps.insert(0, created);
      return created;
    }
    if (path == '/v1/mini-apps/state') {
      final idx = apps.indexWhere((a) => a['id'] == body?['id']);
      if (idx >= 0) {
        final next = Map<String, dynamic>.from(apps[idx]);
        if (body?['state'] != null) next['state'] = body!['state'];
        if (body?['pinned'] != null) next['pinned'] = body!['pinned'];
        apps[idx] = next;
        return next;
      }
      return const {'error': 'not_found'};
    }
    if (path == '/v1/mini-apps/export-template') {
      final target = apps.firstWhere((a) => a['id'] == body?['id']);
      final tpl = <String, dynamic>{
        'format': 'pobi-miniapp-v1',
        'title': target['title'],
        'description': target['description'],
        'category': target['category'],
        'blocks': target['blocks'],
      };
      return {'format': 'pobi-miniapp-v1', 'template': tpl};
    }
    if (path == '/v1/mini-apps/import-template') {
      final tpl = body?['template'] as Json;
      final imported = <String, dynamic>{
        'id': 'app_imp_${apps.length + 1}',
        'title': tpl['title'],
        'description': tpl['description'] ?? '',
        'category': tpl['category'] ?? 'daily',
        'pinned': false,
        'blocks': tpl['blocks'],
        'state': <String, dynamic>{},
      };
      apps.insert(0, imported);
      return imported;
    }
    if (path == '/v1/mini-apps/delete') {
      apps.removeWhere((a) => a['id'] == body?['id']);
      return {'deleted': true, 'id': body?['id']};
    }
    if (path == '/v1/briefing/today') {
      return {
        'date': '2026-12-04',
        'enabled': true,
        'dismissed': false,
        'watches': {'watching': 0, 'ready_for_approval': 0, 'attention_needed': 0},
        'urgent_ready': const <Json>[],
        'conflicts': const <Json>[],
        'lines': const ['단골 버스: 2026-12-04(금요일) 18:00 강릉→서울'],
      };
    }
    if (path == '/v1/memory/prefs') {
      return {
        'prefs': {'assistant_tone': 'polite', 'assistant_name': '포비'},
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
    'MiniAppsVaultPage runs starter template, toggles interactive blocks, exports stripped .pobiapp, and imports',
    (t) async {
      String? copiedClipboard;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copiedClipboard = (call.arguments as Map)['text'] as String?;
        }
        return null;
      });
      addTearDown(
        () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(SystemChannels.platform, null),
      );

      final store = Memory();
      final api = _MiniAppsApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: MiniAppsVaultPage(desk: desk),
        ),
      );
      await t.pumpAndSettle();

      expect(find.textContaining('모임 정산·N빵 계산기'), findsWidgets);
      await t.tap(find.byKey(const ValueKey('starter-use-dutch_pay_calc')));
      await t.pumpAndSettle();

      // Interactive MiniAppRunnerPage renders split_calc, checklist, picker, tracker, comparison, live bind.
      expect(find.textContaining('1인당 20,000원'), findsOneWidget);
      await t.tap(find.text('영수증 합계 확인'));
      await t.pumpAndSettle();
      expect(api.calls.any((c) => c.$2 == '/v1/mini-apps/state'), isTrue);

      await t.scrollUntilVisible(find.textContaining('네이버페이'), 200);
      expect(find.textContaining('네이버페이'), findsOneWidget);
      await t.scrollUntilVisible(find.textContaining('강릉→서울'), 200);
      expect(find.textContaining('강릉→서울'), findsOneWidget);

      await t.scrollUntilVisible(find.byKey(const ValueKey('miniapp-export-btn')), 200);
      await t.tap(find.byKey(const ValueKey('miniapp-export-btn')));
      await t.pumpAndSettle();
      expect(copiedClipboard, isNotNull);
      final decoded = jsonDecode(copiedClipboard!) as Map<String, dynamic>;
      expect(decoded['format'], 'pobi-miniapp-v1');
      expect(decoded.containsKey('state'), isFalse);

      // Navigate back and import .pobiapp JSON
      await t.pageBack();
      await t.pumpAndSettle();
      await t.tap(find.byKey(const ValueKey('miniapp-import-open-btn')));
      await t.pumpAndSettle();
      await t.enterText(find.byKey(const ValueKey('miniapp-import-field')), copiedClipboard!);
      await t.tap(find.byKey(const ValueKey('miniapp-import-submit-btn')));
      await t.pumpAndSettle();
      expect(api.calls.any((c) => c.$2 == '/v1/mini-apps/import-template'), isTrue);
    },
  );

  testWidgets(
    'PobiChatPage renders Mini-App vault + up to 2 pinned chips inside 390x844 Wrap without overflow',
    (t) async {
      final store = Memory();
      final api = _MiniAppsApi(
        store,
        initialApps: [
          for (var i = 1; i <= 3; i++)
            {
              'id': 'app_pin_$i',
              'title': '고정앱 $i',
              'description': '설명',
              'category': 'daily',
              'pinned': true,
              'blocks': [
                {'id': 'b1', 'type': 'checklist', 'title': '목록', 'items': ['하나']},
              ],
              'state': const <String, dynamic>{},
            },
        ],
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
          home: PobiChatPage(
            desk: desk,
            onReview: (k, p) async {},
            onPortfolio: () async {},
          ),
        ),
      );
      await t.pumpAndSettle();

      expect(find.byKey(const ValueKey('mini-apps-vault-chip')), findsOneWidget);
      expect(find.text('고정앱 1'), findsOneWidget);
      expect(find.text('고정앱 2'), findsOneWidget);
      // Capped at max 2 pinned chips on home screen!
      expect(find.text('고정앱 3'), findsNothing);
      expect(t.takeException(), isNull);

      // Chat prompt creates / opens Mini-App assistant flow
      await t.enterText(find.byType(TextField), '더치페이 계산기 미니앱 만들어줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.textContaining('미니앱'), findsWidgets);
    },
  );

  testWidgets(
    'PStack P4/P5: isolated multi-block split/tracker state, live items render, and autoGenerate launch',
    (t) async {
      final store = Memory();
      final multiApp = <String, dynamic>{
        'id': 'app_multi_1',
        'title': '제주 여행 올인원 보드',
        'description': '숙소·식비 분리 정산과 물·산책 스탬프',
        'category': 'travel',
        'theme': 'peach',
        'icon_emoji': '🏝️',
        'generated_by': 'gemini',
        'pinned': false,
        'blocks': [
          {
            'id': 'split_stay',
            'type': 'split_calc',
            'title': '숙소 N빵',
            'total_krw': 80000,
            'people': 2,
            'labels': ['민수', '지우'],
          },
          {
            'id': 'split_food',
            'type': 'split_calc',
            'title': '식비 N빵',
            'total_krw': 40000,
            'people': 2,
          },
          {
            'id': 'log_water',
            'type': 'tracker_log',
            'title': '물 마시기',
            'unit': '잔',
            'target': 5,
          },
          {
            'id': 'log_walk',
            'type': 'tracker_log',
            'title': '산책 체크',
            'unit': '회',
            'target': 3,
          },
          {
            'id': 'live_sched',
            'type': 'live_source_bind',
            'title': '예약 일정 연동',
            'source': 'reservation_ledger',
            'live_data': {
              'summary': '다가오는 일정 1건',
              'items': [
                {'title': '준오헤어 강남점', 'start_at': '2026-12-06T14:00:00+09:00', 'kind': 'naver_booking'},
              ],
            },
          },
        ],
        'state': <String, dynamic>{},
      };
      final api = _MiniAppsApi(store, initialApps: [multiApp]);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: MiniAppRunnerPage(desk: desk, initialApp: multiApp),
        ),
      );
      await t.pumpAndSettle();

      // Tapping +1만원 on first split_calc must NOT mutate second split_calc!
      expect(find.text('총 80,000원 ÷ 2명 → 1인당 40,000원'), findsOneWidget);
      expect(find.text('총 40,000원 ÷ 2명 → 1인당 20,000원'), findsOneWidget);
      await t.tap(find.text('+1만원').first);
      await t.pumpAndSettle();
      expect(find.text('총 90,000원 ÷ 2명 → 1인당 45,000원'), findsOneWidget);
      expect(find.text('총 40,000원 ÷ 2명 → 1인당 20,000원'), findsOneWidget);

      // Tapping 기록 추가 on first tracker must increment only first tracker (1/5), leaving second at 0/3
      await t.scrollUntilVisible(find.text('0/3 회'), 200);
      await t.tap(find.text('기록 추가').first);
      await t.pumpAndSettle();
      expect(find.text('1/5 잔'), findsOneWidget);
      expect(find.text('0/3 회'), findsOneWidget);

      // Live bind renders individual upcoming items
      await t.scrollUntilVisible(find.textContaining('준오헤어 강남점'), 200);
      expect(find.textContaining('준오헤어 강남점'), findsOneWidget);

      // P5: autoGenerate: true triggers generate automatically from initialPrompt
      final apiAuto = _MiniAppsApi(store);
      final deskAuto = Desk(apiAuto, store);
      expect(await deskAuto.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: MiniAppsVaultPage(
            desk: deskAuto,
            initialPrompt: '제주도 2박3일 여행 체크리스트',
            autoGenerate: true,
          ),
        ),
      );
      await t.pumpAndSettle();
      expect(apiAuto.calls.any((c) => c.$2 == '/v1/mini-apps/generate'), isTrue);
      expect(find.text('제주도 2박3일 여행 체크리스트'), findsOneWidget);
      await t.scrollUntilVisible(find.byKey(const ValueKey('miniapp-export-btn')), 200);
      expect(find.byKey(const ValueKey('miniapp-export-btn')), findsOneWidget);
    },
  );

  testWidgets(
    'PStack P7: string picked option and string/double numeric state never crash runner',
    (t) async {
      final store = Memory();
      final api = _MiniAppsApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);

      final appWithNonIntState = <String, dynamic>{
        'id': 'app_p7',
        'title': 'P7 안전 렌더링 보드',
        'description': '문자열 선택지·숫자 상태 호환 검증',
        'category': 'daily',
        'theme': 'peach',
        'icon_emoji': '🏝️',
        'generated_by': 'gemini',
        'pinned': false,
        'blocks': [
          {
            'id': 's1',
            'type': 'split_calc',
            'title': 'N빵',
            'total_krw': 30000,
            'people': 2,
          },
          {
            'id': 't1',
            'type': 'tracker_log',
            'title': '물 마시기',
            'unit': '잔',
            'target': '5',
          },
          {
            'id': 'd1',
            'type': 'decision_picker',
            'title': '점심 메뉴',
            'options': ['김치찌개', '짜장면', '초밥'],
          },
        ],
        'state': {
          'picked': {'d1': '짜장면'},
          'split_by_id': {
            's1': {'total_krw': '45000', 'people': 3.0},
          },
        },
      };
      api.apps.add(appWithNonIntState);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(),
          home: MiniAppRunnerPage(desk: desk, initialApp: appWithNonIntState),
        ),
      );
      await t.pumpAndSettle();

      expect(t.takeException(), isNull);
      expect(find.textContaining('15,000원'), findsWidgets);
      expect(find.textContaining('짜장면'), findsWidgets);
      expect(find.text('0/5 잔'), findsOneWidget);
    },
  );

  testWidgets(
    'MiniAppRunnerPage updates rendered app and state when initialApp changes in didUpdateWidget',
    (t) async {
      final store = Memory();
      final api = _MiniAppsApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);

      final appA = <String, dynamic>{
        'id': 'app_a',
        'title': '첫 번째 미니앱 A',
        'description': '첫 앱 설명',
        'category': 'daily',
        'theme': 'mint',
        'icon_emoji': '🌿',
        'generated_by': 'gemini',
        'pinned': false,
        'blocks': [
          {'id': 'c1', 'type': 'checklist', 'title': 'A 체크', 'items': ['항목 A']},
        ],
        'state': <String, dynamic>{},
      };
      final appB = <String, dynamic>{
        'id': 'app_b',
        'title': '두 번째 미니앱 B',
        'description': '둘째 앱 설명',
        'category': 'travel',
        'theme': 'sky',
        'icon_emoji': '🚄',
        'generated_by': 'gemini',
        'pinned': false,
        'blocks': [
          {'id': 'c2', 'type': 'checklist', 'title': 'B 체크', 'items': ['항목 B']},
        ],
        'state': <String, dynamic>{},
      };

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(),
          home: MiniAppRunnerPage(desk: desk, initialApp: appA),
        ),
      );
      await t.pump();
      expect(find.text('첫 번째 미니앱 A'), findsOneWidget);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(),
          home: MiniAppRunnerPage(desk: desk, initialApp: appB),
        ),
      );
      await t.pump();
      expect(find.text('두 번째 미니앱 B'), findsOneWidget);
      expect(find.text('항목 B'), findsOneWidget);
    },
  );

  testWidgets(
    'runner says who designed the board: hub AI, or the built-in frame when AI design failed',
    (t) async {
      final store = Memory();
      final api = _MiniAppsApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      Json board(String by) => <String, dynamic>{
        'id': 'app_$by',
        'title': '회식 정산',
        'description': '6명 N빵',
        'category': 'daily',
        'theme': 'peach',
        'icon_emoji': '🍻',
        'generated_by': by,
        'pinned': false,
        'blocks': [
          {'id': 's1', 'type': 'split_calc', 'title': 'N빵', 'total_krw': 180000, 'people': 6},
        ],
        'state': <String, dynamic>{},
      };

      await t.pumpWidget(MaterialApp(key: UniqueKey(), home: MiniAppRunnerPage(desk: desk, initialApp: board('hub'))));
      await t.pumpAndSettle();
      expect(find.textContaining('무료·로컬 AI 제작'), findsOneWidget);

      await t.pumpWidget(MaterialApp(key: UniqueKey(), home: MiniAppRunnerPage(desk: desk, initialApp: board('offline'))));
      await t.pumpAndSettle();
      expect(find.textContaining('기본 틀'), findsOneWidget);
      expect(find.textContaining('AI 제작'), findsNothing);
    },
  );
}
