import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/contest_feed.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/pobi_chat.dart';
import 'package:pobi_mobile/shopping_rankings.dart';

import 'widget_test.dart' show screenFont, screenshot;

String reference(String raw) => sha256.convert(utf8.encode(raw)).toString();

class _Desk extends ChangeNotifier implements Desk {
  _Desk({this.paired = false, this.plan = false, this.geminiPlan = false});
  @override
  bool paired;
  bool plan, failAnswer = false;
  bool geminiPlan;
  @override
  String? geminiPlanLabel;
  Completer<String>? geminiPending;
  Completer<bool>? chatStatusPending, geminiStatusPending;
  @override
  bool chatWelcomePending = false;
  @override
  Future<void> acknowledgeChatWelcome() async {
    chatWelcomePending = false;
  }

  Problem? modelProblem;
  Problem? agentProblem;
  bool hubPlan = false;
  bool openclawPlan = false;
  int connects = 0, disconnects = 0;
  final calls = <Json>[];
  final geminiCalls = <Json>[];
  final freeCalls = <Json>[];
  final geminiFreeCalls = <Json>[];
  int googleLogins = 0, googleDisconnects = 0;
  final rail = <Json>[];

  @override
  String? pendingShopComparisonKey;
  @override
  ({String coupang, String toss})? lastShopComparison;
  Problem? comparisonProblem;
  bool loseComparisonReply = false, failComparisonRead = false;
  bool revokeAfterFirstRead = false;
  final comparisonKeys = <String>[], comparisonReads = <String>[];
  final observed = <String, Task>{};

  @override
  Future<({String coupang, String toss})> createShopComparison(
    String key,
  ) async {
    comparisonKeys.add(key);
    if (comparisonProblem != null) throw comparisonProblem!;
    pendingShopComparisonKey = key;
    if (loseComparisonReply) throw const Problem('접수 응답을 받지 못했어요.');
    pendingShopComparisonKey = null;
    return lastShopComparison = (coupang: 'c1', toss: 't2');
  }

  @override
  Future<bool> loadTask(String id) async {
    comparisonReads.add(id);
    if (revokeAfterFirstRead && comparisonReads.length == 1) unpair();
    return !failComparisonRead;
  }

  @override
  Task? byId(String id) => observed[id];

  @override
  String? get serverHost => paired ? 'fixture.invalid' : null;
  @override
  String? get deviceId => paired ? 'fixture-id' : null;
  @override
  bool get online => paired;
  @override
  Future<bool> chatPlanStatus() async => chatStatusPending?.future ?? plan;
  @override
  Future<bool> geminiPlanStatus() async =>
      geminiStatusPending?.future ?? geminiPlan;
  @override
  Future<void> connectGeminiPlan() async {
    googleLogins++;
  }

  @override
  Future<void> disconnectGeminiPlan() async {
    googleDisconnects++;
    geminiPlan = false;
  }

