import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'widget_test.dart' show screenshot, screenFont;
import 'package:pobi_mobile/rail_booking.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('pobi/private');
  late List<MethodCall> calls;
  setUp(() {
    calls = [];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
          calls.add(call);
          return null;
        });
  });
  tearDown(
    () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null),
  );

  Json source(String day, int start, int end) => {
    'day': day,
    'start': start,
    'end': end,
    'origin': '서울',
    'destination': '부산',
    'trains': [
      for (final n in ['001', '003'])
        {
          'grade': 'KTX',
          'number': n,
          'departure': '08:15',
          'arrival': '10:55',
          'arrival_day': day,
        },
    ],
  };

  Future<void> tap(WidgetTester t, String label) async {
    var f = find.text(label);
    if (f.evaluate().isEmpty) {
      await t.scrollUntilVisible(
        f,
        150,
        scrollable: find.byType(Scrollable).first,
      );
    }
    f = f.last;
    await t.ensureVisible(f);
    await t.pumpAndSettle();
    await t.tap(f);
    await t.pumpAndSettle();
  }

  Future<void> enter(WidgetTester t, RailBookingEntry entry) async {
    await t.pumpWidget(MaterialApp(home: Scaffold(body: entry)));
    await tap(t, '기차표 예매');
  }

  testWidgets(
    'default rail booking skips TAGO wall, adjusts passengers, copies draft and opens Korail+',
    (t) async {
      String? copiedText;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(SystemChannels.platform, (call) async {
            if (call.method == 'Clipboard.setData') {
              copiedText = (call.arguments as Map)['text'] as String?;
            }
            return null;
          });
      addTearDown(
        () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(SystemChannels.platform, null),
      );

      await enter(t, const RailBookingEntry());
      expect(find.text('시간표 조회'), findsNothing);
      expect(find.text('성인 1명'), findsOneWidget);

      await t.tap(find.byTooltip('인원 늘리기'));
      await t.pumpAndSettle();
      expect(find.text('성인 2명'), findsOneWidget);

      await tap(t, '조건 복사하고 코레일+ 열기');
      expect(calls.first.method, 'openKorailPlusApp');
      expect(calls.first.arguments, isNull);
      expect(copiedText, contains('서울 → 부산'));
      expect(copiedText, contains('성인 2명 · 일반실'));
      expect(find.text('예매 조건을 복사하고 코레일+를 열었어요.'), findsOneWidget);
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();

      await tap(t, '코레일 공식 예매 열기');
      expect(calls.last.method, 'openSource');
      expect(
        calls.last.arguments,
        'https://www.korail.com/ticket/search/general',
      );
    },
  );

  testWidgets(
    'date and minute window reach source; selection is bound to one of two same-time trains',
    (t) async {
      String? searchedDay;
      await enter(
        t,
        RailBookingEntry.fixture(
          lookup: (day, start, end, origin, destination) async {
            searchedDay = day;
            expect([start, end], [360, 720]);
            return source(day, start, end);
          },
        ),
      );
      await tap(t, '시간표 조회');
      await tap(t, 'KTX 003');
      expect(find.textContaining(searchedDay!), findsWidgets);
      expect(find.textContaining('성인 1명 · 일반실'), findsOneWidget);
      expect(
        t
            .widget<FilledButton>(
              find.ancestor(
                of: find.text('예약 버튼 누르기'),
                matching: find.byType(FilledButton),
              ),
            )
            .onPressed,
        isNull,
      );
      await tap(t, '코레일 공식 예매 열기');
      expect(calls.single.method, 'openSource');
      expect(
        calls.single.arguments,
        'https://www.korail.com/ticket/search/general',
      );
    },
  );

  testWidgets(
    'changing the route, calendar date and departure window clears prior results',
    (t) async {
      Json? query;
      await enter(
        t,
        RailBookingEntry.fixture(
          lookup: (day, start, end, origin, destination) async {
            query = {
              'day': day,
              'start': start,
              'end': end,
              'origin': origin,
              'destination': destination,
            };
            return {
              ...source(day, start, end),
              'origin': origin,
              'destination': destination,
            };
          },
        ),
      );
      await tap(t, '시간표 조회');
      final original = DateTime.parse(query!['day']);
      await t.scrollUntilVisible(
        find.text('KTX 003'),
        140,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('KTX 003'), findsOneWidget);
      await t.scrollUntilVisible(
        find.text('출발역'),
        -200,
        scrollable: find.byType(Scrollable).first,
      );
      await t.tap(find.byType(DropdownButton<String>).first);
      await t.pumpAndSettle();
      await tap(t, '대전');
      expect(find.text('KTX 003'), findsNothing);
      await tap(t, '출발 날짜');
      final chosen = original.add(const Duration(days: 1));
      if (chosen.month != original.month) {
        await t.tap(find.byTooltip('Next month'));
        await t.pumpAndSettle();
      }
      await tap(t, chosen.day.toString());
      await tap(t, 'OK');
      await tap(t, '시작 시각');
      await t.tap(find.byTooltip('Switch to text input mode'));
      await t.pumpAndSettle();
      await t.enterText(find.byType(TextField).first, '07');
      await tap(t, 'OK');
      await tap(t, '시간표 조회');
      expect(query, {
        'day': chosen.toIso8601String().substring(0, 10),
        'start': 420,
        'end': 720,
        'origin': '대전',
        'destination': '부산',
      });
      await tap(t, 'KTX 003');
      expect(find.textContaining('대전 → 부산'), findsOneWidget);
      expect(find.textContaining('07:00~12:00'), findsOneWidget);
    },
  );

  testWidgets(
    'portrait rail search and official handoff render at phone width',
    (t) async {
      t.view.physicalSize = const Size(390, 844);
      t.view.devicePixelRatio = 1;
      addTearDown(t.view.resetPhysicalSize);
      addTearDown(t.view.resetDevicePixelRatio);
      final font = await screenFont(t);
      await t.pumpWidget(
        RepaintBoundary(
          key: const ValueKey('screen'),
          child: MaterialApp(
            debugShowCheckedModeBanner: false,
            theme: pobiTheme(font: font),
            home: Scaffold(
              body: RailBookingEntry.fixture(
                lookup: (day, start, end, origin, destination) async =>
                    source(day, start, end),
              ),
            ),
          ),
        ),
      );
      await tap(t, '기차표 예매');
      await tap(t, '시간표 조회');
      await screenshot(t, 'rail-search-sample');
      await tap(t, 'KTX 003');
      await screenshot(t, 'rail-handoff-sample');
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'confirmation clicks only the selected seat in a real isolated browser; duplicate taps are inert',
    (t) async {
      final commands = <Json>[];
      final dispatched = Completer<void>();
      String? publishedDay;
      await enter(
        t,
        RailBookingEntry.fixture(
          lookup: (day, start, end, origin, destination) async {
            publishedDay = day;
            return source(day, start, end);
          },
          press: (selection) {
            commands.add(selection);
            return dispatched.future;
          },
        ),
      );
      await tap(t, '시간표 조회');
      await tap(t, 'KTX 003');
      await tap(t, '예약 버튼 누르기');
      await tap(t, '돌아가기');
      expect(commands, isEmpty);
      await tap(t, '예약 버튼 누르기');
      await tap(t, '이 열차 한 번 누르기');
      final result = await t.runAsync(
        () => Process.run('node', [
          'test/rail_booking_fixture.cjs',
          jsonEncode(commands.single),
          publishedDay!,
        ]),
      );
      expect(result?.exitCode, 0, reason: result?.stderr.toString());
      if ((result?.stdout as String).trim() == 'SKIP:playwright-core') {
        markTestSkipped('playwright-core package required');
        return;
      }
      expect(jsonDecode(result!.stdout as String), {
        'selected': 1,
        'otherTrain': 0,
        'firstClass': 0,
        'payment': 0,
        'secondDispatch': false,
      });
      dispatched.complete();
      await t.pumpAndSettle();
      expect(find.textContaining('예약 버튼을 한 번 눌렀어요'), findsOneWidget);
      await t.pageBack();
      await t.pumpAndSettle();
      await tap(t, 'KTX 003');
      expect(
        t
            .widget<FilledButton>(
              find.ancestor(
                of: find.text('예약 버튼 누르기'),
                matching: find.byType(FilledButton),
              ),
            )
            .onPressed,
        isNull,
      );
    },
  );

  testWidgets(
    'a legacy SRT label and unknown operators require official matching even with a press adapter',
    (t) async {
      final commands = <Json>[];
      await enter(
        t,
        RailBookingEntry.fixture(
          lookup: (day, start, end, origin, destination) async {
            final r = source(day, start, end);
            r['trains'][0]['grade'] = 'SRT';
            r['trains'][1]['grade'] = '새 운영사';
            return r;
          },
          press: (s) async {
            commands.add(s);
          },
        ),
      );
      await tap(t, '시간표 조회');
      for (final label in ['SRT 001', '새 운영사 003']) {
        await tap(t, label);
        expect(
          find.textContaining('코레일 예매 화면의 열차명과 번호를 대조해 주세요'),
          findsOneWidget,
        );
        expect(
          t
              .widget<FilledButton>(
                find.ancestor(
                  of: find.text('예약 버튼 누르기'),
                  matching: find.byType(FilledButton),
                ),
              )
              .onPressed,
          isNull,
        );
        await t.pageBack();
        await t.pumpAndSettle();
      }
      expect(commands, isEmpty);
    },
  );

  testWidgets(
    'parenthesized and unfamiliar grade labels keep verified journeys visible',
    (t) async {
      await enter(
        t,
        RailBookingEntry.fixture(
          lookup: (day, start, end, origin, destination) async {
            final r = source(day, start, end);
            r['trains'][1]['grade'] = 'KTX-산천(A-type)';
            r['trains'].add(<String, String>{
              ...Map<String, String>.from(r['trains'][1] as Map),
              'number': '007',
              'grade': '가상 철도 (체험)',
            });
            return r;
          },
        ),
      );
      await tap(t, '시간표 조회');
      await t.scrollUntilVisible(
        find.text('KTX 001'),
        140,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('KTX 001'), findsOneWidget);
      await t.scrollUntilVisible(
        find.text('KTX-산천(A-type) 003'),
        140,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('KTX-산천(A-type) 003'), findsOneWidget);
      await t.scrollUntilVisible(
        find.text('가상 철도 (체험) 007'),
        140,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('가상 철도 (체험) 007'), findsOneWidget);
    },
  );

  testWidgets(
    'wrong query, ambiguous identity and outage produce no selectable trains',
    (t) async {
      int i = 0;
      await enter(
        t,
        RailBookingEntry.fixture(
          lookup: (day, start, end, origin, destination) async {
            final r = source(day, start, end);
            if (i++ == 0) return {...r, 'day': '2001-01-01'};
            if (i == 2) {
              return {
                ...r,
                'trains': [r['trains'][0], r['trains'][0]],
              };
            }
            throw const Problem('시간표 연결 대기');
          },
        ),
      );
      for (int i = 0; i < 3; i++) {
        await tap(t, '시간표 조회');
        expect(find.text('KTX 003'), findsNothing);
      }
      expect(find.text('시간표 연결 대기'), findsOneWidget);
    },
  );
}
