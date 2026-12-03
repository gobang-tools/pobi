import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/ai_contests.dart';
import 'package:pobi_mobile/contest_feed.dart';

const url = 'https://www.drivendata.org/competitions/306/competition-doe-gems/';
final gems = AiContest(
  title: 'GEMS',
  summary: 'Geologic mapping',
  url: url,
  listedClosed: false,
  endUtc: DateTime.utc(2099, 12, 3, 22),
);
const past = AiContest(
  title: '지난 대회',
  summary: '',
  url: 'https://www.drivendata.org/competitions/311/dat-parkinsons-challenge/',
  listedClosed: true,
);

void main() {
  const bridge = MethodChannel('pobi/private');
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  List<String> opens = [];
  String? saved;
  var rejectSave = false;
  var reads = 0;

  setUp(() {
    opens = [];
    saved = null;
    reads = 0;
    rejectSave = false;
    messenger.setMockMethodCallHandler(bridge, (call) async {
      switch (call.method) {
        case 'readContestBookmarks':
          reads++;
          return saved;
        case 'writeContestBookmarks':
          if (rejectSave) throw PlatformException(code: 'disk');
          saved = call.arguments as String;
          return null;
        case 'openContestSource':
          opens.add(call.arguments as String);
          return null;
        default:
          throw MissingPluginException();
      }
    });
  });
  tearDown(() => messenger.setMockMethodCallHandler(bridge, null));

  Future<void> enter(
    WidgetTester tester,
    Future<List<AiContest>> Function() load,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: AiContestsEntry(load: load)),
      ),
    );
    expect(reads, 0);
    await tester.tap(find.text('AI 공모전'));
    await tester.pumpAndSettle();
  }

  testWidgets(
    'current entries sort by the next usable deadline and past submissions move below open events',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(400, 1200);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final now = DateTime.now().toUtc();
      AiContest event(String name, int day, int end, int id) => AiContest(
        url: 'https://www.drivendata.org/competitions/$id/sample/',
        title: name,
        summary: '',
        listedClosed: false,
        endUtc: now.add(Duration(days: end)),
        submissionUtc: now.add(Duration(days: day)),
      );
      await enter(
        tester,
        () async => [
          event('제출이 끝난 대회', -1, 1, 1),
          event('나중 제출 대회', 4, 5, 2),
          event('빠른 제출 대회', 1, 18, 3),
        ],
      );
      double y(String name) => tester.getTopLeft(find.text(name)).dy;
      expect(y('빠른 제출 대회'), lessThan(y('나중 제출 대회')));
      expect(y('나중 제출 대회'), lessThan(y('제출이 끝난 대회')));
      expect(find.text('제출 마감'), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'browse current events, open the official link, save, reopen and remove locally',
    (tester) async {
      await enter(tester, () async => [past, gems]);
      expect(find.text('GEMS'), findsOneWidget);
      expect(find.text('지난 대회'), findsNothing);
      await tester.tap(find.byTooltip('관심에 저장'));
      await tester.pumpAndSettle();
      expect(decodeContestBookmarks(saved).single.url, url);
      await tester.tap(find.text('공식 공고'));
      expect(opens, [url]);
      await tester.tap(find.text('종료').first);
      await tester.pumpAndSettle();
      expect(find.text('지난 대회'), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.tap(find.text('AI 공모전'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('관심'));
      await tester.pumpAndSettle();
      expect(find.text('GEMS'), findsOneWidget);
      await tester.tap(find.byTooltip('관심에서 삭제'));
      await tester.pumpAndSettle();
      expect(decodeContestBookmarks(saved), isEmpty);
      expect(find.text('관심에 저장한 대회가 없어요.'), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'offline saved deadlines remain available and retry discovers the official list',
    (tester) async {
      saved = encodeContestBookmarks([gems]);
      var offline = true;
      await enter(tester, () async {
        if (offline) throw const FormatException();
        return [past];
      });
      expect(find.text('공식 목록을 불러올 수 없어요.'), findsOneWidget);
      await tester.tap(find.text('관심'));
      await tester.pumpAndSettle();
      expect(find.text('GEMS'), findsOneWidget);
      expect(find.text('저장 당시 일정 · 원문 확인'), findsOneWidget);
      offline = false;
      await tester.tap(find.byTooltip('목록 새로고침'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('진행'));
      await tester.pumpAndSettle();
      expect(find.text('현재 목록에 진행 중인 대회가 없어요.'), findsOneWidget);
      await tester.tap(find.text('데이콘 국내 대회'));
      expect(opens.last, daconDirectory);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('failed storage writes leave the visible bookmark unchanged', (
    tester,
  ) async {
    rejectSave = true;
    await enter(tester, () async => [gems]);
    await tester.tap(find.byTooltip('관심에 저장'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('관심에 저장'), findsOneWidget);
    expect(find.text('관심 목록을 저장하지 못했어요.'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
