import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/event_applications.dart';

import 'widget_test.dart' show FakeApi, Memory, paired, screenFont, screenshot;

class _Events extends FakeApi {
  _Events(super.memory);
  final close = DateTime.now()
      .toUtc()
      .add(const Duration(days: 14))
      .toIso8601String();
  final lastDay = DateTime.now().toUtc().add(const Duration(days: 20));
  DateTime get dateOnlyCutoff => DateTime.utc(
    lastDay.year,
    lastDay.month,
    lastDay.day + 1,
  ).subtract(const Duration(hours: 9));
  String get shortDay =>
      '${lastDay.year}.${lastDay.month.toString().padLeft(2, '0')}.${lastDay.day.toString().padLeft(2, '0')}';
  final calls = <Json>[];
  Json? application;
  List<dynamic>? catalog;
  bool failApproval = false,
      offlineList = false,
      invalidSource = false,
      discoverDown = false;
  Completer<Json>? reading;
  int preparation = 0;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (!path.startsWith('/v1/events/')) {
      return super.call(origin, method, path, token: token, body: body);
    }
    expect(token, 'fixture-token');
    calls.add({'path': path, 'body': body});
    switch (path) {
      case '/v1/events/list':
      case '/v1/events/discover':
        if (path.endsWith('discover')) {
          expect(method, 'POST');
          expect(body, isEmpty);
          if (discoverDown) throw const Problem('서울시 목록을 불러오지 못했어요.');
        } else {
          expect(method, 'GET');
        }
        if (offlineList) throw const Problem('맥 연결을 확인해 주세요.');
        return {
          'events':
              catalog ??
              [
                {
                  'id': 'quiz',
                  'title': '생활건강 퀴즈 응모',
                  'kind': 'entry',
                  'source_url': invalidSource
                      ? 'https://health.kdca.go.kr@invalid.test/detail'
                      : 'https://health.kdca.go.kr/sample',
                  'form_url': 'https://form.naver.com/response/fixture',
                  'closes_at': close,
                  'announcement': '12월 중 개별 안내',
                  'detail': '퀴즈에 답하고 추첨 결과를 받아보세요.',
                  'auto_supported': true,
                  'application': application == null
                      ? null
                      : jsonDecode(jsonEncode(application)),
                },
                {
                  'id': 'tour',
                  'title': '서울 정원 해설 예약',
                  'kind': 'reservation',
                  'source_url': 'https://yeyak.seoul.go.kr/sample',
                  'form_url': 'https://yeyak.seoul.go.kr/reserve',
                  'closes_at': dateOnlyCutoff.toIso8601String(),
                  'date_only': true,
                  'announcement': '예약 후 주최 측에서 안내',
                  'detail': '원하는 날짜와 시간을 직접 선택해 주세요.',
                  'auto_supported': false,
                  'application': null,
                },
              ],
        };
      case '/v1/events/prepare':
        expect(method, 'POST');
        expect(body, {'id': 'quiz'});
        preparation++;
        return reading?.future ??
            Future.value({
              'fingerprint': 'review-$preparation',
              'summary': '값이 있는 항목 2개 · 마지막 버튼 “제출”',
            });
      case '/v1/events/authorize':
        expect(method, 'POST');
        application = {
          'state': failApproval ? 'unknown' : 'scheduled',
          'due_at': body!['due_at'],
          'detail': failApproval
              ? '주최 측 접수 응답을 확인하지 못했어요.'
              : '맥에서 제출 시각을 기다리고 있어요.',
        };
        if (failApproval) throw const Problem('서버 응답을 확인하지 못했어요.');
        return application!;
      case '/v1/events/cancel':
        expect(body, {'id': 'quiz'});
        application = {'state': 'cancelled', 'detail': '제출 전에 취소했어요.'};
        return application!;
    }
    throw StateError(path);
  }
}

