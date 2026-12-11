import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/event_chat_cards.dart';
import 'package:pobi_mobile/grocery_page.dart';
import 'package:pobi_mobile/main.dart';

import 'https_service_test.dart' show FixtureTrust, TestVault;
import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _ScenarioApi extends FakeApi {
  _ScenarioApi(super.memory);

  final freePrompts = <Json>[];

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
      return {'connected': true, 'pending': false, 'welcomePending': false};
    }
    if (path == '/v1/chat/gemini/plan') {
      return {'connected': true, 'pending': false, 'plan': 'Google AI Pro'};
    }
    if (path == '/v1/chat/free' || path == '/v1/chat/gemini/free') {
      freePrompts.add({'path': path, ...?body});
      final history = (body?['history'] as List?)?.length ?? 0;
      return {
        'answer':
            '${path.contains('gemini') ? 'Gemini' : 'ChatGPT'} 실사용 시나리오 응답 ($history턴)',
      };
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  Future<void> say(WidgetTester t, String text) async {
    await t.enterText(find.byType(TextField), text);
    await t.tap(find.byTooltip('메시지 보내기'));
    await t.pumpAndSettle();
  }

  testWidgets(
    'S5-A: unpaired PobiApp supports full offline tools, public events, Gemini notice, and HTTPS guard',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(430, 932);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _ScenarioApi(store);
      final desk = Desk(api, store);
      final font = await screenFont(t);

      await t.pumpWidget(PobiApp(desk: desk, font: font));
      await t.pumpAndSettle();

      expect(find.text('포비 대화'), findsOneWidget);
      expect(find.text('안녕하세요, 포비입니다.'), findsOneWidget);
      expect(find.textContaining('오늘 도와드릴 일이 있나요?'), findsOneWidget);
      expect(find.text('예약·응모'), findsOneWidget);
      expect(find.text('내 맥에 연결하기'), findsOneWidget);

      await t.tap(find.text('다른 부탁 고르기'));
      await t.pumpAndSettle();
      for (final label in [
        '토스에서 카드·보험 찾기',
        '우리 집 장보기',
        '빈자리 찾고 예약 부탁하기',
        '공모전 제출',
        '기차표 예매',
        'AI 공모전',
      ]) {
        final item = find.text(label);
        await t.scrollUntilVisible(
          item,
          200,
          scrollable: find.byType(Scrollable).last,
        );
        expect(item, findsWidgets);
      }
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();

      await t.tap(find.text('내 맥에 연결하기'));
      await t.pumpAndSettle();
      await t.enterText(
        find.widgetWithText(TextField, '맥의 HTTPS 주소'),
        'http://127.0.0.1:18874',
      );
      await t.enterText(
        find.widgetWithText(TextField, '일회용 등록 코드'),
        '123456',
      );
      final connectButton = find.descendant(
        of: find.byType(PairPage),
        matching: find.byIcon(Icons.link),
      );
      await t.ensureVisible(connectButton);
      await t.tap(connectButton);
      await t.pumpAndSettle();
      expect(find.text('https://로 시작하는 맥의 서버 주소를 입력해 주세요.'), findsOneWidget);

      await t.tap(find.byTooltip('대화로 돌아가기'));
      await t.pumpAndSettle();

      await say(t, '오늘 저녁 뭐 먹지?');
      expect(find.text('부탁 고르기'), findsOneWidget);
      expect(api.requests, isEmpty);

      await say(t, '내 카드랑 보험 찾아줘');
      expect(find.text('카드·보험 확인하기'), findsOneWidget);

      await say(t, '비밀번호 123456 알려줘');
      expect(find.textContaining('개인 정보가 담긴 요청은'), findsOneWidget);

      await say(t, '예약·응모 준비해 줘');
      expect(find.byType(EventChatCards), findsOneWidget);
      expect(find.text('예약·응모 전체 보기'), findsOneWidget);

      await t.tap(find.text('AI 선택'));
      await t.pumpAndSettle();
      await t.tap(find.text('Gemini').last);
      await t.pumpAndSettle();
      expect(find.text('Gemini · 맥 등록 전'), findsOneWidget);
      expect(api.requests, isEmpty);
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'S5-B: paired PobiApp runs 2-turn free chat, blocks PII, resets history on switch, and opens grocery',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(430, 932);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _ScenarioApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-1', '15 Pro Max'), true);
      final font = await screenFont(t);

      await t.pumpWidget(PobiApp(desk: desk, font: font));
      await t.pumpAndSettle();

      expect(find.text('일반 대화 켜짐'), findsOneWidget);

      await say(t, '오늘 저녁 뭐 먹지?');
      await say(t, '더 간단한 걸로 추천해줘');
      expect(api.freePrompts, hasLength(2));
      expect(api.freePrompts.last['path'], '/v1/chat/gemini/free');
      expect(find.text('Gemini 실사용 시나리오 응답 (0턴)'), findsOneWidget);
      expect(find.text('Gemini 실사용 시나리오 응답 (2턴)'), findsOneWidget);

      await say(t, '비밀번호 1234');
      expect(api.freePrompts, hasLength(2));

      await t.tap(find.text('AI 선택'));
      await t.pumpAndSettle();
      await t.tap(find.text('ChatGPT').last);
      await t.pumpAndSettle();
      await say(t, '주말 나들이 추천해줘');
      expect(api.freePrompts, hasLength(3));
      expect(api.freePrompts.last['path'], '/v1/chat/free');
      expect(find.text('ChatGPT 실사용 시나리오 응답 (0턴)'), findsOneWidget);

      await say(t, '우리 집 장보기');
      expect(find.byType(GroceryPage), findsOneWidget);
      expect(api.freePrompts, hasLength(3));
      expect(t.takeException(), isNull);
    },
  );

  final python =
      Platform.environment['POBI_TEST_PYTHON'] ?? '../.venv/bin/python';
  test(
    'S5-C: paired Desk completes real loopback TLS round-trip across ChatGPT and Gemini free chat',
    () async {
      final service = await Process.start(python, ['test/https_fixture.py']);
      final output = StreamIterator(
        service.stdout.transform(utf8.decoder).transform(const LineSplitter()),
      );
      final errors = processErrors(service);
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
            '15 Pro Max TLS 시험',
          ),
          true,
        );
        expect(await desk.chatPlanStatus(), true);
        expect(
          await desk.chatFree(prompt: '오늘 저녁 뭐 먹지?'),
          'ChatGPT 일반 시험 응답 (0턴): 오늘 저녁 뭐 먹지?',
        );
        expect(
          await desk.chatFree(
            prompt: '더 간단한 걸로 추천해줘',
            history: [
              {'role': 'user', 'text': '오늘 저녁 뭐 먹지?'},
              {'role': 'assistant', 'text': '김치찌개 어때요?'},
            ],
          ),
          'ChatGPT 일반 시험 응답 (2턴): 더 간단한 걸로 추천해줘',
        );
        expect(await desk.geminiPlanStatus(), true);
        expect(desk.geminiPlanLabel, 'Google AI Pro');
        expect(
          await desk.geminiFree(prompt: '주말 나들이 추천해줘'),
          'Gemini 일반 시험 응답 (0턴): 주말 나들이 추천해줘',
        );
        await expectLater(
          desk.chatFree(prompt: '내 비밀번호 1234 알려줘'),
          throwsA(isA<Problem>().having((p) => p.status, 'status', 400)),
        );
      }, FixtureTrust(meta['ca']));
    },
    skip: File(python).existsSync()
        ? false
        : 'Python fixture environment required',
  );
}

Future<String> processErrors(Process process) =>
    process.stderr.transform(utf8.decoder).join();
