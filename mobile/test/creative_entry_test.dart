import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/creative_entry.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/desk.dart';
import 'widget_test.dart' show FakeApi, Memory, paired, screenshot, screenFont;

class _Api extends FakeApi {
  _Api(super.memory);
  final creativeRecords = <Json>[];
  Json? composed;
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (!path.startsWith('/v1/creative/')) {
      return super.call(origin, method, path, token: token, body: body);
    }
    expect(token, 'fixture-token');
    if (path.endsWith('/list')) {
      return {
        'inbox': '/private/fixture/creative-inbox',
        'entries': creativeRecords,
        'files': [
          {'name': 'final.png', 'version': 'file-A'},
          {'name': 'signed.pdf', 'version': 'file-B'},
        ],
      };
    }
    if (path.endsWith('/compose')) {
      expect(method, 'POST');
      composed = body;
      creativeRecords.add({
        ...body!,
        'id': body['request_id'],
        'state': 'draft',
      });
    } else if (path.endsWith('/record')) {
      creativeRecords.single['state'] = body!['state'];
      creativeRecords.single[body['state'] == 'sent'
              ? 'sent_evidence'
              : 'receipt_evidence'] =
          body['evidence'];
    }
    return creativeRecords.single;
  }
}

void main() {
  testWidgets(
    'official poster call prefills verified address and dated requirements while unpaired; expires in KST',
    (tester) async {
      final memory = Memory();
      final desk = Desk(_Api(memory), memory);
      const channel = MethodChannel('pobi/private');
      final opened = <MethodCall>[];
      final bridge =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      bridge.setMockMethodCallHandler(channel, (c) async {
        opened.add(c);
        return null;
      });
      addTearDown(() => bridge.setMockMethodCallHandler(channel, null));
      final font = await screenFont(tester);
      tester.view.physicalSize = const Size(430, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      Future<void> display(DateTime now) async {
        await tester.pumpWidget(
          MaterialApp(
            theme: pobiTheme(font: font),
            home: RepaintBoundary(
              key: const ValueKey('screen'),
              child: CreativeEntryPage(
                key: ValueKey(now),
                desk: desk,
                clock: () => now,
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      await display(DateTime.utc(2026, 11, 28));
      expect(find.text('맥을 연결하면 첨부 파일과 내 기록을 볼 수 있어요.'), findsOneWidget);
      await screenshot(tester, 'creative-official');
      await tester.tap(find.byKey(const ValueKey('open-poster-call')));
      await tester.pump();
      expect(opened.single.method, 'openSource');
      expect(
        opened.single.arguments,
        'https://www.mimefestival.com/library/contestView?no=1249',
      );
      await tester.tap(find.byKey(const ValueKey('prepare-poster')));
      await tester.pumpAndSettle();
      expect(find.text('pr@mimefestival.com'), findsOneWidget);
      expect(find.textContaining('생성형 AI'), findsWidgets);
      expect(find.text('2026-12-04'), findsOneWidget);
      expect(
        tester
            .widget<FilledButton>(find.byKey(const ValueKey('compose')))
            .onPressed,
        isNull,
      );
      await display(DateTime.utc(2026, 12, 4, 15));
      expect(find.byKey(const ValueKey('prepare-poster')), findsNothing);
    },
  );
  testWidgets(
    'uncertain Mail result preserves the handoff for a manual draft',
    (tester) async {
      final memory = Memory();
      final api = _Api(memory);
      api.creativeRecords.add({
        'id': 'entry',
        'state': 'check_mail',
        'organizer': '시험 기관',
        'recipient': 'test@example.org',
        'subject': '내 포스터',
        'notice': 'https://arts.example.org/call/7',
        'files': [
          {'name': 'final.png', 'role': 'artwork'},
        ],
        'message': '시험용 제출 본문',
      });
      await tester.pumpWidget(
        MaterialApp(home: CreativeEntryPage(desk: await paired(memory, api))),
      );
      await tester.pumpAndSettle();
      expect(find.text('맥 Mail 확인 필요'), findsOneWidget);
      expect(find.text('시험용 제출 본문'), findsOneWidget);
      expect(find.byKey(const ValueKey('record-received')), findsNothing);
      expect(api.composed, isNull);
    },
  );
  testWidgets(
    'selects real file revisions and keeps draft, sent and receipt separate',
    (tester) async {
      final summaries = <String>[];
      final memory = Memory();
      final api = _Api(memory);
      final desk = await paired(memory, api);
      final font = await screenFont(tester);
      tester.view.physicalSize = const Size(430, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(
        MaterialApp(
          theme: pobiTheme(font: font),
          home: RepaintBoundary(
            key: const ValueKey('screen'),
            child: CreativeEntryPage(desk: desk, onResult: summaries.add),
          ),
        ),
      );
      await tester.pumpAndSettle();
      Future<void> tapKey(String key) async {
        final found = find.byKey(ValueKey(key));
        await tester.ensureVisible(found);
        await tester.tap(found);
        await tester.pumpAndSettle();
      }

      await tapKey('new-entry');
      for (final (key, text) in [
        ('organizer', '도시문화재단'),
        ('notice', 'https://arts.example.org/notice/7'),
        ('recipient', 'art@arts.example.org'),
        ('deadline', '2099-12-01 17:00'),
        ('required_docs', '서명된 참가신청서'),
        ('subject', '겨울 포스터 공모 · 작품 제출'),
        ('message', '작품과 참가신청서를 첨부합니다.'),
      ]) {
        final field = find.byKey(ValueKey(key));
        await tester.ensureVisible(field);
        await tester.enterText(field, text);
        await tester.pump();
      }
      await tapKey('artwork-final.png');
      await tapKey('document-signed.pdf');
      final compose = find.byKey(const ValueKey('compose'));
      await tester.ensureVisible(compose);
      expect(tester.widget<FilledButton>(compose).onPressed, isNull);
      await tapKey('verified');
      await tapKey('compose');
      expect(api.composed?['files'], [
        {'name': 'final.png', 'version': 'file-A', 'role': 'artwork'},
        {'name': 'signed.pdf', 'version': 'file-B', 'role': 'document'},
      ]);
      expect(find.text('맥 Mail 초안'), findsOneWidget);
      await screenshot(tester, 'creative-draft');
      expect(find.byKey(const ValueKey('record-received')), findsNothing);
      await tapKey('record-sent');
      final evidence = find.byKey(const ValueKey('evidence'));
      await tester.enterText(evidence, '보낸 편지함 13:02');
      await tester.pump();
      await tapKey('save-evidence');
      expect(find.text('발송 확인 · 본인 기록'), findsOneWidget);
      await tapKey('record-received');
      await tester.enterText(evidence, '주최 측 접수 회신 A-27');
      await tester.pump();
      await tapKey('save-evidence');
      expect(find.text('접수 확인 · 본인 기록'), findsOneWidget);
      expect(find.textContaining('A-27'), findsOneWidget);
      expect(summaries, hasLength(3));
      expect(summaries.join(' '), isNot(contains('art@')));
      expect(summaries.join(' '), isNot(contains('final.png')));
    },
  );
}
