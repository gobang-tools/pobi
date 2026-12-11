import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/dining_agent.dart';
import 'package:pobi_mobile/main.dart';
import 'package:pobi_mobile/web_session_page.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _AssistantApi extends FakeApi {
  _AssistantApi(super.memory);

  final agentPrompts = <Json>[];
  final diningOps = <(String, Json)>[];
  final webOps = <(String, Json?)>[];

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/chat/plan') {
      return {'connected': false, 'pending': false};
    }
    if (path == '/v1/chat/gemini/plan') {
      return {'connected': true, 'pending': false, 'plan': 'Google AI Ultra'};
    }
    if (path == '/v1/chat/gemini/agent') {
      agentPrompts.add({'path': path, ...?body});
      final prompt = body?['prompt'] as String? ?? '';
      if (prompt.contains('서울 어디')) {
        return {
          'answer': '어느 동네와 몇 분이신지 알려주시면 맥 전용 Chrome의 캐치테이블이나 헤이유미로 바로 도와드릴게요.',
          'action': null,
        };
      }
      if (prompt.contains('성수동')) {
        return {
          'answer': '성수동 파스타집 2명 기준으로 맥 전용 Chrome의 캐치테이블이나 헤이유미 실시간 빈자리를 열어드릴 수 있어요.',
          'action': {
            'tool': 'web_session',
            'site': 'catchtable',
            'query': '성수동 파스타',
            'goal': '성수동 파스타 2명 저녁 7시 찾기',
          },
        };
      }
      return {
        'answer': '안녕하세요, 포비입니다. 무엇을 도와드릴까요?',
        'action': null,
      };
    }
    if (path == '/v1/web-session/open') {
      webOps.add((path, body));
      return {
        'host': 'app.catchtable.co.kr',
        'title': '캐치테이블',
        'excerpt': '원하는 매장을 찾아보세요',
        'gate': null,
        'buttons': <Json>[],
        'inputs': <Json>[],
        'screenshot_b64': null,
        'snapshot_id': 'snap-agent-1',
      };
    }
    if (path.startsWith('/v1/dining/')) {
      diningOps.add((path, {...?body}));
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('pobi/private');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  Future<void> say(WidgetTester t, String text) async {
    await t.enterText(find.byType(TextField), text);
    await t.tap(find.byTooltip('메시지 보내기'));
    await t.pumpAndSettle();
  }

  testWidgets(
    'unpaired landing greets as personal assistant and runs deterministic CatchTable/HeyYumi concierge with 0 metered calls',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      var catchTableOpens = 0;
      String? copied;
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'openCatchTableApp') {
          catchTableOpens++;
          return null;
        }
        return null;
      });
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') {
          copied = (call.arguments as Map)['text'] as String?;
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
      await t.pumpWidget(
        MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: ThemeData(platform: TargetPlatform.iOS),
          home: PobiApp(desk: desk, font: font),
        ),
      );
      await t.pumpAndSettle();

      expect(find.text('안녕하세요, 포비입니다.'), findsOneWidget);
      expect(find.textContaining('오늘 도와드릴 일이 있나요?'), findsOneWidget);
      expect(find.text('서울 식당 빈자리 예약'), findsOneWidget);
      expect(find.text('맥 Chrome 웹 예약'), findsOneWidget);

      await say(t, '안녕하세요');
      expect(
        find.textContaining('안녕하세요, 포비입니다. 오늘 도와드릴 일이 있나요?'),
        findsWidgets,
      );

      await say(t, '캐치테이블을 통해 서울 어디 식당 빈자리 보고 예약해줘');
      expect(find.textContaining('아이폰 보안 정책상 캐치테이블 앱'), findsOneWidget);

      await say(t, '성수동 2명 지금');
      expect(find.textContaining('성수동 · 2명 조건으로 정리했어요'), findsOneWidget);

      await t.ensureVisible(find.text('조건 복사하고 캐치테이블 열기'));
      await t.tap(find.text('조건 복사하고 캐치테이블 열기'));
      await t.pumpAndSettle();
      expect(catchTableOpens, 1);
      expect(copied, '성수동 · 2명');

      await t.ensureVisible(find.text('헤이유미로 지금 빈자리 확인').last);
      await t.tap(find.text('헤이유미로 지금 빈자리 확인').last);
      await t.pumpAndSettle();
      expect(find.byType(DiningAgentPage), findsOneWidget);
      expect(find.text('성수동'), findsOneWidget);
    },
  );

  testWidgets(
    'AI-First paired assistant routes dining & CatchTable queries to Gemini agent and opens WebSessionPage from structured action',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _AssistantApi(store);
      final desk = Desk(api, store);
      expect(
        await desk.pair('https://mac.local:18875', 'code-1', '15 Pro Max'),
        true,
      );
      final font = await screenFont(t);
      await t.pumpWidget(PobiApp(desk: desk, font: font));
      await t.pumpAndSettle();

      expect(find.text('Gemini 계정 연결됨 · Google AI Ultra'), findsOneWidget);
      expect(find.text('일반 대화 켜짐'), findsOneWidget);

      // AI-First: dining query goes straight to /v1/chat/gemini/agent, 0 HeyYumi calls!
      await say(t, '캐치테이블을 통해 서울 어디 식당 빈자리 보고 예약해줘');
      expect(api.agentPrompts, hasLength(1));
      expect(api.diningOps, isEmpty);
      expect(find.textContaining('어느 동네와 몇 분이신지'), findsOneWidget);

      // Turn 2 with specifics triggers AI action for WebSessionPage + HeyYumi option.
      await say(t, '성수동 파스타집 2명 오늘 저녁 7시');
      expect(api.agentPrompts, hasLength(2));
      expect(find.text('맥 전용 Chrome에서 열기'), findsWidgets);
      expect(find.text('헤이유미로 지금 빈자리 확인'), findsWidgets);
      expect(api.diningOps, isEmpty);

      // PII and finance are still blocked on-device before calling Gemini agent.
      await say(t, '010-1234-5678로 예약 문자 보내줘');
      await say(t, '내 카드 혜택 알려줘');
      expect(api.agentPrompts, hasLength(2));

      // Tapping primary AI action opens WebSessionPage pre-configured and opens CatchTable in Mac Chrome.
      final openBtn = find.text('맥 전용 Chrome에서 열기').last;
      await t.ensureVisible(openBtn);
      await t.pumpAndSettle();
      await t.tap(openBtn);
      await t.pumpAndSettle();
      expect(find.byType(WebSessionPage), findsOneWidget);
      expect(api.webOps, hasLength(1));
      expect(api.webOps.single.$2?['site'], 'catchtable');
    },
  );
}
