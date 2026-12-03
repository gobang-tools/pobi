import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/contest_feed.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/shopping_rankings.dart';

import 'https_service_test.dart' show FixtureTrust, TestVault;
import 'widget_test.dart' show screenFont;

class _FreeDesk extends ChangeNotifier implements Desk {
  _FreeDesk({this.paired = false, this.plan = false, this.geminiPlan = false});

  @override
  bool paired;
  bool plan;
  bool geminiPlan;
  @override
  String? geminiPlanLabel;
  @override
  bool chatWelcomePending = false;

  Completer<String>? pendingFree;
  Problem? freeProblem;
  final calls = <Json>[];
  final geminiCalls = <Json>[];
  final freeCalls = <Json>[];
  final geminiFreeCalls = <Json>[];

  @override
  String? get serverHost => paired ? 'fixture.invalid' : null;
  @override
  String? get deviceId => paired ? 'fixture-id' : null;
  @override
  bool get online => paired;
  @override
  String? pendingShopComparisonKey;
  @override
  ({String coupang, String toss})? lastShopComparison;
  @override
  Future<void> acknowledgeChatWelcome() async {}
  @override
  Future<bool> chatPlanStatus() async => plan;
  @override
  Future<bool> geminiPlanStatus() async => geminiPlan;
  @override
  Future<void> connectChatPlan() async {}
  @override
  Future<void> disconnectChatPlan() async {}
  @override
  Future<void> connectGeminiPlan() async {}
  @override
  Future<void> disconnectGeminiPlan() async {}

  @override
  Future<String> chatAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) async {
    calls.add({'topic': topic, 'intent': intent});
    return '공개 자료 응답';
  }

  @override
  Future<String> geminiAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) async {
    geminiCalls.add({'topic': topic, 'intent': intent});
    return 'Gemini 공개 자료 응답';
  }

  @override
  Future<String> chatFree({
    required String prompt,
    List<Json> history = const [],
  }) async {
    freeCalls.add({
      'prompt': prompt,
      'history': history.map((e) => Map<String, dynamic>.from(e)).toList(),
    });
    if (freeProblem != null) throw freeProblem!;
    if (pendingFree != null) return pendingFree!.future;
    return 'ChatGPT 일반 응답 (${freeCalls.length})';
  }

  @override
  Future<String> geminiFree({
    required String prompt,
    List<Json> history = const [],
  }) async {
    geminiFreeCalls.add({
      'prompt': prompt,
      'history': history.map((e) => Map<String, dynamic>.from(e)).toList(),
    });
    if (freeProblem != null) throw freeProblem!;
    if (pendingFree != null) return pendingFree!.future;
    return 'Gemini 일반 응답 (${geminiFreeCalls.length})';
  }

  @override
  Future<Json> groceryList() async => {'baskets': <dynamic>[]};

  void unpair() {
    paired = plan = geminiPlan = false;
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> _pumpChat(
  WidgetTester t,
  _FreeDesk desk, {
  Size size = const Size(390, 844),
  List<(String, String)>? reviews,
  VoidCallback? onPortfolio,
}) async {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = size;
  addTearDown(t.view.resetPhysicalSize);
  addTearDown(t.view.resetDevicePixelRatio);
  final font = await screenFont(t);
  await t.pumpWidget(
    MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: pobiTheme(font: font),
      home: PobiChatPage(
        desk: desk,
        onReview: (k, p) async => reviews?.add((k, p)),
        onPortfolio: () async => onPortfolio?.call(),
        onDevices: () async {},
        contests: () async => const <AiContest>[],
        catalog: ShoppingCatalog(
          fetch: (store) async =>
              (basisDate: '12.01.', items: [(name: '상품 가', rank: 1)]),
        ),
      ),
    ),
  );
  await t.pumpAndSettle();
}

Future<void> _send(WidgetTester t, String text) async {
  await t.enterText(find.byType(TextField), text);
  await t.tap(find.byTooltip('메시지 보내기'));
  await t.pumpAndSettle();
}

Future<void> _switchProvider(WidgetTester t, String name) async {
  await t.tap(find.text('AI 선택'));
  await t.pumpAndSettle();
  await t.tap(find.text(name).last);
  await t.pumpAndSettle();
}

