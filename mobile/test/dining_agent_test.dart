import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/dining_agent.dart';

import 'widget_test.dart' show screenFont, screenshot;

const venue = {
  'place_id': '12345',
  'name': '예시식당 성수점',
  'address': '서울 성동구 예시로 10',
};

class Fixture {
  final calls = <(String, Json)>[];
  Json? row;
  String inquiryState = 'inquiry_pending', nextStatus = 'available';
  bool loseSubmit = false, loseInquiry = false, empty = false;
  int? rejection;
  bool failStatus = false;
  Duration validity = const Duration(minutes: 5);

  Future<Json> request(String op, Json body) async {
    calls.add((op, Map.of(body)));
    final now = DateTime.now().toUtc();
    switch (op) {
      case 'search':
        return {
          'places': empty ? [] : [venue],
        };
      case 'history':
        return {
          'reservations': [
            if (row != null) {...row!},
          ],
        };
      case 'inquire':
        row = {
          ...venue,
          'party': body['party'],
          'id': 'fixture-id',
          'date': '',
          'time': '',
          'state': inquiryState,
        };
        if (loseInquiry) throw const Problem('문의 응답을 잃었어요.');
      case 'status':
        if (failStatus) throw const Problem('상태를 읽지 못했어요.');
        row = {
          ...row!,
          'state': nextStatus,
          if (nextStatus == 'available') ...{
            'verified_by': 'merchant',
            'verified_at': now
                .subtract(const Duration(minutes: 1))
                .toIso8601String(),
            'valid_until': now.add(validity).toIso8601String(),
          },
        };
      case 'prepare':
        row = {
          ...row!,
          'state': 'prepared',
          'date': body['date'],
          'time': body['time'],
          'offer_token': 'offer-fixture',
        };
      case 'submit':
        if (rejection != null) throw Problem('요청 조건을 확인해 주세요.', rejection);
        row = {
          ...row!,
          'state': 'booking_pending',
          'receipt_id': 'FIXTURE-RECEIPT',
        };
        if (loseSubmit) throw const Problem('예약 요청 응답을 잃었어요.');
      default:
        throw StateError('Unexpected operation $op');
    }
    return {...row!};
  }
}

Future<void> enter(
  WidgetTester t,
  Fixture fixture, {
  bool history = false,
  DateTime? day,
  TimeOfDay? time,
  int? party = 2,
  ValueChanged<String>? result,
  String? hint,
  DateTime Function()? clock,
  Size size = const Size(375, 812),
  double scale = 1,
}) async {
  t.view.physicalSize = size;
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
        builder: (ctx, child) => MediaQuery(
          data: MediaQuery.of(ctx).copyWith(
            disableAnimations: true,
            textScaler: TextScaler.linear(scale),
          ),
          child: child!,
        ),
        home: DiningAgentPage(
          key: UniqueKey(),
          request: fixture.request,
          initialQuery: '예시식당',
          initialDate: day,
          initialTime: time,
          initialVisitHint: hint,
          clock: clock ?? DateTime.now,
          initialParty: party,
          onResult: result,
          showHistory: history,
        ),
      ),
    ),
  );
  await t.pumpAndSettle();
}

Future<void> tap(WidgetTester t, Finder f) async {
  await t.ensureVisible(f);
  await t.pumpAndSettle();
  await t.tap(f);
  await t.pumpAndSettle();
}

Future<void> press(WidgetTester t, String name) => tap(t, find.text(name).last);

Future<void> chooseVenue(WidgetTester t) async {
  await press(t, '식당 찾기');
  await press(t, venue['name']!);
}

