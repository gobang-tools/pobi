import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/bus_booking.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/rail_booking.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/voice_composer.dart';
import 'package:pobi_mobile/web_session_page.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _Stage4Api extends FakeApi {
  _Stage4Api(super.memory);

  final calls = <(String, String, Json?)>[];
  String? gate = 'login';
  bool dismissed = false;
  Json? overrideObs;
  Json? preCheckoutObs;
  final List<Json> customSites = [];
  Json prefs = {
    'favorite_bus': {
      'origin': '강릉',
      'destination': '서울',
      'weekday': '금요일',
      'time': '18:00',
      'party': 1,
      'site': 'kobus',
    },
    'assistant_tone': 'polite',
    'assistant_name': '포비',
    'session_ttl_days': 14,
    'briefing_enabled': true,
    'briefing_hour_kst': 8,
  };

  List<Json> _allSites() => [
        {
          'id': 'catchtable',
          'label': '캐치테이블',
          'url': 'https://app.catchtable.co.kr/',
          'host': 'app.catchtable.co.kr',
          'custom': false,
          'logged_in': true,
        },
        {
          'id': 'srt',
          'label': 'SRT 승차권 예매',
          'url': 'https://etk.srail.kr/',
          'host': 'etk.srail.kr',
          'custom': false,
          'logged_in': false,
        },
        ...customSites,
      ];

  Json _obs() => {
        'host': 'nid.naver.com',
        'title': '네이버 로그인',
        'excerpt': '',
        'gate': gate,
        'buttons': const <Json>[],
        'inputs': const <Json>[],
        'screenshot_b64': null,
        'snapshot_id': 'snap-s4',
      };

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
    if (path == '/v1/web-session/sites') {
      return {'sites': _allSites(), 'custom_count': customSites.length, 'max_custom': 24, 'ttl_days': 14};
    }
    if (path == '/v1/web-session/sites_add') {
      final entry = {
        'id': 'custom_ohouse12',
        'label': body?['label'] ?? '오늘의집',
        'url': 'https://ohou.se/',
        'host': 'ohou.se',
        'custom': true,
        'logged_in': false,
      };
      customSites.add(entry);
      return {'site': entry, 'sites': _allSites()};
    }
    if (path == '/v1/web-session/sites_delete') {
      customSites.removeWhere((s) => s['id'] == body?['id']);
      return {'deleted': true, 'id': body?['id'], 'sites': _allSites()};
    }
    if (path == '/v1/web-session/open' || path == '/v1/web-session/observe') {
      return overrideObs ?? _obs();
    }
    if (path == '/v1/web-session/act') {
      if (preCheckoutObs != null) {
        overrideObs = preCheckoutObs;
        return {
          'acted': '다음 열차 선택 완료',
          'reason': '예매 앞단 화면으로 이동했어요.',
          'observation': preCheckoutObs,
        };
      }
      return {'acted': '실행', 'observation': _obs()};
    }
    if (path == '/v1/web-session/gate_status') {
      return {'running': true, 'gate': gate, 'host': 'nid.naver.com', 'cached': false};
    }
    if (path == '/v1/web-session/focus') {
      return {'focused': true};
    }
    if (path == '/v1/web-session/clear_cookies') {
      return {'cleared': true, 'last_cleared_at': '2026-12-03T09:00:00+09:00', 'sites': _allSites()};
    }
    if (path == '/v1/watches/create') {
      return {'id': 'w-1', ...?body};
    }
    if (path == '/v1/watches/list') {
      return {'watches': <Json>[]};
    }
    if (path == '/v1/briefing/today') {
      return {
        'date': '2026-12-03',
        'enabled': true,
        'dismissed': dismissed,
        'lines': [
          '단골 버스: 2026-12-05(금요일) 18:00 강릉→서울',
          '활성 감시·루틴 1건 · 승인 대기 0건 · 식당 0건 · 행사 1건',
        ],
      };
    }
    if (path == '/v1/briefing/dismiss') {
      dismissed = true;
      return {'dismissed': true, 'date': '2026-12-03'};
    }
    if (path == '/v1/memory/prefs') {
      if (method == 'POST' && body != null) {
        prefs = {...prefs, ...body};
      }
      return {'prefs': prefs, 'next_bus': prefs['favorite_bus']};
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  testWidgets(
    'Stage 4 WebSessionPage supports custom site add/delete, clear_cookies, and routine registration',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _Stage4Api(store)..gate = null;
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            canCheckRemoteScreen: () async => false,
          ),
        ),
      );
      await t.pumpAndSettle();

      // Add custom site
      await t.tap(find.byKey(const ValueKey('add-custom-site-chip')));
      await t.pumpAndSettle();
      await t.enterText(find.byKey(const ValueKey('custom-site-url')), 'ohou.se');
      await t.enterText(find.byKey(const ValueKey('custom-site-label')), '오늘의집');
      await t.tap(find.byKey(const ValueKey('custom-site-submit')));
      await t.pumpAndSettle();
      expect(api.calls.any((c) => c.$2 == '/v1/web-session/sites_add'), isTrue);
      expect(find.text('오늘의집'), findsOneWidget);

      // Change TTL to 30 days first, then clear cookies confirmation
      await t.tap(find.byKey(const ValueKey('web-session-clear-cookies')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const ValueKey('ttl-days-30')));
      await t.pumpAndSettle();
      await t.tap(find.byKey(const ValueKey('save-ttl-only-btn')));
      await t.pumpAndSettle();
      expect(api.prefs['session_ttl_days'], 30);
      expect(find.textContaining('쿠키 보관 주기 30일'), findsOneWidget);

      await t.tap(find.byKey(const ValueKey('web-session-clear-cookies')));
      await t.pumpAndSettle();
      await t.tap(find.widgetWithText(FilledButton, '세션 비우기'));
      await t.pumpAndSettle();
      expect(api.calls.any((c) => c.$2 == '/v1/web-session/clear_cookies'), isTrue);

      // Register recurring watch routine
      await t.tap(find.byKey(const ValueKey('register-routine-btn')));
      await t.pumpAndSettle();
      await t.tap(find.widgetWithText(FilledButton, '루틴 등록'));
      await t.pumpAndSettle();
      expect(
        api.calls.any((c) => c.$2 == '/v1/watches/create' && c.$3?['schedule_kind'] == 'daily'),
        isTrue,
      );
    },
  );

  testWidgets(
    'Stage 4 _HumanHandoffCard copies pure host without :18875, hides VNC if unavailable, and auto-observes once when gate clears',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      String? copiedText;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copiedText = (call.arguments as Map)['text'] as String?;
        }
        return null;
      });
      addTearDown(() {
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(SystemChannels.platform, null);
      });

      final store = Memory();
      final api = _Stage4Api(store)..gate = 'login';
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            canCheckRemoteScreen: () async => false,
            gatePollInterval: const Duration(milliseconds: 50),
          ),
        ),
      );
      await t.pumpAndSettle();

      await t.tap(find.text('맥 전용 Chrome에서 열기'));
      await t.pump();
      await t.pump(const Duration(milliseconds: 20));

      expect(find.byKey(const ValueKey('human-handoff-card')), findsOneWidget);
      expect(find.byKey(const ValueKey('handoff-vnc-btn')), findsNothing);

      // Copy pure host (never includes :18875)
      await t.tap(find.byKey(const ValueKey('handoff-copy-host-btn')));
      await t.pump();
      expect(copiedText, '100.64.0.10');

      // Simulate user finishing login on Mac -> gate_status returns null -> auto-triggers observe once with 0 act calls.
      api.gate = null;
      await t.pump(const Duration(milliseconds: 80));
      await t.pumpAndSettle();

      expect(api.calls.any((c) => c.$2 == '/v1/web-session/gate_status'), isTrue);
      expect(api.calls.any((c) => c.$2 == '/v1/web-session/observe'), isTrue);
      expect(api.calls.any((c) => c.$2 == '/v1/web-session/act'), isFalse);
      expect(find.byKey(const ValueKey('human-handoff-card')), findsNothing);
    },
  );

  testWidgets(
    'Stage 4 PobiChatPage renders BriefingBanner, Explore/Persona sheet, and VoiceComposer fills input without auto-sending',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      const speechChannel = MethodChannel('pobi/speech');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(speechChannel, (call) async {
        if (call.method == 'startListening') return {'onDevice': true};
        if (call.method == 'stopListening' || call.method == 'cancel') return null;
        return {'available': true, 'onDevice': true};
      });
      addTearDown(() {
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(speechChannel, null);
      });

      final voice = VoiceComposer(channel: speechChannel);
      final store = Memory();
      final api = _Stage4Api(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(
            desk: desk,
            onReview: (_, _) async {},
            onPortfolio: () async {},
            voiceComposer: voice,
          ),
        ),
      );
      await t.pumpAndSettle();

      // Briefing banner visible and dismissible
      expect(find.byKey(const ValueKey('morning-briefing-banner')), findsOneWidget);
      await t.tap(find.byKey(const ValueKey('briefing-dismiss-btn')));
      await t.pumpAndSettle();
      expect(find.byKey(const ValueKey('morning-briefing-banner')), findsNothing);
      expect(api.dismissed, isTrue);

      // VoiceComposer populates TextField without auto-sending
      await t.tap(find.byKey(const ValueKey('chat-voice-mic')));
      await t.pump();
      expect(voice.listening, isTrue);

      await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .handlePlatformMessage(
        speechChannel.name,
        speechChannel.codec.encodeMethodCall(
          const MethodCall('onSpeechResult', {'text': '성수동 식당 예약', 'isFinal': true}),
        ),
        (_) {},
      );
      await t.pumpAndSettle();
      expect(voice.listening, isFalse);
      final tf = t.widget<TextField>(find.byType(TextField).last);
      expect(tf.controller?.text, '성수동 식당 예약');
      // Must NOT auto-send
      expect(find.text('성수동 식당 예약'), findsOneWidget);

      // Explore sheet opens and saves assistant tone & nickname
      await t.tap(find.byKey(const ValueKey('explore-sheet-chip')));
      await t.pumpAndSettle();
      await t.tap(find.text('친근한 말투'));
      await t.enterText(find.byKey(const ValueKey('explore-assistant-name')), '내비서');
      await t.tap(find.byKey(const ValueKey('explore-save-prefs')));
      await t.pumpAndSettle();
      expect(api.prefs['assistant_tone'], 'friendly');
      expect(api.prefs['assistant_name'], '내비서');
      expect(find.text('반가워요, 내비서예요!'), findsOneWidget);
    },
  );

  testWidgets(
    'Stage 4 WebSessionPage renders Korail sold-out reason with live screenshot and advances to pre-checkout screen',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      const png1x1 =
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=';
      final store = Memory();
      final api = _Stage4Api(store)
        ..overrideObs = {
          'host': 'www.korail.com',
          'title': '코레일 승차권 예매 · 서울 → 부산',
          'excerpt': '08:05 KTX 011 일반실 매진 · 08:35 KTX 015 일반실 예약가능',
          'gate': null,
          'buttons': const [
            {'id': 1, 'label': 'KTX 015 (08:35) 일반실 선택', 'commit': false, 'payment': false},
          ],
          'inputs': const <Json>[],
          'screenshot_b64': png1x1,
          'snapshot_id': 'snap-korail-1',
          'rail_analysis': {
            'stage': 'search_results',
            'status': 'sold_out',
            'headline': '요청 열차 매진 · 원인 및 다음 가능 열차',
            'sold_out_reason':
                '요청하신 08:05 KTX 011편은 일반실(매진) · 특실(매진) · 예약대기 마감 상태라 현재 바로 예매할 수 없어요.',
            'next_available': {
              'train': 'KTX 015',
              'departure': '08:35',
              'arrival': '11:10',
              'seat_summary': '일반실 예약가능 · 특실 매진',
              'fare': '59,800원',
              'button_id': 1,
              'button_label': 'KTX 015 (08:35) 일반실 선택',
            },
            'alternatives': const [
              {
                'train': 'KTX 015',
                'departure': '08:35',
                'arrival': '11:10',
                'seat_summary': '일반실 예약가능 · 특실 매진',
                'fare': '59,800원',
              },
            ],
          },
        }
        ..preCheckoutObs = {
          'host': 'www.korail.com',
          'title': '코레일 예매 앞단 · 운임 및 좌석 확인',
          'excerpt': 'KTX 015 · 서울(08:35) → 부산(11:10) · 5호차 12A · 59,800원',
          'gate': null,
          'buttons': const [
            {'id': 10, 'label': '결제 진행하기', 'commit': true, 'payment': true},
          ],
          'inputs': const <Json>[],
          'screenshot_b64': png1x1,
          'snapshot_id': 'snap-korail-2',
          'rail_analysis': {
            'stage': 'pre_checkout',
            'status': 'pre_checkout',
            'headline': '예매 앞단 도달 · 결제/확정 직전 멈춤',
            'summary': 'KTX 015 · 서울(08:35) → 부산(11:10) · 5호차 12A · 59,800원',
            'sold_out_reason': null,
            'next_available': null,
            'alternatives': const <Json>[],
          },
        };

      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            initialSite: 'korail',
            canCheckRemoteScreen: () async => false,
          ),
        ),
      );
      await t.pumpAndSettle();

      await t.tap(find.text('맥 전용 Chrome에서 열기'));
      await t.pumpAndSettle();

      expect(find.text('맥 전용 Chrome 실시간 화면 스냅샷'), findsOneWidget);
      expect(find.byType(Image), findsOneWidget);
      expect(find.byKey(const ValueKey('rail-sold-out-card')), findsOneWidget);
      expect(find.textContaining('08:05 KTX 011편은 일반실(매진)'), findsOneWidget);

      await t.ensureVisible(find.byKey(const ValueKey('rail-next-train-btn')));
      await t.tap(find.byKey(const ValueKey('rail-next-train-btn')));
      await t.pumpAndSettle();

      expect(find.byKey(const ValueKey('rail-precheckout-card')), findsOneWidget);
      expect(find.text('결제 진행하기 (맥에서 직접 결제)'), findsOneWidget);
      expect(find.byType(Image), findsOneWidget);
    },
  );

  testWidgets(
    'Stage 4 PobiChatPage parses explicit Dec 5 Busan to Seoul after 15h rail booking request and prefills RailBookingPage',
    (t) async {
      final store = Memory();
      final api = _Stage4Api(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(
            desk: desk,
            onReview: (_, _) async {},
            onPortfolio: () async {},
          ),
        ),
      );
      await t.pumpAndSettle();

      await t.enterText(
        find.byType(TextField).last,
        '12월 5일 부산에서 서울 오는거 15시 이후 기차 예매해달라고',
      );
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();

      expect(find.textContaining('부산 → 서울 (15:00~23:59) 조건을 확인했어요.'), findsOneWidget);
      expect(find.text('코레일 예매 앞단 확인 (스크린샷)'), findsOneWidget);

      await t.tap(find.text('기차표 예매'));
      await t.pumpAndSettle();

      expect(
        find.textContaining('출발 희망 15:00~23:59 · 성인 1명 · 일반실'),
        findsOneWidget,
      );
    },
  );

  testWidgets(
    'Stage 4 PobiChatPage retains rail context across shorter-train & min-standing followups and WebSessionPage shows deadline + KorailTalk handoff',
    (t) async {
      final store = Memory();
      final api = _Stage4Api(store)
        ..overrideObs = {
          'host': 'www.korail.com',
          'title': '예약승차권 조회 · 취소',
          'excerpt': 'KTX 042 2026년12월05일(토) 부산 → 서울 (14:20 ~ 16:53) 일반실 7호차 8D (역방향) 결제기한: 2026. 12. 03. 14:31',
          'gate': null,
          'buttons': const [
            {'id': 0, 'label': '결제/발권', 'commit': true, 'payment': true},
          ],
          'inputs': const <Json>[],
          'screenshot_b64': null,
          'snapshot_id': 'snap-hold-1',
          'rail_analysis': {
            'stage': 'pre_checkout',
            'status': 'pre_checkout',
            'headline': '예매 앞단 도달 · 결제/확정 직전 멈춤',
            'summary': 'KTX 042 부산 → 서울 7호차 8D',
            'payment_deadline': '2026. 12. 03. 14:31',
            'held_count': 1,
            'multi_hold_warning': null,
            'sold_out_reason': null,
            'next_available': null,
            'alternatives': const <Json>[],
          },
        };
      api.preCheckoutObs = api.overrideObs;
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(
            desk: desk,
            onReview: (_, _) async {},
            onPortfolio: () async {},
          ),
        ),
      );
      await t.pumpAndSettle();

      Future<void> say(String text) async {
        await t.enterText(find.byType(TextField).last, text);
        await t.testTextInput.receiveAction(TextInputAction.send);
        await t.pumpAndSettle();
      }

      await say('12월 5일 부산에서 서울 오는거 15시 이후 기차 예매해달라고');
      await say('15시 17분 출발하는거 세시간 반이나 걸리네 더 짧은거 없나');
      expect(find.textContaining('고속선 단시간(우회 제외) 우선'), findsOneWidget);

      await say('14시 20분 이후 기차중에 입석을 하더라도 덜 서있고 싶거든');
      expect(find.textContaining('14:20~23:59'), findsWidgets);
      expect(find.textContaining('최소 입석·최장 착석 우선'), findsOneWidget);

      await t.tap(find.text('코레일 예매 앞단 확인 (스크린샷)').last);
      await t.pumpAndSettle();

      expect(find.byKey(const ValueKey('rail-payment-deadline-banner')), findsOneWidget);
      expect(find.textContaining('2026. 12. 03. 14:31'), findsWidgets);
      expect(find.byKey(const ValueKey('rail-open-korailtalk-btn')), findsOneWidget);
    },
  );

  testWidgets(
    'Stage 4 Superpowers review guards: jung-eseo route retention, complaint clock preservation, non-rail isolation, SRT pre-checkout, and query clipping',
    (t) async {
      final store = Memory();
      final api = _Stage4Api(store)
        ..overrideObs = {
          'host': 'etk.srail.kr',
          'title': 'SRT 예약 확인',
          'excerpt': 'SRT 340 수서 → 부산 일반실 3호차 5A 결제기한: 2026.12.03 15:10',
          'gate': null,
          'buttons': const [
            {'id': 0, 'label': '결제하기', 'commit': true, 'payment': true},
          ],
          'inputs': const <Json>[],
          'screenshot_b64': null,
          'snapshot_id': 'snap-srt-1',
          'rail_analysis': {
            'stage': 'pre_checkout',
            'status': 'pre_checkout',
            'headline': '예매 앞단 도달 · 결제/확정 직전 멈춤',
            'summary': 'SRT 340 수서 → 부산 3호차 5A',
            'payment_deadline': '2026.12.03 15:10',
            'held_count': 1,
            'seat_detail': '일반실 3호차 5A',
            'multi_hold_warning': null,
            'sold_out_reason': null,
            'next_available': null,
            'alternatives': const <Json>[],
          },
        };
      api.preCheckoutObs = api.overrideObs;
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(
            desk: desk,
            onReview: (_, _) async {},
            onPortfolio: () async {},
          ),
        ),
      );
      await t.pumpAndSettle();

      Future<void> say(String text) async {
        await t.enterText(find.byType(TextField).last, text);
        await t.testTextInput.receiveAction(TextInputAction.send);
        await t.pumpAndSettle();
      }

      final futureKst = DateTime.now().toUtc().add(const Duration(hours: 9, days: 1));
      final futurePromptDate = '${futureKst.month}월 ${futureKst.day}일';
      final futureIsoDate =
          '${futureKst.year}-${futureKst.month.toString().padLeft(2, '0')}-${futureKst.day.toString().padLeft(2, '0')}';

      // 1) Initial future date Busan -> Seoul after 15:00
      await say('$futurePromptDate 부산에서 서울 오는거 15시 이후 기차 예매해달라고');
      expect(find.textContaining('$futureIsoDate · 부산 → 서울 (15:00~23:59)'), findsOneWidget);

      // 2) Complaint about 15:17 must NOT shrink 15:00~23:59 to 15:17~18:17
      await say('15시 17분 출발하는거 세시간 반이나 걸리네 다른거 없나 더 짧은거');
      expect(
        find.textContaining('$futureIsoDate · 부산 → 서울 (15:00~23:59) · 고속선 단시간(우회 제외) 우선'),
        findsOneWidget,
      );

      // 3) '기차 중에서' must NOT wipe origin/destination
      await say('14시 20분 이후 기차 중에서 입석을 하더라도 덜 서있고 싶거든');
      expect(
        find.textContaining('$futureIsoDate · 부산 → 서울 (14:20~23:59) · 최소 입석·최장 착석 우선'),
        findsOneWidget,
      );

      // 4) Non-rail isolation ('영화 예매해줘' and post-rail '오늘 3시에 비 오나?')
      await say('영화 예매해줘');
      expect(
        find.textContaining('신청과 구매는 해당 서비스의 공식 화면에서 직접 확인해 주세요.'),
        findsOneWidget,
      );

      await say('12월 5일 부산에서 서울 15시 이후 기차 예매해줘');
      await say('오늘 3시에 비 오나?');
      expect(find.textContaining('조건으로 다시 맞췄어요.'), findsNothing);

      // 5) Overlong non-TAGO route + korail.com mention must NOT resurrect 부산→서울 or overflow 80/160
      await say(
        '내일 오후 수서에서 부산 가는 SRT 열차 좌석 남아있는지 korail.com 말고 확인해서 '
        '예매 앞단까지 바로 예매해줘 지금 바로 확인해줘 정말 부탁해 빨리',
      );
      final ctaFinder = find.text('코레일 예매 앞단 확인 (스크린샷)').last;
      await t.ensureVisible(ctaFinder);
      await t.tap(ctaFinder);
      await t.pumpAndSettle();

      final openCall = api.calls.lastWhere((c) => c.$2 == '/v1/web-session/open');
      final openBody = openCall.$3!;
      expect(openBody['site'], 'srt');
      expect(((openBody['query'] as String?) ?? '').length, lessThanOrEqualTo(80));
      expect(((openBody['goal'] as String?) ?? '').length, lessThanOrEqualTo(160));
      expect((openBody['goal'] as String? ?? '').contains('부산→서울'), isFalse);
      expect((openBody['goal'] as String? ?? '').toLowerCase().contains('korail.com'), isFalse);

      // On SRT pre-checkout: seat_detail & deadline shown, KorailTalk button hidden!
      expect(find.textContaining('좌석: 일반실 3호차 5A'), findsOneWidget);
      expect(find.byKey(const ValueKey('rail-payment-deadline-banner')), findsOneWidget);
      expect(find.byKey(const ValueKey('rail-open-korailtalk-btn')), findsNothing);

      // 6) RailBookingEntry(initialOrigin: '부산', initialDestination: null) -> '부산 → 서울'
      await t.pumpWidget(
        MaterialApp(
          key: const ValueKey('rail-entry-fallback-app'),
          theme: pobiTheme(font: font),
          home: const Scaffold(
            body: RailBookingEntry(initialOrigin: '부산'),
          ),
        ),
      );
      await t.pumpAndSettle();
      await t.tap(find.text('기차표 예매'));
      await t.pumpAndSettle();
      expect(find.textContaining('부산 → 서울'), findsOneWidget);
    },
  );

  testWidgets(
    'Layer 2: a rail sentence with a weekday still sends its stations and time to the web session',
    (t) async {
      final store = Memory();
      final api = _Stage4Api(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
        ),
      );
      await t.pumpAndSettle();
      await t.enterText(find.byType(TextField).last, '금요일 저녁 부산역에서 서울역 가는 KTX 표 예매 좀 해줘');
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();

      final cta = find.text('코레일 예매 앞단 확인 (스크린샷)').last;
      await t.ensureVisible(cta);
      await t.tap(cta);
      await t.pumpAndSettle();

      final body = api.calls.lastWhere((c) => c.$2 == '/v1/web-session/open').$3!;
      expect(body['site'], 'korail');
      expect(body['query'] as String, allOf(contains('부산 서울'), contains('18:00')));
      expect(body['goal'] as String, allOf(contains('부산→서울'), contains('18:00 이후'), contains('KTX')));
      expect((body['query'] as String).length, lessThanOrEqualTo(80));
      expect((body['goal'] as String).length, lessThanOrEqualTo(160));
    },
  );

  testWidgets(
    'Layer 2: the bus screen waits for the stop pick, then sends the picked stops to the web session',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 1600);
      addTearDown(t.view.reset);
      final store = Memory();
      final api = _Stage4Api(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: BusBookingPage(desk: desk, initialText: '토요일 9시 광주에서 부산 가는 고속버스'),
        ),
      );
      await t.pumpAndSettle();

      final chrome = find.ancestor(
        of: find.text('맥 전용 Chrome으로 KOBUS 자동 탐색'),
        matching: find.byWidgetPredicate((w) => w is FilledButton),
      );
      expect(t.widget<FilledButton>(chrome).onPressed, isNull);
      expect(find.text('정류장을 고르면 맥 전용 Chrome 탐색을 시작할 수 있어요.'), findsOneWidget);

      await t.tap(find.widgetWithText(ChoiceChip, '광주(유·스퀘어)'));
      await t.pumpAndSettle();
      await t.tap(find.widgetWithText(ChoiceChip, '서부산(사상)'));
      await t.pumpAndSettle();
      expect(t.widget<FilledButton>(chrome).onPressed, isNotNull);

      await t.tap(chrome);
      await t.pumpAndSettle();
      final body = api.calls.lastWhere((c) => c.$2 == '/v1/web-session/open').$3!;
      expect(body['site'], 'kobus');
      expect(body['query'], '광주(유·스퀘어) 서부산(사상)');
      expect(body['goal'] as String, allOf(contains('광주(유·스퀘어)에서 서부산(사상)'), contains('토요일'), contains('09:00')));
    },
  );

  testWidgets(
    'Layer 2: a bus sentence with no route takes the route from the saved favorite and keeps its own weekday',
    (t) async {
      final store = Memory();
      final api = _Stage4Api(store);
      api.prefs = {
        'favorite_bus': {
          'origin': '원주',
          'destination': '서울경부',
          'weekday': '금요일',
          'time': '18:00',
          'party': 1,
          'site': 'kobus',
        },
      };
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: BusBookingPage(desk: desk, initialText: '토요일 고속버스 예매해줘'),
        ),
      );
      await t.pumpAndSettle();
      expect(find.text('원주 → 서울경부'), findsOneWidget);
      expect(find.textContaining('(토요일) · 18:00 출발'), findsOneWidget);
      expect(find.text('출발 정류장을 골라 주세요'), findsNothing);
    },
  );
}
