import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/dining_booking.dart';

import 'widget_test.dart' show screenFont, screenshot;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('pobi/private');
  late List<String> opened;
  String? stored;
  var appOpens = 0;
  var catchTableOpens = 0;
  var failOpen = false;
  var failCatchTableOpen = false;
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() {
    opened = [];
    stored = null;
    appOpens = 0;
    catchTableOpens = 0;
    failOpen = false;
    failCatchTableOpen = false;
    messenger.setMockMethodCallHandler(channel, (call) async {
      switch (call.method) {
        case 'readDiningObservation':
          return stored;
        case 'writeDiningObservation':
          stored = call.arguments as String;
          return null;
        case 'openTablingApp':
          expect(call.arguments, isNull);
          if (failOpen) throw PlatformException(code: 'not_installed');
          appOpens++;
          return null;
        case 'openCatchTableApp':
          expect(call.arguments, isNull);
          if (failOpen || failCatchTableOpen) {
            throw PlatformException(code: 'not_installed');
          }
          catchTableOpens++;
          return null;
        case 'openSource':
          if (failOpen) throw PlatformException(code: 'offline');
          opened.add(call.arguments as String);
          return null;
        default:
          throw MissingPluginException();
      }
    });
  });
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  Future<void> enter(
    WidgetTester t,
    String request, {
    ValueChanged<String>? onResult,
    TargetPlatform platform = TargetPlatform.android,
  }) async {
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
          theme: pobiTheme(font: font).copyWith(platform: platform),
          home: DiningBookingPage(
            key: UniqueKey(),
            initialRequest: request,
            onResult: onResult,
          ),
        ),
      ),
    );
    await t.pumpAndSettle();
  }

  Future<void> tap(WidgetTester t, String label) async {
    final finder = find.text(label).last;
    await t.ensureVisible(finder);
    await t.pumpAndSettle();
    await t.tap(finder);
    await t.pumpAndSettle();
  }

  test(
    'routes dining actions without capturing train or public-event bookings',
    () {
      for (final request in [
        '테이블링으로 7시 두명 예약',
        '줄 서줘',
        '줄 서 줘',
        '강남식당 원격줄서기',
        '저녁 식당 예약해줘',
        '서울신라호텔 팔선 예약',
        '캐치테이블로 웨이팅',
        '캐치테이블을 통해 서울 성수동 식당 2명 빈자리 보고 예약해줘',
        '캐치테이블로 서울 성수동 빈자리 봐줘',
        '서울 어디 식당 빈접도 보고 예약해줘',
      ]) {
        expect(isDiningBookingRequest(request), isTrue, reason: request);
      }
      for (final request in [
        '기차표 예약',
        '기차표 대기 등록',
        '서울시 행사 예약해줘',
        '예약 신청한 행사 목록',
        '테이블링 매출 분석',
      ]) {
        expect(isDiningBookingRequest(request), isFalse, reason: request);
      }
    },
  );

  testWidgets(
    'missing venue, date and meridiem require user input; direct handoff is exact and retains user evidence',
    (t) async {
      final results = <String>[];
      await enter(t, '테이블링으로 7시 두명 예약', onResult: results.add);
      expect(find.text('2'), findsOneWidget);
      await screenshot(t, 'dining-reservation-request');
      await tap(t, '테이블링 열기');
      expect(opened, isEmpty);
      await tap(t, '서울신라호텔 팔선 선택');
      expect(opened, isEmpty);
      await tap(t, '내일');
      await tap(t, '오후 7시');
      await tap(t, '식당 홈페이지');
      await t.ensureVisible(find.text('팔선 예약 페이지 열기'));
      await t.pumpAndSettle();
      await screenshot(t, 'dining-official-restaurant');
      await tap(t, '팔선 예약 페이지 열기');
      expect(opened, [
        'https://www.shillahotels.com/ko/theshilla/seoul/dining/restaurant/palsun.do',
      ]);
      expect(stored, isNull);
      await tap(t, '내가 확인한 결과 기록');
      expect(stored, isNull);
      final proof = find.byKey(const ValueKey('dining-proof'));
      await t.enterText(proof, 'PS-0872');
      await tap(t, '내가 확인한 결과 기록');
      expect(jsonDecode(stored!)['proof'], 'PS-0872');
      expect(results.single, contains('직접 확인'));
      expect(results.single, contains('PS-0872'));
      await enter(t, '줄 서줘');
      expect(find.textContaining('PS-0872'), findsOneWidget);
      expect(find.textContaining('기록 시각'), findsOneWidget);
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'waitlist uses current queue, keeps mode on failure or alternate provider, and invalidates stale handoff after edits',
    (t) async {
      await enter(t, '캐치테이블로 강남식당 두 명 줄 서줘');
      expect(find.text('강남식당'), findsOneWidget);
      expect(find.text('내일'), findsNothing);
      expect(find.text('식당 홈페이지'), findsNothing);
      failOpen = true;
      await tap(t, '캐치테이블 열기');
      expect(find.byKey(const ValueKey('dining-proof')), findsNothing);
      expect(opened, isEmpty);
      failOpen = false;
      await tap(t, '테이블링');
      await tap(t, '테이블링 열기');
      expect(opened, ['https://www.tabling.co.kr/']);
      expect(find.byKey(const ValueKey('dining-proof')), findsOneWidget);
      await screenshot(t, 'dining-waitlist-handoff');
      await t.enterText(find.byKey(const ValueKey('dining-venue')), '다른 식당');
      await t.pump();
      expect(find.byKey(const ValueKey('dining-proof')), findsNothing);
      expect(stored, isNull);
    },
  );

  testWidgets(
    'both requested modes require an explicit choice and unsupported venues have no direct link',
    (t) async {
      await enter(t, '테이블링으로 식당 예약 또는 줄서기');
      expect(find.text('테이블링 열기'), findsNothing);
      await tap(t, '시간 예약');
      await t.enterText(find.byKey(const ValueKey('dining-venue')), '팔선동네점');
      await t.pump();
      expect(find.text('식당 홈페이지'), findsNothing);
    },
  );

  testWidgets(
    'successful Catchtable navigation never transmits guest details or fabricates external confirmation',
    (t) async {
      await enter(t, '캐치테이블로 내일 저녁 7시 30분에 강남식당 세 명 예약');
      expect(find.text('19:30'), findsOneWidget);
      expect(find.text('3'), findsOneWidget);
      expect(find.text('강남식당'), findsOneWidget);
      await tap(t, '캐치테이블 열기');
      expect(opened, ['https://app.catchtable.co.kr/']);
      expect(stored, isNull);
    },
  );

  testWidgets(
    'Korean weekday is the next matching KST date and ambiguous split headcount stays editable',
    (t) async {
      final kst = DateTime.now().toUtc().add(const Duration(hours: 9));
      final today = DateTime(kst.year, kst.month, kst.day);
      var saturday = today;
      while (saturday.weekday != DateTime.saturday) {
        saturday = saturday.add(const Duration(days: 1));
      }
      await enter(t, '테이블링으로 토요일 저녁 7시 서울신라호텔 팔선 성인 2명 어린이 1명 예약');
      expect(
        find.text(saturday.toIso8601String().substring(0, 10)),
        findsOneWidget,
      );
      expect(find.text('19:00'), findsOneWidget);
      expect(find.text('서울신라호텔 팔선'), findsOneWidget);
      await tap(t, '테이블링 열기');
      expect(opened, isEmpty);
    },
  );

  testWidgets(
    'request for a restaurant website never silently defaults to a platform',
    (t) async {
      await enter(t, '내일 저녁 7시 서울신라호텔 팔선 홈페이지에서 2명 예약해 줘');
      await tap(t, '팔선 예약 페이지 열기');
      expect(
        opened.single,
        'https://www.shillahotels.com/ko/theshilla/seoul/dining/restaurant/palsun.do',
      );
      await enter(t, '내일 저녁 7시 강남식당 홈페이지에서 2명 예약해 줘');
      expect(find.text('테이블링 열기'), findsNothing);
      expect(find.text('이용할 곳을 선택하세요'), findsOneWidget);
    },
  );

  testWidgets(
    'unsupported and ambiguous named channels require a fresh choice',
    (t) async {
      await enter(t, '네이버로 강남식당 내일 오후 7시 2명 예약');
      expect(find.text('테이블링 열기'), findsNothing);
      expect(find.text('강남식당'), findsOneWidget);
      await enter(t, '테이블링 또는 캐치테이블에서 강남식당 내일 오후 7시 2명 예약');
      expect(find.text('이용할 곳을 선택하세요'), findsOneWidget);
      expect(opened, isEmpty);
    },
  );

  for (final target in [TargetPlatform.android, TargetPlatform.iOS]) {
    testWidgets(
      'explicit ${target.name} app handoff never treats opening an OS page as a result',
      (t) async {
        await enter(t, '테이블링으로 두 명 원격줄서기', platform: target);
        final label = target == TargetPlatform.iOS
            ? 'App Store에서 테이블링 보기'
            : '테이블링 앱에서 열기';
        await tap(t, label);
        expect(appOpens, 0);
        await t.enterText(find.byKey(const ValueKey('dining-venue')), '강남식당');
        failOpen = true;
        await tap(t, label);
        expect(opened, isEmpty);
        expect(find.text('앱에서 접수 결과를 확인했어요'), findsNothing);
        failOpen = false;
        await tap(t, label);
        expect(appOpens, 1);
        expect(opened, isEmpty);
        expect(stored, isNull);
        expect(find.byKey(const ValueKey('dining-proof')), findsNothing);
        await tap(t, '앱에서 접수 결과를 확인했어요');
        expect(find.byKey(const ValueKey('dining-proof')), findsOneWidget);
        expect(stored, isNull);
      },
    );
  }

  test(
    'parses natural Korean CatchTable availability prompts and vague locations accurately',
    () {
      final concrete = diningRequestDetails(
        '캐치테이블을 통해 서울 성수동 식당 2명 빈자리 보고 예약해줘',
        agent: true,
      );
      expect(concrete.venue, '서울 성수동');
      expect(concrete.party, 2);
      expect(isVagueDiningVenue(concrete.venue), isFalse);
      expect(isCatchTableRequest('캐치테이블을 통해 서울 성수동 식당 2명 빈자리 보고 예약해줘'), isTrue);

      final vague = diningRequestDetails(
        '캐치테이블을 통해 서울 어디 식당 빈자리 보고 예약해줘',
        agent: true,
      );
      expect(isVagueDiningVenue(vague.venue), isTrue);

      final typo = diningRequestDetails('서울 어디 식당 빈접도 보고 예약해줘', agent: true);
      expect(isVagueDiningVenue(typo.venue), isTrue);
      expect(useDiningAgent('서울 어디 식당 빈접도 보고 예약해줘'), isTrue);
    },
  );

  for (final target in [TargetPlatform.android, TargetPlatform.iOS]) {
    testWidgets(
      'CatchTable ${target.name} app handoff copies summary and invokes openCatchTableApp',
      (t) async {
        String? copied;
        messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
          if (call.method == 'Clipboard.setData') {
            copied = (call.arguments as Map)['text'] as String?;
          }
          return null;
        });
        addTearDown(
          () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
        );

        await enter(
          t,
          '캐치테이블을 통해 내일 저녁 7시 성수동 식당 2명 빈자리 보고 예약해줘',
          platform: target,
        );
        expect(find.text('성수동'), findsOneWidget);
        expect(find.text('19:00'), findsOneWidget);
        expect(find.text('2'), findsOneWidget);

        final label = target == TargetPlatform.iOS
            ? '조건 복사하고 App Store에서 캐치테이블 열기'
            : '조건 복사하고 캐치테이블 앱 열기';
        await tap(t, label);
        expect(catchTableOpens, 1);
        expect(copied, contains('성수동'));
        expect(copied, contains('19:00'));
        expect(copied, contains('2명'));
      },
    );
  }
}