  @override
  Future<String> geminiAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) async {
    geminiCalls.add({
      'topic': topic,
      'intent': intent,
      if (journey != null) 'journey': journey,
      if (selection != null) 'selection': selection,
    });
    if (modelProblem != null) throw modelProblem!;
    return geminiPending?.future ?? 'Gemini에서 받은 시험 답변';
  }

  @override
  Future<void> connectChatPlan() async {
    connects++;
  }

  @override
  Future<void> disconnectChatPlan() async {
    disconnects++;
    plan = false;
  }

  @override
  Future<String> chatAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) async {
    calls.add({
      'topic': topic,
      'intent': intent,
      if (journey != null) 'journey': journey,
      if (selection != null) 'selection': selection,
    });
    if (modelProblem != null) throw modelProblem!;
    if (failAnswer) throw const Problem('fixture unavailable');
    return '공개 자료를 기반으로 작성한 시험 답변';
  }

  @override
  Future<String> chatFree({
    required String prompt,
    List<Json> history = const [],
  }) async {
    freeCalls.add({'prompt': prompt, 'history': history});
    return 'ChatGPT 일반 응답';
  }

  @override
  Future<String> geminiFree({
    required String prompt,
    List<Json> history = const [],
  }) async {
    geminiFreeCalls.add({'prompt': prompt, 'history': history});
    return 'Gemini 일반 응답';
  }

  @override
  Future<Json> railTrains(
    String day,
    int start,
    int end,
    String origin,
    String destination,
  ) async {
    final request = {
      'day': day,
      'start': start,
      'end': end,
      'origin': origin,
      'destination': destination,
    };
    rail.add(request);
    return {
      ...request,
      'trains': [
        {
          'grade': 'KTX',
          'number': '121',
          'departure': '07:30',
          'arrival': '09:18',
          'arrival_day': day,
        },
      ],
    };
  }

  @override
  Future<bool> hubPlanStatus() async => hubPlan;

  @override
  Future<bool> openclawPlanStatus() async => openclawPlan;

  @override
  Future<({String answer, Json? action})> agentChat({
    required bool gemini,
    String? providerName,
    required String prompt,
    List<Json> history = const [],
  }) async {
    if (agentProblem != null) throw agentProblem!;
    final p = providerName ?? (gemini ? 'gemini' : 'chatgpt');
    return (answer: '$p 응답: $prompt', action: null);
  }

  void unpair() {
    paired = plan = false;
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Chat {
  _Chat(this.desk);
  final _Desk desk;
  final reviews = <(String, String)>[];
  int portfolios = 0, fetches = 0;
  final contests = [
    const AiContest(
      url: 'https://www.drivendata.org/competitions/101/public-energy/',
      title: '에너지 수요 예측',
      summary: '지역별 에너지 수요를 예측하는 대회예요.',
      listedClosed: false,
      registrationDate: '2100.03.10',
    ),
    const AiContest(
      url: 'https://www.drivendata.org/competitions/102/forest-map/',
      title: '숲 지도 분류',
      summary: '위성 사진 속 숲을 분류해요.',
      listedClosed: false,
      submissionDate: '2100.05.30',
    ),
    const AiContest(
      url: 'https://www.drivendata.org/competitions/103/closed/',
      title: '마감한 대회',
      summary: '',
      listedClosed: true,
    ),
  ];
  Future<void> show(
    WidgetTester t, {
    Future<List<AiContest>> Function()? feed,
    ShoppingCatalog? catalog,
  }) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 844);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    final font = await screenFont(t);
    await t.pumpWidget(
      RepaintBoundary(
        key: const ValueKey('screen'),
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: pobiTheme(font: font),
          home: PobiChatPage(
            desk: desk,
            onReview: (k, p) async => reviews.add((k, p)),
            onPortfolio: () async {
              portfolios++;
            },
            contests: feed ?? () async => contests,
            catalog:
                catalog ??
                ShoppingCatalog(
                  fetch: (store) async {
                    fetches++;
                    return (
                      basisDate: '11.26.',
                      items: [
                        (name: '상품 가', rank: 2),
                        (name: '상품 나', rank: 5),
                        (name: '상품 다', rank: 9),
                        (name: '표시 밖', rank: 12),
                      ],
                    );
                  },
                ),
          ),
        ),
      ),
    );
    await t.pumpAndSettle();
  }
}

Future<void> say(WidgetTester t, String text) async {
  await t.enterText(find.byType(TextField), text);
  await t.tap(find.byTooltip('메시지 보내기'));
  await t.pumpAndSettle();
}

Future<void> choose(WidgetTester t, String name) async {
  await t.tap(find.text('AI 선택'));
  await t.pumpAndSettle();
  await t.tap(find.text(name).last);
  await t.pumpAndSettle();
}

