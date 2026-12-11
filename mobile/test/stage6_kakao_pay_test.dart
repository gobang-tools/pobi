import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/kakao_pay_hub_page.dart';
import 'package:pobi_mobile/mini_apps_page.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/web_session_page.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _Stage6Api extends FakeApi {
  _Stage6Api(super.memory);

  final List<(String, String, Json?)> calls = [];
  bool kakaoConnected = false;
  bool naverLoggedIn = true;
  String preferredPay = 'naver_pay';
  String notifyChannel = 'kakao';
  Json? lastError = {
    'code': 'KOE205',
    'step': 2,
    'title': '‘카카오톡 메시지 전송’ 체크만 켜주세요',
    'guide': '동의항목에서 talk_message를 켜 주세요.',
    'action_label': '동의항목 설정 열기',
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
    if (path == '/v1/notifications') {
      return {
        'channel': kakaoConnected ? 'kakao' : 'local',
        'kakao_connected': kakaoConnected,
        'rest_key_masked': kakaoConnected ? 'abcd••••3456' : '',
        'redirect_uri': 'http://127.0.0.1:18874/oauth/kakao',
        'last_error': lastError,
        'steps': const [],
        'recent_alerts': const [],
      };
    }
    if (path == '/v1/notifications/open-console') {
      return {'opened': true, 'url': 'https://developers.kakao.com/console/app'};
    }
    if (path == '/v1/notifications/start-auth') {
      kakaoConnected = true;
      lastError = null;
      return {
        'started': true,
        'opened': true,
        'rest_key_masked': 'abcd••••3456',
      };
    }
    if (path == '/v1/notifications/test') {
      return {
        'kakao_sent': kakaoConnected,
        'local_sent': true,
        'status': {
          'channel': kakaoConnected ? 'kakao' : 'local',
          'kakao_connected': kakaoConnected,
          'rest_key_masked': kakaoConnected ? 'abcd••••3456' : '',
          'redirect_uri': 'http://127.0.0.1:18874/oauth/kakao',
          'last_error': null,
        },
      };
    }
    if (path == '/v1/memory/prefs') {
      if (method == 'POST' && body != null) {
        if (body['preferred_pay'] is String) preferredPay = body['preferred_pay'] as String;
        if (body['notify_channel'] is String) notifyChannel = body['notify_channel'] as String;
      }
      return {
        'prefs': {
          'preferred_pay': preferredPay,
          'notify_channel': notifyChannel,
          'assistant_tone': 'friendly',
          'assistant_name': '포비',
        },
      };
    }
    if (path == '/v1/web-session/sites') {
      return {
        'sites': [
          {'id': 'naver_shopping', 'label': '네이버 쇼핑', 'custom': false, 'logged_in': naverLoggedIn},
          {'id': 'kakao_booking', 'label': '카카오 예약하기', 'custom': false, 'logged_in': false},
        ],
        'pay_readiness': {
          'naver_logged_in': naverLoggedIn,
          'kakao_logged_in': false,
        },
        'ttl_days': 14,
      };
    }
    if (path == '/v1/web-session/open' || path == '/v1/web-session/observe') {
      return {
        'url': 'https://order.example.kr/checkout',
        'title': '주문서 결제 직전',
        'gate': 'payment',
        'host': 'pay.naver.com',
        'buttons': [
          {'id': 1, 'label': '결제하기', 'commit': true, 'payment': true},
        ],
        'inputs': const [],
      };
    }
    if (path == '/v1/web-session/gate_status') {
      return {'running': true, 'gate': 'payment', 'host': 'pay.naver.com'};
    }
    if (path == '/v1/chat/status') {
      return {'provider': 'gemini', 'connected': true, 'plan': 'Google AI Pro'};
    }
    if (path == '/v1/briefing/today') {
      return {'enabled': false, 'lines': const [], 'urgent_ready': const [], 'conflicts': const []};
    }
    if (path == '/v1/mini-apps') {
      return {'apps': const [], 'templates': const [], 'max_apps': 32};
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  testWidgets(
    'Stage 6: Kakao 1-min wizard, auto-troubleshooting, 3-Pay selector, and WebSession payment handoff bar',
    (t) async {
      String? copiedClipboard;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copiedClipboard = (call.arguments as Map)['text'] as String?;
        }
        return null;
      });
      const privateBridge = MethodChannel('pobi/private');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(privateBridge, (call) async => null);
      addTearDown(() {
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(SystemChannels.platform, null);
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(privateBridge, null);
      });
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _Stage6Api(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: KakaoPayHubPage(desk: desk),
        ),
      );
      await t.pumpAndSettle();

      // Shows auto-troubleshooting card (KOE205) + Naver Pay readiness badge + collapsed Discord note
      expect(find.byKey(const ValueKey('kakao-error-guide-card')), findsOneWidget);
      expect(find.textContaining('카카오톡 메시지 전송'), findsWidgets);

      // Copy redirect & select Toss Pay
      final copyBtn = find.byKey(const ValueKey('kakao-copy-redirect-btn'));
      await t.scrollUntilVisible(copyBtn, 150);
      await t.ensureVisible(copyBtn);
      await t.pumpAndSettle();
      await t.tap(copyBtn);
      await t.pumpAndSettle();
      expect(copiedClipboard, 'http://127.0.0.1:18874/oauth/kakao');

      final tossChip = find.byKey(const ValueKey('pay-choice-toss_pay'));
      await t.scrollUntilVisible(tossChip, 200);
      await t.ensureVisible(tossChip);
      await t.pumpAndSettle();
      expect(find.text('로그인 확인됨'), findsOneWidget);
      await t.tap(tossChip);
      await t.pumpAndSettle();
      expect(api.preferredPay, 'toss_pay');

      // Open console & trigger clipboard auth -> switches into connected state with test alert button
      final openConsoleBtn = find.byKey(const ValueKey('kakao-open-console-btn'));
      await t.scrollUntilVisible(openConsoleBtn, -200);
      await t.ensureVisible(openConsoleBtn);
      await t.pumpAndSettle();
      await t.tap(openConsoleBtn);
      await t.pumpAndSettle();
      final clipAuthBtn = find.byKey(const ValueKey('kakao-clipboard-connect-btn'));
      await t.scrollUntilVisible(clipAuthBtn, 200);
      await t.ensureVisible(clipAuthBtn);
      await t.pumpAndSettle();
      await t.tap(clipAuthBtn);
      await t.pumpAndSettle();
      final refreshBtn = find.byKey(const ValueKey('kakao-refresh-status-btn'));
      await t.scrollUntilVisible(refreshBtn, 150);
      await t.ensureVisible(refreshBtn);
      await t.pumpAndSettle();
      await t.tap(refreshBtn);
      await t.pumpAndSettle();

      final testAlertBtn = find.byKey(const ValueKey('kakao-test-alert-btn'));
      await t.scrollUntilVisible(testAlertBtn, -200);
      await t.ensureVisible(testAlertBtn);
      await t.pumpAndSettle();
      expect(testAlertBtn, findsOneWidget);
      await t.tap(testAlertBtn);
      await t.pumpAndSettle();
      await t.drag(find.byType(ListView), const Offset(0, 600));
      await t.pumpAndSettle();
      expect(find.textContaining('딩동! 카카오톡'), findsOneWidget);

      // WebSessionPage on gate == 'payment' renders 3-Pay Companion bar with toss_pay prioritized
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            initialSite: 'naver_shopping',
            initialQuery: '무향 세제',
          ),
        ),
      );
      await t.pumpAndSettle();

      expect(find.byKey(const ValueKey('pay-companion-bar')), findsOneWidget);
      expect(find.text('🔵 토스페이 열기 (선호)'), findsOneWidget);
      expect(find.byKey(const ValueKey('pay-handoff-naver_pay')), findsOneWidget);
      expect(find.byKey(const ValueKey('pay-handoff-kakao_pay')), findsOneWidget);
    },
  );

  testWidgets(
    'Stage 6: MiniApp runner Kakao share summary button & non-hijacking chat routing',
    (t) async {
      String? copiedClipboard;
      String? nativeSharedText;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copiedClipboard = (call.arguments as Map)['text'] as String?;
        }
        return null;
      });
      const privateBridge = MethodChannel('pobi/private');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(privateBridge, (call) async {
        if (call.method == 'shareText') {
          nativeSharedText = (call.arguments as Map)['text'] as String?;
          return false;
        }
        return null;
      });
      addTearDown(() {
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(SystemChannels.platform, null);
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(privateBridge, null);
      });
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _Stage6Api(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://100.64.0.10:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      final app = <String, dynamic>{
        'id': 'app_share_1',
        'title': '제주 2박3일 정산 보드',
        'description': '공유 테스트',
        'category': 'travel',
        'theme': 'peach',
        'icon_emoji': '🏝️',
        'generated_by': 'gemini',
        'pinned': false,
        'blocks': [
          {'id': 's1', 'type': 'split_calc', 'title': '숙소 N빵', 'total_krw': 180000, 'people': 3},
        ],
        'state': const <String, dynamic>{},
      };

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: MiniAppRunnerPage(desk: desk, initialApp: app),
        ),
      );
      await t.pumpAndSettle();
      final shareBtn = find.byKey(const ValueKey('miniapp-share-summary-btn'));
      await t.scrollUntilVisible(shareBtn, 200);
      await t.ensureVisible(shareBtn);
      await t.pumpAndSettle();
      await t.tap(shareBtn);
      await t.pumpAndSettle();
      expect(nativeSharedText, contains('1인당 60,000원'));
      expect(copiedClipboard, contains('1인당 60,000원'));

      // Verify chat routes Kakao/Pay setup queries cleanly without hijacking shopping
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
      await t.enterText(find.byType(TextField), '카톡 알림 연결해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('카톡 알림 · 간편결제 설정 열기'), findsOneWidget);

      await t.enterText(find.byType(TextField), '네이버 쇼핑에서 무향 세제 최저가');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('맥 전용 Chrome에서 열기'), findsWidgets);
    },
  );
}