Future<void> toPrepared(WidgetTester t, Fixture f) async {
  await chooseVenue(t);
  await press(t, '지금 2명 자리 문의하기');
  expect(find.byType(ChoiceChip), findsNothing);
  await press(t, '최신 상태 확인 · 1토큰');
  expect(find.text('좌석 답변 · 지금 자리 있음'), findsOneWidget);
  await tap(t, find.byType(ChoiceChip).last);
  await press(t, '이 시각으로 예약 조건 확인');
  expect(f.calls.map((c) => c.$1), ['search', 'inquire', 'status', 'prepare']);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets(
    'seat reply precedes minute choice and contact stays local until exact approval; reopen pending and verify receipt',
    (t) async {
      final f = Fixture(), results = <String>[];
      await enter(t, f, result: results.add);
      expect(f.calls, isEmpty);
      await toPrepared(t, f);
      final inquiry = f.calls.firstWhere((c) => c.$1 == 'inquire').$2;
      expect(inquiry, {
        'place_id': venue['place_id'],
        'party': 2,
        'approved': true,
        'request_id': matches(r'^[a-f0-9]{48}$'),
      });
      final offer = f.calls.last.$2;
      expect(offer['date'], matches(r'^\d{4}-\d{2}-\d{2}$'));
      expect(offer['time'], matches(r'^\d{2}:\d{2}$'));
      final phone = find.byType(TextFormField).first;
      await t.enterText(phone, '+1 (202) 555-0101');
      await press(t, '예약 요청 내용 확인');
      expect(find.text('예약 안내를 받을 이메일을 입력해 주세요.'), findsOneWidget);
      expect(find.byType(AlertDialog), findsNothing);
      final email = find.byType(TextFormField).last;
      await t.enterText(email, 'fixture@example.invalid');
      await press(t, '예약 요청 내용 확인');
      expect(find.textContaining('끝자리 0101'), findsOneWidget);
      expect(find.textContaining(offer['time']), findsWidgets);
      expect(find.textContaining('fixture@example.invalid'), findsWidgets);
      await press(t, '돌아가기');
      expect(f.calls.any((c) => c.$1 == 'submit'), isFalse);
      await press(t, '예약 요청 내용 확인');
      await screenshot(t, 'dining-agent-review');
      await press(t, '승인하고 예약 요청');
      expect(f.calls.last.$1, 'submit');
      expect(f.calls.last.$2, {
        'id': 'fixture-id',
        'offer_token': 'offer-fixture',
        'approved': true,
        'guest_phone': '+12025550101',
        'guest_email': 'fixture@example.invalid',
      });
      expect(find.text('예약 요청 접수 · 확정 대기'), findsOneWidget);
      expect(find.text('예약 확정'), findsNothing);
      expect(results.single, contains('확정 대기'));
      expect(results.single, isNot(contains('0101')));
      expect(results.single, isNot(contains('@')));
      expect(find.byType(TextFormField), findsNothing);
      await enter(t, f, history: true);
      expect(find.textContaining('확정 대기'), findsOneWidget);
      f.nextStatus = 'confirmed';
      await press(t, venue['name']!);
      expect(find.text('예약 확정'), findsOneWidget);
      expect(find.textContaining('FIXTURE-RECEIPT'), findsOneWidget);
      await screenshot(t, 'dining-agent-confirmed');
      expect(f.calls.where((c) => c.$1 == 'submit'), hasLength(1));
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'future request needs an explicit switch; unknown and expired answers cannot prepare booking',
    (t) async {
      for (final state in [
        'unverified',
        'expired',
        'unavailable',
        'superseded',
        'inquiry_uncertain',
      ]) {
        final f = Fixture()..inquiryState = state;
        await enter(
          t,
          f,
          day: DateTime(2099, 1, 12),
          time: const TimeOfDay(hour: 19, minute: 0),
        );
        await chooseVenue(t);
        final button = find.widgetWithText(FilledButton, '지금 2명 자리 문의하기');
        expect(t.widget<FilledButton>(button).onPressed, isNull);
        expect(f.calls.map((c) => c.$1), ['search']);
        await tap(t, find.byType(Checkbox));
        await press(t, '지금 2명 자리 문의하기');
        expect(f.calls.last.$1, 'inquire');
        expect(find.byType(ChoiceChip), findsNothing);
        expect(find.text('예약 요청 내용 확인'), findsNothing);
      }
      final f = Fixture()..validity = const Duration(seconds: -1);
      await enter(t, f);
      await chooseVenue(t);
      await press(t, '지금 2명 자리 문의하기');
      await press(t, '최신 상태 확인 · 1토큰');
      expect(find.text('자리 답변 유효 시간 종료'), findsOneWidget);
      expect(find.byType(ChoiceChip), findsNothing);
    },
  );

  testWidgets(
    'response loss preserves inquiry identity and recovers submitted request by read only',
    (t) async {
      final f = Fixture()..loseInquiry = true;
      await enter(t, f);
      await chooseVenue(t);
      await press(t, '지금 2명 자리 문의하기');
      expect(find.textContaining('문의 응답을 잃었어요.'), findsOneWidget);
      f.loseInquiry = false;
      await press(t, '지금 2명 자리 문의하기');
      final attempts = f.calls.where((c) => c.$1 == 'inquire').toList();
      expect(attempts[0].$2['request_id'], attempts[1].$2['request_id']);
      await press(t, '최신 상태 확인 · 1토큰');
      await screenshot(t, 'dining-agent-seats');
      await tap(t, find.byType(ChoiceChip).last);
      await press(t, '이 시각으로 예약 조건 확인');
      await t.enterText(find.byType(TextFormField).first, '010-0000-0000');
      await press(t, '예약 요청 내용 확인');
      f.loseSubmit = true;
      await press(t, '승인하고 예약 요청');
      expect(find.text('예약 요청 결과 확인 필요'), findsOneWidget);
      expect(find.text('예약 요청 내용 확인'), findsNothing);
      f.nextStatus = 'booking_pending';
      await press(t, '최신 상태 확인 · 1토큰');
      expect(find.text('예약 요청 접수 · 확정 대기'), findsOneWidget);
      expect(f.calls.where((c) => c.$1 == 'submit'), hasLength(1));
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'ambiguous visit hint requires switch; a declined submit preserves editable contact',
    (t) async {
      final f = Fixture();
      await enter(t, f, hint: '7시');
      await chooseVenue(t);
      expect(find.textContaining('처음 요청한 방문 조건 · 7시'), findsOneWidget);
      expect(
        t
            .widget<FilledButton>(
              find.widgetWithText(FilledButton, '지금 2명 자리 문의하기'),
            )
            .onPressed,
        isNull,
      );
      await tap(t, find.byType(Checkbox));
      await press(t, '지금 2명 자리 문의하기');
      await press(t, '최신 상태 확인 · 1토큰');
      await tap(t, find.byType(ChoiceChip).last);
      await press(t, '이 시각으로 예약 조건 확인');
      await t.enterText(find.byType(TextFormField).first, '01012345678');
      await press(t, '예약 요청 내용 확인');
      f.rejection = 409;
      await press(t, '승인하고 예약 요청');
      expect(find.textContaining('요청 조건을 확인해 주세요.'), findsOneWidget);
      expect(find.text('예약 요청 결과 확인 필요'), findsNothing);
      expect(find.text('01012345678'), findsOneWidget);
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets('approval arriving after the selected time cannot send', (
    t,
  ) async {
    final f = Fixture();
    var clock = DateTime.now();
    await enter(t, f, clock: () => clock);
    await toPrepared(t, f);
    await t.enterText(find.byType(TextFormField).first, '01012345678');
    await press(t, '예약 요청 내용 확인');
    clock = clock.add(const Duration(minutes: 6));
    await press(t, '승인하고 예약 요청');
    expect(f.calls.any((c) => c.$1 == 'submit'), isFalse);
    expect(find.textContaining('승인하는 동안'), findsOneWidget);
    expect(find.byType(TextFormField), findsNothing);
    await t.pumpWidget(const SizedBox());
  });

  testWidgets(
    'opt-in checks are read only, bounded and stop when view or app leaves',
    (t) async {
      final f = Fixture()..nextStatus = 'inquiry_pending';
      await enter(t, f);
      await chooseVenue(t);
      await press(t, '지금 2명 자리 문의하기');
      int checks() => f.calls.where((c) => c.$1 == 'status').length;
      Future<void> tick() async {
        await t.pump(const Duration(seconds: 30));
        await t.pumpAndSettle();
      }

      await tick();
      expect(checks(), 0);
      await press(t, '답 오면 여기서 보여줘');
      await tick();
      expect(checks(), 1);
      await press(t, '자동 확인 중지 · 남은 4회');
      await tick();
      expect(checks(), 1);
      await press(t, '답 오면 여기서 보여줘');
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tick();
      expect(checks(), 1);
      await press(t, '답 오면 여기서 보여줘');
      await press(t, '문의·예약 기록 보기');
      await tick();
      expect(checks(), 1);
      await tap(t, find.byTooltip('예약 화면으로 돌아가기'));
      await press(t, '답 오면 여기서 보여줘');
      for (var i = 0; i < 6; i++) {
        await tick();
      }
      expect(checks(), 6);
      expect(find.text('답 오면 여기서 보여줘'), findsOneWidget);
      await press(t, '답 오면 여기서 보여줘');
      f.failStatus = true;
      await tick();
      await tick();
      expect(checks(), 7);
      expect(find.textContaining('상태를 읽지 못했어요.'), findsOneWidget);
      f.failStatus = false;
      f.nextStatus = 'available';
      await press(t, '답 오면 여기서 보여줘');
      await tick();
      await tick();
      expect(checks(), 8);
      expect(find.text('답 오면 여기서 보여줘'), findsNothing);
      expect(f.calls.where((c) => c.$1 == 'inquire'), hasLength(1));
      expect(f.calls.where((c) => c.$1 == 'submit'), isEmpty);
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'pending booking can watch until confirmed; absent receipt stays unverified',
    (t) async {
      final f = Fixture()
        ..row = {
          ...venue,
          'id': 'r',
          'party': 2,
          'state': 'booking_pending',
          'date': '',
          'time': '',
          'receipt_id': 'FIXTURE',
        };
      f.nextStatus = 'booking_pending';
      await enter(t, f, history: true);
      await press(t, venue['name']!);
      f.nextStatus = 'confirmed';
      await press(t, '답 오면 여기서 보여줘');
      await t.pump(const Duration(seconds: 30));
      await t.pumpAndSettle();
      expect(find.text('예약 확정'), findsOneWidget);
      final count = f.calls.length;
      await t.pump(const Duration(minutes: 2));
      expect(f.calls.length, count);
      f.row!.remove('receipt_id');
      await enter(t, f, history: true);
      await press(t, venue['name']!);
      expect(find.text('예약 확정'), findsNothing);
      expect(find.text('예약 확정 근거 확인 필요'), findsOneWidget);
    },
  );

  testWidgets(
    'large landscape text, empty history and empty search remain actionable',
    (t) async {
      final f = Fixture()..empty = true;
      await enter(t, f, size: const Size(812, 375), scale: 2);
      await press(t, '식당 찾기');
      expect(find.textContaining('찾은 매장이 없어요'), findsOneWidget);
      await tap(t, find.byTooltip('문의·예약 기록'));
      expect(find.textContaining('기록이 없어요'), findsOneWidget);
      await tap(t, find.byTooltip('예약 화면으로 돌아가기'));
      expect(find.text('식당 찾기'), findsOneWidget);
      expect(t.takeException(), isNull);
    },
  );
}
