import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/kakao_pay_hub_page.dart';
import 'package:pobi_mobile/mini_apps_page.dart';
import 'package:pobi_mobile/voice_composer.dart';
import 'package:pobi_mobile/web_session_page.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _RegressionApi extends FakeApi {
  _RegressionApi(super.memory);

  bool failNextMiniAppSave = false;
  bool return401OnNotifications = false;
  bool returnInvalidNotifications = false;
  bool returnBackedFalse = false;
  final List<(String, String, Json?)> calls = [];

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
    if (path == '/v1/notifications') {
      if (return401OnNotifications) {
        throw const Problem('기기 등록 해제됨', 401);
      }
      if (returnInvalidNotifications) {
        throw const FormatException('bad json');
      }
      return {
        'channel': 'kakao',
        'kakao_connected': false,
        'rest_key_masked': '',
        'redirect_uri': 'http://127.0.0.1:18874/oauth/kakao',
        'last_error': {
          'code': 'access_denied',
          'step': 2,
          'title': '카카오 로그인 동의가 취소되었어요',
          'guide': '다시 로그인 시도해 주세요.',
          'action_label': '다시 로그인 시도',
        },
        'recent_alerts': [],
      };
    }
    if (path == '/v1/notifications/start-auth') {
      return {'started': true, 'opened': false, 'rest_key_masked': 'abcd••••3456'};
    }
    if (path == '/v1/memory/prefs') {
      return {
        'prefs': {
          'preferred_pay': 'kakao_pay',
          'notify_channel': 'kakao',
        },
      };
    }
    if (path == '/v1/web-session/sites') {
      return {
        'sites': [],
        'pay_readiness': {'naver_logged_in': true, 'kakao_logged_in': true},
      };
    }
    if (path == '/v1/web-session/open' || path == '/v1/web-session/observe') {
      return {
        'snapshot_id': 'snap_valid_1',
        'url': 'https://msearch.shopping.naver.com/',
        'host': 'msearch.shopping.naver.com',
        'title': '네이버 쇼핑 목록',
        'excerpt': '정상 목록',
        'gate': null,
        'has_back_tab': true,
        'buttons': <Json>[],
        'inputs': <Json>[],
      };
    }
    if (path == '/v1/web-session/back_tab') {
      return returnBackedFalse
          ? {'backed': false, 'has_back_tab': false}
          : {
              'backed': true,
              'snapshot_id': 'snap_parent_2',
              'url': 'https://msearch.shopping.naver.com/',
              'host': 'msearch.shopping.naver.com',
              'title': '이전 목록',
              'excerpt': '복귀 완료',
              'gate': null,
              'buttons': <Json>[],
              'inputs': <Json>[],
            };
    }
    if (path == '/v1/web-session/progress') {
      return {'active': true, 'step': 1, 'max_steps': 4, 'detail': '확인 중'};
    }
    if (path == '/v1/mini-apps') {
      return {'apps': [], 'max_apps': 32, 'max_pinned': 2};
    }
    if (path == '/v1/mini-apps/state') {
      if (failNextMiniAppSave) {
        throw const Problem('저장 실패 테스트', 500);
      }
      return {
        'id': body?['id'] ?? 'app_1',
        'title': '일정 보드',
        'theme': 'lavender',
        'icon_emoji': '📅',
        'pinned': false,
        'blocks': [
          {
            'id': 'b_brief',
            'type': 'live_source_bind',
            'title': '오늘 충돌',
            'source': 'briefing',
            'live_data': {
              'summary': '단골 버스 일정 충돌 1건',
              'items': [
                {'message': '일정 충돌 경고: 18:00 단골 버스 ↔ 18:30 저녁 예약'},
              ],
            },
          },
          {
            'id': 'b_chk',
            'type': 'checklist',
            'title': '체크',
            'items': ['첫 항목'],
          },
        ],
        'state': body?['state'] ?? <String, dynamic>{},
      };
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

Future<Desk> _pairedDesk(Memory mem, _RegressionApi api) async {
  mem.content =
      '{"origin":"https://100.64.0.10:18875","device_id":"d1","token":"tok","label":"폰"}';
  final desk = Desk(api, mem);
  await desk.start();
  return desk;
}

void main() {
  testWidgets('Desk clears corrupt stored JSON and retires on direct _authCall 401', (t) async {
    final mem = Memory()..content = '{corrupt_json';
    final api = _RegressionApi(mem);
    final desk = Desk(api, mem);
    final ok = await desk.start();
    expect(ok, isTrue);
    expect(desk.storageBlocked, isFalse);
    expect(desk.paired, isFalse);
    expect(mem.content, isNull);

    final paired = await _pairedDesk(mem, api);
    api.return401OnNotifications = true;
    await expectLater(paired.notificationsStatus(), throwsA(isA<Problem>()));
    expect(paired.paired, isFalse);
  });

  testWidgets('KakaoPayHubPage handles 390px layout, access_denied retry, and loading finally', (t) async {
    await screenFont(t);
    t.view.physicalSize = const Size(390, 844);
    t.view.devicePixelRatio = 1.0;
    addTearDown(() {
      t.view.resetPhysicalSize();
      t.view.resetDevicePixelRatio();
    });

    final mem = Memory();
    final api = _RegressionApi(mem);
    final desk = await _pairedDesk(mem, api);

    await t.pumpWidget(
      MaterialApp(home: KakaoPayHubPage(desk: desk)),
    );
    await t.pumpAndSettle();

    final retryBtn = find.text('다시 로그인 시도');
    await t.ensureVisible(retryBtn);
    await t.tap(retryBtn);
    await t.pumpAndSettle();
    expect(
      api.calls.any(
        (c) => c.$2 == '/v1/notifications/start-auth' && c.$3?['use_mac_clipboard'] != true,
      ),
      isTrue,
    );
    expect(
      api.calls.any((c) => c.$2 == '/v1/notifications/open-console'),
      isFalse,
    );

    final kakaoWebBadge = find.text('카카오 웹 로그인됨');
    await t.scrollUntilVisible(kakaoWebBadge, 200);
    expect(kakaoWebBadge, findsOneWidget);
    expect(t.takeException(), isNull);

    // Non-Problem error must still exit _loading spinner via finally
    api.returnInvalidNotifications = true;
    await t.pumpWidget(
      MaterialApp(home: KakaoPayHubPage(key: const ValueKey('reload'), desk: desk)),
    );
    await t.pumpAndSettle();
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.textContaining('문제가 생겼어요'), findsOneWidget);
  });

  testWidgets('MiniAppsVault & MiniAppRunnerPage fix 390px overflow, briefing message, prompt dispose & state rollback', (t) async {
    await screenFont(t);
    t.view.physicalSize = const Size(390, 844);
    t.view.devicePixelRatio = 1.0;
    addTearDown(() {
      t.view.resetPhysicalSize();
      t.view.resetDevicePixelRatio();
    });

    final mem = Memory();
    final api = _RegressionApi(mem);
    final desk = await _pairedDesk(mem, api);

    await t.pumpWidget(MaterialApp(home: MiniAppsVaultPage(desk: desk)));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);

    final initialApp = {
      'id': 'app_1',
      'title': '일정 보드',
      'theme': 'lavender',
      'icon_emoji': '📅',
      'pinned': false,
      'blocks': [
        {
          'id': 'b_brief',
          'type': 'live_source_bind',
          'title': '오늘 충돌',
          'source': 'briefing',
          'live_data': {
            'summary': '단골 버스 일정 충돌 1건',
            'items': [
              {'message': '일정 충돌 경고: 18:00 단골 버스 ↔ 18:30 저녁 예약'},
            ],
          },
        },
        {
          'id': 'b_chk',
          'type': 'checklist',
          'title': '체크',
          'items': ['첫 항목'],
        },
      ],
      'state': <String, dynamic>{},
    };

    await t.pumpWidget(MaterialApp(home: MiniAppRunnerPage(desk: desk, initialApp: initialApp)));
    await t.pumpAndSettle();

    // Briefing conflict message must render
    expect(find.textContaining('일정 충돌 경고: 18:00 단골 버스'), findsOneWidget);

    // Failed state update rolls back optimistic checkbox state
    api.failNextMiniAppSave = true;
    await t.ensureVisible(find.text('첫 항목'));
    await t.tap(find.text('첫 항목'));
    await t.pumpAndSettle();
    expect(find.textContaining('저장 실패 테스트'), findsOneWidget);
    await t.ensureVisible(find.text('첫 항목'));
    expect(find.text('1/1 완료'), findsNothing);
    expect(find.byIcon(Icons.radio_button_unchecked_rounded), findsOneWidget);
    expect(find.text('0/1 완료'), findsOneWidget);

    // Checklist add prompt dialog closes cleanly without ctrl.dispose crash
    api.failNextMiniAppSave = false;
    final addBtn = find.text('항목 추가');
    await t.ensureVisible(addBtn);
    await t.tap(addBtn);
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField).last, '여분 케이블');
    await t.tap(find.text('추가'));
    await t.pumpAndSettle();
    expect(find.text('여분 케이블'), findsOneWidget);
    expect(t.takeException(), isNull);
  });

  testWidgets('WebSessionPage preserves observation on backed:false and disposes cleanly', (t) async {
    await screenFont(t);
    final mem = Memory();
    final api = _RegressionApi(mem)..returnBackedFalse = true;
    final desk = await _pairedDesk(mem, api);

    await t.pumpWidget(
      MaterialApp(
        home: WebSessionPage(
          desk: desk,
          initialSite: 'naver_shopping',
          initialQuery: '세제',
        ),
      ),
    );
    await t.pumpAndSettle();

    expect(find.text('네이버 쇼핑 목록'), findsOneWidget);
    final backBtn = find.byKey(const ValueKey('web-session-back-tab-btn'));
    await t.ensureVisible(backBtn);
    await t.tap(backBtn);
    await t.pumpAndSettle();

    // Observation remains intact and explains no parent tab exists
    expect(find.text('네이버 쇼핑 목록'), findsOneWidget);
    expect(find.textContaining('돌아갈 이전 탭이 없어요'), findsOneWidget);

    // Disposing WebSessionPage never throws setState after dispose
    await t.pumpWidget(const MaterialApp(home: SizedBox()));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
  });

  test('VoiceComposer.dispose clears MethodChannel handler safely', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    const channel = MethodChannel('pobi/speech');
    final voice = VoiceComposer(channel: channel);
    voice.dispose();

    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final encoded = const StandardMethodCodec().encodeMethodCall(
      const MethodCall('onSpeechError', '늦은 콜백'),
    );
    await messenger.handlePlatformMessage('pobi/speech', encoded, (_) {});
  });
}
