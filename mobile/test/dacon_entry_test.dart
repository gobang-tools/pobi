import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/dacon_entry.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'widget_test.dart' show FakeApi, Memory, paired, screenFont, screenshot;

class _Backend extends FakeApi {
  _Backend(super.memory);
  final actions = <String>[];
  String state = 'prepared';
  bool timeout = false;
  Json get row => {
    'id': 'r1',
    'contest_id': '123456',
    'team': '내 팀',
    'kind': 'file',
    'filename': 'final.csv',
    'size': 12,
    'sha256': 'a' * 64,
    'state': state,
    'detail': state == 'submitted' ? '데이콘에서 접수를 확인했어요.' : '',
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
    if (!path.startsWith('/v1/dacon/')) {
      return super.call(origin, method, path, token: token, body: body);
    }
    final op = path.split('/').last;
    actions.add(op);
    if (op == 'files') {
      return {
        'inbox_path': '/private/fixture/inbox',
        'files': [
          {'name': 'final.csv', 'size': 12},
        ],
      };
    }
    if (op == 'history') {
      return {
        'submissions': actions.contains('prepare') ? [row] : [],
      };
    }
    if (op == 'prepare') {
      expect(body, {
        'contest_id': '123456',
        'team': '내 팀',
        'kind': 'file',
        'filename': 'final.csv',
      });
      return row;
    }
    expect(body, {'id': 'r1', 'sha256': 'a' * 64, 'approved': true});
    if (timeout) {
      state = 'uncertain';
      throw Exception('connection loss');
    }
    state = 'submitted';
    return row;
  }
}

void main() {
  test(
    'accepts a DACON competition URL or numeric ID without using lookalike URLs',
    () {
      expect(
        daconContestNumber(
          'https://dacon.io/competitions/official/236111/overview/description',
        ),
        '236111',
      );
      expect(daconContestNumber('236111'), '236111');
      for (final value in [
        'https://dacon.io@fake.test/competitions/official/236111',
        'https://fake.test/competitions/official/236111',
        'abc236111',
        'https://dacon.io/competitions/official/23x',
      ]) {
        expect(daconContestNumber(value), isNull);
      }
    },
  );
  for (final lost in [false, true]) {
    testWidgets('DACON review and explicit submit, lost response $lost', (
      t,
    ) async {
      final mem = Memory(), api = _Backend(mem)..timeout = lost;
      final desk = await paired(mem, api);
      t.view.physicalSize = const Size(410, 840);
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
            home: DaconEntryPage(desk: desk),
          ),
        ),
      );
      await t.pumpAndSettle();
      await t.enterText(find.byKey(const Key('contestId')), '123456');
      await t.enterText(find.byKey(const Key('teamName')), '내 팀');
      await t.tap(find.text('final.csv'));
      await t.pumpAndSettle();
      await t.ensureVisible(find.text('제출 내용 확인'));
      await t.tap(find.text('제출 내용 확인'));
      await t.pumpAndSettle();
      expect(api.actions, isNot(contains('submit')));
      await screenshot(t, 'dacon-review-sample');
      final send = find.text('이 파일 1건 제출');
      await t.ensureVisible(send);
      await t.tap(send);
      await t.pumpAndSettle();
      expect(api.actions.where((x) => x == 'submit').length, 1);
      expect(find.text(lost ? '접수 여부 확인 필요' : '접수됨'), findsWidgets);
      expect(send, findsNothing);
    });
  }
}