void main() {
  late _Events api;

  Future<void> open(
    WidgetTester t, {
    bool portrait = false,
    List<dynamic>? catalog,
    bool publicOnly = false,
    String? initialId,
  }) async {
    if (portrait) {
      t.view.physicalSize = const Size(390, 844);
      t.view.devicePixelRatio = 1;
      addTearDown(t.view.resetPhysicalSize);
      addTearDown(t.view.resetDevicePixelRatio);
    }
    final store = Memory();
    api = _Events(store)..catalog = catalog;
    final desk = publicOnly ? Desk(api, store) : await paired(store, api);
    final font = portrait ? await screenFont(t) : null;
    await t.pumpWidget(
      RepaintBoundary(
        key: const ValueKey('screen'),
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: pobiTheme(font: font),
          home: EventApplicationsPage(desk: desk, initialEventId: initialId),
        ),
      ),
    );
    await t.pumpAndSettle();
  }

  Future<void> tap(WidgetTester t, String label) async {
    final f = find.text(label).last;
    if (find.text(label).evaluate().isEmpty) {
      await t.scrollUntilVisible(
        find.text(label),
        160,
        scrollable: find.byType(Scrollable).first,
      );
    }
    await Scrollable.ensureVisible(t.element(f), alignment: 0.5);
    await t.pumpAndSettle();
    await t.tap(f);
    await t.pumpAndSettle();
  }

  const review = '신청서 열기 · 답변 확인', approve = '이 신청 1건 지금 제출 승인';

  testWidgets(
    'owner reviews one form, explicitly approves, duplicate tap is inert and schedule cancels',
    (t) async {
      await open(t);
      await tap(t, '생활건강 퀴즈 응모');
      expect(find.text(approve), findsNothing);
      await tap(t, review);
      expect(find.textContaining('값이 있는 항목 2개'), findsOneWidget);
      expect(api.calls.where((c) => c['path'].endsWith('authorize')), isEmpty);
      final f = find.text(approve);
      if (f.evaluate().isEmpty) {
        await t.scrollUntilVisible(
          f,
          160,
          scrollable: find.byType(Scrollable).first,
        );
      }
      await Scrollable.ensureVisible(t.element(f), alignment: 0.5);
      await t.pumpAndSettle();
      await t.tap(f);
      await t.tap(f);
      await t.pumpAndSettle();
      final writes = api.calls
          .where((c) => c['path'].endsWith('authorize'))
          .toList();
      expect(writes.length, 1);
      final body = writes.single['body'] as Json;
      expect(body['id'], 'quiz');
      expect(body['approved'], isTrue);
      expect(body['fingerprint'], 'review-1');
      expect(DateTime.parse(body['due_at']).isUtc, isTrue);
      expect(find.textContaining('제출 예약됨'), findsOneWidget);
      await tap(t, '제출 예약 취소');
      expect(find.textContaining('제출 예약 취소됨'), findsOneWidget);
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'lost receipt requires refresh and unknown status never offers another submit',
    (t) async {
      await open(t);
      api.failApproval = true;
      await tap(t, '생활건강 퀴즈 응모');
      await tap(t, review);
      await tap(t, approve);
      expect(find.text(approve), findsNothing);
      await tap(t, '상태 다시 불러오기');
      expect(find.textContaining('접수 여부 확인 필요'), findsOneWidget);
      expect(find.text(review), findsNothing);
      expect(api.calls.where((c) => c['path'].endsWith('authorize')).length, 1);
    },
  );

  testWidgets(
    'background invalidates an in-flight preparation, untrusted source disables preparing',
    (t) async {
      await open(t);
      await tap(t, '생활건강 퀴즈 응모');
      api.reading = Completer<Json>();
      final f = find.text(review);
      await Scrollable.ensureVisible(t.element(f), alignment: 0.5);
      await t.pumpAndSettle();
      await t.tap(f);
      await t.pump();
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      api.invalidSource = true;
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      api.reading!.complete({'fingerprint': 'stale', 'summary': '오래된 답변'});
      await t.pumpAndSettle();
      expect(find.textContaining('오래된 답변'), findsNothing);
      expect(find.text(review), findsNothing);
      expect(find.text('주최 측 공지 열기'), findsNothing);
      expect(find.text(approve), findsNothing);
    },
  );

  testWidgets(
    'filter and official manual reservation open just the organizer URL',
    (t) async {
      const bridge = MethodChannel('pobi/private');
      final calls = <MethodCall>[];
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(bridge, (call) async {
        calls.add(call);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(bridge, null));
      await open(t);
      await tap(t, '내 신청');
      expect(find.textContaining('아직 포비'), findsOneWidget);
      await tap(t, '예약');
      expect(find.text('생활건강 퀴즈 응모'), findsNothing);
      await tap(t, '서울 정원 해설 예약');
      expect(find.textContaining('${api.shortDay} · 시각 미공지'), findsOneWidget);
      await tap(t, '공식 신청 화면 열기');
      expect(calls.single.method, 'openEventSource');
      expect(calls.single.arguments, 'https://yeyak.seoul.go.kr/reserve');
      expect(find.text(review), findsNothing);
    },
  );

  testWidgets(
    'an explicit future KST date and time round-trip as the same UTC instant',
    (t) async {
      await open(t);
      await tap(t, '생활건강 퀴즈 응모');
      await tap(t, review);
      await tap(t, '시각 예약');
      final kstTomorrow = DateTime.now().toUtc().add(
        const Duration(days: 1, hours: 9),
      );
      Navigator.of(
        t.element(find.byType(DatePickerDialog)),
      ).pop(DateTime(kstTomorrow.year, kstTomorrow.month, kstTomorrow.day));
      await t.pumpAndSettle();
      Navigator.of(
        t.element(find.byType(TimePickerDialog)),
      ).pop(const TimeOfDay(hour: 16, minute: 20));
      await t.pumpAndSettle();
      await tap(t, '이 신청 1건 예약 제출 승인');
      final write = api.calls.singleWhere(
        (c) => c['path'].endsWith('authorize'),
      );
      expect(
        DateTime.parse(write['body']['due_at']),
        DateTime.utc(
          kstTomorrow.year,
          kstTomorrow.month,
          kstTomorrow.day,
          7,
          20,
        ),
      );
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets('an offline refresh clears previous review until a fresh read', (
    t,
  ) async {
    await open(t);
    await tap(t, '생활건강 퀴즈 응모');
    await tap(t, review);
    api.offlineList = true;
    await t.tap(find.byTooltip('상태 새로고침'));
    await t.pumpAndSettle();
    expect(find.text(approve), findsNothing);
    api.offlineList = false;
    await tap(t, '상태 다시 불러오기');
    await tap(t, review);
    expect(api.preparation, 2);
  });

  testWidgets(
    'Seoul discovery refreshes official reservations and leaves prior rows usable on failure',
    (t) async {
      await open(t);
      await tap(t, '서울시 무료 예약 찾기');
      expect(api.calls.where((c) => c['path'].endsWith('discover')).length, 1);
      expect(find.text('생활건강 퀴즈 응모'), findsNothing);
      expect(find.text('서울 정원 해설 예약'), findsOneWidget);
      api.discoverDown = true;
      await tap(t, '서울시 무료 예약 찾기');
      await tap(t, '서울 정원 해설 예약');
      expect(find.textContaining('직접 신청'), findsOneWidget);
    },
  );

  testWidgets(
    'verified organizer catalog renders on the phone without any application history',
    (t) async {
      final rows = await t.runAsync(() async {
        final result = await Process.run('python3', [
          '-B',
          '-c',
          'import json; from event_catalog import EVENTS; print(json.dumps([dict(e, id=k, application=None) for k, e in EVENTS.items()]))',
        ], workingDirectory: '../server');
        expect(result.exitCode, 0);
        return jsonDecode(result.stdout as String) as List;
      });
      expect(rows, isNotEmpty);
      await open(t, portrait: true, catalog: rows!);
      expect(find.text('건강 궁금증 톡'), findsOneWidget);
      expect(find.text('착한가격업소 이용자 만족도 조사'), findsOneWidget);
      expect(find.text('서울퓨처랩 12월 퓨처 스포츠'), findsOneWidget);
      expect(api.calls.every((c) => c['path'] == '/v1/events/list'), isTrue);
      await screenshot(t, 'real-events');
    },
  );

  test(
    'public catalog ignores expired or undated entries and strips application history',
    () {
      final input = jsonEncode({
        for (final key in ['active', 'closed', 'undated'])
          key: {
            'closes_at': {
              'active': '2026-12-01T00:00:00+09:00',
              'closed': '2026-11-28T12:00:00+09:00',
              'undated': null,
            }[key],
            'application': {'state': 'scheduled'},
          },
      });
      expect(publicEventsAt(input, DateTime.utc(2026, 11, 28, 3)), [
        {
          'id': 'active',
          'closes_at': '2026-12-01T00:00:00+09:00',
          'application': null,
        },
      ]);
    },
  );

  testWidgets(
    'unpaired phone shows real active notices without private calls or approvals',
    (t) async {
      await open(t, portrait: true, publicOnly: true);
      expect(find.textContaining('공개 공고를 먼저'), findsOneWidget);
      expect(find.text('서울시 무료 예약 찾기'), findsNothing);
      expect(find.text('내 신청'), findsNothing);
      final rows = publicEventsAt(
        await rootBundle.loadString('assets/public_events.json'),
        DateTime.now(),
      );
      if (rows.isNotEmpty) {
        expect(find.text(rows.first['title']), findsOneWidget);
        await screenshot(t, 'real-events-public');
        await tap(t, rows.first['title']);
        expect(find.text('주최 측 공지 열기'), findsOneWidget);
        expect(find.text(review), findsNothing);
      } else {
        expect(find.textContaining('표시할 행사가 없어요'), findsOneWidget);
      }
      expect(api.calls, isEmpty);
    },
  );

  testWidgets(
    'specific chat card opens its event once; backing out restores the whole list',
    (t) async {
      await open(t, initialId: 'tour');
      expect(find.textContaining('원하는 날짜와 시간을'), findsOneWidget);
      await t.tap(find.byType(BackButton));
      await t.pumpAndSettle();
      expect(find.text('생활건강 퀴즈 응모'), findsOneWidget);
      expect(find.text('서울 정원 해설 예약'), findsOneWidget);
      await t.tap(find.byTooltip('상태 새로고침'));
      await t.pumpAndSettle();
      expect(find.text('서울 정원 해설 예약'), findsOneWidget);
      expect(find.textContaining('원하는 날짜와 시간을'), findsNothing);
    },
  );

  testWidgets('missing chat card id falls back to current list', (t) async {
    await open(t, initialId: 'expired-or-missing');
    expect(find.text('생활건강 퀴즈 응모'), findsOneWidget);
    expect(find.text(review), findsNothing);
  });

  testWidgets(
    'phone layout presents deadlines and a readable preauthorization review',
    (t) async {
      await open(t, portrait: true);
      await screenshot(t, 'event-list-sample');
      await tap(t, '생활건강 퀴즈 응모');
      await tap(t, review);
      await t.ensureVisible(find.text(approve));
      await t.pumpAndSettle();
      await screenshot(t, 'event-review-sample');
      expect(t.takeException(), isNull);
    },
  );
}