void main() {
  final keywordField = find.byKey(const ValueKey('comparison-keyword'));
  testWidgets(
    'two shops review the local keyword in either order before sending',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      await app.show(t);
      for (final query in [
        '쿠팡이랑 토스쇼핑에서 무향 세제 찾아줘. 같은 용량끼리 비교해줘',
        '토스쇼핑과 쿠팡에서 무향 세제를 찾아줘',
        '무향 세제를 쿠팡과 토스쇼핑에서 찾아줘',
      ]) {
        await say(t, query);
        expect(keywordField, findsOneWidget);
        expect(t.widget<TextField>(keywordField).controller!.text, '무향 세제');
        expect(find.textContaining('등록된 안드로이드'), findsWidgets);
        expect(find.textContaining('각각 최대 3개'), findsWidgets);
        expect(app.desk.comparisonKeys, isEmpty);
        await t.ensureVisible(find.text('취소').last);
        await t.tap(find.text('취소').last);
        await t.pumpAndSettle();
      }
      expect(app.desk.comparisonKeys, isEmpty);
      expect(app.fetches, 0);
      expect(app.desk.calls, isEmpty);
    },
  );

  testWidgets(
    'comparison retries the same request and refresh only reads its two IDs',
    (t) async {
      final desk = _Desk(paired: true, plan: true)..loseComparisonReply = true;
      final app = _Chat(desk);
      await app.show(t);
      await t.tap(find.text('쿠팡·토스쇼핑 상품 비교'));
      await t.pumpAndSettle();
      final confirm = find.text('두 쇼핑몰 조회');
      expect(
        t
            .widget<FilledButton>(
              find.ancestor(of: confirm, matching: find.byType(FilledButton)),
            )
            .onPressed,
        isNull,
      );
      await t.enterText(keywordField, '무향 세제');
      await t.pumpAndSettle();
      await screenshot(t, 'comparison-review');
      await t.tap(confirm);
      await t.pumpAndSettle();
      expect(desk.comparisonKeys, hasLength(1));
      expect(find.textContaining('접수 응답'), findsOneWidget);
      desk.loseComparisonReply = false;
      desk.failComparisonRead = true;
      await t.tap(find.text('접수 다시 확인'));
      await t.pumpAndSettle();
      expect(desk.comparisonKeys, [
        desk.comparisonKeys.first,
        desk.comparisonKeys.first,
      ]);
      expect(desk.comparisonReads, ['c1', 't2']);
      expect(find.textContaining('새로고침'), findsWidgets);
      desk.failComparisonRead = false;
      await t.tap(find.text('결과 새로고침'));
      await t.pumpAndSettle();
      expect(desk.comparisonKeys, hasLength(2));
      expect(desk.comparisonReads, ['c1', 't2', 'c1', 't2']);
      expect(desk.calls, isEmpty);
      expect(desk.geminiCalls, isEmpty);
    },
  );

  testWidgets(
    'reopening last comparison filters locally without creating tasks',
    (t) async {
      final desk = _Desk(paired: true)
        ..lastShopComparison = (coupang: 'original-c', toss: 'original-t');
      final app = _Chat(desk);
      await app.show(t);
      await t.tap(find.text('지난 비교 결과'));
      await t.pumpAndSettle();
      await t.enterText(keywordField, '무향 세제');
      await t.pump();
      await t.tap(find.text('기존 결과 보기'));
      await t.pumpAndSettle();
      expect(desk.comparisonReads, ['original-c', 'original-t']);
      expect(desk.comparisonKeys, isEmpty);
      expect(desk.calls, isEmpty);
    },
  );
  testWidgets(
    'revocation while reading one shop ends the comparison immediately',
    (t) async {
      final desk = _Desk(paired: true)..revokeAfterFirstRead = true;
      await _Chat(desk).show(t);
      await say(t, '쿠팡과 토스쇼핑에서 생수 찾아줘');
      await t.tap(find.text('두 쇼핑몰 조회'));
      await t.pumpAndSettle();
      expect(desk.comparisonReads, ['c1']);
      expect(find.textContaining('생수'), findsNothing);
    },
  );

  testWidgets('a purged comparison allows fresh review and a new request key', (
    t,
  ) async {
    final desk = _Desk(paired: true)
      ..comparisonProblem = const Problem('이전 작업이 삭제됐어요.', 410);
    await _Chat(desk).show(t);
    await say(t, '쿠팡과 토스쇼핑에서 생수 찾아줘');
    await t.tap(find.text('두 쇼핑몰 조회'));
    await t.pumpAndSettle();
    final oldKey = desk.comparisonKeys.single;
    expect(find.textContaining('삭제'), findsOneWidget);
    expect(find.text('두 쇼핑몰 조회'), findsOneWidget);
    desk.comparisonProblem = null;
    await t.tap(find.text('두 쇼핑몰 조회'));
    await t.pumpAndSettle();
    expect(desk.comparisonKeys, hasLength(2));
    expect(desk.comparisonKeys.last, isNot(oldKey));
  });

  testWidgets(
    'a queued observation advances to a two-store price in chat with no further create',
    (t) async {
      final desk = _Desk(paired: true);
      final app = _Chat(desk);
      Task observation(
        String shop,
        String id,
        String state,
        String title,
        String price,
      ) => Task({
        'id': id,
        'state': state,
        'kind': 'android_shop',
        'place': shop,
        'updated_at': '2026-11-27T01:45:00Z',
        if (state == 'succeeded')
          'result': '${shops[shop]} 오늘 상품 · 집 안드로이드 · 화면 표시가\n$title · $price원',
      });
      desk.observed['c1'] = observation(
        'coupang',
        'c1',
        'succeeded',
        '샘물 생수 2L × 6개',
        '5,900',
      );
      desk.observed['t2'] = observation('toss', 't2', 'queued', '', '');
      await app.show(t);
      await say(t, '쿠팡이랑 토스쇼핑에서 샘물 생수 찾아줘. 같은 용량끼리 비교해줘');
      await t.tap(find.text('두 쇼핑몰 조회'));
      await t.pumpAndSettle();
      expect(find.textContaining('접수됨'), findsOneWidget);
      expect(find.textContaining('1,100원'), findsNothing);
      desk.observed['t2'] = observation(
        'toss',
        't2',
        'succeeded',
        '샘물 생수, 2000mL, 6개',
        '7,000',
      );
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      expect(find.textContaining('쿠팡이 1,100원'), findsOneWidget);
      await screenshot(t, 'comparison-result');
      await say(t, '다시 비교해줘');
      expect(app.fetches, 0);
      expect(desk.calls, isEmpty);
      expect(desk.comparisonKeys, hasLength(1));
    },
  );
  testWidgets(
    'Claude opens its official site while Gemini stays in Pobi and preserves the draft',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      const channel = MethodChannel('pobi/private');
      final opened = <MethodCall>[];
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async {
        opened.add(call);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await app.show(t);
      await t.enterText(find.byType(TextField), '내 보험 시험 초안');
      await choose(t, 'Claude');
      expect(opened.single.arguments, 'https://claude.ai/new');
      expect(find.byType(TextField), findsNothing);
      await t.tap(find.text('Claude 열기'));
      await t.pumpAndSettle();
      expect(opened.last.arguments, 'https://claude.ai/new');
      await t.tap(find.text('포비 대화로 돌아가기'));
      await t.pumpAndSettle();
      await choose(t, 'Gemini');
      expect(opened.map((call) => (call.method, call.arguments)), [
        ('openSource', 'https://claude.ai/new'),
        ('openSource', 'https://claude.ai/new'),
      ]);
      expect(find.byType(TextField), findsOneWidget);
      expect(find.text('내 보험 시험 초안'), findsOneWidget);
      expect(find.text('Gemini 연결 필요'), findsOneWidget);
      await choose(t, 'Gemini');
      expect(find.text('내 보험 시험 초안'), findsOneWidget);
      expect(app.desk.calls, isEmpty);
      expect(app.desk.geminiCalls, isEmpty);
      expect(app.desk.connects, 0);
      expect(app.desk.disconnects, 0);
      expect(app.reviews, isEmpty);
    },
  );

  testWidgets(
    'Gemini is default when connected, handles greetings/followups and switches to ChatGPT without losing attribution',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true, geminiPlan: true));
      await app.show(t);
      expect(find.text('Gemini와 일반 대화하기'), findsOneWidget);
      await say(t, '네이버 인기 상품');
      await say(t, '안녕');
      expect(app.desk.geminiCalls.last, {
        'topic': 'connection',
        'intent': 'explain',
      });
      await say(t, '연결 확인');
      expect(app.desk.geminiCalls.last, {
        'topic': 'connection',
        'intent': 'explain',
      });
      await say(t, '상품 나 자세히 설명해줘');
      expect(app.desk.geminiCalls.last, {
        'topic': 'naver',
        'intent': 'explain',
        'selection': [reference('상품 나')],
      });
      await say(t, 'AI 공모전 찾아줘');
      expect(
        app.desk.geminiCalls.last['selection'],
        app.contests.take(2).toList().reversed.map((e) => reference(e.url)),
      );
      await say(t, '에너지 수요 예측 마감은 언제야?');
      expect(app.desk.geminiCalls.last, {
        'topic': 'contests',
        'intent': 'explain',
        'selection': [reference(app.contests[0].url)],
      });
      expect(find.text('Gemini에서 받은 시험 답변'), findsWidgets);
      await screenshot(t, 'gemini-in-app');
      await choose(t, 'ChatGPT');
      expect(find.text('ChatGPT와 일반 대화하기'), findsOneWidget);
      expect(find.text('Gemini'), findsWidgets);
      await say(t, '첫 번째는?');
      expect(app.desk.calls.last['selection'], [
        reference(app.contests[1].url),
      ]);
      expect(app.desk.geminiCalls, hasLength(6));
      expect(app.desk.calls, hasLength(1));
    },
  );
  testWidgets(
    'only a connected Gemini account shows its verified optional Google plan name',
    (t) async {
      final desk = _Desk(paired: true, geminiPlan: true)
        ..geminiPlanLabel = 'Google AI Ultra';
      await _Chat(desk).show(t);
      expect(find.text('Gemini 계정 연결됨 · Google AI Ultra'), findsOneWidget);
      await t.tap(find.text('계정·사용량'));
      await t.pumpAndSettle();
      expect(find.text('연결됨 · Google AI Ultra'), findsOneWidget);
      desk.geminiPlanLabel = 'Google AI Pro';
      await t.tap(find.text('연결 상태 다시 확인'));
      await t.pumpAndSettle();
      expect(find.text('연결됨 · Google AI Pro'), findsOneWidget);
      await t.pageBack();
      await t.pumpAndSettle();
      expect(find.text('Gemini 계정 연결됨 · Google AI Pro'), findsOneWidget);
      desk.geminiPlanLabel = null;
      await choose(t, 'Gemini');
      expect(find.text('Gemini 계정 연결됨'), findsOneWidget);
      await t.tap(find.text('계정·사용량'));
      await t.pumpAndSettle();
      expect(find.text('연결됨'), findsOneWidget);
      desk.geminiPlan = false;
      desk.geminiPlanLabel = 'Google AI Ultra';
      await t.tap(find.text('연결 상태 다시 확인'));
      await t.pumpAndSettle();
      expect(find.text('로그인 필요'), findsOneWidget);
      expect(find.textContaining('Google AI Ultra'), findsNothing);
      await t.pageBack();
      await t.pumpAndSettle();
      expect(find.text('Gemini 연결 필요'), findsOneWidget);
      expect(find.textContaining('Google AI Ultra'), findsNothing);
      desk.unpair();
      await t.pumpAndSettle();
      expect(find.text('Gemini · 맥 등록 전'), findsOneWidget);
      expect(find.textContaining('Google AI Ultra'), findsNothing);
    },
  );
  testWidgets(
    'Gemini keeps finance, phone actions and unsupported text on the device',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true, geminiPlan: true));
      await app.show(t);
      await choose(t, 'Gemini');
      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      expect(find.text('Gemini에게 물어보기'), findsOneWidget);
      await say(t, '내 보험');
      expect(find.text('카드·보험 확인하기'), findsOneWidget);
      await say(t, '아이폰의 지도 앱에서 서울역을 찾아줘');
      expect(app.reviews, isEmpty);
      await t.tap(find.text('작업 검토하기'));
      expect(app.reviews.single, ('ios_place', '서울역'));
      await say(t, '안녕 01012345678');
      await say(t, '안녕 우리 회사 일정');
      await say(t, '매일 날씨 알려줘');
      expect(app.desk.geminiCalls, isEmpty);
      await say(t, '네이버 인기 상품');
      await say(t, '상품 나 우리회사 일정에 대해');
      await say(t, '내일 오전 서울에서 부산 가는 열차 우리 회사 일정');
      await say(t, '첫 번째는?');
      expect(app.desk.geminiCalls, hasLength(1));
      expect(app.desk.calls, isEmpty);
    },
  );
  testWidgets(
    'Gemini connect, quota, failed answer and confirmed disconnect belong to the Google profile only',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      await app.show(t);
      await choose(t, 'Gemini');
      await say(t, '안녕하세요');
      expect(app.desk.calls, isEmpty);
      expect(app.desk.geminiCalls, isEmpty);
      await t.tap(find.text('연결 설정'));
      await t.pumpAndSettle();
      expect(find.textContaining('추가 사용을 켜 두었다면 AI 크레딧'), findsOneWidget);
      expect(app.desk.googleLogins, 0);
      await t.tap(find.text('맥에서 Google 로그인'));
      await t.pumpAndSettle();
      expect(app.desk.googleLogins, 1);
      expect(find.textContaining('브라우저에서 로그인을 마친 뒤'), findsOneWidget);
      app.desk.geminiPlan = true;
      await t.tap(find.text('연결 상태 다시 확인'));
      await t.pumpAndSettle();
      expect(find.text('연결됨'), findsOneWidget);
      await screenshot(t, 'gemini-account');
      await t.pageBack();
      await t.pumpAndSettle();
      app.desk.modelProblem = const Problem('Gemini 사용 한도에 도달했어요.', 429);
      await say(t, '연결 확인');
      expect(find.text('Gemini 한도 안내'), findsOneWidget);
      await t.tap(find.text('Gemini 한도 안내'));
      await t.pumpAndSettle();
      await t.tap(find.text('Gemini 연결 해제'));
      await t.pumpAndSettle();
      await t.tap(find.text('취소'));
      await t.pumpAndSettle();
      expect(app.desk.googleDisconnects, 0);
      await t.tap(find.text('Gemini 연결 해제'));
      await t.pumpAndSettle();
      await t.tap(find.text('연결 해제'));
      await t.pumpAndSettle();
      expect(app.desk.googleDisconnects, 1);
      expect(app.desk.disconnects, 0);
      expect(app.desk.calls, isEmpty);
    },
  );
  testWidgets('Gemini shows local connection help on an unpaired phone', (
    t,
  ) async {
    final app = _Chat(_Desk());
    await app.show(t);
    await choose(t, 'Gemini');
    await say(t, '안녕');
    expect(find.textContaining('홈에서 이 휴대폰을 맥에 등록한 뒤'), findsOneWidget);
    await t.tap(find.text('Gemini 연결 설정'));
    await t.pumpAndSettle();
    expect(find.text('홈에서 먼저 이 휴대폰을 맥에 등록해 주세요.'), findsOneWidget);
    expect(find.text('맥에서 Google 로그인'), findsNothing);
    expect(app.desk.calls, isEmpty);
    expect(app.desk.geminiCalls, isEmpty);
  });
  testWidgets(
    'old status and late model responses cannot cross provider or pairing changes',
    (t) async {
      final gptStatus = Completer<bool>(), geminiStatus = Completer<bool>();
      final response = Completer<String>();
      final desk = _Desk(paired: true)
        ..chatStatusPending = gptStatus
        ..geminiStatusPending = geminiStatus
        ..geminiPending = response;
      final app = _Chat(desk);
      await app.show(t);
      await choose(t, 'Gemini');
      gptStatus.complete(false);
      await t.enterText(find.byType(TextField), '안녕');
      await t.tap(find.byTooltip('메시지 보내기'));
      await t.pump();
      expect(desk.geminiCalls, isEmpty);
      geminiStatus.complete(true);
      await t.pump();
      expect(desk.geminiCalls, hasLength(1));
      await t.tap(find.text('AI 선택'));
      await t.pump();
      expect(find.text('대화할 AI 선택'), findsNothing);
      desk.unpair();
      await t.pump();
      response.complete('이전 연결에서 온 답변');
      await t.pumpAndSettle();
      expect(find.text('이전 연결에서 온 답변'), findsNothing);
      expect(find.text('Gemini · 맥 등록 전'), findsOneWidget);
      expect(desk.calls, isEmpty);
    },
  );
  testWidgets(
    'unpaired provider error offers a retry, cancelled choice opens nothing',
    (t) async {
      final app = _Chat(_Desk());
      const channel = MethodChannel('pobi/private');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      var calls = 0;
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls++;
        if (calls == 1) throw PlatformException(code: 'source_open');
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await app.show(t);
      await t.tap(find.text('AI 선택'));
      await t.pumpAndSettle();
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(calls, 0);
      await t.tap(find.text('AI 선택'));
      await t.pumpAndSettle();
      await t.tap(find.text('Claude'));
      await t.pumpAndSettle();
      expect(find.text('이 기기에서 공식 페이지를 열 수 없어요.'), findsOneWidget);
      await t.tap(find.text('Claude 열기'));
      await t.pumpAndSettle();
      expect(calls, 2);
      expect(app.desk.connects, 0);
    },
  );

  testWidgets(
    'public chat is available before pairing and follows a specific displayed result',
    (t) async {
      final app = _Chat(_Desk());
      await app.show(t);
      await screenshot(t, 'chat-empty');
      await say(t, '네이버 인기 상품은 뭐야?');
      expect(find.textContaining('상품 가 · 전체 일간 구매 2위'), findsOneWidget);
      expect(find.textContaining('표시 밖'), findsNothing);
      await say(t, '그럼 두 번째는?');
      expect(find.textContaining('상품 나\n전체 일간 구매 5위.'), findsOneWidget);
      expect(app.fetches, 1);
      expect(app.desk.calls, isEmpty);
      await screenshot(t, 'chat-shopping');
      await say(t, '내일 오전 서울에서 부산 가는 열차');
      expect(find.textContaining('열차 시간표를 조회하려면'), findsOneWidget);
      expect(find.text('기차표 예매'), findsOneWidget);
      expect(app.desk.rail, isEmpty);
    },
  );
  testWidgets(
    'grounded contest followups use referenced titles and attributable deadlines',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      var feedReads = 0;
      await app.show(
        t,
        feed: () async {
          feedReads++;
          return app.contests;
        },
      );
      await say(t, '진행 중인 AI 공모전 찾아줘');
      final first = reference(app.contests[1].url),
          second = reference(app.contests[0].url);
      expect(app.desk.calls, [
        {
          'topic': 'contests',
          'intent': 'find',
          'selection': [first, second],
        },
      ]);
      expect(find.text('ChatGPT'), findsOneWidget);
      expect(find.textContaining('마감한 대회'), findsNothing);
      await say(t, '두 번째 대회 마감은 언제야?');
      expect(find.textContaining('참가 접수 마감  2100.03.10'), findsOneWidget);
      expect(app.desk.calls.last, {
        'topic': 'contests',
        'intent': 'explain',
        'selection': [second],
      });
      expect(feedReads, 1);
      await say(t, '다음은?');
      expect(find.textContaining('방금 목록에는 2개'), findsOneWidget);
      expect(app.desk.calls, hasLength(2));
      await say(t, '둘을 비교해줘');
      expect(app.desk.calls.last, {
        'topic': 'contests',
        'intent': 'compare',
        'selection': [first, second],
      });
      expect(find.textContaining('2100.05.30'), findsWidgets);
      await screenshot(t, 'chat-contests');
    },
  );
  testWidgets(
    'private messages and unsupported mixed requests stay out of model calls; review is explicit',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      await app.show(t);
      await say(t, '내 카드랑 보험을 찾아줘');
      expect(app.portfolios, 0);
      await t.tap(find.text('카드·보험 확인하기'));
      expect(app.portfolios, 1);
      await say(t, '아이폰의 지도 앱에서 서울역을 찾아줘');
      expect(app.reviews, isEmpty);
      await t.tap(find.text('작업 검토하기'));
      expect(app.reviews, [('ios_place', '서울역')]);
      await say(t, '폰에서 쿠팡 열어줘');
      expect(find.textContaining('어느 기기에서 볼까요'), findsOneWidget);
      await say(t, '아이폰에서 쿠팡 열어줘');
      expect(find.textContaining('이 조회를 원하면'), findsOneWidget);
      expect(app.reviews, hasLength(1));
      await t.tap(find.text('작업 검토하기').last);
      expect(app.reviews.last, ('ios_shop', 'coupang'));
      await say(t, '쿠팡에 비밀번호 123456 알려줘');
      await say(t, '내일 출장으로 만나는 홍길동과 네이버 상품 찾아봐');
      await t.tap(find.byKey(const ValueKey('free-chat-toggle')));
      await t.pumpAndSettle();
      await say(t, '아무 말이나 물어봄');
      expect(app.desk.calls, isEmpty);
      expect(app.desk.freeCalls, isEmpty);
    },
  );
  testWidgets('rail conversation fills the missing schedule and never books', (
    t,
  ) async {
    final app = _Chat(_Desk(paired: true, plan: true));
    await app.show(t);
    await say(t, '서울에서 부산 가는 열차');
    expect(find.textContaining('날짜(오늘·내일·모레)'), findsOneWidget);
    await say(t, '내일 오전');
    expect(find.textContaining('KTX 121 · 07:30 출발'), findsOneWidget);
    expect(app.desk.rail.single, containsPair('start', 360));
    expect(app.desk.rail.single, containsPair('end', 719));
    await say(t, '그럼 예매해줘');
    expect(app.reviews, isEmpty);
  });
  testWidgets(
    'phone capabilities and a full rail query use only typed public fields',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      await app.show(t);
      await say(t, '연결한 폰으로 뭘 할 수 있어?');
      expect(app.desk.calls.single, {'topic': 'phone', 'intent': 'explain'});
      await say(t, '내일 오전 서울에서 부산 가는 열차');
      expect(app.desk.calls.last, {
        'topic': 'rail',
        'intent': 'find',
        'journey': app.desk.rail.single,
        'selection': [
          reference("KTX|121|07:30|09:18|${app.desk.rail.single['day']}"),
        ],
      });
      await say(t, '첫 번째는?');
      expect(app.desk.calls.last['journey'], app.desk.rail.single);
      expect(app.desk.calls.last['selection'], app.desk.calls[1]['selection']);
      await say(t, '서울에서 광주 가는 열차');
      expect(app.desk.rail, hasLength(1));
      await say(t, '폰에서 쿠팡 열어줘');
      await say(t, '아이폰');
      expect(find.textContaining('이 조회를 원하면'), findsOneWidget);
      expect(app.reviews, isEmpty);
      expect(app.desk.calls, hasLength(3));
      await say(t, '내일 오전 서울에서 부산 가는 열차 우리 회사 일정');
      await say(t, '첫 번째는?');
      expect(app.desk.calls, hasLength(3));
    },
  );
  testWidgets(
    'the exact referenced public rows in every turn reach the model in user order',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      await app.show(t);
      final a = reference('상품 가'), b = reference('상품 나'), c = reference('상품 다');
      await say(t, '네이버 인기 상품');
      expect(app.desk.calls.single['selection'], [a, b, c]);
      await say(t, '두 번째는?');
      expect(app.desk.calls.last, {
        'topic': 'naver',
        'intent': 'explain',
        'selection': [b],
      });
      await say(t, '다음은?');
      expect(app.desk.calls.last['selection'], [c]);
      await say(t, '세 번째랑 첫 번째 비교해줘');
      expect(app.desk.calls.last, {
        'topic': 'naver',
        'intent': 'compare',
        'selection': [c, a],
      });
      await say(t, '그중 뭐가 나아?');
      expect(app.desk.calls.last['selection'], [c, a]);
      expect(app.fetches, 1);
      await say(t, '마감 가까운 공모전');
      expect(app.desk.calls.last, {
        'topic': 'contests',
        'intent': 'first',
        'selection': [reference(app.contests[1].url)],
      });
      await say(t, '두 번째 회사 내부 담당자에게 전달해줘');
      expect(app.desk.calls, hasLength(6));
    },
  );
  testWidgets(
    'first consent and provider-limit actions differ from a busy or changed source',
    (t) async {
      final app = _Chat(
        _Desk(paired: true, plan: true)..chatWelcomePending = true,
      );
      await app.show(t);
      expect(find.text('내 ChatGPT 플랜을 사용해요'), findsOneWidget);
      await t.tap(find.text('확인'));
      await t.pumpAndSettle();
      expect(app.desk.chatWelcomePending, isFalse);
      expect(find.text('ChatGPT 플랜 사용 중'), findsOneWidget);
      expect(find.text('사용량'), findsOneWidget);
      app.desk.modelProblem = const Problem('공식 목록에서 앞서 본 항목을 확인할 수 없어요.', 409);
      await say(t, '네이버 인기 상품');
      expect(find.textContaining('상품 가 · 전체 일간 구매 2위'), findsOneWidget);
      expect(find.text('ChatGPT 연결 확인'), findsNothing);
      app.desk.modelProblem = const Problem('진행 중인 답변이 있어요.', 429);
      await say(t, '두 번째는?');
      expect(find.text('사용량 확인하기'), findsNothing);
      app.desk.modelProblem = const Problem('ChatGPT 사용 한도에 도달했습니다.', 429);
      await say(t, '두 번째는?');
      expect(find.text('사용량 확인하기'), findsOneWidget);
    },
  );
  testWidgets(
    'plan settings connect only on press, recheck browser consent, usage and confirm logout',
    (t) async {
      final app = _Chat(_Desk(paired: true));
      await app.show(t);
      await choose(t, 'ChatGPT');
      await t.tap(find.text('AI 선택'));
      await t.pumpAndSettle();
      await t.tap(find.text('ChatGPT'));
      await t.pumpAndSettle();
      expect(app.desk.connects, 0);
      expect(find.text('ChatGPT 사용량 열기'), findsOneWidget);
      await t.tap(find.text('ChatGPT로 계속하기'));
      await t.pumpAndSettle();
      expect(app.desk.connects, 1);
      expect(find.textContaining('브라우저에서 로그인을 마친 뒤'), findsOneWidget);
      app.desk.plan = true;
      await t.tap(find.text('연결 상태 다시 확인'));
      await t.pumpAndSettle();
      expect(find.text('연결됨'), findsOneWidget);
      await screenshot(t, 'chat-plan');
      await t.tap(find.text('ChatGPT 연결 해제'));
      await t.pumpAndSettle();
      await t.tap(find.text('취소'));
      await t.pumpAndSettle();
      expect(app.desk.disconnects, 0);
      await t.tap(find.text('ChatGPT 연결 해제'));
      await t.pumpAndSettle();
      await t.tap(find.text('연결 해제'));
      await t.pumpAndSettle();
      expect(app.desk.disconnects, 1);
      await t.pageBack();
      await t.pumpAndSettle();
      expect(find.text('AI 선택'), findsOneWidget);
    },
  );
  testWidgets(
    'source errors allow retry; revoked session discards pending messages',
    (t) async {
      final app = _Chat(_Desk(paired: true, plan: true));
      final pending = Completer<List<AiContest>>();
      var count = 0;
      await app.show(
        t,
        feed: () {
          if (++count == 1) throw const FormatException();
          return pending.future;
        },
      );
      await say(t, 'AI 공모전 알려줘');
      expect(find.text('다시 시도'), findsOneWidget);
      await t.tap(find.text('다시 시도'));
      await t.pump();
      app.desk.unpair();
      await t.pump();
      pending.complete(app.contests);
      await t.pumpAndSettle();
      expect(find.text('안녕하세요, 포비입니다.'), findsOneWidget);
      expect(app.desk.calls, isEmpty);
      expect(t.takeException(), isNull);
    },
  );
  testWidgets('model error preserves source output and returns control', (
    t,
  ) async {
    final app = _Chat(_Desk(paired: true, plan: true)..failAnswer = true);
    await app.show(t);
    await say(t, '네이버 인기 상품');
    expect(find.textContaining('상품 가 · 전체 일간 구매 2위'), findsOneWidget);
    expect(find.text('ChatGPT 연결 확인'), findsOneWidget);
    await say(t, '첫 번째 자세히 알려줘');
    expect(find.textContaining('상품 가\n전체 일간 구매 2위.'), findsOneWidget);
    expect(app.desk.calls, hasLength(2));
    expect(app.desk.calls.last['selection'], [reference('상품 가')]);
  });

  testWidgets('Bug #3/#4/#5: unconfigured Hub free-chat, 429 provider-specific label, and 403 zero_cost_lock CTA', (t) async {
    final desk = _Desk(paired: true, geminiPlan: true)..hubPlan = false;
    final app = _Chat(desk);
    await app.show(t);

    // Zero-cost lock 403 on Gemini offers '무료 AI 허브 열기'
    desk.agentProblem = const Problem('zero_cost_lock 잠금으로 차단됐어요.', 403);
    expect(find.text('일반 대화 켜짐'), findsOneWidget);
    await say(t, '오늘 점심 추천');
    expect(find.text('무료 AI 허브 열기'), findsOneWidget);

    // Switch to Hub when unconfigured (Bug #3: freeChat still active for 0-token guide)
    await choose(t, '무료·로컬 AI 허브');
    expect(find.text('일반 대화 켜짐'), findsOneWidget);

    // 429 on Hub shows 'AI 허브 설정 열기', never 'Gemini 한도 안내'
    desk.agentProblem = const Problem('무료 AI 한도에 도달했어요.', 429);
    await say(t, '한도 테스트');
    expect(find.text('AI 허브 설정 열기'), findsOneWidget);
    expect(find.text('Gemini 한도 안내'), findsNothing);
  });
}
