import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/web_session_page.dart';

import 'widget_test.dart' show FakeApi, Memory, screenFont;

class _WebSessionApi extends FakeApi {
  _WebSessionApi(super.memory);

  final ops = <(String, Json?)>[];
  String? gate;
  String snap = 'snap-1';

  Json _obs() => {
    'host': 'm.place.naver.com',
    'title': '성수동 파스타 · 네이버 플레이스',
    'excerpt': '오늘 오후 7시 2명 자리 확인 가능',
    'gate': gate,
    'buttons': [
      {'id': 0, 'label': '오후 7시', 'commit': false, 'payment': false},
      {'id': 1, 'label': '예약 확정하기', 'commit': true, 'payment': false},
      {'id': 2, 'label': '보증금 결제', 'commit': true, 'payment': true},
    ],
    'inputs': [
      {'id': 0, 'label': '검색어', 'kind': 'search'},
    ],
    'screenshot_b64': null,
    'snapshot_id': snap,
  };

  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (path.startsWith('/v1/web-session/')) {
      ops.add((path, body));
      if (path.endsWith('/open') || path.endsWith('/observe')) {
        return _obs();
      }
      if (path.endsWith('/steer')) {
        return {'queued': true, 'note': body?['note'], 'pending_count': 1};
      }
      if (path.endsWith('/act')) {
        if (body?['kind'] == 'ai_step' || body?['kind'] == 'auto_loop') {
          return {
            'acted': body?['kind'] == 'auto_loop' ? '“조회하기” 선택 완료' : null,
            'reason': '최종 예약 확정 버튼 앞에서 승인을 기다리고 있어요.',
            if (body?['kind'] == 'auto_loop')
              'steps': [
                {'step': 1, 'acted': '“조회하기” 선택 완료', 'reason': '시간 조회'},
                {'step': 2, 'acted': null, 'reason': '확정 승인 대기'},
              ],
            'pending_approval': {
              'target_id': 1,
              'label': '예약 확정하기',
              'reason': '최종 확정',
            },
            'observation': _obs(),
          };
        }
        snap = 'snap-2';
        return {
          'acted': '“예약 확정하기” 선택 완료',
          'reason': null,
          'pending_approval': null,
          'observation': _obs(),
        };
      }
      if (path.endsWith('/close_tab')) {
        return {'closed': true};
      }
    }
    return super.call(origin, method, path, token: token, body: body);
  }
}

void main() {
  testWidgets(
    'WebSessionPage shows Takeover banner on captcha/login, runs AI step, requires explicit confirmation on commit, and disables payment',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _WebSessionApi(store)..gate = 'captcha';
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);
      final receipts = <String>[];

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(
            desk: desk,
            initialSite: 'catchtable',
            onResult: receipts.add,
          ),
        ),
      );
      await t.pumpAndSettle();

      await t.tap(find.text('맥 전용 Chrome에서 열기'));
      await t.pumpAndSettle();
      expect(find.textContaining('Cloudflare/CAPTCHA'), findsOneWidget);
      expect(find.text('AI에게 다음 단계 진행 맡기기'), findsNothing);

      // Owner passes captcha in Mac Chrome and taps refresh.
      api.gate = null;
      await t.tap(find.text('다시 확인'));
      await t.pumpAndSettle();
      await t.scrollUntilVisible(
        find.text('보증금 결제 (맥에서 직접 결제)'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await t.pumpAndSettle();
      expect(find.text('AI에게 다음 단계 진행 맡기기'), findsOneWidget);
      expect(find.text('보증금 결제 (맥에서 직접 결제)'), findsOneWidget);

      // Payment button is disabled.
      final payBtn = find.widgetWithText(OutlinedButton, '보증금 결제 (맥에서 직접 결제)');
      expect(t.widget<OutlinedButton>(payBtn).onPressed, isNull);

      // Enter AI goal and run ai_step -> pauses with confirmation AlertDialog on commit button!
      await t.enterText(find.byKey(const ValueKey('web-session-goal')), '7시 예약 진행해줘');
      await t.pump();
      await t.ensureVisible(find.text('AI에게 다음 단계 진행 맡기기'));
      await t.tap(find.text('AI에게 다음 단계 진행 맡기기'));
      await t.pumpAndSettle();

      expect(find.text('이 버튼을 실행할까요?'), findsOneWidget);
      expect(find.textContaining('“예약 확정하기”'), findsOneWidget);
      expect(
        api.ops.where((e) => e.$1 == '/v1/web-session/act' && e.$2?['kind'] == 'click'),
        isEmpty,
      );

      await t.tap(find.text('승인하고 실행'));
      await t.pumpAndSettle();

      final click = api.ops.last;
      expect(click.$1, '/v1/web-session/act');
      expect(click.$2?['kind'], 'click');
      expect(click.$2?['target_id'], 1);
      expect(click.$2?['approved'], isTrue);
      expect(receipts.single, contains('선택 완료'));
    },
  );

  testWidgets(
    'WebSessionPage supports KOBUS bus preset, live steer queueing, and auto_loop halting on commit approval',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 844);
      addTearDown(t.view.reset);

      final store = Memory();
      final api = _WebSessionApi(store);
      final desk = Desk(api, store);
      expect(await desk.pair('https://mac.local:18875', 'code', '내 폰'), true);
      final font = await screenFont(t);

      await t.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: WebSessionPage(desk: desk, initialSite: 'catchtable'),
        ),
      );
      await t.pumpAndSettle();

      await t.tap(find.text('고속버스(KOBUS)'));
      await t.pumpAndSettle();
      await t.tap(find.text('맥 전용 Chrome에서 열기'));
      await t.pumpAndSettle();
      expect(
        api.ops.any((e) => e.$1 == '/v1/web-session/open' && e.$2?['site'] == 'kobus'),
        isTrue,
      );

      // Steer before auto_loop
      await t.scrollUntilVisible(
        find.byKey(const ValueKey('web-session-steer')),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await t.enterText(find.byKey(const ValueKey('web-session-steer')), '18시 30분 우등 확인');
      await t.pump();
      await t.tap(find.text('지시 반영'));
      await t.pumpAndSettle();
      expect(
        api.ops.any((e) => e.$1 == '/v1/web-session/steer' && e.$2?['note'] == '18시 30분 우등 확인'),
        isTrue,
      );

      // Run auto_loop -> stops on pending_approval AlertDialog
      await t.enterText(find.byKey(const ValueKey('web-session-goal')), '강릉에서 서울 금요일 18시 버스');
      await t.pump();
      await t.ensureVisible(find.text('확정 직전까지 AI 자동 진행'));
      await t.tap(find.text('확정 직전까지 AI 자동 진행'));
      await t.pumpAndSettle();

      expect(
        api.ops.any((e) => e.$1 == '/v1/web-session/act' && e.$2?['kind'] == 'auto_loop' && e.$2?['site'] == 'kobus'),
        isTrue,
      );
      expect(find.text('이 버튼을 실행할까요?'), findsOneWidget);
    },
  );
}
