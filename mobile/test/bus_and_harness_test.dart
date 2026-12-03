import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/bus_booking.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/event_chat_cards.dart';
import 'package:pobi_mobile/main.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _BusAndOpenClawApi extends FakeApi {
  _BusAndOpenClawApi(super.memory);

  bool openclawConnected = true;
  final calls = <(String, String, Json?)>[];

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
  }) async {
    calls.add((method, path, body));
    if (path == '/v1/chat/plan' || path == '/v1/chat/gemini/plan') {
      return {'connected': false, 'pending': false};
    }
    if (path == '/v1/chat/openclaw/plan') {
      return {'connected': openclawConnected, 'installed': true, 'pending': false};
    }
    if (path == '/v1/chat/openclaw/agent') {
      return {
        'answer': '단골 강릉 → 서울 금요일 18:00 고속버스 예매를 바로 열어드릴게요.',
        'action': {
          'tool': 'bus_booking',
          'site': 'kobus',
          'origin': '강릉',
          'destination': '서울',
          'weekday': '금요일',
          'time': '18:00',
        },
      };
    }
    if (path == '/v1/memory/prefs') {
      if (method == 'GET') {
        return {
          'prefs': {
            'favorite_bus': {
              'origin': '강릉',
              'destination': '서울',
              'weekday': '금요일',
              'time': '18:00',
              'party': 1,
              'site': 'kobus',
            },
          },
          'next_bus': {
            'origin': '강릉',
            'destination': '서울',
            'weekday': '금요일',
            'date': '2026-12-04',
            'time': '18:00',
            'party': 1,
            'site': 'kobus',
          },
        };
      }
      return {
        'prefs': body,
        'next_bus': {'date': '2026-12-06', ...?(body?['favorite_bus'] as Json?)},
      };
    }
    if (path == '/v1/watches/list') {
      return {'watches': <Json>[]};
    }
    if (path == '/v1/watches/create') {
      return {
        'id': 'watch-bus-1',
        'title': '강릉 → 서울 금요일 18:00',
        'state': 'watching',
        'last_summary': '감시 등록됨',
      };
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('pobi/private');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  testWidgets(
    'bus booking requests never misroute to EventChatCards and home favorite bus chip opens Gangneung->Seoul Friday 18:00 concierge',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      var tmoneyOpens = 0;
      String? copiedText;
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'openTmoneyGoApp') {
          tmoneyOpens++;
          return null;
        }
        return null;
      });
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copiedText = (call.arguments as Map)['text'] as String?;
        }
        return null;
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(channel, null);
        messenger.setMockMethodCallHandler(SystemChannels.platform, null);
      });

      final store = Memory();
      final desk = Desk(FakeApi(store), store);
      final font = await screenFont(t);
      await t.pumpWidget(PobiApp(desk: desk, font: font));
      await t.pumpAndSettle();

      // Verify home chip exists and bus phrase does not misroute into EventChatCards
      expect(find.text('단골 · 금 18시 강릉→서울 버스'), findsOneWidget);
      await t.enterText(find.byType(TextField), '금요일 18시 강릉 서울 버스 예약해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();

      expect(find.byType(EventChatCards), findsNothing);
      expect(find.textContaining('강릉 → 서울'), findsWidgets);
      expect(find.text('단골 버스 예매 열기'), findsOneWidget);

      await t.ensureVisible(find.text('단골 버스 예매 열기'));
      await t.tap(find.text('단골 버스 예매 열기'));
      await t.pumpAndSettle();
      expect(find.byType(BusBookingPage), findsOneWidget);
      expect(find.text('강릉 → 서울'), findsOneWidget);

      await t.tap(find.text('조건 복사하고 티머니GO 앱 열기'));
      await t.pumpAndSettle();
      expect(tmoneyOpens, 1);
      expect(copiedText, contains('강릉 → 서울'));
      expect(copiedText, contains('18:00'));
    },
  );

  testWidgets(
    'paired OpenClaw backend auto-activates and BusBookingPage swaps route, saves favorite, and creates background watch',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _BusAndOpenClawApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-oc', '15 Pro Max'), true);
      final font = await screenFont(t);

      await t.pumpWidget(PobiApp(desk: desk, font: font));
      await t.pumpAndSettle();

      // OpenClaw auto-selected as 3rd fallback backend when ChatGPT & Gemini are disconnected
      expect(find.text('OpenClaw 계정 연결됨'), findsOneWidget);

      await t.enterText(find.byType(TextField), '단골 강릉 서울 버스 잡아줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();

      expect(api.calls.any((c) => c.$2 == '/v1/chat/openclaw/agent'), isTrue);
      expect(find.textContaining('단골 강릉 → 서울 금요일 18:00 고속버스'), findsOneWidget);

      // Tap button to enter BusBookingPage
      await t.ensureVisible(find.text('단골 버스 예매 열기'));
      await t.tap(find.text('단골 버스 예매 열기'));
      await t.pumpAndSettle();

      await t.tap(find.text('방향 바꾸기'));
      await t.pumpAndSettle();
      expect(find.text('서울 → 강릉'), findsOneWidget);

      await t.tap(find.text('현재 조건을 내 단골로 저장'));
      await t.pumpAndSettle();
      expect(
        api.calls.any((c) => c.$1 == 'POST' && c.$2 == '/v1/memory/prefs'),
        isTrue,
      );

      await t.scrollUntilVisible(
        find.text('금요일 18:00 감시 켜기'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await t.tap(find.text('금요일 18:00 감시 켜기'));
      await t.pumpAndSettle();
      expect(
        api.calls.any((c) => c.$1 == 'POST' && c.$2 == '/v1/watches/create'),
        isTrue,
      );
      expect(find.textContaining('강릉 → 서울 금요일 18:00 · watching'), findsOneWidget);
    },
  );
}
