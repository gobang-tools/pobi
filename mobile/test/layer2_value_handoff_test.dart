// Layer-2 regressions: what the owner typed must survive the tap into the next screen,
// and coming back from that screen must not break the chat.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/bus_booking.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/event_chat_cards.dart';
import 'package:pobi_mobile/grocery_page.dart';
import 'package:pobi_mobile/grocery_repeat.dart';
import 'package:pobi_mobile/grocery_said_items.dart';
import 'package:pobi_mobile/rail_booking.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/web_handoff.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

void main() {
  testWidgets('returning from the reservation list re-reads events without an error', (t) async {
    final store = Memory();
    final desk = Desk(FakeApi(store), store);
    final font = await screenFont(t);
    await t.pumpWidget(
      MaterialApp(
        theme: pobiTheme(font: font),
        home: Scaffold(
          body: SingleChildScrollView(
            child: EventChatCards(desk: desk, request: '지금 응모 가능한 이벤트 찾아줘'),
          ),
        ),
      ),
    );
    await t.pumpAndSettle();
    await t.tap(find.text('예약·응모 전체 보기'));
    await t.pumpAndSettle();
    expect(find.text('예약·응모 전체 보기'), findsNothing);

    await t.pageBack();
    await t.pumpAndSettle();

    expect(t.takeException(), isNull);
    expect(find.text('예약·응모 전체 보기'), findsOneWidget);
  });

  group('bus sentence → stops', () {
    final sunday = DateTime(2026, 12, 6, 9); // Sunday

    test('named stops, weekday, night time-of-day word and site survive T10-11', () {
      final r = parseBusRequest(
        '일요일 밤 광주 유스퀘어에서 센트럴시티 올라오는 프리미엄 고속버스 예매할래',
        nowKst: sunday,
      );
      expect((r.origin, r.destination), ('광주(유·스퀘어)', '센트럴시티(서울)'));
      expect(r.originChoices + r.destinationChoices, isEmpty);
      expect((r.weekday, r.date, r.time, r.weekdayRead, r.timeRead, r.site), (
        '일요일',
        '2026-12-06',
        '21:00',
        true,
        true,
        'kobus',
      ));
    });

    test('dawn and night+hour expressions map to 24-hour clock times', () {
      final dawn = parseBusRequest('내일 새벽 대전복합에서 서울경부 가는 고속버스', nowKst: sunday);
      expect((dawn.date, dawn.time, dawn.timeRead), ('2026-12-07', '05:00', true));
      final lateNight = parseBusRequest('토요일 밤 10시 광주 유스퀘어에서 동서울 가는 고속버스', nowKst: sunday);
      expect((lateNight.weekday, lateNight.time, lateNight.timeRead), ('토요일', '22:00', true));
    });

    test('no city in the sentence means no city in the result', () {
      final r = parseBusRequest('고속버스 예매해줘', nowKst: sunday);
      expect((r.origin, r.destination, r.routeRead), ('', '', false));
      expect((r.weekdayRead, r.timeRead), (false, false));
    });

    test('two bare cities read as origin then destination', () {
      final r = parseBusRequest('서울 부산 버스 토요일 9시', nowKst: sunday);
      expect((r.origin, r.destination), ('서울', '부산'));
      expect(r.destinationChoices, ['부산', '서부산(사상)']);
      expect((r.weekday, r.time, r.timeRead), ('토요일', '09:00', true));
    });

    test('only the destination was said', () {
      final r = parseBusRequest('동대구 가는 고속버스 표', nowKst: sunday);
      expect((r.origin, r.destination, r.routeRead), ('', '동대구', true));
      expect(r.destinationChoices, isEmpty);
    });

    test('everyday words that are also stop names are not read as stops', () {
      final r = parseBusRequest('예산 3만원으로 부산에서 대전 가는 버스 지도로 보여주세요', nowKst: sunday);
      expect((r.origin, r.destination), ('부산', '대전'));
    });

    test('a small stop is read when the words around it say so', () {
      final r = parseBusRequest('예산에서 서울경부 가는 버스', nowKst: sunday);
      expect((r.origin, r.destination), ('예산', '서울경부'));
    });

    test('tomorrow is tomorrow, not Sunday', () {
      final r = parseBusRequest('내일 부산에서 서울 가는 버스', nowKst: sunday);
      expect((r.weekday, r.date, r.weekdayRead), ('월요일', '2026-12-07', true));
    });
  });

  group('bus screen', () {
    Future<void> open(WidgetTester t, String text) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 1600);
      addTearDown(t.view.reset);
      final store = Memory();
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: BusBookingPage(desk: Desk(FakeApi(store), store), initialText: text),
        ),
      );
      await t.pumpAndSettle();
    }

    testWidgets('with nothing said and nothing saved it asks for both stops, naming no city', (t) async {
      await open(t, '');
      expect(find.text('출발지 → 도착지'), findsOneWidget);
      expect(find.text('출발지와 도착지를 골라 주세요.'), findsOneWidget);
      expect(find.textContaining('서울'), findsNothing);

      await t.tap(find.text('출발 고르기'));
      await t.pumpAndSettle();
      await t.enterText(find.byKey(const ValueKey('bus-stop-search')), '원주혁');
      await t.pumpAndSettle();
      await t.tap(find.text('원주혁신'));
      await t.pumpAndSettle();
      expect(find.text('원주혁신 → 도착지'), findsOneWidget);
    });

    testWidgets('a city with several stops is offered as choices and the pick replaces it', (t) async {
      await open(t, '일요일 광주에서 동서울 가는 고속버스');
      expect(find.text('광주 → 동서울'), findsOneWidget);
      expect(find.text('출발 정류장을 골라 주세요'), findsOneWidget);
      expect(find.text('도착 정류장을 골라 주세요'), findsNothing);

      await t.tap(find.widgetWithText(ChoiceChip, '광주비아'));
      await t.pumpAndSettle();
      expect(find.text('광주비아 → 동서울'), findsOneWidget);
      expect(find.text('출발 정류장을 골라 주세요'), findsNothing);
    });

    testWidgets('unspoken weekday and time stay unselected instead of pretending Friday 18:00', (t) async {
      await open(t, '광주비아에서 동서울 가는 고속버스');
      expect(find.text('광주비아 → 동서울'), findsOneWidget);
      expect(find.textContaining('금요일'), findsNothing);
      expect(find.textContaining('18:00 출발'), findsNothing);
      expect(find.textContaining('요일·날짜 미선택 · 출발 시각 미선택'), findsOneWidget);

      final copyBtn = find.ancestor(
        of: find.text('조건 복사하고 티머니GO 앱 열기'),
        matching: find.byWidgetPredicate((w) => w is OutlinedButton),
      );
      expect(t.widget<OutlinedButton>(copyBtn).onPressed, isNull);

      await t.tap(find.widgetWithText(ChoiceChip, '일'));
      await t.pumpAndSettle();
      await t.tap(find.widgetWithText(ChoiceChip, '21:00'));
      await t.pumpAndSettle();

      expect(find.textContaining('(일요일) · 21:00 출발'), findsOneWidget);
      expect(t.widget<OutlinedButton>(copyBtn).onPressed, isNotNull);
    });

    testWidgets('T10-11 Sunday night carries 21:00 into both chat Chrome open and BusBookingPage', (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 1200);
      addTearDown(t.view.reset);
      final webOpens = <Json>[];
      final store = Memory();
      final api = _AgentButtonApi(
        store,
        actionFor: (_) => {'tool': 'bus_booking', 'site': 'kobus'},
        webOpens: webOpens,
      );
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-a5', '내 폰'), true);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
        ),
      );
      await t.pumpAndSettle();

      await t.enterText(
        find.byType(TextField).last,
        '일요일 밤 광주 유스퀘어에서 센트럴시티 올라오는 프리미엄 고속버스 예매할래',
      );
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();

      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();

      expect(webOpens, hasLength(1));
      expect(webOpens.single['site'], 'kobus');
      expect(webOpens.single['query'], '광주(유·스퀘어) 센트럴시티(서울)');
      expect(webOpens.single['goal'] as String, allOf(contains('일요일'), contains('21:00')));

      await t.pageBack();
      await t.pumpAndSettle();

      await t.ensureVisible(find.text('단골 버스 예매 열기').last);
      await t.tap(find.text('단골 버스 예매 열기').last);
      await t.pumpAndSettle();

      expect(find.text('광주(유·스퀘어) → 센트럴시티(서울)'), findsOneWidget);
      expect(find.textContaining('21:00 출발'), findsOneWidget);
      expect(find.textContaining('18:00 출발'), findsNothing);
    });

    testWidgets('bus_booking action with generic city names does not overwrite canonical stops parsed from the sentence', (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 1200);
      addTearDown(t.view.reset);
      final webOpens = <Json>[];
      final store = Memory();
      final api = _AgentButtonApi(
        store,
        actionFor: (_) => {
          'tool': 'bus_booking',
          'site': 'kobus',
          'origin': '광주',
          'destination': '서울',
        },
        webOpens: webOpens,
      );
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-a5b', '내 폰'), true);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
        ),
      );
      await t.pumpAndSettle();

      await t.enterText(
        find.byType(TextField).last,
        '일요일 밤 광주 유스퀘어에서 센트럴시티 올라오는 프리미엄 고속버스 예매할래',
      );
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();

      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();

      expect(webOpens.single['query'], '광주(유·스퀘어) 센트럴시티(서울)');
    });
  });

  group('rail sentence → picker values', () {
    // Sunday 2026-12-06 09:00 KST.
    final now = DateTime(2026, 12, 6, 9);

    test('weekday, evening and both stations are read from one sentence', () {
      final p = parseRailPrefill('금요일 저녁 부산역에서 서울역 가는 KTX 표 예매 좀 해줘', nowKst: now);
      expect((p.origin, p.destination, p.day, p.start, p.end), ('부산', '서울', '2026-12-11', 1080, 1319));
      expect(p.unlisted, isEmpty);
    });

    test('SRT stations like Suseo are listed so T10-13 reads both stations', () {
      final p = parseRailPrefill('KTX 말고 수서에서 타는 SRT로 바꿔서 수서→대전 오전 8시쯤 열차 예매해줘', nowKst: now);
      expect((p.origin, p.destination, p.day, p.start, p.end), ('수서', '대전', null, 480, 660));
      expect(p.unlisted, isEmpty);
    });

    test('a station the picker does not list is reported, never replaced', () {
      final p = parseRailPrefill('곡성에서 대전 오전 8시쯤 열차 예매해줘', nowKst: now);
      expect((p.origin, p.destination, p.day, p.start, p.end), (null, '대전', null, 480, 660));
      expect(p.unlisted, ['곡성']);
    });

    test('city names map to their station and next-week weekdays count from Monday', () {
      final p = parseRailPrefill('다음 주 화요일 대구에서 서울 오전 기차', nowKst: now);
      expect((p.origin, p.destination, p.day, p.start, p.end), ('동대구', '서울', '2026-12-08', 360, 719));
    });

    test('a duration is not a departure time', () {
      final p = parseRailPrefill('2시간 안 걸리는 서울 부산 KTX', nowKst: now);
      expect((p.origin, p.destination, p.start, p.end), ('서울', '부산', null, null));
    });

    test('a sentence with no trip details fills nothing', () {
      final p = parseRailPrefill('기차표 예매해줘', nowKst: now);
      expect((p.origin, p.destination, p.day, p.start, p.end), (null, null, null, null, null));
      expect(railPrefillNote(p), isNull);
    });

    test('the note says what was read and what is still to pick', () {
      final note = railPrefillNote(
        parseRailPrefill('곡성에서 대전 오전 8시쯤 열차 예매해줘', nowKst: now),
      )!;
      expect(note, contains('도착 대전'));
      expect(note, contains('08:00~11:00'));
      expect(note, contains('곡성역은 이 목록에 없어요'));
      expect(note, contains('출발역'));
      expect(note, contains('날짜'));
    });
  });

  testWidgets('the rail picker opened from chat carries the sentence, not Seoul→Busan defaults', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 844);
    addTearDown(t.view.reset);
    final store = Memory();
    final desk = Desk(FakeApi(store), store);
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

    final entry = find.text('기차표 예매').last;
    await t.ensureVisible(entry);
    await t.tap(entry);
    await t.pumpAndSettle();

    final kst = DateTime.now().toUtc().add(const Duration(hours: 9));
    final friday = DateTime(kst.year, kst.month, kst.day + (DateTime.friday - kst.weekday) % 7);
    final day =
        '${friday.year}-${friday.month.toString().padLeft(2, '0')}-${friday.day.toString().padLeft(2, '0')}';
    final summary = t.widgetList<SelectableText>(find.byType(SelectableText)).map((w) => w.data ?? '').join('\n');
    expect(summary, contains('$day · 부산 → 서울'));
    expect(summary, contains('18:00~21:59'));
    expect(find.textContaining('문장에서 읽은 값'), findsOneWidget);
  });

  testWidgets('a rail follow-up that names no station keeps what the rail turn right before it said; a turn about something else drops it', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 844);
    addTearDown(t.view.reset);
    final store = Memory();
    final desk = Desk(FakeApi(store), store);
    final font = await screenFont(t);
    await t.pumpWidget(
      MaterialApp(
        theme: pobiTheme(font: font),
        home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
      ),
    );
    await t.pumpAndSettle();
    Future<void> say(String text) async {
      await t.enterText(find.byType(TextField).last, text);
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();
    }

    Future<String> openLastPicker() async {
      final entry = find.text('기차표 예매').last;
      await t.ensureVisible(entry);
      await t.tap(entry);
      await t.pumpAndSettle();
      final summary = t.widgetList<SelectableText>(find.byType(SelectableText)).map((w) => w.data ?? '').join('\n');
      await t.pageBack();
      await t.pumpAndSettle();
      return summary;
    }

    // T20-09 (2층 측정 2026-12-07): 셋째 차례의 열차 화면에 첫 차례에서 말한 도착역 '서울'이 없었다.
    await say('모레 서울 올라가는 기차표 좀 찾아봐바');
    await say('아따 아까 본 그 새벽 열차 말고 점심때 거로 다시 봐줘');
    await say('그중에서 제일 덜 걷고 환승 없는 거로 보여줘');
    expect(await openLastPicker(), contains('→ 서울'));

    // 다른 이야기가 끼면 예전 구간을 말한 것처럼 채우지 않는다.
    await say('우유랑 계란 장보기 해줘');
    await say('기차표 예매 화면 좀 열어줘');
    expect(await openLastPicker(), contains('도착역 미선택'));
  });

  testWidgets('T10-13 SRT Suseo→Daejeon carries stations to srt web session and leaves unspoken date empty in picker', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 1200);
    addTearDown(t.view.reset);
    final webOpens = <Json>[];
    final store = Memory();
    final api = _AgentButtonApi(store, actionFor: (_) => null, webOpens: webOpens);
    final desk = Desk(api, store);
    expect(await desk.pair('https://mac.local:18875', 'code-a4', '내 폰'), true);
    final font = await screenFont(t);
    await t.pumpWidget(
      MaterialApp(
        theme: pobiTheme(font: font),
        home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
      ),
    );
    await t.pumpAndSettle();

    // Unpaired/default home chip must not fabricate a Friday 18:00 favorite route.
    expect(find.textContaining('단골 · 금 18시'), findsNothing);
    expect(find.text('고속·시외버스 예매'), findsOneWidget);

    await t.enterText(
      find.byType(TextField).last,
      'KTX 말고 수서에서 타는 SRT로 바꿔서 수서→대전 오전 8시쯤 열차 예매해줘',
    );
    await t.testTextInput.receiveAction(TextInputAction.send);
    await t.pumpAndSettle();

    await t.ensureVisible(find.text('코레일 예매 앞단 확인 (스크린샷)').last);
    await t.tap(find.text('코레일 예매 앞단 확인 (스크린샷)').last);
    await t.pumpAndSettle();

    expect(webOpens, hasLength(1));
    expect(webOpens.single['site'], 'srt');
    expect(webOpens.single['query'], '수서 대전 08:00');
    expect(webOpens.single['goal'] as String, startsWith('수서→대전 08:00 이후'));

    await t.pageBack();
    await t.pumpAndSettle();

    await t.ensureVisible(find.text('기차표 예매').last);
    await t.tap(find.text('기차표 예매').last);
    await t.pumpAndSettle();

    expect(find.text('수서'), findsOneWidget);
    expect(find.text('대전'), findsOneWidget);
    expect(find.text('날짜를 골라 주세요'), findsOneWidget);
    expect(find.text('SRT 공식 예매 열기'), findsOneWidget);

    final copyBtn = find.ancestor(
      of: find.text('조건 복사하고 코레일+ 열기'),
      matching: find.byWidgetPredicate((w) => w is FilledButton),
    );
    expect(t.widget<FilledButton>(copyBtn).onPressed, isNull);
  });

  group('shopping & non-booking sentences never attach a restaurant booking button', () {
    Future<({List<Json> webOpens, Future<void> Function(String) say})> mountPairedChat(
      WidgetTester t,
      Json? Function(String prompt) actionFor,
    ) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);
      final webOpens = <Json>[];
      final store = Memory();
      final api = _AgentButtonApi(store, actionFor: actionFor, webOpens: webOpens);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-1', '15 Pro Max'), true);
      final font = await screenFont(t);
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
        ),
      );
      await t.pumpAndSettle();
      Future<void> say(String text) async {
        await t.enterText(find.byType(TextField).last, text);
        await t.tap(find.byTooltip('메시지 보내기'));
        await t.pumpAndSettle();
      }
      return (webOpens: webOpens, say: say);
    }

    testWidgets('Olive Young stock prompt remaps naver_booking to oliveyoung', (t) async {
      final h = await mountPairedChat(
        t,
        (_) => {'tool': 'web_session', 'site': 'naver_booking'},
      );
      await h.say('올영세일이라 저번에 산 립밤이랑 클렌징오일 다시 살까 하는데 재고 넉넉해?');

      final btn = find.text('맥 전용 Chrome에서 열기').last;
      await t.ensureVisible(btn);
      await t.tap(btn);
      await t.pumpAndSettle();

      expect(h.webOpens, hasLength(1));
      expect(h.webOpens.single['site'], 'oliveyoung');
    });

    testWidgets('soymilk box purchase without site opens naver_shopping with extracted item query', (t) async {
      final h = await mountPairedChat(
        t,
        (_) => {'tool': 'web_session'},
      );
      await h.say('우리 영감님 드실 두유 한 박스 시켜야 쓰겠는데');

      final btn = find.text('맥 전용 Chrome에서 열기').last;
      await t.ensureVisible(btn);
      await t.tap(btn);
      await t.pumpAndSettle();

      expect(h.webOpens, hasLength(1));
      expect(h.webOpens.single['site'], 'naver_shopping');
      expect(h.webOpens.single['query'], '두유 한 박스');
    });

    testWidgets('unsupported store, transit inquiry with naver_booking, or unknown server site shows no Chrome button', (t) async {
      final h = await mountPairedChat(t, (prompt) {
        if (prompt.contains('당근')) {
          return {'tool': 'web_session', 'site': 'naver_booking'};
        }
        if (prompt.contains('대전 출장')) {
          return {'tool': 'web_session', 'site': 'naver_booking'};
        }
        return {'tool': 'web_session', 'site': 'unknown_mall'};
      });

      await h.say('당근에서 45만원에 올린 아이패드 에어5 네고 어떻게 보내?');
      expect(find.text('맥 전용 Chrome에서 열기'), findsNothing);

      await h.say('다음 주 화요일에 대전 출장 가야 해서 오전 시간대 교통편 좀 보자');
      expect(find.text('맥 전용 Chrome에서 열기'), findsNothing);

      await h.say('그냥 오늘 날씨 어때?');
      expect(find.text('맥 전용 Chrome에서 열기'), findsNothing);
    });

    testWidgets('general chat with naver_booking is blocked, and nail/pasta retail prompts remap naver_booking to shopping', (t) async {
      final h = await mountPairedChat(
        t,
        (_) => {'tool': 'web_session', 'site': 'naver_booking'},
      );
      await h.say('그냥 오늘 날씨 어때?');
      expect(find.text('맥 전용 Chrome에서 열기'), findsNothing);

      await h.say('올리브영 네일 스티커 세일 재고 있나 봐줘');
      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'oliveyoung');
      await t.pageBack();
      await t.pumpAndSettle();

      await h.say('무신사 스튜디오 니트 세일 재고 있나 봐줘');
      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'musinsa');
      await t.pageBack();
      await t.pumpAndSettle();

      await h.say('파스타 소스 대용량 재고 넉넉한 쇼핑몰 어디야?');
      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'naver_shopping');
    });

    testWidgets('R1: dining & cafe reservation buttons survive food/store homographs while genuine commerce stays blocked', (t) async {
      var mode = 'naver_booking';
      final h = await mountPairedChat(t, (prompt) {
        if (mode == 'dining_catchtable') {
          return {'tool': 'dining_catchtable', 'venue': '알리오올리오', 'party': 2};
        }
        if (mode == 'web_catchtable') {
          return {'tool': 'web_session', 'site': 'catchtable', 'query': '알리오올리오'};
        }
        if (mode == 'dining_heyyumi') {
          return {'tool': 'dining_heyyumi', 'venue': '알리오올리오'};
        }
        if (mode == 'web_no_site') {
          return {'tool': 'web_session'};
        }
        return {'tool': 'web_session', 'site': 'naver_booking', 'query': prompt};
      });

      Future<void> expectWebSite(String prompt, String expectedSite, {String actionMode = 'naver_booking'}) async {
        mode = actionMode;
        final before = h.webOpens.length;
        await h.say(prompt);
        final btn = find.text('맥 전용 Chrome에서 열기').last;
        await t.ensureVisible(btn);
        await t.tap(btn);
        await t.pumpAndSettle();
        expect(h.webOpens.length, before + 1, reason: prompt);
        expect(h.webOpens.last['site'], expectedSite, reason: prompt);
        await t.pageBack();
        await t.pumpAndSettle();
      }

      // Balanced 10 commerce & non-booking cases first: 9 attach NO Chrome button at all, 1 ('수분크림') remaps to naver_shopping
      mode = 'naver_booking';
      for (final commercePrompt in [
        '당근에서 아이패드 사려고',
        '크림에서 조던 시세 봐줘',
        '알리에서 케이블 주문',
        '테무에서 수납함 주문하려고',
        '옥션에서 생수 2L 주문하려고',
        '아마존에서 영양제 직구 배송비 얼마야',
        '야놀자로 내일 체크인인 가평 풀빌라 잡았는데 지금 취소하면 위약금 몇 프로나 떼여?',
        '여기어때에서 부산 해운대 호텔 예약했는데 오늘 오후 3시 체크인인데도 문자가 안 와',
        '수리 예약은 아직 잡지 말고 배터리 가격만 알려줘',
      ]) {
        await h.say(commercePrompt);
        expect(
          find.text('맥 전용 Chrome에서 열기'),
          findsNothing,
          reason: 'Expected NO Chrome button on "$commercePrompt"',
        );
      }
      expect(h.webOpens, isEmpty);
      await expectWebSite('겨울용 수분크림 최저가 사이트 알려줘', 'naver_shopping');

      // 1~10: R1 table cases + extended homograph/landmark dining cases
      await expectWebSite('알리오올리오 파스타 맛집 예약해줘', 'naver_booking');
      await expectWebSite('캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘', 'catchtable', actionMode: 'dining_catchtable');
      expect(find.text('조건 복사하고 캐치테이블 열기'), findsWidgets);
      await expectWebSite('캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘', 'catchtable', actionMode: 'web_catchtable');
      await expectWebSite('생크림 케이크 맛집 토요일 2명 예약해줘', 'naver_booking');
      await expectWebSite('당근케이크 유명한 카페 토요일 예약해줘', 'naver_booking');

      mode = 'dining_heyyumi';
      await h.say('토요일 저녁 알리오올리오 2명 예약해줘');
      expect(find.text('헤이유미로 지금 빈자리 확인'), findsWidgets);

      await expectWebSite('크림파스타 맛집 예약해줘', 'naver_booking', actionMode: 'web_no_site');
      await expectWebSite('테무진 양갈비 맛집 금요일 3명 예약해줘', 'naver_booking');
      await expectWebSite('광명 이케아 근처 파스타 맛집 저녁 7시 2명 예약해줘', 'naver_booking');
      await expectWebSite('예약 시간 바뀐 거 일행한테 알리고 강남 미용실 네이버 예약해줘', 'naver_booking');
    });

    testWidgets('a booking request keeps its button past refund or cancel terms; a question about a booking already made gets none', (t) async {
      final h = await mountPairedChat(t, (prompt) => {'tool': 'web_session', 'site': 'naver_booking', 'query': prompt});
      const placeSites = {'naver_booking', 'catchtable', 'tabling', 'kakao_booking'};
      final chromeBtn = find.text('맥 전용 Chrome에서 열기');
      // The chat list keeps only what is on screen, so each press is tied to its sentence by a word from it.
      Future<Json?> pressLastFor(String prompt, String marker) async {
        final opensBefore = h.webOpens.length;
        await h.say(prompt);
        if (chromeBtn.evaluate().isEmpty) return null;
        await t.ensureVisible(chromeBtn.last);
        await t.tap(chromeBtn.last);
        await t.pumpAndSettle();
        final opened = h.webOpens.length > opensBefore ? h.webOpens.last : null;
        await t.pageBack();
        await t.pumpAndSettle();
        if (opened == null || !'${opened['query']} ${opened['goal']}'.contains(marker)) return null;
        return opened;
      }

      // Questions first: the terms veto a booking site when nobody asked to book.
      for (final (prompt, marker) in [
        ('오마카세 예약해뒀는데 위약금 얼마나 물어?', '예약해뒀는데'),
        ('식당 예약해놨는데 환불 되나?', '예약해놨는데'),
        ('미용실 예약해야 하는데 무료 취소 되는지 알려줘', '예약해야'),
        ('오마카세 예약 걸어둔 거 취소하고 환불 받고 싶어', '걸어둔'),
      ]) {
        final opened = await pressLastFor(prompt, marker);
        expect(placeSites.contains(opened?['site']), isFalse, reason: 'booking site opened for the question "$prompt": $opened');
      }

      // Seen 2026-12-06 with the local model: the right booking action was dropped because of these passing words.
      for (final (prompt, marker) in [
        ('무료 취소 되는 식당으로 토요일 2명 예약해줘', '무료 취소'),
        ('위약금 없는 오마카세 금요일 7시 2명 예약해줘', '위약금'),
        ('고객센터 통화 끝나면 갈 파스타집 1시 2명 예약해줘', '파스타집'),
        ('환불 안 되는 거 알아. 오마카세 금요일 8시 2명 예약만 잡아줘', '환불'),
        // A store the person has been to, mentioned in passing, in everyday wording.
        ('당근에서 만난 분이랑 갈 식당 토요일 예약 좀 해줘', '당근에서 만난'),
        ('이케아 갔다가 들를 근처 맛집 예약하자', '예약하자'),
        ('번개장터 거래 끝나고 갈 미용실 내일 예약 가능한지 봐줘', '번개장터'),
      ]) {
        final opened = await pressLastFor(prompt, marker);
        expect(opened, isNotNull, reason: 'booking button missing for "$prompt"');
        expect(placeSites.contains(opened!['site']), isTrue, reason: 'not a booking site for "$prompt": $opened');
      }
    });

    testWidgets('a follow-up that only says 장바구니 stays in the AI conversation it continues; a grocery request by name still opens our grocery', (t) async {
      final asked = <String>[];
      final h = await mountPairedChat(t, (prompt) {
        asked.add(prompt);
        return null;
      });
      bool groceryOpened() => Navigator.of(t.element(find.byType(Scaffold).last)).canPop();

      // T03-12 (2층 측정 2026-12-07): 무신사 상담을 잇는 말이 '장바구니' 한 낱말 때문에 우리 집 장보기를 열었다.
      await h.say('무신사에서 아디다스 삼바 블랙 찜해놓고 재입고 알림 켜놨는데 방금 알림 떴거든? 지금 살까 말까');
      expect(asked, hasLength(1));
      for (final followUp in [
        '장바구니 담아두고 적립금 선할인까지 적용하면 크림 최저가보다 싸겠지?',
        '그럼 장바구니에 넣어두고 쿠폰 받으면 더 싸져?',
      ]) {
        await h.say(followUp);
        expect(asked.last, followUp, reason: 'AI 대화의 후속 문장은 AI가 받아야 한다');
        expect(groceryOpened(), isFalse, reason: followUp);
      }

      // 장보기를 이름으로 부르면 AI 답 바로 뒤에서도 장보기가 열린다.
      final before = asked.length;
      await h.say('우유랑 계란 장보기에 담아줘');
      expect(asked, hasLength(before));
      expect(groceryOpened(), isTrue);
    });

    testWidgets('with no AI conversation before it, 장바구니에 담아줘 still opens our grocery', (t) async {
      final asked = <String>[];
      final h = await mountPairedChat(t, (prompt) {
        asked.add(prompt);
        return null;
      });
      await h.say('장바구니에 우유 담아줘');
      expect(asked, isEmpty);
      expect(Navigator.of(t.element(find.byType(Scaffold).last)).canPop(), isTrue);
    });

    testWidgets('a shop comparison that only forbids 카톡 알림 and 페이 창 goes to the AI; asking to connect 카톡 알림 opens the settings card', (t) async {
      final asked = <String>[];
      final h = await mountPairedChat(t, (prompt) {
        asked.add(prompt);
        return null;
      });
      // T09-04 (2층 측정 2026-12-07): 쇼핑몰 두 곳 가격 비교 부탁이 "카톡 … 페이" 낱말 때문에 간편결제 설정 카드로 갔다.
      await h.say('올리브영이랑 무신사 뷰티에 같은 선크림 세일가 다른지 보고 정리만 해줘 카톡으로 알림 보내거나 페이 창 띄우지 말고');
      expect(asked, hasLength(1));
      expect(find.text('카톡 알림 · 간편결제 설정 열기'), findsNothing);

      await h.say('카톡 알림 연결해줘');
      expect(asked, hasLength(1));
      expect(find.text('카톡 알림 · 간편결제 설정 열기'), findsOneWidget);
    });

    testWidgets('a question about a salon or clinic goes to the AI; asking to book or find one still gets the Naver booking line', (t) async {
      final asked = <String>[];
      final h = await mountPairedChat(t, (prompt) {
        asked.add(prompt);
        return null;
      });
      final hubLine = find.text('포비 · 네이버 예약·플레이스');

      // T11-09 · T11-11 (2층 측정 2026-12-07): 상담 질문이 '미용실 · 예약' 낱말 때문에 네이버 예약 줄로 가서 AI가 답하지 못했다.
      for (final question in [
        '동네 미용실 네이버 예약 보니까 열펌이랑 새치염색 같이 하면 3시간 반 걸린다는데 하루에 다 하는 게 나아, 나눠서 가는 게 나아?',
        '아 그리고 오후 3시 네이버 미용실 예약도 4시로 미루려면 예약 변경 수수료 물어야 해?',
        '피부과 레이저 받은 날 저녁에 세수해도 되는지 알려줘',
      ]) {
        await h.say(question);
        expect(asked.isNotEmpty && asked.last == question, isTrue, reason: '상담 질문은 AI가 받아야 한다: $question');
      }
      expect(hubLine, findsNothing);
    });

    testWidgets('asking to find or recommend a salon or clinic still gets the Naver booking line without an AI call', (t) async {
      final asked = <String>[];
      final h = await mountPairedChat(t, (prompt) {
        asked.add(prompt);
        return null;
      });
      for (final request in ['동네 피부과 추천해 주세요', '집 근처 한의원 좀 찾아줘', '네일샵 추천 부탁드립니다']) {
        await h.say(request);
        expect(asked, isEmpty, reason: request);
        expect(find.text('포비 · 네이버 예약·플레이스'), findsWidgets, reason: request);
      }
    });

    testWidgets('a rail follow-up the AI answers keeps the stations said one turn earlier', (t) async {
      final h = await mountPairedChat(t, (prompt) => prompt.contains('한 시간 뒤') ? {'tool': 'rail_korail'} : null);
      await h.say('서울에서 부산 가는 KTX 내일 아침 표 찾아줘');
      await h.say('한 시간 뒤 것도 있어?');

      final entry = find.text('기차표 예매 (코레일+)').last;
      await t.ensureVisible(entry);
      await t.tap(entry);
      await t.pumpAndSettle();
      final summary = t.widgetList<SelectableText>(find.byType(SelectableText)).map((w) => w.data ?? '').join('\n');
      expect(summary, contains('서울 → 부산'));
    });

    testWidgets('a rail follow-up the AI answers by opening the rail site carries the stations said one turn earlier', (t) async {
      final h = await mountPairedChat(
        t,
        (prompt) => prompt.contains('이른 시간') ? {'tool': 'web_session', 'site': 'korail'} : null,
      );
      await h.say('서울에서 부산 가는 KTX 내일 아침 표 찾아줘');
      await h.say('아까보다 이른 시간 없나?');

      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'korail');
      expect(h.webOpens.last['goal'], allOf(contains('서울→부산'), contains('아까보다 이른 시간 없나?')));
      expect(h.webOpens.last['query'], allOf(contains('서울'), contains('부산')));
    });

    testWidgets('a follow-up after a rail card the app drew itself reaches the AI with that rail turn in its history', (t) async {
      agentBodies.clear();
      final h = await mountPairedChat(t, (_) => null);
      await h.say('수서에서 광주송정 가는 SRT 금요일 저녁 표 찾아줘');
      expect(agentBodies, isEmpty, reason: 'the app answers the rail request itself, without the AI');
      await h.say('더 빠른 걸로 다시 찾아줘');

      expect(agentBodies, hasLength(1));
      final history = ((agentBodies.single['history'] as List?) ?? const []).cast<Map>();
      expect(history.where((turn) => turn['role'] == 'user').map((turn) => turn['text']),
          contains('수서에서 광주송정 가는 SRT 금요일 저녁 표 찾아줘'));
      final shown = history.where((turn) => turn['role'] == 'assistant').map((turn) => '${turn['text']}').join('\n');
      expect(shown, allOf(contains('수서'), contains('광주송정')));
    });

    testWidgets('after a rail card, a switch to a salon, café, store or bus is never taken by the rail card', (t) async {
      // 풀빌라 · 카페 · 다이소 were taken by the rail card before the 2026-12-07 veto words; the rest
      // guard the other routes that catch these words first today.
      final h = await mountPairedChat(t, (_) => null);
      for (final phrase in [
        '그럼 미용실 예약해줘', '병원 예약해줘', '치과 예약도 해줘', '펜션 예약해줘', '풀빌라 예약해줘',
        '헤어 예약해줘', '카페 예약해줘', '베이커리 예약해줘', '고속버스 예매해줘', '시외버스 예매해줘',
        '다이소 예약해줘', '무신사 예약 구매해줘', '오늘의집 예약 배송해줘', '그럼 미용실도 내일 출발 전에 예약해줘',
      ]) {
        await h.say('서울에서 부산 가는 KTX 내일 아침 표 찾아줘');
        final railCards = find.textContaining('코레일').evaluate().length;
        await h.say(phrase);
        // Older bubbles may scroll out of the lazy list, so the count may drop but must never grow.
        expect(find.textContaining('코레일').evaluate().length, lessThanOrEqualTo(railCards), reason: '"$phrase" drew a rail card');
      }
    });

    testWidgets('T11-11: a question about moving a salon booking that exists opens no booking site', (t) async {
      final h = await mountPairedChat(t, (_) => {'tool': 'web_session', 'site': 'naver_booking'});
      await h.say('아 그리고 오후 3시 네이버 미용실 예약도 4시로 미루려면 예약 변경 수수료 물어야 해?');
      expect(find.text('맥 전용 Chrome에서 열기'), findsNothing);
    });

    testWidgets('L2-07: naming Olive Young opens Olive Young even when the AI picked Naver Shopping', (t) async {
      final h = await mountPairedChat(t, (_) => {'tool': 'web_session', 'site': 'naver_shopping', 'query': '올리브영 립밤 수분크림'});
      await h.say('올리브영 세일 기간이라 립밤이랑 수분크림 재고 있나 봐줘');
      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'oliveyoung');
    });

    testWidgets('T07-03: a run-together rail sentence reaches Layer 3 as day, stations and time', (t) async {
      final h = await mountPairedChat(t, (_) => null);
      await h.say('낼아침서울에서부산가는케텍스막차말고첫차시간표랑표값알려조');
      await t.ensureVisible(find.text('코레일 예매 앞단 확인 (스크린샷)').last);
      await t.tap(find.text('코레일 예매 앞단 확인 (스크린샷)').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'korail');
      expect(h.webOpens.last['query'], matches(RegExp(r'^\d{4}-\d{2}-\d{2} 서울 부산 06:00$')));
      expect(h.webOpens.last['goal'], allOf(contains('서울→부산 06:00 이후'), contains('첫차')));
    });

    testWidgets('an AI-opened rail site also gets the read values when the sentence names the stations', (t) async {
      final h = await mountPairedChat(t, (p) => p.contains('이른') ? {'tool': 'web_session', 'site': 'korail'} : null);
      await h.say('내일 아침 서울에서 부산 가는 KTX 더 이른 거 있어?');
      final btn = find.text('맥 전용 Chrome에서 열기');
      if (btn.evaluate().isEmpty) return; // the app answered this one itself
      await t.ensureVisible(btn.last);
      await t.tap(btn.last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['query'], matches(RegExp(r'^\d{4}-\d{2}-\d{2} 서울 부산')));
    });

    testWidgets('a Layer-3 stop explains why, returns the chat to general talk and tells the AI', (t) async {
      agentBodies.clear();
      _AgentButtonApi.actReply = {
        'acted': null,
        'reason': '신규 예약이 아니라 기존 예약 변경·수수료 문의로 보여 멈췄어요.',
        'pending_approval': null,
        'drift_detected': false,
        'observation': {'host': 'm.place.naver.com', 'title': '플레이스', 'gate': null, 'snapshot_id': 'snap-2', 'buttons': <Json>[], 'inputs': <Json>[]},
        'steps': <Json>[],
      };
      addTearDown(() => _AgentButtonApi.actReply = null);
      final h = await mountPairedChat(
        t,
        (p) => p.contains('미용실') ? {'tool': 'web_session', 'site': 'naver_booking', 'query': '강남 미용실'} : null,
      );
      await h.say('강남 미용실 토요일 2시 예약해줘');
      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      await t.ensureVisible(find.text('확정 직전까지 AI 자동 진행'));
      await t.tap(find.text('확정 직전까지 AI 자동 진행'));
      await t.pumpAndSettle();
      expect(find.text(phoneHandoffLabel), findsWidgets, reason: 'the web sheet offers the phone handoff');
      await t.pageBack();
      await t.pumpAndSettle();

      expect(find.textContaining('기존 예약 변경·수수료 문의로 보여 멈췄어요'), findsWidgets);
      expect(find.textContaining('일반 대화'), findsWidgets);
      expect(find.text(phoneHandoffLabel), findsWidgets, reason: 'the chat bubble offers the phone handoff');

      final before = agentBodies.length;
      await h.say('그럼 그냥 추천만 해줘');
      expect(agentBodies.length, before + 1);
      final history = ((agentBodies.last['history'] as List?) ?? const []).cast<Map>();
      final told = history.map((turn) => '${turn['text']}').join('\n');
      expect(told, allOf(contains('네이버 예약·플레이스'), contains('강남 미용실'), contains('수수료')));
    });

    testWidgets('R3: dining_heyyumi and dining_catchtable carry spoken party/day/time into next screen and web goal while keeping unspoken fields empty', (t) async {
      var which = 'heyyumi_full';
      final h = await mountPairedChat(t, (_) {
        if (which == 'heyyumi_full') {
          return {'tool': 'dining_heyyumi', 'venue': '알리오올리오'};
        }
        if (which == 'heyyumi_unspoken') {
          return {'tool': 'dining_heyyumi', 'venue': '알리오올리오'};
        }
        return {'tool': 'dining_catchtable', 'venue': '알리오올리오', 'party': 2};
      });

      // 1. dining_heyyumi with spoken Saturday + evening + 2 guests must pass party=2 and Saturday hint into DiningAgentPage
      await h.say('토요일 저녁 알리오올리오 2명 예약해줘');
      await t.ensureVisible(find.text('헤이유미로 지금 빈자리 확인').last);
      await t.tap(find.text('헤이유미로 지금 빈자리 확인').last);
      await t.pumpAndSettle();
      expect(find.textContaining('토요일'), findsWidgets);
      expect(find.textContaining('2명'), findsOneWidget);
      await t.pageBack();
      await t.pumpAndSettle();

      // 2. dining_heyyumi with unspoken party/date/time must leave party/date/time unfabricated
      which = 'heyyumi_unspoken';
      await h.say('알리오올리오 파스타 맛집 예약해줘');
      await t.ensureVisible(find.text('헤이유미로 지금 빈자리 확인').last);
      await t.tap(find.text('헤이유미로 지금 빈자리 확인').last);
      await t.pumpAndSettle();
      expect(find.textContaining('문장에서 읽은 조건'), findsNothing);
      final unspokenFields = t
          .widgetList<TextField>(find.byType(TextField))
          .map((w) => w.controller?.text ?? '')
          .toList();
      expect(unspokenFields.where((f) => RegExp(r'^\d+$').hasMatch(f)), isEmpty);
      await t.pageBack();
      await t.pumpAndSettle();

      // 3. dining_catchtable without explicit goal still carries full spoken prompt ('저녁 7시 2명') into /v1/web-session/open goal
      which = 'catchtable';
      await h.say('캐치테이블에서 알리오올리오 저녁 7시 2명 예약해줘');
      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기').last);
      await t.tap(find.text('맥 전용 Chrome에서 열기').last);
      await t.pumpAndSettle();
      expect(h.webOpens.last['site'], 'catchtable');
      expect(h.webOpens.last['goal'], contains('저녁 7시 2명'));
    });

    testWidgets('prior-turn action button is visually dimmed with 이전 대화 marker after topic changes, yet remains tappable', (t) async {
      final h = await mountPairedChat(
        t,
        (_) => {'tool': 'web_session', 'site': 'oliveyoung', 'query': '립밤 클렌징오일'},
      );
      await h.say('올영세일이라 저번에 산 립밤이랑 클렌징오일 다시 살까 하는데 재고 넉넉해?');

      expect(find.text('이전 대화'), findsNothing);
      final activeBtn = t.widget<TextButton>(
        find.ancestor(of: find.text('맥 전용 Chrome에서 열기'), matching: find.byType(TextButton)),
      );
      expect(activeBtn.style?.foregroundColor?.resolve(const <WidgetState>{}), isNull);

      // Turn 2 switches topic to household grocery; auto-opened GroceryPage is popped back to chat.
      await h.say('그건 주말에 매장 가서 발색 보고 살게. 당장 내일 아침 먹을 우유랑 식빵 새벽배송 장보기 비교부터 해줘');
      Navigator.of(t.element(find.byType(Scaffold).last)).pop();
      await t.pumpAndSettle();

      expect(find.text('이전 대화'), findsOneWidget);
      final dimmedBtn = t.widget<TextButton>(
        find.ancestor(of: find.text('맥 전용 Chrome에서 열기'), matching: find.byType(TextButton)),
      );
      expect(dimmedBtn.style?.foregroundColor?.resolve(const <WidgetState>{}), dim);

      final currentBtn = t.widget<TextButton>(
        find.ancestor(of: find.text('우리 집 장보기'), matching: find.byType(TextButton)),
      );
      expect(currentBtn.style?.foregroundColor?.resolve(const <WidgetState>{}), isNull);

      await t.ensureVisible(find.text('맥 전용 Chrome에서 열기'));
      await t.tap(find.text('맥 전용 Chrome에서 열기'));
      await t.pumpAndSettle();
      expect(h.webOpens, hasLength(1));
      expect(h.webOpens.single['site'], 'oliveyoung');
    });
  });

  group('grocery Layer-2 save, missing-spec guidance, and duplicate-open guard', () {
    testWidgets('unsaid specs stay empty, name which items need a spec, and surface a bottom summary if saved blank', (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);
      final store = Memory();
      final api = _GrocerySaveApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-1', '15 Pro Max'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: GroceryPage(desk: desk, saidItems: groceryItemsSaid('우유랑 식빵 새벽배송 장보기 비교해줘')),
        ),
      );
      await t.pumpAndSettle();

      expect(find.textContaining('비어 있는 규격·옵션(우유 · 식빵)'), findsOneWidget);
      expect(find.text('예: 1L, 30구, 한 봉지'), findsWidgets);

      final saveBtn = find.text('장바구니 저장');
      await t.scrollUntilVisible(saveBtn, 200, scrollable: find.byType(Scrollable).first);
      await t.tap(saveBtn);
      await t.pumpAndSettle();

      expect(api.creates, isEmpty);
      expect(find.textContaining('비어 있는 필수 칸'), findsOneWidget);

      // Typing into the first item's spec updates the top banner live without needing another Save tap.
      final specField = find.byWidgetPredicate(
        (w) => w is TextField && w.decoration?.labelText == '규격·옵션',
      );
      await t.ensureVisible(specField.first);
      await t.enterText(specField.first, '1L');
      await t.pump();
      expect(find.textContaining('비어 있는 규격·옵션(식빵)'), findsOneWidget);
    });

    testWidgets('re-tapping the chat grocery button after saving opens the saved basket instead of a duplicate create form', (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);
      final store = Memory();
      final api = _GrocerySaveApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-1', '15 Pro Max'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
        ),
      );
      await t.pumpAndSettle();

      await t.enterText(find.byType(TextField).last, '우리 영감님 드실 두유 한 박스 시켜야 쓰겠는데');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();

      await t.enterText(find.byType(TextField).last, '검은콩 든 비싼 거 말고 아까 그 싼 놈으로 비교해바');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();

      expect(find.text('새 장바구니'), findsOneWidget);
      // Unsaved back-out -> re-tap chat button must still open the prefilled create form.
      while (Navigator.of(t.element(find.byType(Scaffold).last)).canPop()) {
        Navigator.of(t.element(find.byType(Scaffold).last)).pop();
        await t.pumpAndSettle();
      }
      await t.ensureVisible(find.text('우리 집 장보기').last);
      await t.tap(find.text('우리 집 장보기').last);
      await t.pumpAndSettle();
      expect(find.text('새 장바구니'), findsOneWidget);

      final saveBtn = find.text('장바구니 저장');
      await t.scrollUntilVisible(saveBtn, 200, scrollable: find.byType(Scrollable).first);
      await t.tap(saveBtn);
      await t.pumpAndSettle();

      expect(api.creates, hasLength(1));
      expect(api.creates.single['items'], [
        {'name': '두유', 'spec': '한 박스', 'quantity': 1},
      ]);
      expect(find.text('장바구니 비교'), findsOneWidget);

      // Navigate all the way back to chat and tap the same chat button again.
      while (Navigator.of(t.element(find.byType(Scaffold).last)).canPop()) {
        Navigator.of(t.element(find.byType(Scaffold).last)).pop();
        await t.pumpAndSettle();
      }
      await t.ensureVisible(find.text('우리 집 장보기').last);
      await t.tap(find.text('우리 집 장보기').last);
      await t.pumpAndSettle();

      expect(find.text('새 장바구니'), findsNothing);
      expect(find.text('장바구니 비교'), findsOneWidget);
      expect(api.creates, hasLength(1));

      // Verify repeat-mode GroceryPage also opens the saved basket directly when initialBasketId is set.
      final savedId = api.rows.first['id'] as String;
      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: GroceryPage(
            desk: desk,
            repeat: GroceryRepeatRequest.parse('지난번 장보기 다시 비교해줘'),
            initialBasketId: savedId,
          ),
        ),
      );
      await t.pumpAndSettle();
      expect(find.text('장바구니 비교'), findsOneWidget);
      expect(find.text('지난 주문 선택'), findsNothing);
    });

    testWidgets('R2: food words (생크림, 크림치즈, 아이스크림, 당근, 알리오올리오) open household grocery while 수분크림 and other stores route to shopping', (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);
      final store = Memory();
      final api = _GrocerySaveApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code-1', '15 Pro Max'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: PobiChatPage(desk: desk, onReview: (_, _) async {}, onPortfolio: () async {}),
        ),
      );
      await t.pumpAndSettle();

      Future<void> sendAndExpectGroceryItems(String prompt, List<String> expectedNames) async {
        await t.enterText(find.byType(TextField).last, prompt);
        await t.tap(find.byTooltip('메시지 보내기'));
        await t.pumpAndSettle();
        expect(find.text('새 장바구니'), findsOneWidget, reason: prompt);
        for (final name in expectedNames) {
          expect(find.text(name), findsWidgets, reason: 'Missing "$name" for "$prompt"');
        }
        while (Navigator.of(t.element(find.byType(Scaffold).last)).canPop()) {
          Navigator.of(t.element(find.byType(Scaffold).last)).pop();
          await t.pumpAndSettle();
        }
      }

      // 6 food grocery prompts must open household grocery
      await sendAndExpectGroceryItems('생크림이랑 딸기 새벽배송으로 시켜줘', ['생크림', '딸기']);
      await sendAndExpectGroceryItems('크림치즈랑 베이글 새벽배송으로 시켜줘', ['크림치즈', '베이글']);
      await sendAndExpectGroceryItems('아이스크림이랑 우유 장보기 비교해줘', ['아이스크림', '우유']);
      await sendAndExpectGroceryItems('당근이랑 양파 장보기 비교해줘', ['당근', '양파']);
      await sendAndExpectGroceryItems('알리오올리오 소스랑 파스타 면 새벽배송으로 시켜줘', ['알리오올리오 소스', '파스타 면']);

      await t.enterText(find.byType(TextField).last, '우리 집 장바구니 쿠팡 컬리 비교해줘');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pumpAndSettle();
      expect(find.text('우리 집 장보기'), findsWidgets);
      while (Navigator.of(t.element(find.byType(Scaffold).last)).canPop()) {
        Navigator.of(t.element(find.byType(Scaffold).last)).pop();
        await t.pumpAndSettle();
      }

      // 6 cosmetic / non-grocery store prompts must NOT open household grocery
      for (final nonGrocery in [
        '수분크림이랑 립밤 새벽배송으로 시켜줘',
        '올리브영 장바구니에 넣을 선크림 추천해줘',
        '무신사 장바구니 결제하자',
        '다이소몰 장바구니 꿀템 알려줘',
        '알리에서 케이블 장바구니 담아줘',
        '크림에서 조던 시세랑 장바구니 봐줘',
      ]) {
        await t.enterText(find.byType(TextField).last, nonGrocery);
        await t.tap(find.byTooltip('메시지 보내기'));
        await t.pumpAndSettle();
        expect(find.text('새 장바구니'), findsNothing, reason: nonGrocery);
        expect(Navigator.of(t.element(find.byType(Scaffold).last)).canPop(), isFalse, reason: nonGrocery);
      }
    });
  });
}