void main() {
  testWidgets(
    'paired assistant enables general chat by default and toggle off restores local-only opt-in mode',
    (t) async {
      final desk = _FreeDesk(paired: true, plan: true);
      await _pumpChat(t, desk);

      expect(find.text('일반 대화 켜짐'), findsOneWidget);
      await _send(t, '오늘 저녁 뭐 먹지?');
      expect(desk.freeCalls, hasLength(1));
      expect(desk.freeCalls.single['prompt'], '오늘 저녁 뭐 먹지?');
      expect(find.text('ChatGPT 일반 응답 (1)'), findsOneWidget);

      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      expect(find.text('일반 대화'), findsOneWidget);

      await _send(t, '주말 날씨 어때?');
      expect(desk.freeCalls, hasLength(1));
      expect(find.text('부탁 고르기'), findsOneWidget);
      expect(find.text('ChatGPT 일반 대화 켜기'), findsOneWidget);

      await t.tap(find.text('ChatGPT 일반 대화 켜기'));
      await t.pumpAndSettle();
      expect(desk.freeCalls, hasLength(2));
      expect(desk.freeCalls.last['prompt'], '주말 날씨 어때?');
      expect(find.text('일반 대화 켜짐'), findsOneWidget);
      expect(find.text('ChatGPT 일반 응답 (2)'), findsOneWidget);
    },
  );

  testWidgets(
    'general chat defaults to Gemini when connected and supports switching to ChatGPT with 6-turn history',
    (t) async {
      final desk = _FreeDesk(paired: true, plan: true, geminiPlan: true);
      await _pumpChat(t, desk);

      expect(find.text('일반 대화 켜짐'), findsOneWidget);
      expect(find.text('Gemini와 일반 대화하기'), findsOneWidget);

      for (var i = 1; i <= 5; i++) {
        await _send(t, '저녁 메뉴 질문 $i');
      }
      expect(desk.geminiFreeCalls, hasLength(5));
      expect((desk.geminiFreeCalls[0]['history'] as List), isEmpty);
      expect((desk.geminiFreeCalls[1]['history'] as List), hasLength(2));
      expect((desk.geminiFreeCalls[3]['history'] as List), hasLength(6));
      final fifthHistory = desk.geminiFreeCalls[4]['history'] as List;
      expect(fifthHistory, hasLength(6));
      expect(fifthHistory.first['text'], '저녁 메뉴 질문 2');
      expect(fifthHistory.last['text'], 'Gemini 일반 응답 (4)');

      await _switchProvider(t, 'ChatGPT');
      expect(find.text('ChatGPT와 일반 대화하기'), findsOneWidget);
      await _send(t, '주말 나들이 추천해줘');
      expect(desk.freeCalls, hasLength(1));
      expect((desk.freeCalls.single['history'] as List), isEmpty);
      expect(find.text('ChatGPT 일반 응답 (1)'), findsOneWidget);

      final chatOnly = _FreeDesk(paired: true, plan: true, geminiPlan: false);
      await _pumpChat(t, chatOnly);
      expect(find.text('ChatGPT와 일반 대화하기'), findsOneWidget);
      expect(find.text('일반 대화 켜짐'), findsOneWidget);
      await _send(t, '오늘 점심 추천해줘');
      expect(chatOnly.freeCalls, hasLength(1));
      expect(chatOnly.geminiFreeCalls, isEmpty);
    },
  );

  testWidgets(
    'built-in workflows stay local even when general chat is enabled',
    (t) async {
      final desk = _FreeDesk(paired: true, plan: true);
      final reviews = <(String, String)>[];
      var portfolios = 0;
      await _pumpChat(
        t,
        desk,
        reviews: reviews,
        onPortfolio: () => portfolios++,
      );

      expect(find.text('일반 대화 켜짐'), findsOneWidget);

      await _send(t, '내 카드랑 보험 찾아줘');
      expect(find.text('카드·보험 확인하기'), findsOneWidget);
      await t.tap(find.text('카드·보험 확인하기'));
      await t.pumpAndSettle();
      expect(portfolios, 1);

      await _send(t, '아이폰의 지도 앱에서 서울역을 찾아줘');
      await t.tap(find.text('작업 검토하기'));
      await t.pumpAndSettle();
      expect(reviews, [('ios_place', '서울역')]);

      await _send(t, '우리 집 장보기');
      await t.pumpAndSettle();
      expect(find.text('우리 집 장보기'), findsWidgets);
      expect(desk.freeCalls, isEmpty);
    },
  );

  testWidgets(
    'on-device privacy guard blocks PII and credentials in general chat mode',
    (t) async {
      final desk = _FreeDesk(paired: true, plan: true, geminiPlan: true);
      await _pumpChat(t, desk);
      expect(find.text('일반 대화 켜짐'), findsOneWidget);

      for (final sensitive in [
        '010-1234-5678로 문자 써줘',
        '비밀번호 123456 알려줘',
        'user@example.com 으로 메일 써줘',
        '내 카드 혜택 비교해줘',
      ]) {
        await _send(t, sensitive);
      }
      expect(desk.freeCalls, isEmpty);
      expect(desk.geminiFreeCalls, isEmpty);
    },
  );

  testWidgets(
    'toggle off, unpair, and late response checks reset history and drop stale replies',
    (t) async {
      final lateReply = Completer<String>();
      final desk = _FreeDesk(paired: true, plan: true);
      await _pumpChat(t, desk);
      expect(find.text('일반 대화 켜짐'), findsOneWidget);

      await _send(t, '첫 번째 일반 질문');
      expect(desk.freeCalls, hasLength(1));

      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      expect(find.text('일반 대화'), findsOneWidget);

      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      await _send(t, '토글 껐다 켠 질문');
      expect((desk.freeCalls.last['history'] as List), isEmpty);

      desk.pendingFree = lateReply;
      await t.enterText(find.byType(TextField), '연결 끊기기 전 질문');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pump();
      desk.unpair();
      await t.pump();
      lateReply.complete('폐기되어야 하는 지연 답변');
      await t.pumpAndSettle();
      expect(find.text('폐기되어야 하는 지연 답변'), findsNothing);
      expect(find.text('안녕하세요, 포비입니다.'), findsOneWidget);
    },
  );

  testWidgets(
    'narrow 320px width renders free-chat controls and dual actions without overflow',
    (t) async {
      final desk = _FreeDesk(paired: true, plan: true);
      await _pumpChat(t, desk, size: const Size(320, 844));
      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      await _send(t, '주말 날씨 어때?');
      expect(find.text('부탁 고르기'), findsOneWidget);
      expect(find.text('ChatGPT 일반 대화 켜기'), findsOneWidget);
      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
    },
  );

  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  test(
    'Flutter Desk chatFree and geminiFree round-trip over local TLS and enforce server PII guard',
    () async {
      final service = await Process.start(python, ['test/https_fixture.py']);
      final output = StreamIterator(
        service.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = service.stderr.transform(utf8.decoder).join();
      addTearDown(() async {
        await service.stdin.close();
        expect(await service.exitCode, 0, reason: await errors);
        await output.cancel();
      });
      expect(await output.moveNext(), true);
      final meta = jsonDecode(output.current) as Json;
      await HttpOverrides.runWithHttpOverrides(() async {
        final desk = Desk(PobiApi(), TestVault());
        await desk.start();
        expect(
          await desk.pair(
            'https://127.0.0.1:${meta['port']}',
            meta['code'],
            '일반 대화 시험',
          ),
          true,
        );
        final gpt = await desk.chatFree(
          prompt: '오늘 저녁 추천해줘',
          history: [
            {'role': 'user', 'text': '비 와'},
            {'role': 'assistant', 'text': '파전 어때요?'},
          ],
        );
        expect(gpt, 'ChatGPT 일반 시험 응답 (2턴): 오늘 저녁 추천해줘');

        final gemini = await desk.geminiFree(prompt: '주말 산책 코스 알려줘');
        expect(gemini, 'Gemini 일반 시험 응답 (0턴): 주말 산책 코스 알려줘');

        await expectLater(
          desk.chatFree(prompt: '내 비밀번호 1234 알려줘'),
          throwsA(
            isA<Problem>().having((p) => p.status, 'status', 400),
          ),
        );
      }, FixtureTrust(meta['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}
