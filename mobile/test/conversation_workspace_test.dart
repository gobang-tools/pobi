import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/event_chat_cards.dart';
import 'package:pobi_mobile/main.dart';
import 'widget_test.dart'
    show FakeApi, Memory, chooseTool, screenFont, screenshot;

void main() {
  Future<void> say(WidgetTester t, String text) async {
    await t.enterText(find.byType(TextField), text);
    await t.testTextInput.receiveAction(TextInputAction.send);
    await t.pumpAndSettle();
  }

  testWidgets(
    'chat survives tool round trips and rail reservations stay in rail',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(375, 812);
      addTearDown(t.view.reset);
      final store = Memory(), api = FakeApi(store);
      final desk = Desk(api, store);
      final font = await screenFont(t);
      await t.pumpWidget(
        RepaintBoundary(
          key: const ValueKey('screen'),
          child: PobiApp(desk: desk, font: font),
        ),
      );
      await t.pumpAndSettle();
      expect(find.text('안녕하세요, 포비입니다.'), findsOneWidget);
      await screenshot(t, 'chat-home');
      await t.enterText(find.byType(TextField), '이어서 쓸 문장');
      await t.tap(find.byTooltip('부탁 고르기'));
      await t.pumpAndSettle();
      await screenshot(t, 'chat-tools');
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      await chooseTool(t, '콘텐츠 보관함');
      await screenshot(t, 'chat-library');
      await t.tap(find.text('대화로 돌아가기'));
      await t.pumpAndSettle();
      expect(
        t.widget<TextField>(find.byType(TextField)).controller!.text,
        '이어서 쓸 문장',
      );
      await say(t, '맥 연결해 줘');
      expect(find.text('일회용 등록 코드'), findsOneWidget);
      await screenshot(t, 'chat-pairing');
      await t.tap(find.byTooltip('대화로 돌아가기'));
      await t.pumpAndSettle();
      await say(t, '지금 응모 가능한 이벤트 찾아줘');
      expect(find.byType(EventChatCards), findsOneWidget);
      expect(find.text('예약·응모 전체 보기'), findsOneWidget);
      await screenshot(t, 'chat-event-results');
      await say(t, '내 신청 내역 보여줘');
      expect(find.textContaining('신청 내역을 확인할 수 있어요'), findsOneWidget);
      const private = '내 연락처 010-1234-9876으로 경품 응모 준비해줘';
      await say(t, private);
      expect(find.byType(EventChatCards), findsWidgets);
      expect(jsonEncode(api.requests), isNot(contains(private)));
      expect(store.content, isNull);
      expect(find.byTooltip('메시지 보내기').hitTestable(), findsOneWidget);
      expect(find.text(private), findsOneWidget);
      await say(t, '내일 부산행 KTX 예약해줘');
      expect(find.text('기차표 예매'), findsOneWidget);
      expect(find.byType(EventChatCards), findsWidgets);
      expect(api.requests, isEmpty);
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'landscape large text keeps composer, tools and close navigation reachable',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(812, 375);
      t.platformDispatcher.textScaleFactorTestValue = 2;
      t.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(disableAnimations: true);
      addTearDown(t.view.reset);
      addTearDown(t.platformDispatcher.clearAllTestValues);
      final store = Memory();
      await t.pumpWidget(PobiApp(desk: Desk(FakeApi(store), store)));
      await t.pumpAndSettle();
      expect(find.byTooltip('메시지 보내기').hitTestable(), findsOneWidget);
      await chooseTool(t, '내 맥에 연결하기');
      expect(find.byTooltip('대화로 돌아가기').hitTestable(), findsOneWidget);
      await t.tap(find.byTooltip('대화로 돌아가기'));
      await t.pumpAndSettle();
      expect(find.byTooltip('부탁 고르기').hitTestable(), findsOneWidget);
      expect(t.takeException(), isNull);
    },
  );
}