/// What the chat sent to the AI, newest last (a test that reads it clears it first).
final agentBodies = <Json>[];

class _AgentButtonApi extends FakeApi {
  _AgentButtonApi(super.memory, {required this.actionFor, required this.webOpens});

  final Json? Function(String prompt) actionFor;
  final List<Json> webOpens;

  /// What Layer 3 answers to `/v1/web-session/act` (the AI run on the Mac).
  static Json? actReply;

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
      final prompt = body?['prompt'] as String? ?? '';
      agentBodies.add({...?body});
      return {
        'answer': '확인해 드릴게요.',
        'action': actionFor(prompt),
      };
    }
    if (path == '/v1/rail/trains') {
      // One early train so a timetable turn shows its rail card (T07-03).
      final day = body?['day'] as String? ?? '';
      return {
        ...?body,
        'trains': [
          {
            'grade': 'KTX',
            'number': '001',
            'departure': '06:10',
            'arrival': '08:50',
            'arrival_day': day,
            'origin': body?['origin'],
            'destination': body?['destination'],
          },
        ],
      };
    }
    if (path == '/v1/web-session/act' && actReply != null) {
      return actReply!;
    }
    if (path == '/v1/web-session/open') {
      webOpens.add({...?(body)});
      return {
        'host': 'www.oliveyoung.co.kr',
        'title': '가짜 화면',
        'excerpt': '검색 결과',
        'gate': null,
        'buttons': const <Json>[],
        'inputs': const <Json>[],
        'screenshot_b64': null,
        'snapshot_id': 'snap-1',
      };
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

class _GrocerySaveApi extends FakeApi {
  _GrocerySaveApi(super.memory);

  final List<Json> creates = <Json>[];
  final List<Json> rows = <Json>[];

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path == '/v1/chat/plan') return {'connected': false, 'pending': false};
    if (path == '/v1/chat/gemini/plan') {
      return {'connected': true, 'pending': false, 'plan': 'Google AI Ultra'};
    }
    if (path == '/v1/chat/gemini/agent') {
      return {'answer': '두유 주문을 도와드릴게요.', 'action': null};
    }
    if (path == '/v1/grocery/list' && method == 'GET') {
      return {'baskets': rows};
    }
    if (path == '/v1/grocery/create' && method == 'POST') {
      creates.add({...?(body)});
      final created = <String, dynamic>{
        'id': body!['id'],
        'version': 1,
        'title': body['title'],
        'usual': body['usual'],
        'deadline': body['deadline'],
        'items': body['items'],
        'quotes': <String, dynamic>{},
        'winners': <String>[],
        'expected_saving': null,
        'actual': null,
        'cash_difference': null,
        'actual_saving': null,
        'on_time': null,
        'reason': null,
      };
      rows.removeWhere((r) => r['id'] == created['id']);
      rows.insert(0, created);
      return created;
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}
