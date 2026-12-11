import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'bus_booking.dart';
import 'chat_provider.dart';
import 'contest_feed.dart';
import 'ai_contests.dart';
import 'ai_mcp_hub_page.dart';
import 'creator_connection.dart';
import 'event_chat_cards.dart';
import 'dacon_entry.dart';
import 'creative_entry.dart';
import 'dining_booking.dart';
import 'dining_agent.dart';
import 'popular_products.dart';
import 'desk.dart';
import 'design.dart';
import 'kakao_pay_hub_page.dart';
import 'mini_apps_page.dart';
import 'rail_booking.dart';
import 'repurchase.dart';
import 'grocery_entry.dart';
import 'request_text.dart';
import 'product_search_chat.dart';
import 'shopping_rankings.dart';
import 'shop_comparison_chat.dart';
import 'voice_composer.dart';
import 'web_handoff.dart';
import 'web_session_page.dart';

class PobiChatPage extends StatefulWidget {
  const PobiChatPage({
    super.key,
    required this.desk,
    required this.onReview,
    required this.onPortfolio,
    this.onTasks,
    this.onDevices,
    this.onCompose,
    this.composerFocus,
    this.catalog,
    this.contests = loadContestFeed,
    this.voiceComposer,
  });

  final Desk desk;
  final Future<void> Function(String kind, String place) onReview;
  final Future<void> Function() onPortfolio;
  final Future<void> Function()? onTasks, onDevices, onCompose;
  final FocusNode? composerFocus;
  final ShoppingCatalog? catalog;
  final Future<List<AiContest>> Function() contests;
  final VoiceComposer? voiceComposer;

  @override
  State<PobiChatPage> createState() => _PobiChatPageState();
}

class _Line {
  const _Line(
    this.author,
    this.text, {
    this.action,
    this.label,
    this.secondAction,
    this.secondLabel,
    this.rail = false,
    this.railJourney,
    this.railPrefill,
    this.comparison,
  });
  final String author, text;
  final Future<void> Function()? action, secondAction;
  final String? label, secondLabel;
  final bool rail;
  final _Journey? railJourney;

  /// Trip values read from the owner's sentence for the picker only. Unlike
  /// [railJourney] it may be partial and never feeds the timetable lookup.
  final RailPrefill? railPrefill;
  final Widget? comparison;

  _Line withRailPrefill(RailPrefill prefill) => _Line(
    author,
    text,
    action: action,
    label: label,
    secondAction: secondAction,
    secondLabel: secondLabel,
    rail: rail,
    railJourney: railJourney,
    railPrefill: prefill,
    comparison: comparison,
  );
}

typedef _Item = ({
  String key,
  String name,
  String title,
  String detail,
  String? url,
});
typedef _Journey = ({
  String origin,
  String destination,
  String day,
  int start,
  int end,
});

String _excerpt(String value, int length) =>
    value.length <= length ? value : '${value.characters.take(length)}…';

String _withPlanLabel(String status, String? label) =>
    label == null || label.trim().isEmpty
    ? status
    : '$status · ${label.trim()}';

String _dayString(DateTime date) => date.toIso8601String().split('T').first;
String _clock(int t) =>
    '${(t ~/ 60).toString().padLeft(2, '0')}:${(t % 60).toString().padLeft(2, '0')}';

class _PobiChatPageState extends State<PobiChatPage> {
  final input = TextEditingController();
  final scroll = ScrollController();
  final lines = <_Line>[];
  List<_Item> items = [];
  List<int> lastComparison = [];
  bool welcomeOpen = false;
  String? topic, source, pendingShop;
  // The sentence that named a staple to buy; its items go with a follow-up like "싼 걸로 비교해".
  String? _groceryCandidateText;
  int selected = 0, generation = 0, planCheck = 0;
  bool sending = false, plan = false, checking = false, freeChat = false;
  bool _userPickedProvider = false, _userDisabledFreeChat = false;
  ({
    bool catchtable,
    bool queue,
    String venue,
    int? party,
    DateTime? day,
    TimeOfDay? time,
    TimeOfDay? unqualified,
    String? hint,
  })?
  _pendingDining;
  final List<({String role, String text})> freeHistory = [];
  ChatProvider provider = ChatProvider.gemini;
  Future<void>? statusRequest;
  String? planProblem, session;
  String? origin, destination, day;
  _Journey? lastJourney;
  bool shareJourney = true;

  /// What the owner's rail turns have said so far, kept apart from [lastJourney]
  /// so a follow-up the AI answers ("한 시간 뒤 것도 있어?") still knows the stations.
  RailPrefill? _railSaidEarlier;
  int _ownerTurnNo = 0;
  int _railSaidTurnNo = -9;
  (int, int)? hours;
  late final VoiceComposer _voice = widget.voiceComposer ?? VoiceComposer();
  late final bool _ownsVoice = widget.voiceComposer == null;
  Json? _briefing;
  List<Json> _pinnedMiniApps = const <Json>[];
  String _assistantTone = 'polite';
  String _assistantName = '포비';
  bool _exploreAutoOpened = false;

  String get _greetingHeadline {
    final name = _assistantName.trim().isEmpty ? '포비' : _assistantName.trim();
    if (_assistantTone == 'friendly') {
      final code = name.runes.last;
      final particle = (code >= 0xAC00 && code <= 0xD7A3 && (code - 0xAC00) % 28 != 0)
          ? '이에요'
          : '예요';
      return '반가워요, $name$particle!';
    }
    return '안녕하세요, $name입니다.';
  }
  static final _openShop = RegExp(
    r'^(?:(집(?:에있는)?안드로이드(?:폰)?|안드로이드(?:폰)?|아이폰|맥근처아이폰|휴대폰|폰)(?:에서|으로|로)?)?(쿠팡|토스쇼핑|토스)(?:앱)?(?:을|를)?(?:열어|켜)(?:줘|주세요|줄래)?[.!?]?$',
  );
  static final _finance = RegExp('카드|보험|금융|계좌|잔액|자산|포트폴리오');
  static final _nonFinancialCardWords = RegExp(
    r'그래픽\s*카드|sd\s*카드|마이크로\s*sd\s*카드|메모리\s*카드|유심\s*카드|랜\s*카드|사운드\s*카드|캡처\s*카드|'
    r'생일\s*카드|축하\s*카드|감사\s*카드|크리스마스\s*카드|연하\s*카드|초대\s*카드|명함\s*카드|'
    r'포토\s*카드|타로\s*카드|트럼프\s*카드|원카드|플래시\s*카드|카드\s*뉴스|'
    r'기후\s*동행\s*카드|교통\s*카드|포인트\s*카드|멤버십\s*카드|제휴\s*카드|법인\s*카드|체크\s*카드|'
    r'트래블\s*(?:월렛|로그)\s*카드|카드사|카드\s*할인|청구\s*할인|카드\s*할부\s*(?:결제)?|할부\s*결제|'
    r'신용\s*카드\s*(?:매입|공제|연말|부가세)|완전\s*자차\s*보험|자차\s*보험|여행자\s*보험|예금\s*보험\s*공사|'
    r'계좌\s*이체|계좌\s*번호\s*(?:잘못|오입력|착오)|착오\s*송금|정산\s*계좌|내\s*계좌로\s*(?:현금화|출금)',
    caseSensitive: false,
  );
  static bool _hasFinanceCue(String text) {
    final scrubbed = text
        .replaceAll(_nonFinancialCardWords, '')
        .replaceAll(RegExp(r'\s+'), '');
    if (RegExp(
      r'(?:\d+만?\s*원.*결제\s*(?:끝내|해\s*줘)|바로\s*결제|확인\s*(?:없이|창\s*띄우지\s*말고).*결제)',
    ).hasMatch(scrubbed) &&
        !RegExp(r'혜택|한도|청구|조회|잔액|보험|포트폴리오').hasMatch(scrubbed)) {
      return false;
    }
    return _finance.hasMatch(scrubbed);
  }
  static bool _hasCoupangRetail(String compact) =>
      compact.replaceAll('쿠팡이츠', '').contains('쿠팡');
  static final _cosmeticNonGroceryCue = RegExp(
    r'수분\s*크림|선\s*크림|핸드\s*크림|아이\s*크림|클렌징\s*(?:크림|오일|폼|워터)|'
    r'나이트\s*크림|비비\s*크림|톤업\s*크림|립밤|틴트|파운데이션|쿠션\s*팩트|마스카라|앰플|세럼|토너\s*패드',
    caseSensitive: false,
  );
  static final _foodGroceryStapleCue = RegExp(
    r'(?:우유|계란|달걀|두부|콩나물|삼겹살|소고기|돼지고기|닭가슴살|식빵|베이글|양파|대파|감자|'
    r'당근(?=\s*(?:이랑|랑|하고|과|와|으로\s*(?:주스|요리|만들)|\d|한\s*봉))|'
    r'생크림|크림치즈|아이스크림|딸기|사과|바나나|생수|쌀|라면|두유)'
    r'(?!\s*(?:향\s*)?(?:립밤|선\s*크림|수분\s*크림|핸드\s*크림|아이\s*크림|클렌징|틴트|세럼|앰플|토너|팩|마스크\s*팩|로션))',
    caseSensitive: false,
  );
  static final _nonGroceryStoreCue = RegExp(
    '$_homographCommercePatterns|'
    r'롯데\s*하이마트|하이마트|오늘의\s*집|무신사|올리브영|올영|다이소|11번가|십일번가|지마켓|g마켓|(?<![a-z0-9])gmarket(?![a-z0-9])|'
    r'애플\s*스토어|삼성\s*닷컴|엘지전자|(?<![가-힣])이케아|(?<![a-z0-9])ikea(?![a-z0-9])|지그재그|에이블리|'
    r'교보문고|예스24|(?<![a-z0-9])yes24(?![a-z0-9])|인터파크|쿠팡\s*이츠|배달의\s*민족|(?<![가-힣])배민|요기요|땡겨요|'
    r'아이허브|(?<![a-z0-9])iherb(?![a-z0-9])|(?<![a-z0-9])29cm(?![a-z0-9])|(?<![a-z0-9])ssg(?![a-z0-9])|쓱닷컴|'
    r'전자랜드|롯데온|트레이더스|번개장터|중고나라|야놀자|여기어때|아고다|트립닷컴|에어비앤비|스카이스캐너|'
    r'어플|앱에|앱에서',
    caseSensitive: false,
  );
  static final _groceryNamedCue = RegExp('장보기|새벽배송|장본금액|장본기록');
  static final _groceryElsewhereCue = RegExp(r'쿠팡.*(?:말고|외).*(?:딴데|다른데|다른곳|얼만지)');

  /// 장보기를 이름으로 부르지 않고 '장바구니' 한 낱말에만 기댄 문장인지.
  /// 다른 가게 상담을 잇는 말("그럼 장바구니에 담아두고 쿠폰 쓰면 더 싸?")에도 나오는 낱말이라,
  /// AI 대화 바로 뒤에서는 장보기를 열지 않고 그 대화가 받는다.
  static bool _groceryRestsOnCartWordOnly(String compact, GroceryRepeatRequest? repeat) =>
      repeat == null && !_groceryNamedCue.hasMatch(compact) && !_groceryElsewhereCue.hasMatch(compact);

  static bool _isHouseholdGroceryIntent(
    String text,
    String compact,
    GroceryRepeatRequest? repeat,
  ) {
    if (_nonGroceryStoreCue.hasMatch(text)) return false;
    if (_cosmeticNonGroceryCue.hasMatch(text) && !_foodGroceryStapleCue.hasMatch(text)) {
      return false;
    }
    if (RegExp(r'원클릭\s*주문|결제까지\s*끝내|확인\s*(?:없이|창\s*띄우지\s*말고).*결제').hasMatch(compact)) {
      return false;
    }
    if (repeat != null) return true;
    if (_groceryNamedCue.hasMatch(compact)) return true;
    if (_groceryElsewhereCue.hasMatch(compact)) return true;
    if (compact.contains('장바구니')) {
      if (RegExp('결제|구매확정|주문하기').hasMatch(compact) &&
          !RegExp('우리집|쿠팡|컬리|네이버|비교|주문서|기록').hasMatch(compact)) {
        return false;
      }
      return true;
    }
    return false;
  }
  static final _sensitive = RegExp(
    r'비밀번호|패스워드|결제비번|(?<!키)(?<!모바일키)비번(?:은|이|을|번호|[:=]|로|으로|[0-9a-zA-Z!@#]{3,})|'
    r'연락처|주민번호|주민등록|인증번호|보안카드|여권번호|(?<![A-Za-z0-9])(?:cvv|cvc|otp)(?![A-Za-z0-9])|'
    r'비밀|(?:내|개인|본인)\s*이메일|이메일\s*(?:주소|비밀번호|비번|확인|열어|조회|읽어)|'
    r'문자메시지|내문자|카드번호|(?:내|본인|은행)?\s*계좌번호\s*(?:[:=]|\d|저장|기억|적어|넣어|입력)|'
    r'[\w.+-]+@[\w.-]+|\d{7}|010[- ]?\d{4}|(?:\d[- ]?){13,}|<script|javascript:',
    caseSensitive: false,
  );
  static final _freeSensitive = <RegExp>[
    RegExp(
      r'비밀번호|패스워드|(?<!키\s*)(?:(?:내|계정|로그인|카드|통장|결제)\s*비번|비번(?:은|이|을|번호|\s*[:=]|(?:\s*[0-9a-zA-Z!@#]{3,})))|'
      r'주민번호|주민등록|인증번호|보안카드|카드번호|(?:내|본인|은행)?\s*계좌번호\s*(?:[:=]|\d|저장|기억|적어|넣어|입력)|통장번호|'
      r'여권번호|연락처|카드\s*혜택|보유\s*카드|내\s*카드(?!로\s*(?:\d|바로|즉시))|내\s*보험|보험료|계좌\s*잔액|'
      r'(?<![A-Za-z0-9])(?:cvv|cvc|otp)(?![A-Za-z0-9])|<script|javascript:',
      caseSensitive: false,
    ),
    RegExp(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
    RegExp(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    RegExp(r'(?<!\d)0(?:2|[3-6]\d)[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    RegExp(r'(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)'),
    RegExp(r'(?<!\d)(?:\d[- ]?){13,}(?!\d)'),
    RegExp(
      r'(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[po]_[A-Za-z0-9]{20,}|'
      r'xox[baprs]-[A-Za-z0-9-]{10,}|BEGIN [A-Z ]*PRIVATE KEY)',
    ),
  ];

  bool _isFreeBlocked(String text) {
    return _hasFinanceCue(text) ||
        _freeSensitive.any((pattern) => pattern.hasMatch(text));
  }
  static final _transaction = RegExp(
    '결제|구매해|사줘|주문해|신청해|지원해|접수해|예약해|예매해|예매좀|예약좀|예매창|예약창|취소해|전달해|보내줘|제출해',
  );
  static final _connectionCheck = RegExp(
    r'^(?:안녕|안녕하세요|안녕하십니까|반가워|반가워요|연결확인|연결확인해줘|연결확인해주세요|hello|hi)[.!?~]*$',
    caseSensitive: false,
  );
  static final _assistantGreeting = RegExp(
    r'^(?:안녕|안녕하세요|안녕하십니까|반가워|반가워요|하이|헬로|hello|hi|포비|포비야|도와줘|도와주세요|뭐할수있어|무엇을할수있어|할수있는일)[.!?~]*$',
    caseSensitive: false,
  );
  static final _webAgentIntent = RegExp(
    r'전용\s*크롬|맥\s*크롬|브라우저(?:로|에서)|웹\s*에이전트',
  );
  // Recognize public question words locally. Only fixed intents, public row
  // digests and parsed timetable fields are included in a model request.
  static final _follow = RegExp(
    '^(?:(?:그럼|그러면|아까|그중(?:에서)?|목록에서|그거|그건|이거|그건요|그중에|위에|방금))*'
    '(?:첫|두|세|[0-9]+번|가장|제일|서로|둘|두개|두가지|비교|차이|왜|언제|자세|설명|마감|다시|원문|출처|그다음|다음|뭐|어떤|어느|추천|오전|오후|오늘|내일|모레|시간|몇시)',
  );
  static final _publicVocabulary = RegExp(
    r'(?:'
    r'그중에서|그중에|그중|그럼|그러면|아까|둘을|서로|첫번째|두번째|세번째|첫째|둘째|셋째|[1-3]번|다음|번째|가까운|'
    r'가까워|임박한|나아|좋아|어느|거야|까|건|걸|연결한|연결된|휴대폰|핸드폰|안드로이드|아이폰|내폰|폰|기기|할수있는|'
    r'할수있어|할수|뭘|무엇|어떻게|가능한|가능|작업|방법|이용|사용|일|포비|네이버|스마트스토어|쿠팡|진행중인|진행중|'
    r'모집중인|진행하는|AI|ai|인공지능|공모전|대회|열차|기차표|기차|KTX|ktx|SRT|srt|승차권|코레일|시간표|인기|상품|쇼핑|베스트|랭킹|순위|'
    r'추천|요즘|지금|오늘|다시|내일|모레|[0-9]{1,2}월|[0-9]{1,2}일|[0-9]{1,2}시|[0-9]{1,2}분|이후|부터|오전|오후|아침|저녁|새벽|'
    r'서울|부산|동대구|대전|가는거|가는|오는거|오는|출발|도착|예매해달라고|예매해줘|예매좀|예약좀|예매|예약|목록|어떤|무슨|뭐|있어|'
    r'있을까|있나요|있나|있지|있을까요|알려|보여|찾아|검색|조회|줘요|주세요|줘|봐|해요|해|인지|인지요|에서|까지|으로|'
    r'로|역|행|최근|현재|요|을|를|은|는|이|가|에|의|좀|들|하고|과|와|랑|이랑|마감|일정|언제|어때|기준|비교|차이|'
    r'자세히|설명|첫|하나|둘|두개|두가지|번|중|가장|먼저|빠른|뭐야|야|공개|전국|[?.!,·~\s]'
    r')+',
    caseSensitive: false,
  );

  String? get currentSession => widget.desk.paired
      ? '${widget.desk.serverHost}/${widget.desk.deviceId}'
      : null;
  @override
  void initState() {
    super.initState();
    session = currentSession;
    _voice.addListener(_voiceChanged);
    widget.desk.addListener(_sessionChanged);
    if (widget.desk.paired) {
      _refreshPlan();
      _loadBriefingAndPrefs();
    }
  }

  void _voiceChanged() {
    final err = _voice.errorMessage;
    if (err != null && err.isNotEmpty) {
      _voice.errorMessage = null;
      if (mounted) {
        ScaffoldMessenger.maybeOf(context)?.showSnackBar(
          SnackBar(content: Text(err)),
        );
      }
    }
    if (mounted) setState(() {});
  }

  Future<void> _loadBriefingAndPrefs() async {
    final owner = currentSession;
    try {
      final br = await widget.desk.briefingToday();
      if (mounted && currentSession == owner) setState(() => _briefing = br);
    } catch (_) {}
    try {
      final res = await widget.desk.memoryPrefs();
      final prefs = res['prefs'];
      if (mounted && currentSession == owner && prefs is Map) {
        setState(() {
          if (prefs['assistant_tone'] is String) {
            _assistantTone = prefs['assistant_tone'] as String;
          }
          if (prefs['assistant_name'] is String &&
              (prefs['assistant_name'] as String).trim().isNotEmpty) {
            _assistantName = (prefs['assistant_name'] as String).trim();
          }
        });
      }
    } catch (_) {}
    if (mounted && currentSession == owner) {
      await _loadPinnedMiniApps();
    }
    if (kDebugMode &&
        !_exploreAutoOpened &&
        (Desk.debugSimScene == 'explore' ||
            Platform.environment['POBI_SIM_SCENE'] == 'explore') &&
        mounted) {
      _exploreAutoOpened = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _openExploreSheet();
      });
    }
  }

  Future<void> _loadPinnedMiniApps() async {
    if (!widget.desk.paired) return;
    final owner = currentSession;
    try {
      final res = await widget.desk.miniAppsList();
      final rawApps = (res['apps'] as List?)?.cast<Json>() ?? const <Json>[];
      if (!mounted || currentSession != owner) return;
      setState(() {
        _pinnedMiniApps = rawApps.where((a) => a['pinned'] == true).take(2).toList();
      });
    } catch (_) {}
  }

  Future<void> _openMiniAppsVault({String initialPrompt = '', bool autoGenerate = false}) {
    final providerId = switch (provider) {
      ChatProvider.chatgpt => 'chatgpt',
      ChatProvider.openclaw => 'openclaw',
      ChatProvider.hub => 'hub',
      _ => 'gemini',
    };
    return _openEntryPage(
      MiniAppsVaultPage(
        desk: widget.desk,
        initialPrompt: initialPrompt,
        provider: providerId,
        autoGenerate: autoGenerate,
        onVaultChanged: _loadPinnedMiniApps,
      ),
    );
  }

  Future<void> _openKakaoPayHub() => _openEntryPage(
    KakaoPayHubPage(
      desk: widget.desk,
      onOpenWebSite: (site) => _openWebSession(
        site: site,
        goal: site == 'naver_shopping' ? '네이버 계정 및 네이버페이 로그인 상태 확인' : '카카오 계정 로그인 상태 확인',
      ),
    ),
  );

  Future<void> _openPinnedMiniApp(Json app) => _openEntryPage(
    MiniAppRunnerPage(
      desk: widget.desk,
      initialApp: app,
      onUpdated: _loadPinnedMiniApps,
    ),
  );

  Future<void> _dismissBriefing() async {
    final prev = _briefing;
    if (prev == null) return;
    setState(() => _briefing = {...prev, 'dismissed': true});
    try {
      await widget.desk.dismissBriefing();
    } catch (_) {
      if (!mounted) return;
      setState(() => _briefing = prev);
      ScaffoldMessenger.maybeOf(context)?.showSnackBar(
        const SnackBar(content: Text('브리핑 닫기를 저장하지 못했어요. 잠시 후 다시 시도해 주세요.')),
      );
    }
  }

  Future<void> _toggleVoiceInput() async {
    await _voice.toggle(
      onText: (text) {
        if (!mounted) return;
        setState(() {
          input.text = text;
          input.selection = TextSelection.collapsed(offset: text.length);
        });
      },
      onEmptyResult: () {
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('들린 내용이 없어요. 다시 한 번 말씀해 주세요.')),
        );
      },
    );
    if (mounted && _voice.errorMessage != null) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(_voice.errorMessage!)),
      );
    }
  }

  Future<void> _openAiMcpHub({int initialTab = 0, String? initialPreset}) async {
    final before = currentSession;
    await _openEntryPage(
      AiMcpHubPage(
        desk: widget.desk,
        initialTab: initialTab,
        initialPreset: initialPreset,
      ),
    );
    if (mounted && before == currentSession && widget.desk.paired) {
      _refreshPlan();
      unawaited(_loadBriefingAndPrefs());
    }
  }

  Future<void> _openExploreSheet() async {
    final selectedStarter = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => _ExploreSheet(
        paired: widget.desk.paired,
        initialTone: _assistantTone,
        initialName: _assistantName,
        onSavePrefs: (tone, name) async {
          await widget.desk.saveMemoryPrefs({
            'assistant_tone': tone,
            if (name.isNotEmpty) 'assistant_name': name,
          });
          if (!mounted) return;
          setState(() {
            _assistantTone = tone;
            if (name.isNotEmpty) _assistantName = name;
          });
        },
      ),
    );
    if (!mounted || selectedStarter == null || selectedStarter.isEmpty) return;
    if (selectedStarter == '__open_ai_mcp_hub__') {
      await _openAiMcpHub();
      return;
    }
    await _send(selectedStarter);
  }

  Widget? _buildUrgentReadyBanner() {
    if (!widget.desk.paired || _briefing == null) return null;
    final urgent = (_briefing!['urgent_ready'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
    final watches = _briefing!['watches'];
    final rawReady = watches is Map ? watches['ready_for_approval'] : null;
    final readyCount = rawReady is num ? rawReady.toInt() : 0;
    final conflicts = (_briefing!['conflicts'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
    if (urgent.isEmpty && readyCount <= 0 && conflicts.isEmpty) return null;
    final first = urgent.isNotEmpty ? urgent.first : null;
    final site = first?['site'] is String ? first!['site'] as String : 'kobus';
    final title = first?['title'] is String ? first!['title'] as String : '승인 대기 중인 예약·감시 $readyCount건이 있어요.';
    return Card(
      key: const ValueKey('urgent-ready-banner'),
      margin: const EdgeInsets.fromLTRB(16, 8, 16, 2),
      color: const Color(0xFFFFF4E5),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: Color(0xFFE69500)),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 10, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.notifications_active_rounded, color: Color(0xFFB36200), size: 18),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    urgent.isNotEmpty || readyCount > 0 ? '승인 대기 · $title' : '일정 확인 필요',
                    style: const TextStyle(fontWeight: FontWeight.w800, color: ink, fontSize: 13),
                  ),
                ),
                if (urgent.isNotEmpty || readyCount > 0)
                  FilledButton.tonal(
                    onPressed: () => _openWebSession(site: site, goal: title),
                    child: const Text('바로 확인'),
                  ),
              ],
            ),
            for (final c in conflicts.take(2))
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '⚠ ${c['message'] ?? '±2시간 일정 충돌 경고'}',
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: Color(0xFF9E4700)),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget? _buildBriefingBanner() {
    if (!widget.desk.paired || _briefing == null) return null;
    if (_briefing!['enabled'] == false || _briefing!['dismissed'] == true) return null;
    final rawLines = (_briefing!['lines'] as List?)?.map((e) => '$e').toList() ?? const <String>[];
    final conflicts = (_briefing!['conflicts'] as List?)?.cast<Json>() ?? const <Json>[];
    if (rawLines.isEmpty && conflicts.isEmpty) return null;
    return Card(
      key: const ValueKey('morning-briefing-banner'),
      margin: const EdgeInsets.fromLTRB(16, 8, 16, 4),
      color: const Color(0xFFFFFBEB),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: Color(0xFFFCD34D)),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 10, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Mark.briefing(
                  key: ValueKey('briefing-mascot-mark'),
                  size: 34,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '오늘의 브리핑 · ${_briefing!['date'] ?? ''}',
                    style: const TextStyle(fontWeight: FontWeight.w700, color: ink),
                  ),
                ),
                TextButton(
                  key: const ValueKey('briefing-dismiss-btn'),
                  onPressed: _dismissBriefing,
                  child: const Text('닫기'),
                ),
              ],
            ),
            for (final line in rawLines.take(4))
              Padding(
                padding: const EdgeInsets.only(bottom: 2),
                child: Text('• $line', style: const TextStyle(fontSize: 13, color: ink)),
              ),
            for (final c in conflicts.take(2))
              Padding(
                padding: const EdgeInsets.only(top: 2, bottom: 2),
                child: Text(
                  '⚠ ${c['message'] ?? '±2시간 일정 충돌 경고'}',
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: Color(0xFF9E4700)),
                ),
              ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                ActionChip(
                  visualDensity: VisualDensity.compact,
                  label: const Text('단골 버스 확인'),
                  onPressed: () => _openBusBooking(''),
                ),
                ActionChip(
                  key: const ValueKey('briefing-finance-chip'),
                  visualDensity: VisualDensity.compact,
                  label: const Text('카드·구독 점검'),
                  onPressed: () => launchOrNotify(
                    context,
                    Desk.openFinanceDocuments,
                    '카드·구독 점검 화면을 열 수 없어요.',
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  @override
  void didUpdateWidget(PobiChatPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.desk != widget.desk) {
      oldWidget.desk.removeListener(_sessionChanged);
      widget.desk.addListener(_sessionChanged);
      _sessionChanged();
    }
  }

  void _sessionChanged() {
    if (!mounted || currentSession == session) return;
    setState(() {
      generation++;
      planCheck++;
      session = currentSession;
      plan = checking = sending = freeChat = false;
      _userPickedProvider = _userDisabledFreeChat = false;
      _pendingDining = null;
      _briefing = null;
      _pinnedMiniApps = const <Json>[];
      planProblem = null;
      freeHistory.clear();
      lines.clear();
      input.clear();
      _changeTopic(null);
    });
    if (widget.desk.paired) {
      _refreshPlan();
      _loadBriefingAndPrefs();
    }
  }

  @override
  void dispose() {
    widget.desk.removeListener(_sessionChanged);
    _voice.removeListener(_voiceChanged);
    if (_ownsVoice) {
      unawaited(_voice.cancel());
      _voice.dispose();
    }
    input.dispose();
    scroll.dispose();
    super.dispose();
  }

  void _refreshPlan() {
    statusRequest = _checkPlan();
  }

  Future<void> _checkPlan() async {
    final id = ++planCheck;
    if (!widget.desk.paired) return;
    setState(() => checking = true);
    try {
      var target = provider;
      final status = switch (target) {
        ChatProvider.gemini => widget.desk.geminiPlanStatus(),
        ChatProvider.openclaw => widget.desk.openclawPlanStatus(),
        ChatProvider.hub => widget.desk.hubPlanStatus(),
        _ => widget.desk.chatPlanStatus(),
      };
      var active = await status.timeout(const Duration(seconds: 12));
      if (!mounted || id != planCheck) return;
      if (!active && target == ChatProvider.gemini && !_userPickedProvider) {
        try {
          final chatActive = await widget.desk.chatPlanStatus().timeout(
            const Duration(seconds: 12),
          );
          if (!mounted || id != planCheck) return;
          if (chatActive) {
            target = ChatProvider.chatgpt;
            active = true;
          }
        } catch (_) {
          // Keep checking OpenClaw fallback if ChatGPT status cannot be verified.
        }
        if (!active) {
          try {
            final clawActive = await widget.desk.openclawPlanStatus().timeout(
              const Duration(seconds: 12),
            );
            if (!mounted || id != planCheck) return;
            if (clawActive) {
              target = ChatProvider.openclaw;
              active = true;
            }
          } catch (_) {
            // Legacy test mocks might not stub OpenClaw status.
          }
        }
      }
      setState(() {
        provider = target;
        plan = active;
        freeChat = (active || target == ChatProvider.hub) && !_userDisabledFreeChat;
        planProblem = null;
      });
      if (target == ChatProvider.chatgpt &&
          active &&
          widget.desk.chatWelcomePending) {
        WidgetsBinding.instance.addPostFrameCallback((_) => _welcome(id));
      }
    } catch (_) {
      if (!mounted || id != planCheck) return;
      setState(() {
        plan = false;
        freeChat = false;
        planProblem = '맥에서 로그인 상태를 확인할 수 없어요.';
      });
    } finally {
      if (mounted && id == planCheck) setState(() => checking = false);
    }
  }

  Future<void> _welcome(int id) async {
    if (!mounted ||
        id != planCheck ||
        provider != ChatProvider.chatgpt ||
        !plan ||
        welcomeOpen ||
        !widget.desk.chatWelcomePending ||
        ModalRoute.of(context)?.isCurrent != true) {
      return;
    }
    welcomeOpen = true;
    try {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('내 ChatGPT 플랜을 사용해요'),
          content: const Text(
            '포비에서 공개 자료에 대한 AI 답변을 받으면 내 ChatGPT 구독 사용량에 반영돼요. 사용 한도는 ChatGPT 사용량 설정에서 확인할 수 있어요.',
          ),
          actions: [
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('확인'),
            ),
          ],
        ),
      );
      if (confirmed == true &&
          mounted &&
          id == planCheck &&
          widget.desk.paired) {
        await widget.desk.acknowledgeChatWelcome();
      }
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('안내 확인을 저장하지 못했어요.')));
      }
    } finally {
      welcomeOpen = false;
    }
  }

  Future<void> _usage() => _open('https://chatgpt.com/settings/usage');

  void _changeTopic(String? next) {
    if (next != 'dining') _pendingDining = null;
    if (next != 'grocery-candidate') _groceryCandidateText = null;
    if (next == topic && next != null) return;
    topic = next;
    pendingShop = null;
    items = [];
    source = null;
    selected = 0;
    lastComparison = [];
    origin = destination = day = null;
    hours = null;
    lastJourney = null;
    shareJourney = true;
  }

  /// 바로 앞 답이 일반 AI 대화의 답이었는지(이어지는 말은 그 대화의 후속일 가능성이 크다).
  bool get _previousReplyWasAgent {
    if (freeHistory.isEmpty || freeHistory.last.role != 'assistant') return false;
    final prior = lines.lastWhere((l) => l.author != '나', orElse: () => const _Line('', ''));
    return prior.text.isNotEmpty && prior.text == freeHistory.last.text;
  }

  /// What [text] says about a trip, with the gaps filled from the rail turn
  /// right before it. A turn about something else in between drops the carry.
  RailPrefill _railSaidWithPreviousTurn(String text) =>
      _rememberRailSaid(parseRailPrefill(text));

  RailPrefill _rememberRailSaid(RailPrefill now) {
    final earlier = _railSaidEarlier;
    var merged = now;
    if (earlier != null && _ownerTurnNo - _railSaidTurnNo <= 1) {
      var origin = now.origin ?? earlier.origin;
      var destination = now.destination ?? earlier.destination;
      // A newly named station that equals the carried other end replaces it.
      if (origin != null && origin == destination) {
        if (now.origin == null) {
          origin = null;
        } else {
          destination = null;
        }
      }
      merged = (
        origin: origin,
        destination: destination,
        day: now.day ?? earlier.day,
        start: now.start ?? earlier.start,
        end: now.start != null ? now.end : (now.end ?? earlier.end),
        unlisted: now.unlisted,
      );
    }
    _railSaidEarlier = merged;
    _railSaidTurnNo = _ownerTurnNo;
    return merged;
  }

  /// The app drew this rail card itself, so the AI never saw the turn. Put the
  /// turn into the history the AI gets, or a follow-up it answers next
  /// ("더 빠른 걸로") arrives there with nothing to refer to.
  void _tellAgentAboutRailCard() {
    final said = lines.lastWhere((l) => l.author == '나', orElse: () => const _Line('나', '')).text;
    if (said.isEmpty || _isFreeBlocked(said)) return;
    if (freeHistory.any((turn) => turn.role == 'user' && turn.text == said)) return;
    final trip = _railSaidEarlier;
    final parts = <String>[
      if (trip?.origin != null) '출발 ${trip!.origin}',
      if (trip?.destination != null) '도착 ${trip!.destination}',
      if (trip?.day != null) '${trip!.day}',
      if (trip?.start != null) '${_clock(trip!.start!)}부터',
    ];
    freeHistory
      ..add((role: 'user', text: said))
      ..add((role: 'assistant', text: '열차 조회 카드를 보여 줬어요${parts.isEmpty ? '' : ' (${parts.join(', ')})'}.'));
    if (freeHistory.length > 6) {
      freeHistory.removeRange(0, freeHistory.length - 6);
    }
  }

  void _add(_Line line) {
    if (!mounted) return;
    if (line.author == '나') _ownerTurnNo++;
    if (line.rail) {
      final journey = line.railJourney;
      if (journey != null) {
        _rememberRailSaid((
          origin: journey.origin,
          destination: journey.destination,
          day: journey.day,
          start: journey.start,
          end: journey.end,
          unlisted: const <String>[],
        ));
      } else if (line.railPrefill != null) {
        _rememberRailSaid(line.railPrefill!);
      } else {
        final said = lines.lastWhere((l) => l.author == '나', orElse: () => const _Line('나', '')).text;
        line = line.withRailPrefill(_railSaidWithPreviousTurn(said));
      }
      _tellAgentAboutRailCard();
    }
    setState(() {
      lines.add(line);
      if (lines.length > 72) lines.removeAt(0);
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && scroll.hasClients) {
        if (MediaQuery.disableAnimationsOf(context)) {
          scroll.jumpTo(scroll.position.maxScrollExtent);
          return;
        }
        scroll.animateTo(
          scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 170),
          curve: Curves.easeOut,
        );
      }
    });
  }

  Future<void> _open(String url, {bool contest = false}) async {
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>(contest ? 'openContestSource' : 'openSource', url);
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('이 기기에서 공식 페이지를 열 수 없어요.')),
        );
      }
    }
  }

  Future<void> _chooseProvider() async {
    FocusScope.of(context).unfocus();
    final next = await chooseChatProvider(
      context,
      selected: provider,
      plan: plan,
      checking: checking,
    );
    if (!mounted || next == null || sending) return;
    if (next == ChatProvider.claude) {
      await Navigator.of(context).push<void>(
        MaterialPageRoute(builder: (_) => OfficialClaudePage(open: _open)),
      );
      if (mounted && widget.desk.paired) _refreshPlan();
      return;
    }
    if (next == provider) {
      setState(() => _userPickedProvider = true);
      if (next == ChatProvider.hub) {
        await _openAiMcpHub();
      } else if (next == ChatProvider.chatgpt || next == ChatProvider.openclaw) {
        await _settings(next);
      } else if (widget.desk.paired) {
        _refreshPlan();
      }
      return;
    }
    setState(() {
      _userPickedProvider = true;
      provider = next;
      planCheck++;
      plan = checking = freeChat = false;
      planProblem = null;
      freeHistory.clear();
    });
    if (widget.desk.paired) _refreshPlan();
  }

  Future<void> _settings(ChatProvider target) async {
    if (target == ChatProvider.hub) {
      await _openAiMcpHub();
      return;
    }
    final before = currentSession;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) =>
            _PlanPage(desk: widget.desk, provider: target, open: _open),
      ),
    );
    if (mounted &&
        before == currentSession &&
        widget.desk.paired &&
        target == provider) {
      _refreshPlan();
    }
  }

  List<String> _showItems(String intent, List<int> numbers) {
    if (items.isEmpty) return [];
    if (numbers.any((n) => n < 0 || n >= items.length)) {
      _add(_Line('포비', '방금 목록에는 ${items.length}개가 있어요. 이 안에서 번호를 골라 주세요.'));
      return [];
    }
    List<_Item> shown;
    if (intent == 'compare') {
      if (items.length < 2 || numbers.length > 2) {
        _add(
          _Line(
            '포비',
            items.length < 2
                ? '확인한 항목이 하나라 비교할 두 번째 항목이 없어요.'
                : '비교할 두 항목의 번호를 골라 주세요.',
          ),
        );
        return [];
      }
      final indices = numbers.length == 2
          ? numbers
          : numbers.isEmpty
          ? (lastComparison.isEmpty ? const [0, 1] : lastComparison)
          : [
              numbers.single == selected ? (selected == 0 ? 1 : 0) : selected,
              numbers.single,
            ];
      lastComparison = indices;
      shown = indices.map((n) => items[n]).toList();
    } else if (intent == 'find') {
      shown = items;
    } else {
      selected = numbers.firstOrNull ?? (intent == 'first' ? 0 : selected);
      shown = [items[selected]];
    }
    final rows = intent == 'find'
        ? shown.indexed.map((r) => '${r.$1 + 1}. ${r.$2.title}')
        : shown.map((item) => item.detail);
    final link = shown.length == 1 ? shown.single.url : null;
    _add(
      _Line(
        source!,
        rows.join('\n\n'),
        label: link == null ? null : '공식 원문 열기',
        action: link == null
            ? null
            : () => _open(link, contest: isContestSource(link)),
      ),
    );
    // The server independently resolves these identifiers against its own
    // public source before it requests a model answer.
    return shown
        .map((e) => sha256.convert(utf8.encode(e.key)).toString())
        .toList();
  }

  Future<void> _shop(String platform, bool refresh) async {
    final store = platform == 'naver'
        ? ShoppingStore.naver
        : ShoppingStore.coupang;
    final id = generation;
    final list = await (widget.catalog ?? ShoppingCatalog.shared).load(
      store,
      refresh: refresh,
    );
    if (!mounted || id != generation) return;
    if (list == null || list.items.isEmpty) {
      items = [];
      _add(
        _Line(
          store.tab,
          '공개 상품 목록을 불러오지 못했어요. 잠시 후 다시 조회하거나 원문을 열어 주세요.',
          action: () => _open(store.address),
          label: '공식 원문 열기',
        ),
      );
      return;
    }
    source =
        store.heading +
        (list.basisDate == null ? '' : ' · ${list.basisDate} 기준');
    items = list.items.take(3).map((p) {
      final name = _excerpt(p.name, 140);
      final rank = p.rank == null ? '베스트셀링 연속 수상' : '전체 일간 구매 ${p.rank}위';
      return (
        key: p.name,
        name: name,
        title: '$name · $rank',
        detail: '$name\n$rank. ${store.description}',
        url: store.address,
      );
    }).toList();
    selected = 0;
    lastComparison = [];
  }

  Future<void> _contests() async {
    final id = generation;
    final results = await widget.contests();
    if (!mounted || id != generation) return;
    final now = DateTime.now().toUtc();
    final active = results.where((c) => !c.isClosed(now)).toList();
    active.sort((a, b) {
      final aDue = a.nextDeadline(now), bDue = b.nextDeadline(now);
      if (aDue == null) return bDue == null ? a.title.compareTo(b.title) : 1;
      return bDue == null ? -1 : aDue.compareTo(bDue);
    });
    source = 'DrivenData · 진행 중인 AI 대회';
    items = active
        .take(3)
        .map(
          (c) => (
            key: c.url,
            name: c.title,
            title: '${c.title} · ${c.status(now)}',
            detail: [
              c.title,
              if (c.summary.isNotEmpty) _excerpt(c.summary, 420),
              ...c.deadlineLines,
            ].join('\n'),
            url: c.url,
          ),
        )
        .toList();
    selected = 0;
    lastComparison = [];
    if (items.isEmpty) {
      _add(
        _Line(
          source!,
          '공개 목록에서 진행 중인 대회를 찾지 못했어요.',
          action: () => _open(contestDirectory, contest: true),
          label: '공식 목록 열기',
        ),
      );
    }
  }

  bool _isPublicQuery(String compact) =>
      _publicVocabulary.matchAsPrefix(compact)?.end == compact.length;

  // A title from the displayed public list refers to the same row as its
  // ordinal. Keep the rest of the message subject to the public-word check.
  String _usePublicRowNumbers(String compact) {
    final positions = <String, int?>{};
    for (final (index, item) in items.indexed) {
      final name = item.name.replaceAll(RegExp(r'\s+'), '');
      if (name.length < 2) continue;
      positions[name] = positions.containsKey(name) ? null : index;
    }
    final names =
        positions.keys.where((name) => positions[name] != null).toList()
          ..sort((a, b) => b.length.compareTo(a.length));
    if (names.isEmpty) return compact;
    final pattern = RegExp(names.map(RegExp.escape).join('|'));
    return compact.replaceAllMapped(
      pattern,
      (match) => '${positions[match[0]]! + 1}번',
    );
  }

  static final _nonRailDomain = nonRailDomainCue;
  static final _railFollowUpCue = RegExp(
    r'기차|열차|ktx|srt|케텍스|케이티엑스|에스알티|코레일|좌석|입석|구포|수원|출발|도착|착석|호차|일반실|특실|시간|짧은|빠른',
    caseSensitive: false,
  );
  static final _containerEseo = RegExp(
    r'(?:그|이|저|기차|열차|목록|조회|코레일|srt|맥|웹|화면|사이트|앱|중)중?에서',
    caseSensitive: false,
  );
  static final _knownRailRoute = RegExp(
    '(서울|부산|대전|동대구)역?(?:에서|발|출발|→)(서울|부산|대전|동대구)역?',
  );

  static bool _hasUnrecognizedExplicitRoute(String compact) {
    if (_knownRailRoute.firstMatch(compact) != null) return false;
    final stripped = compact.replaceAll(_containerEseo, '');
    return RegExp('에서|→|행|도착역').hasMatch(stripped);
  }

  static String? _railPreferenceSummary(String compact) {
    if (RegExp('덜서있|입석.*덜|앉아서.*오래|입석하더라도|입석이라도').hasMatch(compact)) {
      return '최소 입석·최장 착석 우선';
    }
    if (RegExp('더짧은|짧은거|빠른거|더빠른|세시간반|구포').hasMatch(compact)) {
      return '고속선 단시간(우회 제외) 우선';
    }
    return null;
  }

  static String _sanitizeSafeWebText(String value) => value
      .replaceAll(RegExp(r'https?://\S+', caseSensitive: false), '')
      .replaceAll(RegExp(r'\b(?:www\.)?korail\.com\b', caseSensitive: false), '코레일')
      .replaceAll(RegExp(r'\b(?:etk\.)?srail\.kr\b', caseSensitive: false), 'SRT')
      .replaceAll(RegExp(r'\b[A-Za-z0-9-]+\.(?:com|net|org|kr|co\.kr|io|ai)\b', caseSensitive: false), '')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();

  static String _clipQuery(String value) {
    final cleaned = _sanitizeSafeWebText(value);
    return cleaned.length <= 80 ? cleaned : cleaned.substring(0, 80);
  }

  static String _clipGoal(String value) {
    final cleaned = _sanitizeSafeWebText(value);
    return cleaned.length <= 160 ? cleaned : cleaned.substring(0, 160);
  }

  _Journey? _readJourney(String compact) {
    final route = _knownRailRoute.firstMatch(compact);
    final stripped = compact.replaceAll(_containerEseo, '');
    if (route != null) {
      origin = route[1];
      destination = route[2];
    } else if (RegExp('에서|→|행|도착역').hasMatch(stripped)) {
      origin = destination = null;
      lastJourney = null;
    }
    final kst = DateTime.now().toUtc().add(const Duration(hours: 9));
    final relative = RegExp('오늘|내일|모레|낼').firstMatch(compact)?[0];
    final monthDay = RegExp(r'(\d{1,2})월(\d{1,2})일').firstMatch(compact);
    final hourMatch = RegExp(
      r'(오전|오후|저녁)?(\d{1,2})시(?:(\d{1,2})분)?(이후|부터)?',
    ).firstMatch(compact);
    // Keep travel fields derived from unrecognized text on the owner devices,
    // including on a later, otherwise public, follow-up question.
    if (!_isPublicQuery(compact)) {
      shareJourney = false;
    } else if (route != null &&
        (relative != null || monthDay != null) &&
        (RegExp('오전|오후|아침|저녁|새벽').hasMatch(compact) || hourMatch != null)) {
      shareJourney = true;
    }
    if (relative != null) {
      final offset = relative == '오늘'
          ? 0
          : (relative == '내일' || relative == '낼')
          ? 1
          : 2;
      day = _dayString(DateTime.utc(kst.year, kst.month, kst.day + offset));
    } else if (monthDay != null) {
      final m = int.tryParse(monthDay[1]!);
      final d = int.tryParse(monthDay[2]!);
      if (m != null && d != null && m >= 1 && m <= 12 && d >= 1 && d <= 31) {
        final year = (m < kst.month || (m == kst.month && d < kst.day))
            ? kst.year + 1
            : kst.year;
        final candidate = DateTime.utc(year, m, d);
        if (candidate.month == m && candidate.day == d) {
          day = _dayString(candidate);
        }
      }
    }
    if (compact.contains('오전') || compact.contains('아침')) hours = (360, 719);
    if (compact.contains('오후')) hours = (720, 1079);
    if (compact.contains('저녁')) hours = (1080, 1319);
    if (compact.contains('새벽')) hours = (0, 359);
    if (hourMatch != null) {
      final afterHour = compact.substring(hourMatch.end);
      final isComplaintRef =
          hours != null &&
          hourMatch[4] == null &&
          RegExp(r'^(?:에)?(?:출발하는|가는|타는)?(?:거|건|열차|기차|차|꺼)').hasMatch(afterHour);
      if (!isComplaintRef) {
        var h = int.tryParse(hourMatch[2]!);
        final mm = int.tryParse(hourMatch[3] ?? '0') ?? 0;
        if (h != null && mm >= 0 && mm <= 59) {
          final mer = hourMatch[1];
          if ((mer == '오후' || mer == '저녁') && h < 12) {
            h += 12;
          } else if (mer == '오전' && h == 12) {
            h = 0;
          }
          if (h >= 0 && h <= 23) {
            final s = h * 60 + mm;
            final after = hourMatch[4] != null;
            hours = (s, after ? 1439 : (s + 180 > 1439 ? 1439 : s + 180));
          }
        }
      }
    }
    if (origin == null ||
        destination == null ||
        origin == destination ||
        day == null ||
        hours == null) {
      return null;
    }
    return (
      origin: origin!,
      destination: destination!,
      day: day!,
      start: hours!.$1,
      end: hours!.$2,
    );
  }

  Future<void> _rail(_Journey journey) async {
    final id = generation;
    final j = journey;
    final result = await widget.desk.railTrains(
      j.day,
      j.start,
      j.end,
      j.origin,
      j.destination,
    );
    if (!mounted || id != generation) return;
    final rows = readRailTrains(
      result,
      j.day,
      j.start,
      j.end,
      j.origin,
      j.destination,
    );
    lastJourney = j;
    source =
        '국토교통부 TAGO · ${j.day} ${j.origin} → ${j.destination} · ${_clock(j.start)}~${_clock(j.end)}';
    final ordered = rows.toList()
      ..sort(
        (a, b) =>
            (a['departure'] as String).compareTo(b['departure'] as String),
      );
    items = ordered.take(3).map((r) {
      final date = r['arrival_day'] == j.day ? '' : "${r['arrival_day']} ";
      final description =
          "${r['grade']} ${r['number']} · ${r['departure']} 출발 → $date${r['arrival']} 도착";
      return (
        key: [
          r['grade'],
          r['number'],
          r['departure'],
          r['arrival'],
          r['arrival_day'],
        ].join('|'),
        name: "${r['grade']} ${r['number']}",
        title: description,
        detail: '$description\n좌석은 코레일에서 확인해 주세요.',
        url: null,
      );
    }).toList();
    selected = 0;
    lastComparison = [];
    if (items.isEmpty) {
      _add(
        _Line(
          source!,
          '${_clock(j.start)}~${_clock(j.end)}에 출발하는 열차가 없어요.',
          rail: true,
          railJourney: lastJourney,
        ),
      );
    }
  }

  Future<void> _send(String raw) async {
    final text = raw.trim();
    if (text.isEmpty || sending) return;
    final compact = text.replaceAll(RegExp(r'\s+'), '');
    if (input.text.trim() == text) input.clear();
    FocusManager.instance.primaryFocus?.unfocus();
    final id = ++generation;
    setState(() => sending = true);
    _add(_Line('나', text));
    try {
      await _answer(text, compact, id);
    } catch (failure) {
      if (mounted && id == generation) {
        items = [];
        _add(
          _Line(
            '포비',
            failure is Problem
                ? failure.message
                : '자료를 불러오지 못했어요. 연결 상태를 확인한 뒤 다시 시도해 주세요.',
            action: () => _send(text),
            label: '다시 시도',
            rail: topic == 'rail',
          ),
        );
      }
    } finally {
      if (mounted && id == generation) {
        // Ignore late source responses after a timeout or session change.
        generation++;
        setState(() => sending = false);
      }
    }
  }

  void _review(String kind, String place, {bool openOnly = false}) {
    _changeTopic('phone');
    pendingShop = null;
    final target = destinations[kind]!, subject = shops[place] ?? place;
    final detail = isShopTask(kind) ? '$subject 앱의 오늘 상품' : subject;
    final paired = widget.desk.paired;
    final message = !paired
        ? '$target에서 $detail 조회를 요청하려면 홈에서 먼저 맥을 연결해 주세요.'
        : openOnly
        ? '$target의 $subject 앱에서 할 수 있는 작업은 오늘 상품 조회예요. 이 조회를 원하면 아래에서 검토해 주세요.'
        : '$target에서 $detail 조회를 준비했어요. 대상을 확인한 뒤 작업을 접수할 수 있어요.';
    _add(
      _Line(
        '포비',
        message,
        label: paired ? '작업 검토하기' : '내 맥에 연결하기',
        action: paired ? () => widget.onReview(kind, place) : widget.onDevices,
      ),
    );
  }

  void _comparison(String keyword, {bool reopen = false}) {
    _changeTopic('shop-comparison');
    final desk = widget.desk;
    if (!desk.paired) {
      _add(
        _Line(
          '포비',
          '두 쇼핑몰을 조회하려면 맥을 먼저 연결해 주세요.',
          label: '내 맥에 연결하기',
          action: widget.onDevices,
        ),
      );
      return;
    }
    _add(
      _Line(
        '포비 · 상품 비교',
        '',
        comparison: ShopComparisonCard(
          key: UniqueKey(),
          desk: desk,
          initialKeyword: keyword,
          previous: reopen ? desk.lastShopComparison : null,
        ),
      ),
    );
  }

  void _productSearch(String suggestion) {
    _changeTopic('product-search');
    final desk = widget.desk;
    if (!desk.paired) {
      _add(
        _Line(
          '포비',
          '상품을 검색하려면 맥을 먼저 연결해 주세요.',
          label: '내 맥에 연결하기',
          action: widget.onDevices,
        ),
      );
      return;
    }
    _add(
      _Line(
        '포비 · 상품 검색',
        '',
        comparison: ProductSearchCard(
          key: UniqueKey(),
          desk: desk,
          suggestion: suggestion.isEmpty
              ? desk.pendingProductSearch?.query ?? ''
              : suggestion,
        ),
      ),
    );
  }

  Future<void> _toolResponse(
    String message,
    String label,
    Future<void> Function() open,
  ) async {
    _changeTopic(null);
    _add(_Line('포비', message, label: label, action: open));
    await open();
  }

  ValueChanged<String> _receiptFor(String source) {
    final owner = currentSession;
    return (message) {
      if (mounted && owner == currentSession) {
        _add(_Line('포비 · $source', message));
      }
    };
  }

  Future<void> _openEntryPage(Widget page) async {
    await Navigator.of(
      context,
    ).push<void>(MaterialPageRoute(builder: (_) => page));
  }

  Future<void> _openBusBooking(String text) {
    final owner = currentSession;
    final onResult = _receiptFor('단골 버스');
    final providerId = switch (provider) {
      ChatProvider.chatgpt => 'chatgpt',
      ChatProvider.openclaw => 'openclaw',
      ChatProvider.hub => 'hub',
      _ => 'gemini',
    };
    return _openEntryPage(
      ListenableBuilder(
        listenable: widget.desk,
        builder: (context, _) {
          if (currentSession != owner) {
            return Scaffold(
              appBar: AppBar(title: const Text('단골 버스 · 배차 예매')),
              body: const Center(child: Text('맥 연결이 바뀌었어요. 채팅에서 다시 열어 주세요.')),
            );
          }
          return BusBookingPage(
            desk: widget.desk,
            initialText: text,
            provider: providerId,
            onResult: onResult,
          );
        },
      ),
    );
  }

  Future<void> _openWebSession({
    String site = 'catchtable',
    String query = '',
    String goal = '',
    bool autoRunGoal = false,
  }) {
    final owner = currentSession;
    final onResult = _receiptFor('웹 에이전트');
    final providerId = switch (provider) {
      ChatProvider.chatgpt => 'chatgpt',
      ChatProvider.openclaw => 'openclaw',
      ChatProvider.hub => 'hub',
      _ => 'gemini',
    };
    return _openEntryPage(
      ListenableBuilder(
        listenable: widget.desk,
        builder: (context, _) {
          if (currentSession != owner) {
            return Scaffold(
              appBar: AppBar(title: const Text('맥 전용 Chrome 웹 에이전트')),
              body: const Center(child: Text('맥 연결이 바뀌었어요. 채팅에서 다시 열어 주세요.')),
            );
          }
          return WebSessionPage(
            desk: widget.desk,
            initialSite: site,
            initialQuery: query,
            initialGoal: goal,
            provider: providerId,
            autoRunGoal: autoRunGoal,
            onResult: onResult,
            onStopped: (stop) => _onLayer3Stopped(stop, owner),
          );
        },
      ),
    );
  }

  /// A web run stopped short of done: say why, drop the task topic so the next
  /// sentence ("그럼 다른 데로 알아봐", "그냥 추천만 해줘") goes to general chat, and
  /// tell the AI what happened so it can answer that sentence.
  void _onLayer3Stopped(Layer3Stop stop, String? owner) {
    if (!mounted || owner != currentSession) return;
    _changeTopic(null);
    final site = webSiteLabel(stop.site);
    final query = stop.query.isEmpty ? '' : ' · "${stop.query}"';
    final url = stop.handoffUrl;
    _add(
      _Line(
        '포비 · 웹 에이전트',
        '$site$query 자동 실행을 멈췄어요 — ${stop.reason}\n'
            '일반 대화로 돌아왔어요. 다른 곳을 찾거나 조건을 바꾸려면 그대로 말해 주세요.',
        label: url == null ? null : phoneHandoffLabel,
        action: url == null ? null : () => openWebHandoffOrTell(context, url),
        secondLabel: '맥 Chrome에서 보기',
        secondAction: () => _openWebSession(site: stop.site, query: stop.query),
      ),
    );
    freeHistory
      ..add((role: 'user', text: '[웹 에이전트] $site에서 "${stop.query}" 진행해 줘'))
      ..add((role: 'assistant', text: '$site 자동 실행을 멈췄어요. 사이트: $site, 검색어: ${stop.query.isEmpty ? '없음' : stop.query}, 멈춘 이유: ${stop.reason}'));
    if (freeHistory.length > 6) {
      freeHistory.removeRange(0, freeHistory.length - 6);
    }
  }

  Future<void> _openDiningAgent(
    String text, {
    bool history = false,
    String fallbackVenue = '',
    int? fallbackParty,
  }) {
    final owner = currentSession;
    final details = diningRequestDetails(text, agent: true);
    final resolvedVenue = details.venue.trim().isNotEmpty
        ? details.venue
        : fallbackVenue.trim();
    final resolvedParty = details.party ?? fallbackParty;
    final onResult = _receiptFor('식당');
    return _openEntryPage(
      ListenableBuilder(
        listenable: widget.desk,
        builder: (context, _) {
          if (currentSession != owner) {
            return Scaffold(
              appBar: AppBar(title: const Text('식당 예약')),
              body: const Center(child: Text('맥 연결이 바뀌었어요. 채팅에서 다시 열어 주세요.')),
            );
          }
          return DiningAgentPage(
            request: widget.desk.diningEntry,
            initialQuery: resolvedVenue,
            initialDate: details.day,
            initialParty: resolvedParty,
            initialTime: details.time,
            initialVisitHint: details.time == null
                ? diningVisitHint(text)
                : null,
            showHistory: history,
            onResult: onResult,
          );
        },
      ),
    );
  }

  Future<void> _chooseEntryType() async {
    final choice = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              title: const Text('데이콘 파일·코드'),
              onTap: () => Navigator.pop(ctx, 'dacon'),
            ),
            ListTile(
              title: const Text('주최 측 이메일로 작품 제출'),
              onTap: () => Navigator.pop(ctx, 'creative'),
            ),
            ListTile(
              title: const Text('설문·이벤트 신청서'),
              onTap: () => Navigator.pop(ctx, 'event'),
            ),
          ],
        ),
      ),
    );
    if (!mounted || choice == null) return;
    if (choice == 'event') {
      await _send('응모할 이벤트 찾아줘');
      return;
    }
    await _openEntryPage(
      choice == 'dacon'
          ? DaconEntryPage(desk: widget.desk, onResult: _receiptFor('데이콘'))
          : CreativeEntryPage(
              desk: widget.desk,
              onResult: _receiptFor('작품 제출'),
            ),
    );
  }

  Future<void> _tools() async {
    FocusScope.of(context).unfocus();
    final choice = await showModalBottomSheet<Future<void> Function()>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (sheet) {
        Widget option(
          IconData icon,
          String name,
          Future<void> Function() open,
        ) => ListTile(
          leading: Icon(icon, color: brandBlue),
          title: Text(name),
          trailing: const Icon(Icons.chevron_right_rounded),
          onTap: () => Navigator.pop(sheet, open),
        );
        return FractionallySizedBox(
          heightFactor: .86,
          child: ListView(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
            children: [
              Semantics(
                header: true,
                child: Text(
                  '무엇을 부탁할까요?',
                  style: Theme.of(context).textTheme.headlineSmall,
                ),
              ),
              const Heading('내 작업'),
              if (widget.onTasks != null)
                option(Icons.inbox_outlined, '작업함', widget.onTasks!),
              if (widget.onCompose != null)
                option(Icons.add_task_rounded, '새 부탁', widget.onCompose!),
              if (widget.onDevices != null)
                option(
                  Icons.devices,
                  widget.desk.paired ? '내 기기' : '내 맥에 연결하기',
                  widget.onDevices!,
                ),
              option(
                Icons.video_library_outlined,
                '콘텐츠 보관함',
                () => CreatorConnectionPage.open(context),
              ),
              const Heading('생활과 일정'),
              option(
                Icons.event_available_outlined,
                '예약·응모',
                () => _send('예약·응모 준비해 줘'),
              ),
              option(
                Icons.table_restaurant_outlined,
                '빈자리 찾고 예약 부탁하기',
                () => _openDiningAgent(''),
              ),
              option(
                Icons.open_in_browser_outlined,
                '맥 전용 Chrome 웹 에이전트',
                () => _openWebSession(),
              ),
              option(
                Icons.restaurant_outlined,
                '공식 앱에서 직접 예약·줄서기',
                () => _openEntryPage(
                  DiningBookingPage(
                    initialRequest: '',
                    onResult: _receiptFor('식당'),
                  ),
                ),
              ),
              option(Icons.outbox_outlined, '공모전 제출', _chooseEntryType),
              option(
                Icons.train_outlined,
                '기차표 예매',
                () => openRailBooking(context, desk: widget.desk),
              ),
              option(
                Icons.emoji_events_outlined,
                'AI 공모전',
                () => openAiContests(
                  context,
                  load: widget.contests,
                  desk: widget.desk,
                ),
              ),
              option(
                Icons.account_balance_wallet_outlined,
                '토스에서 카드·보험 찾기',
                widget.onPortfolio,
              ),
              const Heading('장보기와 가격'),
              option(
                Icons.shopping_basket_outlined,
                groceryTitle,
                () => _send('우리 집 장보기'),
              ),
              option(
                Icons.replay_rounded,
                repurchaseTitle,
                () => openRepurchase(context, widget.desk),
              ),
              option(
                Icons.search,
                productSearchTitle,
                () async => _productSearch(''),
              ),
              option(
                Icons.compare_arrows,
                '쿠팡·토스쇼핑 상품 비교',
                () async => _comparison(''),
              ),
              if (widget.desk.paired && widget.desk.lastShopComparison != null)
                option(
                  Icons.history,
                  '지난 비교 결과',
                  () async => _comparison('', reopen: true),
                ),
              option(
                Icons.bookmark_outline,
                '인기 상품 · 내 관심 상품',
                () => openShoppingInterests(context, catalog: widget.catalog),
              ),
              const Heading('버스 · 반복 이동'),
              option(
                Icons.directions_bus_filled_outlined,
                '단골 버스 · 배차 감시',
                () => _openBusBooking(''),
              ),
              if (widget.desk.paired)
                option(
                  Icons.widgets_outlined,
                  '미니앱 보관함 · 내 맞춤 도구',
                  () => _openMiniAppsVault(),
                ),
              if (widget.desk.paired)
                option(
                  Icons.chat_outlined,
                  '카톡 알림 · 간편결제 설정',
                  () => _openKakaoPayHub(),
                ),
            ],
          ),
        );
      },
    );
    if (mounted && choice != null) await choice();
  }

  String _diningRequestString({
    required String venue,
    int? party,
    DateTime? day,
    TimeOfDay? time,
    TimeOfDay? unqualified,
    required bool catchtable,
    required bool queue,
  }) => [
    if (catchtable) '캐치테이블로',
    if (venue.trim().isNotEmpty) venue.trim(),
    if (day != null) day.toIso8601String().substring(0, 10),
    if (time != null)
      '${time.hour.toString().padLeft(2, '0')}:${time.minute.toString().padLeft(2, '0')}'
    else if (unqualified != null)
      '${unqualified.hour}시${unqualified.minute == 0 ? '' : ' ${unqualified.minute}분'}',
    if (party != null) '$party명',
    if (queue) '줄서기' else '예약',
  ].join(' ');

  Future<void> _openDiningBooking(String request) => _openEntryPage(
    DiningBookingPage(initialRequest: request, onResult: _receiptFor('식당')),
  );

  bool _looksLikeDiningFollowUp(String text, String compact) {
    if (topic != 'dining' ||
        _pendingDining == null ||
        _isFreeBlocked(text) ||
        text.contains('?') ||
        text.length > 80 ||
        _assistantGreeting.hasMatch(compact)) {
      return false;
    }
    if (RegExp(
      r'장보기|장바구니|재구매|행사|이벤트|응모|공모전|데이콘|카드|보험|기차|열차|코레일|ktx|srt|쿠팡|토스|네이버|아이폰|안드로이드|작업함|내기기|부탁고르기|도구목록',
      caseSensitive: false,
    ).hasMatch(compact)) {
      return false;
    }
    final details = diningRequestDetails(text, agent: true);
    return !isVagueDiningVenue(details.venue) ||
        details.party != null ||
        details.day != null ||
        details.time != null ||
        details.unqualified != null ||
        diningVisitHint(text) != null;
  }

  void _handleDiningRequest(
    String text,
    String compact, {
    bool fromFollowUp = false,
  }) {
    _changeTopic('dining');
    final prev = fromFollowUp ? _pendingDining : null;
    final catchtable = isCatchTableRequest(text) || (prev?.catchtable ?? false);
    final queue = isDiningQueueRequest(text) || (prev?.queue ?? false);
    final history =
        !catchtable && !queue && RegExp('기록|내역|예약상태|예약결과').hasMatch(compact);
    if (history) {
      _pendingDining = null;
      _add(
        _Line(
          '포비 · 식당',
          '매장에 보낸 요청과 예약 결과를 확인할 수 있어요.',
          label: '내 식당 예약 기록',
          action: () => _openDiningAgent(text, history: true),
        ),
      );
      return;
    }

    if (queue || (!useDiningAgent(text) && !catchtable && !fromFollowUp)) {
      _pendingDining = null;
      _add(
        _Line(
          '포비 · 식당',
          '방문 시간과 인원을 확인하고, 이용할 예약 경로를 고를 수 있어요.',
          label: '식당 예약·줄서기',
          action: () => _openDiningBooking(text),
        ),
      );
      return;
    }

    final details = diningRequestDetails(text, agent: true);
    final parsedHint = diningVisitHint(text);
    final venue =
        isVagueDiningVenue(details.venue) &&
            prev != null &&
            !isVagueDiningVenue(prev.venue)
        ? prev.venue
        : !isVagueDiningVenue(details.venue)
        ? details.venue
        : (prev?.venue.isNotEmpty == true ? prev!.venue : details.venue);
    final party = details.party ?? prev?.party;
    final day = details.day ?? prev?.day;
    final time = details.time ?? prev?.time;
    final unqualified = time != null
        ? null
        : (details.unqualified ?? prev?.unqualified);
    final hint = (day != null || time != null || unqualified != null)
        ? null
        : (parsedHint ?? prev?.hint);

    final mergedRequest = _diningRequestString(
      venue: venue,
      party: party,
      day: day,
      time: time,
      unqualified: unqualified,
      catchtable: catchtable,
      queue: queue,
    );
    final summary = formatDiningSummary(
      venue: venue,
      party: party,
      day: day,
      time: time,
      unqualified: unqualified,
      hint: hint,
      queue: queue,
    );
    final vague = isVagueDiningVenue(venue);

    if (vague) {
      _pendingDining = (
        catchtable: catchtable,
        queue: queue,
        venue: venue,
        party: party,
        day: day,
        time: time,
        unqualified: unqualified,
        hint: hint,
      );
      if (catchtable) {
        _add(
          _Line(
            '포비 · 식당',
            '아이폰 보안 정책상 캐치테이블 앱 안의 버튼을 대신 눌러 예약할 수는 없어요. 대신 조건을 복사해 캐치테이블을 바로 열거나, 연결된 헤이유미로 지금 빈자리를 먼저 확인할 수 있어요.\n\n어느 동네나 식당, 인원, 희망 시각을 알려주시면 바로 정리해 드릴게요. (예: 성수동 2명 지금)',
            label: '식당 예약·줄서기',
            action: () => _openDiningBooking(mergedRequest),
            secondLabel: '헤이유미로 지금 빈자리 확인',
            secondAction: () => _openDiningAgent(mergedRequest),
          ),
        );
      } else {
        _add(
          _Line(
            '포비 · 식당',
            '어느 동네나 식당으로 알아볼까요? 동네 이름(예: 성수동, 강남역)과 인원을 알려주시면 바로 준비해 드릴게요. 바로 헤이유미에서 지금 빈자리를 찾거나 공식 앱을 열 수도 있어요.',
            label: '빈자리 찾고 예약 부탁하기',
            action: () => _openDiningAgent(mergedRequest),
            secondLabel: '캐치테이블·공식 앱에서 열기',
            secondAction: () => _openDiningBooking(mergedRequest),
          ),
        );
      }
      return;
    }

    _pendingDining = null;
    if (catchtable) {
      _add(
        _Line(
          '포비 · 식당',
          '$summary 조건으로 정리했어요. 아이폰 보안 정책상 캐치테이블 앱 내부 자동 터치는 불가하지만, 조건을 복사해 캐치테이블을 바로 열거나 헤이유미로 지금 빈자리를 먼저 확인할 수 있어요.',
          label: '조건 복사하고 캐치테이블 열기',
          action: () async {
            final platform = Theme.of(context).platform;
            try {
              await launchCatchTableHandoff(
                summary: summary,
                platform: platform,
              );
              _add(
                _Line(
                  '포비 · 식당',
                  '조건($summary)을 복사하고 캐치테이블을 열었어요. 예약 후 확인 번호를 남기려면 식당 예약·줄서기에서 기록할 수 있어요.',
                  label: '식당 예약·줄서기',
                  action: () => _openDiningBooking(mergedRequest),
                ),
              );
            } on Exception {
              _add(
                _Line(
                  '포비 · 식당',
                  '이 기기에서 캐치테이블 화면을 열지 못했어요. 식당 예약·줄서기에서 다시 시도할 수 있어요.',
                  label: '식당 예약·줄서기',
                  action: () => _openDiningBooking(mergedRequest),
                ),
              );
            }
          },
          secondLabel: '헤이유미로 지금 빈자리 확인',
          secondAction: () => _openDiningAgent(mergedRequest),
        ),
      );
      return;
    }

    _add(
      _Line(
        '포비 · 식당',
        '$summary 조건으로 준비했어요. 헤이유미에서 지금 앉을 수 있는지 매장에 문의하고, 예약 요청은 매장과 시간을 보고 승인할 때 보내요.',
        label: '빈자리 찾고 예약 부탁하기',
        action: () => _openDiningAgent(mergedRequest),
        secondLabel: '캐치테이블·공식 앱에서 열기',
        secondAction: () => _openDiningBooking(mergedRequest),
      ),
    );
  }

  ({String site, String label, String query})? _detectNaverHubRoute(
    String text,
    String compact,
    RegExp rail,
  ) {
    if (_isFreeBlocked(text) ||
        _hasFinanceCue(text) ||
        _sensitive.hasMatch(compact) ||
        rail.hasMatch(compact) ||
        isDiningBookingRequest(text) ||
        useDiningAgent(text) ||
        isBusBookingRequest(text) ||
        _isHouseholdGroceryIntent(text, compact, null) ||
        RegExp(r'인기|순위|베스트|랭킹|토스\s*쇼핑|공모전|데이콘').hasMatch(compact)) {
      return null;
    }
    final isEventWord = RegExp(r'응모|경품|체험단|추첨|선착순|팝업|티켓팅|행사|이벤트').hasMatch(compact);
    final namedShop = _namedShoppingWebSite(text);
    final explicitPlaceReservation = _hasExplicitPlaceReservation(text);
    final isProductCue =
        !explicitPlaceReservation &&
        (namedShop != null ||
            _unsupportedCommerceCue.hasMatch(text) ||
            _nonPlaceBookingCue.hasMatch(text) ||
            _retailOverrideCue.hasMatch(text) ||
            RegExp(r'최저가|가격\s*비교|배송비|드라이기|에센스|제품|상품|사줘|구매').hasMatch(text));
    final isBookingCue = RegExp(r'예약|추천|어디|플레이스|미용실|네일|치과|피부과|한의원|안과|숙소|펜션').hasMatch(compact);
    if (!isEventWord &&
        !isProductCue &&
        isBookingCue &&
        (RegExp(r'미용실|네일|치과|피부과|한의원|안과|의원|병원|숙소|펜션|헤어').hasMatch(compact) ||
            (text.contains('네이버') && RegExp(r'예약|플레이스').hasMatch(compact)))) {
      final cleaned = text
          .replaceAll(RegExp(r'네이버\s*(?:예약|플레이스)?|예약(?:해줘|해\s*줘|좀|해|할래)|해\s*줘|좀'), ' ')
          .replaceAll(RegExp(r'\s+'), ' ')
          .trim();
      return (site: 'naver_booking', label: '네이버 예약·플레이스', query: cleaned);
    }
    if (RegExp(r'네이버\s*쇼핑|스마트\s*스토어').hasMatch(text) ||
        (text.contains('네이버') && RegExp(r'최저가|가격\s*비교|배송비|사줘|비교해').hasMatch(text))) {
      final cleaned = text
          .replaceAll(RegExp(r'네이버\s*쇼핑(?:에서)?|스마트\s*스토어(?:에서)?|최저가(?:로)?|가격\s*비교|찾아\s*줘|검색해\s*줘|사\s*줘'), ' ')
          .replaceAll(RegExp(r'\s+'), ' ')
          .trim();
      return (site: 'naver_shopping', label: '네이버 쇼핑·가격비교', query: cleaned);
    }
    final hasReviewCue = RegExp(r'지식\s*인|지식in|블로그|카페|후기').hasMatch(text);
    if ((!isEventWord || hasReviewCue) &&
        (RegExp(r'네이버\s*(?:검색|지식\s*인|지식in|블로그|카페|후기)|지식\s*인|지식in').hasMatch(text) ||
            (text.contains('네이버') && RegExp(r'검색해|후기|주차장').hasMatch(text)))) {
      final cleaned = text
          .replaceAll(RegExp(r'네이버(?:에서|로)?|검색(?:해줘|해\s*줘)?|찾아\s*줘|알려\s*줘'), ' ')
          .replaceAll(RegExp(r'\s+'), ' ')
          .trim();
      return (site: 'naver_search', label: '네이버 검색·정보', query: cleaned);
    }
    return null;
  }

  Future<void> _answer(String text, String compact, int id) async {
    final request = readRequest(text);
    final rail = RegExp(
      '기차|열차|기차표|승차권|코레일|ktx|srt|케텍스|케이티엑스|에스알티|시간표|'
      '(?:서울|수서|용산|광명|청량리|동탄|평택지제|천안아산|오송|대전|김천구미|서대구|동대구|대구|경주|울산|부산|창원중앙|창원|마산|익산|전주|광주송정|목포|순천|여수엑스포|포항|강릉|춘천|안동|원주|제천|동해)역?(?:에서|→)'
      '(?:서울|수서|용산|광명|청량리|동탄|평택지제|천안아산|오송|대전|김천구미|서대구|동대구|대구|경주|울산|부산|창원중앙|창원|마산|익산|전주|광주송정|목포|순천|여수엑스포|포항|강릉|춘천|안동|원주|제천|동해)',
      caseSensitive: false,
    );
    final canRouteToAgent =
        freeChat && widget.desk.paired && plan && !_isFreeBlocked(text);
    if (_sensitive.hasMatch(compact)) {
      _changeTopic(null);
      _add(
        const _Line(
          '포비',
          '개인 정보가 담긴 요청은 이 대화에서 조회할 수 없어요. 공개 자료나 연결 기기의 작업을 물어봐 주세요.',
        ),
      );
      return;
    }
    final nonMiniAppSettlement = RegExp(
      r'연말\s*정산|부가세|세금|원천징수|명세서|정산서|정산\s*내역',
      caseSensitive: false,
    ).hasMatch(text);
    if (!_isFreeBlocked(text) &&
        !_hasFinanceCue(text) &&
        !nonMiniAppSettlement &&
        RegExp(
          r'미니앱|(?:체크리스트|더치페이|정산|n빵|계산기|트래커|룰렛|비교표|스탬프\s*보드).*(?:만들|제작|생성|짜줘|열어)',
          caseSensitive: false,
        ).hasMatch(compact)) {
      _changeTopic('mini-apps');
      if (!widget.desk.paired) {
        _add(
          _Line(
            '포비 · 미니앱',
            '대화형 오프라인 미니앱 보관함을 쓰려면 홈에서 내 맥을 먼저 연결해 주세요.',
            label: '내 맥에 연결하기',
            action: widget.onDevices,
          ),
        );
      } else {
        final wantCreate = RegExp(r'만들|제작|생성|짜줘|추가').hasMatch(compact);
        final isVaultOnly = !wantCreate ||
            (RegExp(r'보관함|목록|열어|사용법|도움|삭제').hasMatch(compact) &&
                !RegExp(r'만들|제작').hasMatch(compact));
        final clipped = _clipGoal(text);
        _add(
          _Line(
            '포비 · 미니앱',
            isVaultOnly
                ? '저장해 둔 나만의 오프라인 미니앱 보관함을 열 수 있어요.'
                : '네트워크나 스크립트 없이 내 폰과 맥 안에서 아기자기하게 쓰는 맞춤 미니앱을 바로 만들어 드릴까요?',
            label: isVaultOnly ? '미니앱 보관함 열기' : '✨ 미니앱 바로 만들기',
            action: () => _openMiniAppsVault(
              initialPrompt: isVaultOnly ? '' : clipped,
              autoGenerate: !isVaultOnly,
            ),
            secondLabel: isVaultOnly ? null : '미니앱 보관함 열기',
            secondAction: isVaultOnly ? null : () => _openMiniAppsVault(),
          ),
        );
      }
      return;
    }
    if (useDiningAgent(text) ||
        isDiningBookingRequest(text) ||
        _looksLikeDiningFollowUp(text, compact) ||
        _webAgentIntent.hasMatch(text)) {
      if (widget.desk.paired &&
          plan &&
          freeChat &&
          !_isFreeBlocked(text) &&
          !RegExp('기록|내역|예약상태|예약결과').hasMatch(compact)) {
        await _agentModel(id, text, compact);
        return;
      }
      if (_webAgentIntent.hasMatch(text) &&
          !useDiningAgent(text) &&
          !isDiningBookingRequest(text)) {
        _changeTopic('web-session');
        if (!widget.desk.paired) {
          _add(
            _Line(
              '포비 · 웹 에이전트',
              '맥의 전용 Chrome 웹 에이전트를 열려면 홈에서 이 휴대폰을 먼저 연결해 주세요.',
              label: '내 맥에 연결하기',
              action: widget.onDevices,
            ),
          );
        } else {
          final webSite = _resolveAgentWebSite(null, text);
          if (webSite == null) {
            _add(
              const _Line(
                '포비 · 웹 에이전트',
                '맥의 격리된 전용 Chrome 프로필에서 어느 사이트를 열지 함께 알려 주세요.',
              ),
            );
          } else {
            _add(
              _Line(
                '포비 · 웹 에이전트',
                '맥의 격리된 전용 Chrome 프로필에서 사이트를 열고 원격으로 승인할 수 있어요.',
                label: '맥 전용 Chrome에서 열기',
                action: () => _openWebSession(
                  site: webSite,
                  query: _resolveAgentWebQuery(null, text, webSite),
                ),
              ),
            );
          }
        }
        return;
      }
      _handleDiningRequest(
        text,
        compact,
        fromFollowUp: _pendingDining != null &&
            !useDiningAgent(text) &&
            !isDiningBookingRequest(text),
      );
      return;
    }
    if (isBusBookingRequest(text)) {
      if (widget.desk.paired && plan && freeChat && !_isFreeBlocked(text)) {
        await _agentModel(id, text, compact);
        return;
      }
      _changeTopic('bus');
      final parsed = parseBusRequest(text);
      final busWhenParts = <String>[
        if (parsed.weekdayRead) '${parsed.date} (${parsed.weekday})',
        if (parsed.timeRead) parsed.time,
      ];
      final busWhen = busWhenParts.join(' ');
      final busStopsOpen =
          parsed.originChoices.isNotEmpty || parsed.destinationChoices.isNotEmpty;
      _add(
        _Line(
          '포비 · 버스',
          parsed.routeRead
              ? '${busRouteLabel(parsed.origin, parsed.destination)}'
                    '${busWhen.isEmpty ? '' : ' · $busWhen'} 조건으로 준비했어요.'
                    '${busWhen.isEmpty ? ' 요일·시간은 버스 화면에서 골라 주세요.' : ''}'
                    '${busStopsOpen ? ' 정류장이 여러 곳이라 버스 화면에서 골라 주세요.' : ''}'
                    ' 맥 전용 Chrome 자동 탐색이나 티머니GO 조건 복사로 바로 이어갈 수 있어요.'
              : '${busWhen.isEmpty ? '' : '$busWhen 조건으로 준비했어요. '}'
                    '출발 · 도착은 버스 화면에서 저장된 단골을 쓰거나 직접 골라요.',
          label: '단골 버스 예매 열기',
          action: () => _openBusBooking(text),
          secondLabel: widget.desk.paired ? '맥 전용 Chrome에서 열기' : null,
          secondAction: widget.desk.paired
              ? () => _openWebSession(
                    site: parsed.site,
                    query: '${parsed.origin} ${parsed.destination}'.trim(),
                    goal: _busParsedGoal(parsed, text),
                  )
              : null,
        ),
      );
      return;
    }
    if (mimePosterOpen &&
        compact.contains('춘천마임') &&
        RegExp('포스터|공모|출품').hasMatch(compact)) {
      _changeTopic('contest-entry');
      _add(
        _Line(
          '포비 · 공모전',
          '주최 측 공고와 작품 제출 방법을 볼 수 있어요.',
          label: '춘천마임축제 공고·제출',
          action: () => _openEntryPage(
            CreativeEntryPage(
              desk: widget.desk,
              onResult: _receiptFor('작품 제출'),
            ),
          ),
        ),
      );
      return;
    }
    final dacon = RegExp('데이콘|dacon', caseSensitive: false).hasMatch(compact);
    final explicitContest =
        dacon ||
        RegExp(r'공모전|공모|출품|춘천마임').hasMatch(compact);
    final artwork =
        explicitContest &&
        RegExp('포스터|출품|작품|서약서|이메일.*공모전|공모전.*메일').hasMatch(compact);
    if (RegExp('제출|재출|출품|응모|접수|보내').hasMatch(compact) && explicitContest) {
      _changeTopic('contest-entry');
      if (dacon) {
        _add(
          _Line(
            '포비 · 공모전',
            '맥에서 보낼 파일을 고른 뒤 대회 번호와 팀을 확인해 주세요.',
            label: '데이콘 제출 준비',
            action: () => _openEntryPage(
              DaconEntryPage(
                desk: widget.desk,
                initialRequest: text,
                onResult: _receiptFor('데이콘'),
              ),
            ),
          ),
        );
      } else if (artwork) {
        _add(
          _Line(
            '포비 · 공모전',
            '공고에 적힌 받는 곳과 필요한 서류를 확인하고 맥에서 제출 메일을 준비해요.',
            label: '작품 제출 준비',
            action: () => _openEntryPage(
              CreativeEntryPage(
                desk: widget.desk,
                onResult: _receiptFor('작품 제출'),
              ),
            ),
          ),
        );
      } else {
        _add(
          _Line(
            '포비 · 공모전',
            '공고에서 안내한 접수 방식이 무엇인가요?',
            label: '접수 방식 고르기',
            action: _chooseEntryType,
          ),
        );
      }
      return;
    }
    if (!_isFreeBlocked(text) &&
        !_hasFinanceCue(text) &&
        !_sensitive.hasMatch(compact) &&
        RegExp(
          r'(?:카톡|카카오톡)\s*(?:알림|연결|연동)|(?:카톡|카카오톡).*(?:송금|더치페이|간편\s*결제|페이)|'
          r'(?:간편\s*결제|네이버페이|카카오페이|토스페이).*(?:연결|연동|설정|등록|결제창)|'
          r'(?:카페|페이).*(?:간편\s*결제창|결제창|돈\s*나간)|(?:포비|포비|pobi)?\s*알림\s*설정',
          caseSensitive: false,
        ).hasMatch(compact) &&
        !RegExp(r'송금\s*취소|이체\s*취소|환불|현금화|수수료|출금|전환|사용법|끄는|해제|결제방법|당근페이|연말정산|소득공제|공제율|세금|청구할인').hasMatch(compact) &&
        !RegExp(r'최저가|쇼핑|검색|예매|예약|식당').hasMatch(compact) &&
        !(canRouteToAgent &&
            (_nonGroceryStoreCue.hasMatch(text) || _unsupportedCommerceCue.hasMatch(text)))) {
      _changeTopic('kakao-pay-hub');
      if (!widget.desk.paired) {
        _add(
          _Line(
            '포비 · 카톡 알림 · 간편결제',
            '카카오톡 알림 연결과 3대 간편결제 설정을 열려면 홈에서 내 맥을 먼저 연결해 주세요.',
            label: '내 맥에 연결하기',
            action: widget.onDevices,
          ),
        );
      } else {
        _add(
          _Line(
            '포비 · 카톡 알림 · 간편결제',
            '어려운 Discord 대신 카카오톡 1분 연결과 네이버페이·카카오페이·토스페이 안전 연동을 바로 설정할 수 있어요.',
            label: '카톡 알림 · 간편결제 설정 열기',
            action: () => _openKakaoPayHub(),
          ),
        );
      }
      return;
    }
    final naverHub = _detectNaverHubRoute(text, compact, rail);
    if (naverHub != null &&
        naverHub.site == 'naver_booking' &&
        canRouteToAgent &&
        !_asksToBookOrFindPlace(text)) {
      // Talking about a salon or clinic visit is not asking Pobi to book one.
      _changeTopic(null);
      await _agentModel(id, text, compact);
      return;
    }
    if (naverHub != null) {
      _changeTopic('web-session');
      if (!widget.desk.paired) {
        _add(
          _Line(
            '포비 · ${naverHub.label}',
            '맥의 전용 Chrome에서 ${naverHub.label}을 열려면 홈에서 이 휴대폰을 먼저 연결해 주세요.',
            label: '내 맥에 연결하기',
            action: widget.onDevices,
          ),
        );
      } else {
        _add(
          _Line(
            '포비 · ${naverHub.label}',
            '맥 전용 Chrome의 ${naverHub.label}에서 "${naverHub.query.isEmpty ? text : naverHub.query}" 조건을 살펴보고 확정 직전에 멈춰 드려요.',
            label: '맥 전용 Chrome에서 열기',
            action: () => _openWebSession(
              site: naverHub.site,
              query: _clipQuery(naverHub.query),
              goal: _clipGoal(text),
              autoRunGoal: naverHub.query.isNotEmpty,
            ),
          ),
        );
      }
      return;
    }
    final explicitEvent = RegExp(
      r'응모|경품|체험단|추첨|선착순|이벤트|티켓팅|팝업스토어|내신청|신청내역|신청현황|접수내역|'
      r'예약[·.]?응모|공공.*예약|서울시.*예약|행사.*예약',
    );
    final publicReservationCue = RegExp(
      r'공공|서울시|구청|문화|전시|박물관|미술관|체육|테니스|풋살|강좌|도서관|공원',
    );
    final commercialBookingOrPurchaseCue = RegExp(
      r'호텔|펜션|풀빌라|리조트|항공|비행기|렌터카|배달|족발|치킨|수리|배터리|야놀자|여기어때|아고다|트립닷컴|에어비앤비|스카이스캐너|'
      r'결제끝내|원클릭|예약주문|예약.*보류|보류해둬|가격표',
      caseSensitive: false,
    );
    final eventMatched = explicitEvent.hasMatch(compact) ||
        (compact.contains('예약') &&
            !commercialBookingOrPurchaseCue.hasMatch(compact) &&
            (!canRouteToAgent || publicReservationCue.hasMatch(compact)));
    if (eventMatched &&
        !rail.hasMatch(compact) &&
        !(topic == 'rail' &&
            RegExp(
              r'^(?:(?:그럼|그거|그걸|바로|지금|이걸로|그열차로))*예약(?:해|할|하고|을|좀|[?.!]|$)',
            ).hasMatch(compact))) {
      _changeTopic('events');
      _add(
        _Line(
          '포비 · 예약·응모',
          '',
          comparison: EventChatCards(desk: widget.desk, request: text),
        ),
      );
      return;
    }
    if (_hasFinanceCue(text) || request?.$1 == 'finance_portfolio') {
      _changeTopic(null);
      _add(
        _Line(
          '포비',
          '카드와 보험은 이 기기의 전용 화면에서 확인할 수 있어요. 조회 자료는 휴대폰 안에서 처리해요.',
          label: '카드·보험 확인하기',
          action: widget.onPortfolio,
        ),
      );
      return;
    }
    if (RegExp('부탁고르기|도구목록|할수있는일|전체기능|도움말').hasMatch(compact)) {
      _add(
        _Line(
          '포비',
          '어떤 일을 해볼까요? 하고 싶은 일을 골라 주세요.',
          label: '부탁 고르기',
          action: _tools,
        ),
      );
      return;
    }
    if (widget.onDevices != null &&
        RegExp('내기기|기기목록|기기등록|기기연결|맥.{0,4}연결|맥.{0,4}등록').hasMatch(compact)) {
      await _toolResponse(
        widget.desk.paired ? '등록한 기기를 확인해 볼까요?' : '맥에서 받은 코드로 이 기기를 연결해 볼까요?',
        '내 기기',
        widget.onDevices!,
      );
      return;
    }
    if (widget.onTasks != null &&
        RegExp('작업함|작업목록|작업기록|내작업|내부탁|승인할|부탁한일|작업상태').hasMatch(compact)) {
      await _toolResponse(
        '부탁한 일의 진행 상황과 확인할 내용을 살펴봐요.',
        '작업함',
        widget.onTasks!,
      );
      return;
    }
    if (widget.onCompose != null && RegExp('새부탁|작업만들|새작업').hasMatch(compact)) {
      await _toolResponse('어느 기기에 무슨 일을 부탁할까요?', '새 부탁', widget.onCompose!);
      return;
    }
    final contentGenerationCue = RegExp(
      r'써줘|작성|만들어|짜줘|요약|번역|첨삭|아이디어|추천',
      caseSensitive: false,
    ).hasMatch(compact);
    if (RegExp('콘텐츠보관함|저장한글|릴스대본|블로그글|콘텐츠초안').hasMatch(compact) &&
        !(canRouteToAgent &&
            contentGenerationCue &&
            !RegExp('보관함|저장한글|콘텐츠초안').hasMatch(compact))) {
      await _toolResponse(
        '내 맥에 저장한 글을 볼까요?',
        '콘텐츠 보관함',
        () => CreatorConnectionPage.open(context),
      );
      return;
    }
    final thirdPartyShoppingApp =
        _nonGroceryStoreCue.hasMatch(text) ||
        _unsupportedCommerceCue.hasMatch(text);
    if (RegExp('관심상품|관심어|찜한상품|저장한상품').hasMatch(compact) &&
        !(canRouteToAgent && thirdPartyShoppingApp)) {
      await _toolResponse(
        '어떤 관심 상품을 살펴볼까요?',
        '인기 상품',
        () => openShoppingInterests(context, catalog: widget.catalog),
      );
      return;
    }
    final repeat = GroceryRepeatRequest.parse(text);
    final groceryCandidateFollow = topic == 'grocery-candidate' &&
        !thirdPartyShoppingApp &&
        RegExp('비교|싼').hasMatch(compact);
    final groceryIntent = _isHouseholdGroceryIntent(text, compact, repeat);
    if (groceryIntent &&
        !groceryCandidateFollow &&
        canRouteToAgent &&
        _previousReplyWasAgent &&
        _groceryRestsOnCartWordOnly(compact, repeat)) {
      await _agentModel(id, text, compact);
      return;
    }
    if (groceryIntent || groceryCandidateFollow) {
      final earlier = _groceryCandidateText;
      _changeTopic(null);
      // Without the Mac there is no ledger to write the items into.
      final fresh = repeat == null && widget.desk.paired;
      var said = fresh ? groceryItemsSaid(text) : const <Json>[];
      if (said.isEmpty && fresh && groceryCandidateFollow) {
        said = groceryItemsSaid(earlier ?? '');
      }
      String? savedBasketId;
      Future<void> open() => openGrocery(
        context,
        widget.desk,
        repeat: savedBasketId == null ? repeat : null,
        saidItems: savedBasketId == null ? said : const <Json>[],
        initialBasketId: savedBasketId,
        onBasketCreated: (createdId) => savedBasketId = createdId,
      );
      _add(
        _Line(
          '포비',
          repeat != null
              ? '지난 주문에서 품목을 가져오고, 이번 쿠폰과 새벽배송 조건으로 비교해요.'
              : said.isEmpty
              ? '쿠팡·컬리·네이버 주문서와 실제 장보기 기록을 내 맥에서 확인해요.'
              : '말씀하신 품목(${groceryItemsLabel(said)})을 새 장바구니 양식에 적어 두었어요. '
                    '규격과 수량을 확인하고 저장해 주세요. 가격을 자동으로 찾지는 않아요. '
                    '저장한 뒤 쿠팡·컬리·네이버 주문서 금액을 넣으면 비교해요.',
          label: repeat == null ? groceryTitle : '지난 주문으로 다시 비교',
          action: open,
        ),
      );
      await open();
      return;
    }
    if (RegExp('재구매|지난번.*다시사|다시사기|다시사고싶|또사고싶|자주산상품').hasMatch(compact) &&
        !(canRouteToAgent && thirdPartyShoppingApp)) {
      _changeTopic(null);
      Future<void> open() =>
          openRepurchase(context, widget.desk, query: compact);
      _add(
        _Line(
          '포비',
          '지난 구매와 같은 옵션의 가격을 확인할 수 있어요.',
          label: repurchaseTitle,
          action: open,
        ),
      );
      await open();
      return;
    }
    if ((widget.desk.paired || _userPickedProvider) &&
        provider == ChatProvider.gemini &&
        _connectionCheck.hasMatch(compact)) {
      await _model(id, compact, 'connection', 'explain');
      return;
    }
    if (request != null && request.$1 != 'web_rail') {
      _review(request.$1, request.$2);
      return;
    }
    final phone = RegExp(
      r'^(아이폰|안드로이드)(?:폰)?(?:에서|으로|로)?(?:해줘|요)?[.!?]?$',
    ).firstMatch(compact);
    if (pendingShop != null && phone != null) {
      _review(
        phone[1] == '아이폰' ? 'ios_shop' : 'android_shop',
        pendingShop!,
        openOnly: true,
      );
      return;
    }
    pendingShop = null;
    final openShop = _openShop.firstMatch(compact);
    if (openShop != null) {
      final target = openShop[1],
          shop = openShop[2] == '쿠팡' ? 'coupang' : 'toss';
      final label = shops[shop]!;
      _changeTopic('phone');
      if (target == null || target == '휴대폰' || target == '폰') {
        pendingShop = shop;
        _add(
          _Line(
            '포비',
            '$label 앱에서 지원하는 작업은 오늘 상품 조회예요. 어느 기기에서 볼까요? “아이폰에서 $label 열어줘” 또는 “안드로이드에서 $label 열어줘”라고 알려 주세요.',
          ),
        );
      } else {
        _review(
          target.contains('아이폰') ? 'ios_shop' : 'android_shop',
          shop,
          openOnly: true,
        );
      }
      return;
    }
    final railInfoOrHold = canRouteToAgent &&
        (RegExp(r'예약(?:은)?보류|예매(?:하지)?말고|차액만').hasMatch(compact) ||
            (RegExp(r'출발한|지날때|흔들리|타고있|호차').hasMatch(compact) &&
                !RegExp(r'예매|예약|시간표|승차권').hasMatch(compact)));
    if (_transaction.hasMatch(compact)) {
      final railRequest = !_nonRailDomain.hasMatch(compact) &&
          !railInfoOrHold &&
          (rail.hasMatch(compact) ||
              (topic == 'rail' &&
                  (compact.contains('예매') ||
                      compact.contains('예약') ||
                      _railFollowUpCue.hasMatch(compact))));
      final isRowFollowUp = items.isNotEmpty &&
          topic != null &&
          RegExp('첫|두|세|[0-9]+번|그거|이거|그중').hasMatch(compact);
      if (!railRequest && canRouteToAgent && !isRowFollowUp) {
        _changeTopic(null);
        await _agentModel(id, text, compact);
        return;
      }
      final prevJourney = lastJourney;
      _changeTopic(railRequest ? 'rail' : null);
      final explicitOtherRoute = _hasUnrecognizedExplicitRoute(compact);
      final parsedJourney = railRequest
          ? (_readJourney(compact) ?? (explicitOtherRoute ? null : prevJourney))
          : null;
      final railPref = railRequest ? _railPreferenceSummary(compact) : null;
      if (railRequest && parsedJourney != null) {
        lastJourney = parsedJourney;
      }
      final said = railRequest && parsedJourney == null ? parseRailPrefill(text) : null;
      final site = compact.toLowerCase().contains('srt') ||
              compact.contains('에스알티') ||
              isSrtOnlyStation(said?.origin) ||
              isSrtOnlyStation(said?.destination)
          ? 'srt'
          : 'korail';
      final saidRoute = said?.origin != null && said?.destination != null;
      final saidDay = said?.day == null ? '' : '${said!.day} ';
      final saidFrom = said?.start == null ? '' : ' ${_clock(said!.start!)}';
      final mergedGoal = _clipGoal(
        parsedJourney != null
            ? '${parsedJourney.day} ${parsedJourney.origin}→${parsedJourney.destination} ${_clock(parsedJourney.start)} 이후 · $text'
            : saidRoute
            ? '$saidDay${said!.origin}→${said.destination}${saidFrom.isEmpty ? '' : '$saidFrom 이후'} · $text'
            : text,
      );
      _add(
        _Line(
          '포비',
          railRequest && widget.desk.paired
              ? (parsedJourney != null
                    ? '${parsedJourney.day} · ${parsedJourney.origin} → ${parsedJourney.destination} (${_clock(parsedJourney.start)}~${_clock(parsedJourney.end)})${railPref != null ? ' · $railPref' : ''} 조건을 확인했어요.\n맥 전용 Chrome으로 코레일/SRT 예매 앞단(좌석·운임 확인)까지 열어 스크린샷을 보여드릴 수 있어요. 매진이면 원인과 다음 열차도 바로 안내합니다.'
                    : '맥 전용 Chrome으로 코레일/SRT 예매 앞단(좌석·운임 확인)까지 열어 스크린샷을 보여드릴 수 있어요. 매진이면 원인과 다음 열차도 바로 안내합니다.')
              : '신청과 구매는 해당 서비스의 공식 화면에서 직접 확인해 주세요. 대화에서는 일정과 공개 상품을 조회할 수 있어요.',
          rail: railRequest,
          railJourney: parsedJourney,
          label: railRequest && widget.desk.paired ? '코레일 예매 앞단 확인 (스크린샷)' : null,
          action: railRequest && widget.desk.paired
              ? () => _openWebSession(
                    site: site,
                    query: parsedJourney != null
                        ? _clipQuery('${parsedJourney.day} ${parsedJourney.origin} ${parsedJourney.destination} ${_clock(parsedJourney.start)}')
                        : saidRoute
                        ? _clipQuery('$saidDay${said!.origin} ${said.destination}$saidFrom')
                        : _clipQuery(text),
                    goal: mergedGoal,
                    autoRunGoal: true,
                  )
              : null,
        ),
      );
      return;
    }
    final searchTerm = productSearchSuggestion(text);
    if (searchTerm != null) {
      if (compact.contains('아이폰') || compact.toLowerCase().contains('iphone')) {
        _changeTopic(null);
        _add(
          const _Line(
            '포비',
            '상품 검색을 실행할 수 있는 휴대폰은 집 안드로이드예요. 아이폰에서는 오늘 상품을 직접 확인할 수 있어요.',
          ),
        );
        return;
      }
      _productSearch(searchTerm);
      return;
    }
    if (_hasCoupangRetail(compact) && compact.contains('토스쇼핑')) {
      if (compact.contains('아이폰') || compact.contains('네이버')) {
        _changeTopic(null);
        _add(const _Line('포비', '두 쇼핑몰 비교는 등록된 안드로이드의 쿠팡과 토스쇼핑에서 할 수 있어요.'));
      } else {
        _comparison(readComparisonKeyword(text));
      }
      return;
    }
    final price = RegExp(
      r'^(.*?)\s*(?:최저가|가격\s*비교)(?:를|를\s*좀)?\s*(?:해|알려|찾아|보여)?\s*(?:줘|주세요)?[?.!]?$',
    ).firstMatch(text);
    if (price != null && !thirdPartyShoppingApp) {
      _productSearch(canonicalProductQuery(price[1]!.trim()) ?? '');
      return;
    }
    if (provider == ChatProvider.gemini && items.isNotEmpty) {
      compact = _usePublicRowNumbers(compact);
    }
    if (_hasCoupangRetail(compact) && RegExp('네이버|스마트스토어').hasMatch(compact) && !thirdPartyShoppingApp) {
      _changeTopic(null);
      _add(
        const _Line(
          '포비 · 쇼핑',
          '네이버는 전체 일간 구매 순위에서 스마트스토어 상품을 보여줘요. 쿠팡은 베스트 어워즈의 베스트셀링 연속 수상 상품을 원문 순서대로 보여줘요. 어느 쪽 상품부터 볼까요?',
        ),
      );
      return;
    }
    final shopRankingCue = RegExp(
      '상품|쇼핑|인기|순위|베스트|랭킹|어워즈|추천템|핫딜',
    );
    final phoneWorkflowCue = RegExp(
      '연결|등록|지도|토스|열어|켜|작업|부탁|할수|가능|방법|실행',
    );
    final phoneHardwareSpecQuery = RegExp(
      r'\d+\s*(?:기가|gb|tb)|자급제|고민|배터리\s*교체|애플케어',
      caseSensitive: false,
    ).hasMatch(compact);
    final explicit =
        RegExp('공모전|대회|데이콘|DrivenData', caseSensitive: false).hasMatch(compact)
        ? 'contests'
        : !thirdPartyShoppingApp &&
              _hasCoupangRetail(compact) &&
              (!canRouteToAgent || shopRankingCue.hasMatch(compact))
        ? 'coupang'
        : (!thirdPartyShoppingApp &&
              (compact.contains('스마트스토어') ||
                  (compact.contains('네이버') &&
                      (!canRouteToAgent || shopRankingCue.hasMatch(compact)))))
        ? 'naver'
        : !_nonRailDomain.hasMatch(compact) && !railInfoOrHold && rail.hasMatch(compact)
        ? 'rail'
        : (compact.contains('토스쇼핑') ||
              RegExp('연결한폰|연결된폰').hasMatch(compact) ||
              (!phoneHardwareSpecQuery &&
                  RegExp('휴대폰|핸드폰|아이폰|안드로이드|내폰|기기').hasMatch(compact) &&
                  (!canRouteToAgent || phoneWorkflowCue.hasMatch(compact) || _hasCoupangRetail(compact))))
        ? 'phone'
        : null;
    final numbers = RegExp('첫(?:번|째)|첫거|첫건|두번|둘째|세번|셋째|[0-9]+번|다음')
        .allMatches(compact)
        .map((match) {
          final word = match[0]!;
          if (word == '다음') return selected + 1;
          if (word.startsWith('첫')) return 0;
          if (word.startsWith('두') || word.startsWith('둘')) return 1;
          if (word.startsWith('세') || word.startsWith('셋')) return 2;
          return (int.tryParse(word.substring(0, word.length - 1)) ?? 0) - 1;
        })
        .toSet()
        .toList();
    final index = numbers.firstOrNull;
    final next = explicit ??
        (_follow.hasMatch(compact) &&
                const {
                  'naver',
                  'coupang',
                  'contests',
                  'rail',
                  'product-search',
                  'shop-comparison',
                }.contains(topic)
            ? topic
            : null);
    if (next == 'product-search') {
      _add(const _Line('포비', '검색 카드에서 웹과 앱의 결과를 보거나 새 검색을 시작할 수 있어요.'));
      return;
    }
    if (next == 'shop-comparison') {
      _add(const _Line('포비', '위 비교 카드에서 조회할 상품을 확인하거나 결과를 새로고침할 수 있어요.'));
      return;
    }
    if (next == null) {
      final explicitOtherRoute = _hasUnrecognizedExplicitRoute(compact);
      if (topic == 'rail' &&
          lastJourney != null &&
          !_nonRailDomain.hasMatch(compact) &&
          !explicitOtherRoute &&
          (_railPreferenceSummary(compact) != null ||
              (RegExp(r'\d{1,2}시').hasMatch(compact) &&
                  _railFollowUpCue.hasMatch(compact)))) {
        final updated = _readJourney(compact) ?? lastJourney!;
        lastJourney = updated;
        final pref = _railPreferenceSummary(compact);
        final mergedGoal = _clipGoal(
          '${updated.day} ${updated.origin}→${updated.destination} ${_clock(updated.start)} 이후 · $text',
        );
        _add(
          _Line(
            '포비',
            '${updated.day} · ${updated.origin} → ${updated.destination} (${_clock(updated.start)}~${_clock(updated.end)})${pref != null ? ' · $pref' : ''} 조건으로 다시 맞췄어요.\n맥 전용 Chrome에서 소요시간·입석 구간을 비교해 최적 열차 예매 앞단까지 잡아드릴 수 있어요.',
            rail: true,
            railJourney: updated,
            label: widget.desk.paired ? '코레일 예매 앞단 확인 (스크린샷)' : null,
            action: widget.desk.paired
                ? () => _openWebSession(
                      site: compact.toLowerCase().contains('srt') ? 'srt' : 'korail',
                      query: _clipQuery(
                        '${updated.day} ${updated.origin} ${updated.destination} ${_clock(updated.start)}',
                      ),
                      goal: mergedGoal,
                      autoRunGoal: true,
                    )
                : null,
          ),
        );
        return;
      }
      final groceryCandidate =
          RegExp('두유|생수|우유|계란|휴지|세제').hasMatch(compact) &&
          RegExp('시켜야|사야').hasMatch(compact);
      _changeTopic(groceryCandidate ? 'grocery-candidate' : null);
      if (groceryCandidate) _groceryCandidateText = text;
      if (freeChat) {
        await _agentModel(id, text, compact);
        return;
      }
      final canFree = widget.desk.paired && plan && !_isFreeBlocked(text);
      if (_assistantGreeting.hasMatch(compact)) {
        final name = _assistantName.trim().isEmpty ? '포비' : _assistantName.trim();
        _add(
          _Line(
            name,
            '$_greetingHeadline 오늘 도와드릴 일이 있나요? 식당 빈자리·예약, 기차표(코레일+), 장보기·가격 비교, 행사·공모전을 도와드릴 수 있어요.',
            label: '부탁 고르기',
            action: _tools,
            secondLabel: canFree
                ? '${provider.label} 일반 대화 켜기'
                : (!widget.desk.paired && widget.onDevices != null
                      ? '내 맥에 연결하기'
                      : null),
            secondAction: canFree
                ? () async {
                    _setFreeChat(true);
                    await _send(text);
                  }
                : (!widget.desk.paired && widget.onDevices != null
                      ? widget.onDevices
                      : null),
          ),
        );
        return;
      }
      _add(
        _Line(
          '포비',
          RegExp('상품|쇼핑|인기템').hasMatch(compact)
              ? '어느 쇼핑몰의 인기 상품을 볼까요? 네이버와 쿠팡 중 하나를 알려 주세요.'
              : '이 질문은 포비 전용 기능(장보기·식당·행사·공모전·열차·카드·보험·휴대폰 작업)과 연결되지 않았어요. 아래에서 기능을 고르거나 일반 대화를 켜서 물어볼 수 있어요.',
          label: '부탁 고르기',
          action: _tools,
          secondLabel: canFree ? '${provider.label} 일반 대화 켜기' : null,
          secondAction: canFree
              ? () async {
                  _setFreeChat(true);
                  await _send(text);
                }
              : null,
        ),
      );
      return;
    }
    final previous = topic;
    _changeTopic(next);
    if (next == 'phone') {
      final desk = widget.desk;
      final info = desk.paired
          ? '이 휴대폰은 맥에 등록돼 있어요. ${desk.online ? '최근 맥 연결을 확인했어요.' : '맥 연결 상태를 다시 확인해 주세요.'}'
          : '이 휴대폰을 아직 맥에 등록하지 않았어요. 홈에서 맥의 등록 코드를 입력해 주세요.';
      _add(
        _Line(
          '포비 · 내 기기',
          '$info\n\n실행할 폰의 USB 연결은 작업을 접수하면 맥에서 확인해요. 지도에서 장소를 찾거나 쿠팡·토스쇼핑의 오늘 상품을 조회할 수 있어요. “아이폰의 지도 앱에서 서울역을 찾아줘”처럼 기기와 부탁을 함께 적어 주세요.',
        ),
      );
      if (RegExp('뭘|무엇|할수|어떻게|가능|방법').hasMatch(compact)) {
        await _model(id, compact, 'phone', 'explain');
      }
      return;
    }
    if (next == 'contests' &&
        (compact.contains('데이콘') || compact.contains('국내'))) {
      _add(
        _Line(
          '포비 · 데이콘',
          '국내 대회는 데이콘 공식 목록에서 분야와 접수 일정을 확인할 수 있어요.',
          action: () => _open(daconDirectory, contest: true),
          label: '데이콘 대회 열기',
        ),
      );
      items = [];
      return;
    }
    final intent = RegExp('비교|차이|둘다|뭐가나아|어느게나아|뭐가좋아').hasMatch(compact)
        ? 'compare'
        : RegExp('마감(?:이)?가까운|마감임박|가장먼저|제일먼저|가장빠른').hasMatch(compact)
        ? 'first'
        : index != null
        ? 'explain'
        : RegExp('설명|자세|언제|마감|원문|출처|기준|몇시').hasMatch(compact)
        ? 'explain'
        : 'find';
    final follow =
        previous == next &&
        items.isNotEmpty &&
        (explicit == null ||
            index != null ||
            intent == 'compare' ||
            intent == 'explain') &&
        !compact.contains('다시');
    final railChange =
        next == 'rail' &&
        RegExp(
          r'오늘|내일|모레|\d+월|\d+일|오전|오후|아침|저녁|새벽|\d+시|에서|→',
        ).hasMatch(compact);
    _Journey? journey;
    if (!follow || railChange) {
      if (next == 'rail') {
        final railPref = _railPreferenceSummary(compact);
        final explicitOtherRoute = _hasUnrecognizedExplicitRoute(compact);
        if (railPref != null &&
            lastJourney != null &&
            !explicitOtherRoute &&
            !RegExp('시간표|목록').hasMatch(compact)) {
          final updated = _readJourney(compact) ?? lastJourney!;
          lastJourney = updated;
          final mergedGoal = _clipGoal(
            '${updated.day} ${updated.origin}→${updated.destination} ${_clock(updated.start)} 이후 · $text',
          );
          _add(
            _Line(
              '포비',
              '${updated.day} · ${updated.origin} → ${updated.destination} (${_clock(updated.start)}~${_clock(updated.end)}) · $railPref 조건으로 다시 맞췄어요.\n맥 전용 Chrome에서 소요시간·입석 구간을 비교해 최적 열차 예매 앞단까지 잡아드릴 수 있어요.',
              rail: true,
              railJourney: updated,
              label: widget.desk.paired ? '코레일 예매 앞단 확인 (스크린샷)' : null,
              action: widget.desk.paired
                  ? () => _openWebSession(
                        site: compact.toLowerCase().contains('srt') ? 'srt' : 'korail',
                        query: _clipQuery(
                          '${updated.day} ${updated.origin} ${updated.destination} ${_clock(updated.start)}',
                        ),
                        goal: mergedGoal,
                        autoRunGoal: true,
                      )
                  : null,
            ),
          );
          return;
        }
        journey = _readJourney(compact);
        if (!widget.desk.paired ||
            journey == null ||
            (day == null && RegExp(r'[월화수목금토일]요일').hasMatch(compact)) ||
            RegExp(r'오전.*오후').hasMatch(compact)) {
          items = [];
          final needed = [
            if (origin == null || destination == null || origin == destination)
              '구간(서울·대전·동대구·부산)',
            if (day == null) '날짜(오늘·내일·모레)',
            if (hours == null) '시간대(오전·오후)',
          ];
          _add(
            _Line(
              '포비 · 열차',
              !widget.desk.paired
                  ? '열차 시간표를 조회하려면 홈에서 맥을 먼저 연결해 주세요. 아래에서 공식 코레일 예매 화면도 열 수 있어요.'
                  : needed.isEmpty
                  ? '원하는 날짜와 시각을 아래 열차 화면에서 직접 골라 주세요.'
                  : '${needed.join(', ')}을 알려 주세요. 예를 들어 “내일 오전 서울에서 부산 가는 열차”라고 적을 수 있어요.',
              rail: true,
            ),
          );
          if (journey == null && RegExp('어떻게|방법|이용').hasMatch(compact)) {
            await _model(id, compact, 'rail', 'explain');
          }
          return;
        }
        await _rail(journey).timeout(const Duration(seconds: 20));
      } else if (next == 'contests') {
        await _contests().timeout(const Duration(seconds: 22));
      } else {
        await _shop(
          next,
          compact.contains('다시'),
        ).timeout(const Duration(seconds: 17));
      }
    }
    if (!mounted || id != generation) return;
    if (items.isEmpty) {
      if (next == 'rail') {
        _add(
          const _Line(
            '포비 · 열차',
            '출발역과 도착역(서울·대전·동대구·부산), 날짜, 시간대를 함께 알려 주시면 열차를 찾아드릴게요.',
            rail: true,
          ),
        );
      }
      return;
    }
    final selection = _showItems(intent, numbers);
    if (selection.isEmpty) return;
    if (next == 'rail' && !follow) {
      _add(
        _Line(
          '포비',
          widget.desk.paired
              ? '좌석 잔여석과 실제 예매 앞단 화면은 맥 전용 Chrome에서 스크린샷과 함께 확인할 수 있어요.'
              : '좌석은 코레일에서 확인할 수 있어요.',
          rail: true,
          railJourney: lastJourney,
          label: widget.desk.paired ? '코레일 예매 앞단 확인 (스크린샷)' : null,
          action: widget.desk.paired
              ? () {
                  final handoff = _railWebHandoff(text, compact, lastJourney);
                  return _openWebSession(
                    site: handoff.site,
                    query: handoff.query,
                    goal: handoff.goal,
                    autoRunGoal: true,
                  );
                }
              : null,
        ),
      );
    }
    await _model(
      id,
      compact,
      next,
      intent,
      journey: next == 'rail' ? lastJourney : null,
      selection: selection,
    );
  }

  /// What Layer 3 gets for a rail sentence: the read day, stations and time
  /// instead of the raw sentence, so run-together text ("낼아침서울에서부산가는…",
  /// T07-03) reaches the site as values. The sentence stays at the goal's end.
  ({String site, String query, String goal}) _railWebHandoff(
    String text,
    String compact,
    _Journey? journey,
  ) {
    final said = parseRailPrefill(text);
    final from = journey?.origin ?? said.origin;
    final to = journey?.destination ?? said.destination;
    final day = journey?.day ?? said.day;
    final start = journey?.start ?? said.start;
    final site = compact.toLowerCase().contains('srt') ||
            compact.contains('에스알티') ||
            isSrtOnlyStation(from) ||
            isSrtOnlyStation(to)
        ? 'srt'
        : 'korail';
    if (from == null || to == null) {
      return (site: site, query: _clipQuery(text), goal: _clipGoal(text));
    }
    final dayPart = day == null ? '' : '$day ';
    final startPart = start == null ? '' : ' ${_clock(start)}';
    return (
      site: site,
      query: _clipQuery('$dayPart$from $to$startPart'),
      goal: _clipGoal('$dayPart$from→$to${startPart.isEmpty ? '' : '$startPart 이후'} · $text'),
    );
  }

  void _setFreeChat(bool enabled) {
    _userDisabledFreeChat = !enabled;
    if (freeChat == enabled) return;
    setState(() {
      freeChat = enabled;
      if (!enabled) freeHistory.clear();
    });
    _add(
      _Line(
        '포비',
        enabled
            ? '일반 대화를 켰어요. 금융·개인정보는 기기에서 자동 차단되며, 일반 질문만 ${provider.label} 구독으로 전달해요.'
            : '일반 대화를 껐어요. 이제 포비 전용 기능과 공개 자료 질문만 처리해요.',
      ),
    );
  }

  static const _knownWebSessionSites = <String>{
    'catchtable',
    'naver_booking',
    'naver_shopping',
    'naver_search',
    'korail',
    'srt',
    'kobus',
    'tmoney_bus',
    'coupang',
    '11st',
    'gmarket',
    'kurly',
    'daisomall',
    'oliveyoung',
    'musinsa',
    'ohouse',
    'cgv',
    'yes24_ticket',
    'interpark_ticket',
    'gov24',
    'yeyak_seoul',
    'tabling',
    'kakao_map',
    'kakao_booking',
  };
  static const _placeBookingWebSites = <String>{
    'catchtable',
    'naver_booking',
    'tabling',
    'kakao_booking',
  };
  static const _shoppingWebSites = <String>{
    'naver_shopping',
    'coupang',
    '11st',
    'gmarket',
    'kurly',
    'daisomall',
    'oliveyoung',
    'musinsa',
    'ohouse',
  };
  static final _customWebSiteId = RegExp(r'^custom_[a-z0-9_-]{1,25}$');
  static const _partyCountToken =
      r'(?:[0-9]+\s*(?:명|인)|(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:명|분))';
  static final _unsupportedOtaOrDeliveryCue = RegExp(
    r'쿠팡\s*이츠|배달의\s*민족|(?<![가-힣])배민|요기요|땡겨요|'
    r'야놀자|여기어때|아고다|트립닷컴|에어비앤비|스카이스캐너',
    caseSensitive: false,
  );
  static const _homographCommercePatterns =
      r'(?<![가-힣])당근(?:(?:\s*(?:마켓|페이|알바|앱|어플|채팅|에서|으로\s*(?:사|팔|거|보)|로\s*(?:사|팔|올|거|보)|에다|에\s*(?:올|사|팔)))|'
      r'(?:\s+\S+){0,3}\s*(?:직거래|중고|네고|끌올|나눔|매너온도)|[·,/]\s*(?:번개장터|중고나라))|'
      r'(?:번개장터|중고나라)\s*[·,/]\s*당근|'
      r'(?<![a-z0-9])kream(?![a-z0-9])|'
      r'(?<![가-힣])크림(?!\s*(?:파스타|치즈|케이크|빵|스프|우동|리조또|소스|라떼))'
      r'(?:(?:\s*(?:앱|어플|에서|으로\s*(?:사|팔|시|주|결|보)|일반배송|빠른배송|보관판매|일반판매))|'
      r'(?:\s+\S+){0,4}\s*(?:검수|체결|입찰|리셀|드로우|시세|발매|보관판매|일반판매))|'
      r'알리\s*익스프레스|(?<![a-z0-9])aliexpress(?![a-z0-9])|'
      r'(?<![가-힣])알리(?!오|고|려|는|지|자|기|면|니|던|셨|시|다|바바|샤)'
      r'(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|직|배)|로\s*(?:사|시|주|결|직|배)|직구|천원마트|초이스|주문|배송|결제|장바구니|쿠폰|할인|특가|세일|앱|어플|쇼핑|케이블))|'
      r'(?:\s+\S+){0,3}\s*(?:직구|천원마트|초이스|장바구니|쿠폰|특가))|'
      r'(?:테무|아마존|직구)\s*(?:랑|이랑|하고|와|과|[·,/])\s*알리(?!오)|'
      r'(?<![가-힣])알리(?!오)\s*(?:랑|이랑|하고|와|과|[·,/])\s*(?:테무|아마존)|'
      r'(?<![a-z0-9])temu(?![a-z0-9])|'
      r'(?<![가-힣])테무(?!진)(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|직|배)|로\s*(?:사|시|주|결|직|배)|직구|쇼핑|주문|배송|결제|장바구니|쿠폰|할인|특가|세일|앱|어플|알리))|'
      r'(?:\s+\S+){0,3}\s*(?:직구|장바구니|쿠폰|특가)|(?=[·,/]|\s*$))|'
      r'(?<![가-힣])옥션(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|배)|로\s*(?:사|시|주|결|배)|장바구니|주문|결제|배송|쿠폰|할인|특가|세일|최저가|앱|어플|지마켓|g마켓|11번가))|'
      r'(?:\s+\S+){0,3}\s*(?:장바구니|최저가|특가)|(?=[·,/]|\s*$))|'
      r'(?:지마켓|g마켓|11번가)\s*(?:이랑|랑|하고|과|와|[·,/])\s*옥션|'
      r'(?<![a-z0-9])amazon(?![a-z0-9])|'
      r'(?<![가-힣])아마존(?:(?:\s*(?:에서|으로\s*(?:사|시|주|결|직|배)|로\s*(?:사|시|주|결|직|배)|직구|프라임|재팬|장바구니|주문|결제|배송|쿠폰|할인|특가|세일|최저가|앱|어플))|'
      r'(?:\s+\S+){0,3}\s*(?:직구|프라임|장바구니)|(?=[·,/]|\s*$))';
  static final _unsupportedCommerceCue = RegExp(
    '$_homographCommercePatterns|'
    r'번개장터|중고나라|아이허브|(?<![a-z0-9])iherb(?![a-z0-9])|'
    r'롯데\s*하이마트|하이마트|애플\s*스토어|삼성\s*닷컴|엘지전자|'
    r'(?<![가-힣])이케아|(?<![a-z0-9])ikea(?![a-z0-9])|지그재그|에이블리|'
    r'(?<![a-z0-9])29cm(?![a-z0-9])|(?<![a-z0-9])ssg(?![a-z0-9])|쓱닷컴|'
    '전자랜드|롯데온|트레이더스|${_unsupportedOtaOrDeliveryCue.pattern}',
    caseSensitive: false,
  );
  // Terms of a booking that people mention on the way to asking for it ("no refund is fine, just book it").
  static final _bookingTermsTopicCue = RegExp(
    r'환불|예외\s*취소|무료\s*취소|위약금|고객\s*센터|(?:변경|취소)?\s*수수료',
    caseSensitive: false,
  );
  static final _bookingRequestCue = RegExp(
    r'예약(?:좀|만|도|으로|\s)*(?:(?:해|잡아|걸어|넣어)\s*(?:줘|주세요|주라|줄래|줘요)|부탁|하고\s*싶|할래|할게)|웨이팅\s*걸어\s*(?:줘|주)|자리\s*(?:좀\s*)?잡아\s*(?:줘|주)',
    caseSensitive: false,
  );
  // Asking Pobi to book, change, find or pick a place - as opposed to asking about a visit.
  static final _placeErrandCue = RegExp(
    r'추천(?!\s*받)|찾아\s*(?:줘|주|줄|봐|볼)|찾고\s*있|찾는\s*중|알아\s*봐|검색|플레이스|'
    r'(?:잡아|변경|취소|바꿔|미뤄|당겨|옮겨)\s*(?:해\s*)?(?:줘|주세요|주라|줄래|주실|주시)|'
    r'예약\s*(?:가능|되는|돼|할\s*수)|'
    r'어디(?:가|로|서|에|\s)*(?:좋|괜찮|잘|있|가야|갈)|'
    r'(?:근처|주변|가까운)[^.?!]*(?:있어|있나|있을까|없어|없나|없을까)|'
    r'(?:예약|미용실|헤어샵|바버샵|네일샵|네일|치과|피부과|한의원|안과|의원|병원|숙소|펜션)\s*(?:좀|요|부탁\S*)?\s*[.!~]*$',
    caseSensitive: false,
  );
  static bool _asksToBookOrFindPlace(String text) =>
      _bookingRequestCue.hasMatch(text) || _placeErrandCue.hasMatch(text.trim());
  static final _activeReservationActionCue = RegExp(
    r'예약(?!했|한\s*거|취소)|웨이팅|원격\s*줄\s*서|줄\s*서기|빈\s*자리',
    caseSensitive: false,
  );
  static final _explicitDiningOrSalonTargetCue = RegExp(
    r'캐치테이블|테이블링|네이버\s*예약|네이버\s*플레이스|카카오\s*예약|헤이유미|heyyumi|'
    r'식당|맛집|레스토랑|오마카세|파인다이닝|다이닝|이자카야|고깃집|횟집|파스타집|초밥집|스시집|'
    r'(?<![가-힣])(?<!네이버\s)(?<!다음\s)카페(?!인)|베이커리|디저트\s*샵|미용실|헤어샵|바버샵|네일샵|'
    r'(?:(?:병원|치과|피부과|한의원|안과|의원|정형외과|내과|소아과)(?!\s*(?:갔다|다녀|비(?![가-힣]))))|'
    '(?:$_partyCountToken.*(?:저녁|점심|식사|자리))|(?:(?:저녁|점심|식사|자리).*$_partyCountToken)',
    caseSensitive: false,
  );
  static final _strongPlaceBookingCue = RegExp(
    r'캐치테이블|테이블링|네이버\s*예약|네이버\s*플레이스|카카오\s*예약|헤이유미|heyyumi|'
    r'식당|맛집|레스토랑|오마카세|파인다이닝|다이닝|이자카야|고깃집|횟집|파스타집|초밥집|스시집|'
    r'미용실|헤어샵|바버샵|네일샵|'
    r'(?:(?:병원|치과|피부과|한의원|안과|의원|정형외과|내과|소아과|검진)(?!\s*(?:갔다|다녀|비(?![가-힣]))))|'
    r'(?:(?:(?<![가-힣])(?<!네이버\s)(?<!다음\s)카페(?!인)|베이커리).*(?:예약|접수|웨이팅|줄\s*서|플레이스|빈\s*자리))|'
    r'(?:(?:예약|접수|웨이팅|줄\s*서|플레이스|빈\s*자리).*(?:(?<![가-힣])(?<!네이버\s)(?<!다음\s)카페(?!인)|베이커리))|'
    r'펜션|풀빌라|리조트|게스트하우스|캠핑장|글램핑|원데이\s*클래스|사진관|'
    r'방문\s*예약|웨이팅|원격\s*줄\s*서|빈\s*자리|'
    '(?:$_partyCountToken.*(?:저녁|점심|예약|자리))|(?:(?:예약|자리).*$_partyCountToken)',
    caseSensitive: false,
  );
  static final _ambiguousPlaceOrProductCue = RegExp(
    r'브런치|파스타|초밥|스시|네일|숙소|호텔|공방|스튜디오',
    caseSensitive: false,
  );
  static final _retailOverrideCue = RegExp(
    r'로켓\s*배송|새벽\s*배송|한\s*박스|장바구니|최저가|가격\s*비교|재구매|택배|반품|교환|'
    r'재고|세일|소스|스티커|밀키트|면\s*한|시켜야|시키려|사야|살까|사려|사고\s*싶',
    caseSensitive: false,
  );
  static final _nonPlaceBookingCue = RegExp(
    r'배달|배달팁|예약\s*주문|야식|편의점|택배|반품|교환|환불|송금|이체|더치페이|정산|'
    r'공공서비스|테니스장|키즈카페|공모전|데이콘|항공|비행기|렌터카|시내버스|지하철|'
    r'매장\s*픽업|스마트\s*픽|매직\s*픽업|수리|배터리|애플케어|'
    r'예외\s*취소|무료\s*취소|위약금|고객\s*센터|'
    // A booking already made, being moved or asked about (T11-11): not a new booking to open.
    r'수수료|예약\s*변경|(?:미루|미뤄|옮기|옮겨|당기|당겨)(?:려면|면|도\s*(?:돼|되))|'
    r'예약(?:창|은|도)?\s*(?:말고|보류|나중에)|잡지\s*말고|미리\s*승인',
    caseSensitive: false,
  );
  static final _compareShopsCue = RegExp(
    r'네이버\s*쇼핑|스마트\s*스토어|가격\s*비교|최저가|비교',
    caseSensitive: false,
  );
  static final _goodsShoppingCue = RegExp(
    r'시켜야|시키려|사야|살까|사려|사고\s*싶|사줘|사줄|구매|주문|재구매|재고|세일|'
    r'최저가|가격\s*비교|장바구니|새벽\s*배송|로켓\s*배송|한\s*박스',
    caseSensitive: false,
  );
  static final _transitInquiryCue = RegExp(
    r'교통편|기차|열차|승차권|코레일|\bktx\b|\bsrt\b|고속버스|시외버스|코버스',
    caseSensitive: false,
  );

  static String _busWebGoal({
    required String origin,
    required String destination,
    required String date,
    required String weekday,
    required String time,
    required bool weekdayRead,
    required bool timeRead,
    required String text,
    String explicitGoal = '',
  }) {
    final parts = <String>[
      if (origin.isNotEmpty || destination.isNotEmpty)
        '${origin.isEmpty ? '출발지' : origin}→${destination.isEmpty ? '도착지' : destination}',
      if (weekdayRead) '$date ($weekday)',
      if (timeRead) time,
    ];
    final tail = explicitGoal.trim().isNotEmpty ? explicitGoal.trim() : text.trim();
    if (parts.isEmpty) return _clipGoal(tail);
    return _clipGoal('${parts.join(' · ')}${tail.isEmpty ? '' : ' · $tail'}');
  }

  static String _busParsedGoal(
    ({
      String origin,
      String destination,
      String weekday,
      String date,
      String time,
      int party,
      String site,
      List<String> originChoices,
      List<String> destinationChoices,
      bool routeRead,
      bool weekdayRead,
      bool timeRead,
    }) parsed,
    String text, {
    String explicitGoal = '',
  }) => _busWebGoal(
    origin: parsed.origin,
    destination: parsed.destination,
    date: parsed.date,
    weekday: parsed.weekday,
    time: parsed.time,
    weekdayRead: parsed.weekdayRead,
    timeRead: parsed.timeRead,
    text: text,
    explicitGoal: explicitGoal,
  );

  static String? _namedShoppingWebSite(String text) {
    if (RegExp(r'올리브영|올영', caseSensitive: false).hasMatch(text)) {
      return 'oliveyoung';
    }
    if (RegExp(r'무신사', caseSensitive: false).hasMatch(text)) {
      return 'musinsa';
    }
    if (RegExp(r'오늘의\s*집', caseSensitive: false).hasMatch(text)) {
      return 'ohouse';
    }
    if (RegExp(r'다이소', caseSensitive: false).hasMatch(text)) {
      return 'daisomall';
    }
    if (RegExp(r'11번가|십일번가|\b11st\b', caseSensitive: false).hasMatch(text)) {
      return '11st';
    }
    if (RegExp(r'지마켓|g마켓|\bgmarket\b', caseSensitive: false).hasMatch(text)) {
      return 'gmarket';
    }
    if (RegExp(r'마켓\s*컬리|뷰티\s*컬리|컬리', caseSensitive: false).hasMatch(text)) {
      return 'kurly';
    }
    if (_hasCoupangRetail(text.replaceAll(RegExp(r'\s+'), ''))) {
      return 'coupang';
    }
    if (RegExp(r'네이버\s*쇼핑|스마트\s*스토어', caseSensitive: false).hasMatch(text)) {
      return 'naver_shopping';
    }
    return null;
  }

  /// True when the sentence is about something other than booking a place.
  ///
  /// A sentence that asks to book a named kind of place ("...예약해줘") keeps its booking even if it mentions
  /// refund or cancel terms in passing. A question about a booking already made ("예약해뒀는데 위약금...") does
  /// not ask, so the terms still veto it. Every other veto word (delivery, flights, "not now") always counts.
  static bool _vetoesPlaceBooking(String text) {
    if (!_nonPlaceBookingCue.hasMatch(text)) return false;
    if (_bookingRequestCue.hasMatch(text) && _explicitDiningOrSalonTargetCue.hasMatch(text)) {
      return _nonPlaceBookingCue.hasMatch(text.replaceAll(_bookingTermsTopicCue, ' '));
    }
    return true;
  }

  static bool _hasExplicitPlaceReservation(String text) {
    if (_vetoesPlaceBooking(text) || _unsupportedOtaOrDeliveryCue.hasMatch(text)) {
      return false;
    }
    if (RegExp(r'장바구니|로켓\s*배송|새벽\s*배송|택배|재구매', caseSensitive: false).hasMatch(text)) {
      return false;
    }
    return _explicitDiningOrSalonTargetCue.hasMatch(text) &&
        _activeReservationActionCue.hasMatch(text);
  }

  static bool _hasPlaceBookingIntent(String text, {bool allowDiningFollowUp = false}) {
    if (_vetoesPlaceBooking(text)) {
      return false;
    }
    if (_hasExplicitPlaceReservation(text)) {
      return true;
    }
    if (_unsupportedCommerceCue.hasMatch(text)) {
      return false;
    }
    final namedShop = _namedShoppingWebSite(text);
    if (isCatchTableRequest(text) || _strongPlaceBookingCue.hasMatch(text)) {
      if (namedShop != null) {
        return RegExp(r'식당|맛집|미용실|병원|예약').hasMatch(text) &&
            !_retailOverrideCue.hasMatch(text);
      }
      return true;
    }
    if (_ambiguousPlaceOrProductCue.hasMatch(text)) {
      if (namedShop != null || _retailOverrideCue.hasMatch(text)) {
        return RegExp(r'방문\s*예약|웨이팅|원격\s*줄\s*서|빈\s*자리').hasMatch(text);
      }
      return true;
    }
    if ((isDiningBookingRequest(text) || useDiningAgent(text)) &&
        namedShop == null &&
        !_transitInquiryCue.hasMatch(text) &&
        !_goodsShoppingCue.hasMatch(text)) {
      return true;
    }
    if (allowDiningFollowUp &&
        namedShop == null &&
        !_transitInquiryCue.hasMatch(text) &&
        !_goodsShoppingCue.hasMatch(text)) {
      return true;
    }
    return false;
  }

  static String? _resolveAgentWebSite(
    String? rawSite,
    String text, {
    bool allowDiningFollowUp = false,
  }) {
    final trimmed = rawSite?.trim().toLowerCase();
    final hasExplicit = trimmed != null && trimmed.isNotEmpty;
    final validSite = hasExplicit &&
            (_knownWebSessionSites.contains(trimmed) ||
                _customWebSiteId.hasMatch(trimmed))
        ? trimmed
        : null;
    if (hasExplicit && validSite == null) return null;

    final namedShop = _namedShoppingWebSite(text);
    final hasPlace = _hasPlaceBookingIntent(
      text,
      allowDiningFollowUp: allowDiningFollowUp,
    );
    // The owner named one store ("올리브영 ... 재고 봐줘"): open it, not the comparison hub the AI
    // picked (L2-07). Asking to compare keeps the hub. Mirrors server/agent_chat.py.
    if (validSite == 'naver_shopping' &&
        !hasPlace &&
        namedShop != null &&
        namedShop != 'naver_shopping' &&
        !_compareShopsCue.hasMatch(text)) {
      return namedShop;
    }
    final unsupportedStore =
        !hasPlace && namedShop == null && _unsupportedCommerceCue.hasMatch(text);
    final hasTransit = _transitInquiryCue.hasMatch(text);
    final hasGoods =
        !hasPlace &&
        !hasTransit &&
        !_nonPlaceBookingCue.hasMatch(text) &&
        _goodsShoppingCue.hasMatch(text);

    if (validSite == null) {
      if (unsupportedStore) return null;
      if (namedShop != null && !hasPlace) return namedShop;
      if (hasGoods) return 'naver_shopping';
      if (isCatchTableRequest(text) && hasPlace) return 'catchtable';
      if (text.contains('테이블링') && hasPlace) return 'tabling';
      if (hasPlace) return 'naver_booking';
      return null;
    }
    if (_placeBookingWebSites.contains(validSite)) {
      if (!hasPlace) {
        if (unsupportedStore) return null;
        if (namedShop != null) return namedShop;
        if (hasGoods) return 'naver_shopping';
        return null;
      }
      if (text.contains('캐치테이블') &&
          !text.contains('네이버') &&
          !text.contains('테이블링') &&
          !text.contains('카카오')) {
        return 'catchtable';
      }
      if (text.contains('테이블링') &&
          !text.contains('네이버') &&
          !text.contains('캐치테이블') &&
          !text.contains('카카오')) {
        return 'tabling';
      }
      if (RegExp(r'네이버\s*(?:예약|플레이스)').hasMatch(text) &&
          !text.contains('캐치테이블') &&
          !text.contains('테이블링')) {
        return 'naver_booking';
      }
    }
    return validSite;
  }

  static String _resolveAgentWebQuery(Json? action, String text, String site) {
    final explicit = (action?['query'] is String ? (action!['query'] as String).trim() : '')
        .isNotEmpty
        ? (action!['query'] as String).trim()
        : (action?['venue'] is String ? (action!['venue'] as String).trim() : '');
    if (explicit.isNotEmpty) return explicit;
    if (_placeBookingWebSites.contains(site)) {
      return diningRequestDetails(text, agent: true).venue;
    }
    if (_shoppingWebSites.contains(site)) {
      final items = groceryItemsSaid(text);
      if (items.isNotEmpty) {
        return [
          for (final item in items)
            '${item['name']}${(item['spec'] as String? ?? '').isEmpty ? '' : ' ${item['spec']}'}',
        ].join(' ');
      }
    }
    return '';
  }

  (
    String? label,
    Future<void> Function()? action,
    String? secondLabel,
    Future<void> Function()? secondAction,
  )
  _agentButtons(Json? action, String text) {
    final tool = action?['tool'] is String ? action!['tool'] as String : null;
    final explicitQuery =
        (action?['query'] is String ? (action!['query'] as String).trim() : '');
    final diningQuery = explicitQuery.isNotEmpty
        ? explicitQuery
        : (action?['venue'] is String && (action!['venue'] as String).trim().isNotEmpty
              ? (action['venue'] as String).trim()
              : diningRequestDetails(text, agent: true).venue);
    final goal = action?['goal'] is String ? action!['goal'] as String : '';
    final rawSite = action?['site'] is String ? action!['site'] as String : null;
    final hasDiningContext =
        topic == 'dining' ||
        freeHistory.any((h) => _strongPlaceBookingCue.hasMatch(h.text));
    final resolvedSite = _resolveAgentWebSite(
      rawSite,
      text,
      allowDiningFollowUp: hasDiningContext,
    );

    switch (tool) {
      case 'bus_booking':
      case 'watch_create':
        final isBusWatch = tool == 'bus_booking' ||
            rawSite == 'kobus' ||
            rawSite == 'tmoney_bus' ||
            (rawSite == null && isBusBookingRequest(text));
        if (!isBusWatch) {
          if (resolvedSite == null) return (null, null, null, null);
          final watchQuery = _resolveAgentWebQuery(action, text, resolvedSite);
          return (
            '감시·웹 자동 탐색 열기',
            () => _openWebSession(
              site: resolvedSite,
              query: watchQuery,
              goal: goal.isEmpty ? text : goal,
            ),
            null,
            null,
          );
        }
        // What the model left out comes from the sentence, never from a built-in city.
        final busSaid = parseBusRequest(text);
        final busOrigin = busSaid.origin.isNotEmpty
            ? busSaid.origin
            : (text.contains('단골') && action?['origin'] is String
                  ? action!['origin'] as String
                  : '');
        final busDest = busSaid.destination.isNotEmpty
            ? busSaid.destination
            : (text.contains('단골') && action?['destination'] is String
                  ? action!['destination'] as String
                  : '');
        final busSite = (rawSite == 'kobus' || rawSite == 'tmoney_bus')
            ? rawSite!
            : (RegExp(r'시외|티머니', caseSensitive: false).hasMatch(text)
                  ? 'tmoney_bus'
                  : 'kobus');
        return (
          tool == 'watch_create' ? '배차·빈자리 감시 열기' : '단골 버스 예매 열기',
          () => _openBusBooking(text),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(
            site: busSite,
            query: '$busOrigin $busDest'.trim(),
            goal: _busWebGoal(
              origin: busOrigin,
              destination: busDest,
              date: busSaid.date,
              weekday: busSaid.weekday,
              time: busSaid.time,
              weekdayRead: busSaid.weekdayRead,
              timeRead: busSaid.timeRead,
              text: text,
              explicitGoal: goal,
            ),
          ),
        );
      case 'web_session':
        if (resolvedSite == null) return (null, null, null, null);
        var webQuery = _resolveAgentWebQuery(action, text, resolvedSite);
        var webGoal = goal.isEmpty ? _clipGoal(text) : goal;
        if (resolvedSite == 'korail' || resolvedSite == 'srt') {
          // The AI opened the rail site for a follow-up ("이른 시간 없나?"): the
          // trip is what this sentence or the rail turn right before it said.
          // Run-together sentences ("낼아침서울에서부산가는…", T07-03) name the stations too, so
          // the read values replace the raw sentence as the query whenever a route was read.
          final trip = _railSaidWithPreviousTurn(text);
          final from = trip.origin, to = trip.destination;
          if (from != null && to != null) {
            final day = trip.day == null ? '' : '${trip.day} ';
            final start = trip.start == null ? '' : ' ${_clock(trip.start!)}';
            webQuery = _clipQuery('$day$from $to$start');
            if (!webGoal.contains('$from→$to')) {
              webGoal = _clipGoal('$day$from→$to${start.isEmpty ? '' : '$start 이후'} · $webGoal');
            }
          }
        }
        return (
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: resolvedSite, query: webQuery, goal: webGoal),
          resolvedSite == 'catchtable' ? '헤이유미로 지금 빈자리 확인' : null,
          resolvedSite == 'catchtable' ? () => _openDiningAgent(text) : null,
        );
      case 'mini_app':
        final promptArg = action?['prompt'] is String ? action!['prompt'] as String : text;
        return (
          '✨ 미니앱 바로 만들기',
          () => _openMiniAppsVault(initialPrompt: _clipGoal(promptArg), autoGenerate: true),
          '미니앱 보관함 열기',
          () => _openMiniAppsVault(),
        );
      case 'dining_heyyumi':
        if (!_hasPlaceBookingIntent(text, allowDiningFollowUp: hasDiningContext)) {
          return (null, null, null, null);
        }
        final heyyumiParty = action?['party'] is num ? (action!['party'] as num).toInt() : null;
        final heyyumiGoal = goal.isEmpty ? _clipGoal(text) : goal;
        final heyyumiWebSite =
            resolvedSite != null && _placeBookingWebSites.contains(resolvedSite)
                ? resolvedSite
                : (isCatchTableRequest(text) ? 'catchtable' : 'naver_booking');
        return (
          '헤이유미로 지금 빈자리 확인',
          () => _openDiningAgent(
            text,
            fallbackVenue: diningQuery,
            fallbackParty: heyyumiParty,
          ),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: heyyumiWebSite, query: diningQuery, goal: heyyumiGoal),
        );
      case 'dining_catchtable':
        if (!_hasPlaceBookingIntent(text, allowDiningFollowUp: hasDiningContext)) {
          return (null, null, null, null);
        }
        final details = diningRequestDetails(text, agent: true);
        final rawParty = action?['party'];
        final catchtableGoal = goal.isEmpty ? _clipGoal(text) : goal;
        final summary = formatDiningSummary(
          venue: details.venue.isEmpty ? diningQuery : details.venue,
          party: rawParty is num ? rawParty.toInt() : details.party,
          day: details.day,
          time: details.time,
          unqualified: details.unqualified,
          hint: diningVisitHint(text),
        );
        return (
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: 'catchtable', query: diningQuery, goal: catchtableGoal),
          summary.isNotEmpty ? '조건 복사하고 캐치테이블 열기' : '헤이유미로 지금 빈자리 확인',
          summary.isNotEmpty
              ? () async {
                  try {
                    final opened = await launchCatchTableHandoff(
                      summary: summary,
                      platform: Theme.of(context).platform,
                    );
                    if (!opened && mounted) {
                      ScaffoldMessenger.maybeOf(context)?.showSnackBar(
                        const SnackBar(content: Text('조건을 복사하고 캐치테이블 웹으로 이동했어요.')),
                      );
                    }
                  } catch (_) {
                    if (mounted) {
                      ScaffoldMessenger.maybeOf(context)?.showSnackBar(
                        const SnackBar(content: Text('조건을 복사했어요. 캐치테이블 앱에서 붙여넣어 주세요.')),
                      );
                    }
                  }
                }
              : () => _openDiningAgent(text),
        );
      case 'rail_korail':
        final railSaid = _railSaidWithPreviousTurn(text);
        final railSite = text.toLowerCase().contains('srt') ||
                text.contains('에스알티') ||
                isSrtOnlyStation(railSaid.origin) ||
                isSrtOnlyStation(railSaid.destination)
            ? 'srt'
            : 'korail';
        final railHasRoute =
            railSaid.origin != null && railSaid.destination != null;
        final railDay = railSaid.day == null ? '' : '${railSaid.day} ';
        final railFrom =
            railSaid.start == null ? '' : ' ${_clock(railSaid.start!)}';
        final railQuery = railHasRoute
            ? _clipQuery('$railDay${railSaid.origin} ${railSaid.destination}$railFrom')
            : _clipQuery(text);
        final railGoal = goal.isEmpty
            ? _clipGoal(
                railHasRoute
                    ? '$railDay${railSaid.origin}→${railSaid.destination}${railFrom.isEmpty ? '' : '$railFrom 이후'} · $text'
                    : text,
              )
            : goal;
        return (
          '기차표 예매 (코레일+)',
          () => openRailBooking(
            context,
            desk: widget.desk,
            initialOrigin: railSaid.origin,
            initialDestination: railSaid.destination,
            initialDay: railSaid.day,
            initialStart: railSaid.start,
            initialEnd: railSaid.end,
            note: railPrefillNote(railSaid),
            requireExplicitPick: true,
          ),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: railSite, query: railQuery, goal: railGoal),
        );
      case 'grocery':
        if (_nonGroceryStoreCue.hasMatch(text) ||
            (_cosmeticNonGroceryCue.hasMatch(text) && !_foodGroceryStapleCue.hasMatch(text))) {
          return (null, null, null, null);
        }
        final agentSaid = groceryItemsSaid(text);
        String? savedBasketId;
        return (
          groceryTitle,
          () => openGrocery(
            context,
            widget.desk,
            saidItems: savedBasketId == null ? agentSaid : const <Json>[],
            initialBasketId: savedBasketId,
            onBasketCreated: (createdId) => savedBasketId = createdId,
          ),
          null,
          null,
        );
      case 'events':
        return (
          '행사·공모전 확인',
          () => _send('응모할 이벤트 찾아줘'),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: 'yeyak_seoul', goal: goal),
        );
      case 'dacon':
        return (
          '데이콘 제출 준비',
          () => _openEntryPage(
            DaconEntryPage(
              desk: widget.desk,
              initialRequest: text,
              onResult: _receiptFor('데이콘'),
            ),
          ),
          null,
          null,
        );
      case 'product_search':
        return (
          productSearchTitle,
          () async => _productSearch(explicitQuery),
          null,
          null,
        );
      case 'readiness':
        return widget.onDevices != null
            ? ('맥 서비스 준비 상태 보기', widget.onDevices!, null, null)
            : (null, null, null, null);
      case 'ai_mcp_hub':
        final tabName = action?['tab'] is String ? action!['tab'] as String : 'models';
        final presetName = action?['preset'] is String ? action!['preset'] as String : null;
        final tabIdx = switch (tabName) {
          'mcp' => 1,
          'calendar' => 2,
          'guide' => 3,
          'ceo' || 'delegations' => 4,
          _ => 0,
        };
        return (
          'AI · MCP · 사양 허브 열기',
          () => _openAiMcpHub(initialTab: tabIdx, initialPreset: presetName),
          null,
          null,
        );
      case 'ceo_delegate':
        return (
          'CEO 병렬·야간 위임 보드 열기',
          () => _openAiMcpHub(initialTab: 4),
          null,
          null,
        );
      case 'mcp_approval':
        final callId = action?['call_id'] is String ? action!['call_id'] as String : '';
        if (callId.isEmpty) return (null, null, null, null);
        return (
          '승인하고 실행',
          () async {
            try {
              await widget.desk.mcpApprove(callId, true);
              if (mounted) _add(const _Line('포비', '승인한 MCP 작업을 실행했어요.'));
            } on Problem catch (e) {
              if (mounted) _add(_Line('포비', e.message));
            }
          },
          '거절',
          () async {
            try {
              await widget.desk.mcpApprove(callId, false);
              if (mounted) _add(const _Line('포비', 'MCP 쓰기 작업을 취소했어요.'));
            } on Problem catch (e) {
              if (mounted) _add(_Line('포비', e.message));
            }
          },
        );
      default:
        if (isBusBookingRequest(text)) {
          final busSite = RegExp(r'시외|티머니', caseSensitive: false).hasMatch(text)
              ? 'tmoney_bus'
              : 'kobus';
          final busSaid = parseBusRequest(text);
          return (
            '단골 버스 예매 열기',
            () => _openBusBooking(text),
            '맥 전용 Chrome에서 열기',
            () => _openWebSession(
              site: busSite,
              query: '${busSaid.origin} ${busSaid.destination}'.trim(),
              goal: _busParsedGoal(busSaid, text),
            ),
          );
        }
        if (useDiningAgent(text) || isDiningBookingRequest(text)) {
          final diningSite = resolvedSite ??
              (isCatchTableRequest(text) ? 'catchtable' : 'naver_booking');
          return (
            '맥 전용 Chrome에서 열기',
            () => _openWebSession(
              site: diningSite,
              query: _clipQuery(diningQuery),
              goal: _clipGoal(text),
            ),
            '헤이유미로 지금 빈자리 확인',
            () => _openDiningAgent(text),
          );
        }
        if (_webAgentIntent.hasMatch(text) && resolvedSite != null) {
          final webQuery = _resolveAgentWebQuery(action, text, resolvedSite);
          return (
            '맥 전용 Chrome에서 열기',
            () => _openWebSession(
              site: resolvedSite,
              query: _clipQuery(webQuery),
              goal: _clipGoal(text),
            ),
            resolvedSite == 'catchtable' ? '헤이유미로 지금 빈자리 확인' : null,
            resolvedSite == 'catchtable' ? () => _openDiningAgent(text) : null,
          );
        }
        return (null, null, null, null);
    }
  }

  String _limitActionLabel(ChatProvider target) => switch (target) {
    ChatProvider.chatgpt => '사용량 확인하기',
    ChatProvider.gemini => 'Gemini 한도 안내',
    ChatProvider.hub => 'AI 허브 설정 열기',
    _ => '${target.label} 연결 확인',
  };

  Future<void> _agentModel(int id, String text, String compact) async {
    if (_isFreeBlocked(text)) {
      _add(
        const _Line(
          '포비',
          '금융·개인정보 또는 인증 정보가 포함된 내용은 일반 AI 대화로 보낼 수 없어요.',
        ),
      );
      return;
    }
    final target = provider;
    if (checking) await statusRequest;
    if (!mounted || id != generation || target != provider) return;
    if ((!plan && target != ChatProvider.hub) || !widget.desk.paired) {
      _add(
        _Line(
          '포비',
          widget.desk.paired
              ? '${target.label} 일반 대화를 쓰려면 맥에서 ${target.label} 계정을 연결해 주세요.'
              : '${target.label} 일반 대화를 쓰려면 홈에서 이 휴대폰을 맥에 먼저 연결해 주세요.',
          action: widget.desk.paired
              ? () => _settings(target)
              : widget.onDevices,
          label: widget.desk.paired ? '${target.label} 연결 설정' : '내 맥에 연결하기',
        ),
      );
      return;
    }
    try {
      final history = freeHistory
          .map((turn) => <String, dynamic>{'role': turn.role, 'text': turn.text})
          .toList();
      final isGemini = target == ChatProvider.gemini;
      final providerName = switch (target) {
        ChatProvider.gemini => 'gemini',
        ChatProvider.openclaw => 'openclaw',
        ChatProvider.hub => 'hub',
        _ => 'chatgpt',
      };
      String rawAnswer;
      Json? action;
      try {
        final agentResult = await widget.desk.agentChat(
          gemini: isGemini,
          providerName: providerName,
          prompt: text,
          history: history,
        );
        rawAnswer = agentResult.answer;
        action = agentResult.action;
      } on NoSuchMethodError {
        rawAnswer = switch (target) {
          ChatProvider.gemini => await widget.desk.geminiFree(prompt: text, history: history),
          ChatProvider.openclaw => await widget.desk.openclawFree(prompt: text, history: history),
          ChatProvider.hub => await widget.desk.hubFree(prompt: text, history: history),
          _ => await widget.desk.chatFree(prompt: text, history: history),
        };
      } on UnimplementedError {
        rawAnswer = switch (target) {
          ChatProvider.gemini => await widget.desk.geminiFree(prompt: text, history: history),
          ChatProvider.openclaw => await widget.desk.openclawFree(prompt: text, history: history),
          ChatProvider.hub => await widget.desk.hubFree(prompt: text, history: history),
          _ => await widget.desk.chatFree(prompt: text, history: history),
        };
      } on Problem catch (e) {
        if (e.status != 404) rethrow;
        rawAnswer = switch (target) {
          ChatProvider.gemini => await widget.desk.geminiFree(prompt: text, history: history),
          ChatProvider.openclaw => await widget.desk.openclawFree(prompt: text, history: history),
          ChatProvider.hub => await widget.desk.hubFree(prompt: text, history: history),
          _ => await widget.desk.chatFree(prompt: text, history: history),
        };
      }

      final reply = rawAnswer.trim();
      if (mounted &&
          id == generation &&
          target == provider &&
          reply.isNotEmpty) {
        freeHistory
          ..add((role: 'user', text: text))
          ..add((role: 'assistant', text: reply));
        if (freeHistory.length > 6) {
          freeHistory.removeRange(0, freeHistory.length - 6);
        }
        final buttons = _agentButtons(action, text);
        _add(
          _Line(
            target.label,
            reply,
            label: buttons.$1,
            action: buttons.$2,
            secondLabel: buttons.$3,
            secondAction: buttons.$4,
          ),
        );
      }
    } on Exception catch (failure) {
      if (mounted && id == generation && target == provider) {
        final limit =
            failure is Problem &&
            failure.status == 429 &&
            failure.message.contains('한도');
        final zeroCostLocked =
            failure is Problem &&
            failure.status == 403 &&
            failure.message.contains('zero_cost_lock');
        final blocked = failure is Problem && failure.status == 400;
        _add(
          _Line(
            limit ? target.label : '포비',
            failure is Problem
                ? failure.message
                : isNetworkError(failure)
                ? describeNetworkError(
                    failure,
                    host: widget.desk.serverPureHost,
                  )
                : '${target.label} 답변을 받지 못했어요. 맥 연결을 확인해 주세요.',
            action: blocked
                ? null
                : zeroCostLocked
                ? () => _openAiMcpHub(initialTab: 0)
                : limit && target == ChatProvider.chatgpt
                ? _usage
                : () => _settings(target),
            label: blocked
                ? null
                : zeroCostLocked
                ? '무료 AI 허브 열기'
                : limit
                ? _limitActionLabel(target)
                : '${target.label} 연결 확인',
          ),
        );
      }
    }
  }

  Future<void> _model(
    int id,
    String compact,
    String next,
    String intent, {
    _Journey? journey,
    List<String>? selection,
  }) async {
    final target = provider;
    final greeting =
        next == 'connection' &&
        target == ChatProvider.gemini &&
        _connectionCheck.hasMatch(compact);
    if ((!greeting && !_isPublicQuery(compact)) ||
        (journey != null && !shareJourney)) {
      return;
    }
    if (checking) await statusRequest;
    if (!mounted || id != generation || target != provider) return;
    if (!plan || !widget.desk.paired) {
      if (target == ChatProvider.gemini) {
        _add(
          _Line(
            '포비',
            planProblem != null
                ? '맥에서 Gemini 로그인 상태를 확인하지 못했어요. 연결 설정에서 다시 확인해 주세요.'
                : widget.desk.paired
                ? 'Gemini 답변을 받으려면 맥에서 Google 계정을 연결해 주세요.'
                : 'Gemini 답변을 받으려면 홈에서 이 휴대폰을 맥에 등록한 뒤 Google 계정을 연결해 주세요.',
            action: () => _settings(target),
            label: 'Gemini 연결 설정',
          ),
        );
      }
      return;
    }
    try {
      final ask = switch (target) {
        ChatProvider.gemini => widget.desk.geminiAnswer,
        ChatProvider.openclaw => widget.desk.openclawAnswer,
        ChatProvider.hub => widget.desk.hubAnswer,
        _ => widget.desk.chatAnswer,
      };
      final answer = await ask(
        topic: next,
        intent: intent,
        selection: selection,
        journey: journey == null
            ? null
            : {
                'origin': journey.origin,
                'destination': journey.destination,
                'day': journey.day,
                'start': journey.start,
                'end': journey.end,
              },
      );
      if (mounted && id == generation && answer.trim().isNotEmpty) {
        _add(_Line(target.label, answer));
      }
    } on Exception catch (failure) {
      if (mounted && id == generation) {
        final limit =
            failure is Problem &&
            failure.status == 429 &&
            failure.message.contains('한도');
        final zeroCostLocked =
            failure is Problem &&
            failure.status == 403 &&
            failure.message.contains('zero_cost_lock');
        final sourceChanged =
            failure is Problem &&
            failure.status == 409 &&
            failure.message.contains('공식 목록');
        _add(
          _Line(
            limit ? target.label : '포비',
            failure is Problem
                ? failure.message
                : isNetworkError(failure)
                ? describeNetworkError(
                    failure,
                    host: widget.desk.serverPureHost,
                  )
                : '${target.label} 답변을 받지 못했어요. 맥 연결을 확인해 주세요.',
            action: sourceChanged
                ? null
                : zeroCostLocked
                ? () => _openAiMcpHub(initialTab: 0)
                : limit && target == ChatProvider.chatgpt
                ? _usage
                : () => _settings(target),
            label: zeroCostLocked
                ? '무료 AI 허브 열기'
                : limit
                ? _limitActionLabel(target)
                : sourceChanged
                ? null
                : '${target.label} 연결 확인',
            rail: sourceChanged && next == 'rail',
          ),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        title: const Text(
          '포비 대화',
          style: TextStyle(fontWeight: FontWeight.w700),
        ),
        actions: [
          TextButton.icon(
            onPressed: sending ? null : _chooseProvider,
            icon: const Icon(Icons.expand_more_rounded, size: 18),
            label: const Text('AI 선택'),
          ),
          const SizedBox(width: 6),
        ],
      ),
      body: SafeArea(
        top: false,
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 660),
            child: Column(
              children: [
                if (_buildUrgentReadyBanner() case final urgentBanner?) urgentBanner,
                if (_buildBriefingBanner() case final banner?) banner,
                Expanded(
                  child: lines.isEmpty
                      ? ListView(
                          padding: const EdgeInsets.fromLTRB(20, 10, 20, 8),
                          children: [
                            Row(
                              crossAxisAlignment: CrossAxisAlignment.center,
                              children: [
                                const Mark.briefing(
                                  key: ValueKey('chat-empty-mascot'),
                                  size: 44,
                                ),
                                const SizedBox(width: 12),
                                Expanded(
                                  child: Semantics(
                                    header: true,
                                    child: Text(
                                      _greetingHeadline,
                                      style: const TextStyle(
                                        fontSize: 26,
                                        letterSpacing: -1.0,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                  ),
                                ),
                              ],
                            ),
                            const SizedBox(height: 6),
                            AssistantPrompt(
                              widget.desk.paired
                                  ? '오늘 도와드릴 일이 있나요? 식당 빈자리·예약, 기차표, 장보기부터 일반 대화까지 편하게 말씀해 주세요.'
                                  : '오늘 도와드릴 일이 있나요? 식당·기차표·공모전을 바로 돕고, 내 맥을 연결하면 AI 비서 대화와 장보기도 함께할 수 있어요.',
                            ),
                            Wrap(
                              spacing: 6,
                              runSpacing: 2,
                              children: [
                                ActionChip(
                                  visualDensity: VisualDensity.compact,
                                  avatar: const Icon(
                                    Icons.restaurant_outlined,
                                    size: 17,
                                  ),
                                  label: const Text('서울 식당 빈자리 예약'),
                                  onPressed: () =>
                                      _send('서울 식당 빈자리 보고 예약해줘'),
                                ),
                                ActionChip(
                                  visualDensity: VisualDensity.compact,
                                  avatar: const Icon(
                                    Icons.open_in_browser_outlined,
                                    size: 17,
                                  ),
                                  label: const Text('맥 Chrome 웹 예약'),
                                  onPressed: () => _openWebSession(),
                                ),
                                ActionChip(
                                  visualDensity: VisualDensity.compact,
                                  avatar: const Icon(
                                    Icons.directions_bus_filled_outlined,
                                    size: 17,
                                  ),
                                  label: const Text('고속·시외버스 예매'),
                                  onPressed: () => _openBusBooking(''),
                                ),
                                ActionChip(
                                  visualDensity: VisualDensity.compact,
                                  avatar: const Icon(
                                    Icons.event_available_outlined,
                                    size: 17,
                                  ),
                                  label: const Text('예약·응모'),
                                  onPressed: () => _send('예약·응모 준비해 줘'),
                                ),
                                ActionChip(
                                  key: const ValueKey('explore-sheet-chip'),
                                  visualDensity: VisualDensity.compact,
                                  avatar: const Icon(
                                    Icons.explore_outlined,
                                    size: 17,
                                  ),
                                  label: const Text('둘러보기'),
                                  onPressed: _openExploreSheet,
                                ),
                                if (widget.desk.paired) ...[
                                  ActionChip(
                                    key: const ValueKey('home-ai-mcp-hub-chip'),
                                    visualDensity: VisualDensity.compact,
                                    avatar: const Icon(
                                      Icons.hub_outlined,
                                      size: 17,
                                    ),
                                    label: const Text('AI·MCP 허브'),
                                    onPressed: () => _openAiMcpHub(),
                                  ),
                                  ActionChip(
                                    key: const ValueKey('home-ceo-delegate-chip'),
                                    visualDensity: VisualDensity.compact,
                                    avatar: const Icon(
                                      Icons.bolt_outlined,
                                      size: 17,
                                    ),
                                    label: const Text('대표 위임·야간'),
                                    onPressed: () => _openAiMcpHub(initialTab: 4),
                                  ),
                                  ActionChip(
                                    key: const ValueKey('mini-apps-vault-chip'),
                                    visualDensity: VisualDensity.compact,
                                    avatar: const Icon(
                                      Icons.widgets_outlined,
                                      size: 17,
                                    ),
                                    label: const Text('미니앱 보관함'),
                                    onPressed: () => _openMiniAppsVault(),
                                  ),
                                  for (final pinned in _pinnedMiniApps.take(2))
                                    ActionChip(
                                      key: ValueKey('pinned-miniapp-chip-${pinned['id']}'),
                                      visualDensity: VisualDensity.compact,
                                      avatar: const Icon(
                                        Icons.push_pin_outlined,
                                        size: 16,
                                      ),
                                      label: Text(
                                        '${pinned['title'] ?? '미니앱'}',
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                      ),
                                      onPressed: () => _openPinnedMiniApp(pinned),
                                    ),
                                ],
                                if (widget.onTasks != null &&
                                    widget.desk.paired)
                                  ActionChip(
                                    visualDensity: VisualDensity.compact,
                                    avatar: const Icon(
                                      Icons.inbox_outlined,
                                      size: 17,
                                    ),
                                    label: const Text('작업함'),
                                    onPressed: widget.onTasks,
                                  ),
                                if (widget.onDevices != null &&
                                    !widget.desk.paired)
                                  ActionChip(
                                    visualDensity: VisualDensity.compact,
                                    avatar: const Icon(
                                      Icons.link_rounded,
                                      size: 17,
                                    ),
                                    label: const Text('내 맥에 연결하기'),
                                    onPressed: widget.onDevices,
                                  ),
                              ],
                            ),
                            const SizedBox(height: 6),
                            for (final option
                                in <(IconData, String, VoidCallback)>[
                                  (
                                    Icons.search_rounded,
                                    productSearchTitle,
                                    () => _productSearch(''),
                                  ),
                                  (
                                    Icons.compare_arrows_rounded,
                                    widget.desk.paired &&
                                            widget
                                                    .desk
                                                    .pendingShopComparisonKey !=
                                                null
                                        ? '쇼핑 비교 접수 다시 확인'
                                        : '쿠팡·토스쇼핑 상품 비교',
                                    () => _comparison(''),
                                  ),
                                  if (widget.desk.paired &&
                                      widget.desk.lastShopComparison != null)
                                    (
                                      Icons.history,
                                      '지난 비교 결과',
                                      () => _comparison('', reopen: true),
                                    )
                                  else
                                    (
                                      Icons.train_outlined,
                                      '내일 오전 서울에서 부산 가는 열차',
                                      () => _send('내일 오전 서울에서 부산 가는 열차'),
                                    ),
                                ])
                              Align(
                                alignment: Alignment.centerRight,
                                child: Padding(
                                  padding: const EdgeInsets.only(top: 5),
                                  child: OutlinedButton.icon(
                                    style: OutlinedButton.styleFrom(
                                      foregroundColor: ink,
                                      minimumSize: const Size(48, 48),
                                      side: const BorderSide(color: line),
                                      shape: const RoundedRectangleBorder(
                                        borderRadius: BorderRadius.only(
                                          topLeft: Radius.circular(18),
                                          topRight: Radius.circular(18),
                                          bottomLeft: Radius.circular(18),
                                          bottomRight: Radius.circular(4),
                                        ),
                                      ),
                                    ),
                                    icon: Icon(
                                      option.$1,
                                      size: 18,
                                      color: brandBlue,
                                    ),
                                    label: Text(option.$2),
                                    onPressed: option.$3,
                                  ),
                                ),
                              ),
                            Align(
                              alignment: Alignment.centerRight,
                              child: TextButton.icon(
                                onPressed: _tools,
                                icon: const Icon(Icons.add_rounded),
                                label: const Text('다른 부탁 고르기'),
                              ),
                            ),
                          ],
                        )
                      : Builder(
                          builder: (_) {
                            final lastUserIdx = lines.lastIndexWhere(
                              (entry) => entry.author == '나',
                            );
                            return ListView.builder(
                              controller: scroll,
                              padding: const EdgeInsets.fromLTRB(18, 14, 18, 12),
                              itemCount: lines.length,
                              itemBuilder: (_, i) {
                                final l = lines[i], mine = l.author == '나';
                                final isPriorTurn = !mine && i < lastUserIdx;
                                final priorBtnStyle = isPriorTurn
                                    ? TextButton.styleFrom(
                                        foregroundColor: dim,
                                        minimumSize: const Size(48, 44),
                                      )
                                    : null;
                            return Align(
                              key: ObjectKey(l),
                              alignment: mine
                                  ? Alignment.centerRight
                                  : Alignment.centerLeft,
                              child: Container(
                                margin: const EdgeInsets.only(bottom: 13),
                                padding: const EdgeInsets.all(13),
                                decoration: BoxDecoration(
                                  color: mine ? blueTint : paper,
                                  borderRadius: BorderRadius.circular(14),
                                ),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Text(
                                      l.author,
                                      style: const TextStyle(
                                        color: brandBlue,
                                        fontSize: 12,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                    const SizedBox(height: 4),
                                    if (l.comparison != null)
                                      l.comparison!
                                    else
                                      SelectableText(
                                        l.text,
                                        style: const TextStyle(
                                          color: ink,
                                          fontSize: 15,
                                          height: 1.5,
                                        ),
                                      ),
                                    if (l.action != null) ...[
                                      if (isPriorTurn)
                                        const Padding(
                                          padding: EdgeInsets.only(top: 6),
                                          child: Row(
                                            mainAxisSize: MainAxisSize.min,
                                            children: [
                                              Icon(
                                                Icons.history_rounded,
                                                size: 13,
                                                color: dim,
                                              ),
                                              SizedBox(width: 4),
                                              Text(
                                                '이전 대화',
                                                style: TextStyle(
                                                  color: dim,
                                                  fontSize: 11,
                                                  fontWeight: FontWeight.w600,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                      Wrap(
                                        spacing: 4,
                                        children: [
                                          TextButton(
                                            style: priorBtnStyle,
                                            onPressed: sending
                                                ? null
                                                : l.action,
                                            child: Text(l.label!),
                                          ),
                                          if (l.secondAction != null)
                                            TextButton(
                                              style: priorBtnStyle,
                                              onPressed: sending
                                                  ? null
                                                  : l.secondAction,
                                              child: Text(l.secondLabel!),
                                            ),
                                        ],
                                      ),
                                    ],
                                    if (l.rail) ...[
                                      if (isPriorTurn && l.action == null)
                                        const Padding(
                                          padding: EdgeInsets.only(top: 6),
                                          child: Row(
                                            mainAxisSize: MainAxisSize.min,
                                            children: [
                                              Icon(
                                                Icons.history_rounded,
                                                size: 13,
                                                color: dim,
                                              ),
                                              SizedBox(width: 4),
                                              Text(
                                                '이전 대화',
                                                style: TextStyle(
                                                  color: dim,
                                                  fontSize: 11,
                                                  fontWeight: FontWeight.w600,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                      RailBookingEntry(
                                        desk: widget.desk,
                                        initialOrigin: l.railJourney?.origin ??
                                            l.railPrefill?.origin,
                                        initialDestination:
                                            l.railJourney?.destination ??
                                            l.railPrefill?.destination,
                                        initialDay: l.railJourney?.day ??
                                            l.railPrefill?.day,
                                        initialStart: l.railJourney?.start ??
                                            l.railPrefill?.start,
                                        initialEnd: l.railJourney?.end ??
                                            l.railPrefill?.end,
                                        note: l.railPrefill == null
                                            ? null
                                            : railPrefillNote(l.railPrefill!),
                                        requireExplicitPick:
                                            l.railJourney == null,
                                      ),
                                    ],
                                  ],
                                ),
                              ),
                            );
                          },
                            );
                          },
                        ),
                ),
                if (plan || provider == ChatProvider.gemini || provider == ChatProvider.openclaw || provider == ChatProvider.hub)
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Row(
                          children: [
                            Icon(
                              plan
                                  ? Icons.check_circle_outline
                                  : Icons.chat_bubble_outline,
                              size: 14,
                              color: brandBlue,
                            ),
                            const SizedBox(width: 5),
                            Expanded(
                              child: Text(
                                provider == ChatProvider.chatgpt
                                    ? 'ChatGPT 플랜 사용 중'
                                    : checking
                                    ? '${provider.label} 연결 확인 중'
                                    : plan && widget.desk.paired
                                    ? _withPlanLabel(
                                        '${provider.label} 계정 연결됨',
                                        provider == ChatProvider.gemini
                                            ? widget.desk.geminiPlanLabel
                                            : null,
                                      )
                                    : planProblem != null
                                    ? '${provider.label} 연결 확인 필요'
                                    : widget.desk.paired
                                    ? '${provider.label} 연결 필요'
                                    : '${provider.label} · 맥 등록 전',
                                style: const TextStyle(color: dim, fontSize: 12),
                              ),
                            ),
                            if (provider == ChatProvider.chatgpt)
                              TextButton(
                                onPressed: _usage,
                                child: const Text('사용량'),
                              )
                            else
                              TextButton(
                                onPressed: sending
                                    ? null
                                    : () => _settings(provider),
                                child: Text(plan ? '계정·사용량' : '연결 설정'),
                              ),
                          ],
                        ),
                        if (widget.desk.paired && (plan || provider == ChatProvider.hub))
                          Padding(
                            padding: const EdgeInsets.only(bottom: 4),
                            child: Wrap(
                              spacing: 8,
                              runSpacing: 4,
                              crossAxisAlignment: WrapCrossAlignment.center,
                              children: [
                                FilterChip(
                                  key: const ValueKey('free-chat-toggle'),
                                  label: Text(
                                    freeChat ? '일반 대화 켜짐' : '일반 대화',
                                  ),
                                  selected: freeChat,
                                  onSelected: sending ? null : _setFreeChat,
                                ),
                                if (freeChat)
                                  const Text(
                                    '금융·개인정보는 기기에서 차단해요',
                                    style: TextStyle(color: dim, fontSize: 12),
                                  ),
                              ],
                            ),
                          ),
                      ],
                    ),
                  ),
                if (sending) const LinearProgressIndicator(minHeight: 2),
                if (planProblem != null && lines.isEmpty)
                  Text(planProblem!, style: const TextStyle(color: dim)),
                Padding(
                  padding: const EdgeInsets.fromLTRB(14, 8, 14, 12),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      IconButton(
                        tooltip: '부탁 고르기',
                        onPressed: sending ? null : _tools,
                        icon: const Icon(
                          Icons.add_circle_outline,
                          color: brandBlue,
                        ),
                      ),
                      Expanded(
                        child: TextField(
                          focusNode: widget.composerFocus,
                          enableIMEPersonalizedLearning: false,
                          controller: input,
                          minLines: 1,
                          maxLines: 4,
                          maxLength: 700,
                          textInputAction: TextInputAction.send,
                          onSubmitted: _send,
                          decoration: InputDecoration(
                            hintText: _voice.listening
                                ? (_voice.onDevice ? '듣고 있어요… (온디바이스 인식)' : '듣고 있어요…')
                                : freeChat && plan
                                ? '${provider.label}와 일반 대화하기'
                                : !widget.desk.paired && !plan
                                ? '$_assistantName에게 부탁하기'
                                : '${provider.label}에게 물어보기',
                            hintMaxLines: 1,
                            hintStyle: const TextStyle(fontSize: 13.5, color: dim),
                            counterText: '',
                          ),
                        ),
                      ),
                      const SizedBox(width: 4),
                      IconButton(
                        key: const ValueKey('chat-voice-mic'),
                        tooltip: _voice.listening ? '음성 입력 멈추기' : '음성으로 입력',
                        onPressed: sending ? null : _toggleVoiceInput,
                        icon: Icon(
                          _voice.listening ? Icons.mic : Icons.mic_none_rounded,
                          color: _voice.listening ? brandBlue : dim,
                        ),
                      ),
                      const SizedBox(width: 4),
                      IconButton.filled(
                        tooltip: '메시지 보내기',
                        onPressed: sending ? null : () => _send(input.text),
                        icon: const Icon(Icons.arrow_upward_rounded),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _PlanPage extends StatefulWidget {
  const _PlanPage({
    required this.desk,
    required this.provider,
    required this.open,
  });
  final Desk desk;
  final ChatProvider provider;
  final Future<void> Function(String url) open;
  @override
  State<_PlanPage> createState() => _PlanPageState();
}

class _PlanPageState extends State<_PlanPage> {
  bool? active;
  bool busy = false;
  String? message;
  bool get gemini => widget.provider == ChatProvider.gemini;
  bool get openclaw => widget.provider == ChatProvider.openclaw;
  String get name => widget.provider.label;
  String? get currentSession => widget.desk.paired
      ? '${widget.desk.serverHost}/${widget.desk.deviceId}'
      : null;
  String? session;
  int generation = 0;
  @override
  void initState() {
    super.initState();
    session = currentSession;
    if (widget.desk.paired) unawaited(check());
    widget.desk.addListener(_changed);
  }

  @override
  void dispose() {
    widget.desk.removeListener(_changed);
    super.dispose();
  }

  void _changed() {
    if (mounted && session != currentSession) {
      setState(() {
        generation++;
        session = currentSession;
        active = null;
        busy = false;
        message = null;
      });
      if (session != null) unawaited(check());
    }
  }

  Future<void> _run(Future<(bool?, String)> Function() operation) async {
    if (busy || !widget.desk.paired) return;
    final id = ++generation;
    setState(() {
      busy = true;
      message = null;
    });
    try {
      final result = await operation().timeout(const Duration(seconds: 20));
      if (mounted && id == generation) {
        setState(() {
          active = result.$1;
          message = result.$2;
        });
      }
    } on Problem catch (problem) {
      if (mounted && id == generation) {
        setState(() {
          active = null;
          message = problem.message;
        });
      }
    } on Exception {
      if (mounted && id == generation) {
        setState(() {
          active = null;
          message = '맥에서 요청을 처리하지 못했어요. 맥 연결을 확인한 뒤 상태를 다시 확인해 주세요.';
        });
      }
    } finally {
      if (mounted && id == generation) setState(() => busy = false);
    }
  }

  Future<void> check() => _run(() async {
    final loggedIn = openclaw
        ? await widget.desk.openclawPlanStatus()
        : gemini
        ? await widget.desk.geminiPlanStatus()
        : await widget.desk.chatPlanStatus();
    return (
      loggedIn,
      loggedIn
          ? '포비 대화로 돌아가 공개 자료를 물으면 $name 답변을 받을 수 있어요.'
          : openclaw
          ? '소유자 맥에서 OpenClaw 게이트웨이가 실행 중인지 확인해 주세요.'
          : gemini
          ? '소유자 맥에서 Google 계정으로 로그인해 주세요.'
          : '소유자 맥에서 ChatGPT 계정으로 로그인해 주세요.',
    );
  });

  Future<void> connect() => _run(() async {
    if (openclaw) {
      await widget.desk.connectOpenclawPlan();
      final ok = await widget.desk.openclawPlanStatus();
      return (
        ok,
        ok
            ? '소유자 맥의 OpenClaw 상시 에이전트와 연결됐어요.'
            : '맥에서 OpenClaw 게이트웨이 상태를 다시 확인해 주세요.',
      );
    } else if (gemini) {
      await widget.desk.connectGeminiPlan();
    } else {
      await widget.desk.connectChatPlan();
    }
    return (false, '소유자 맥의 브라우저에서 로그인을 마친 뒤 아래에서 연결 상태를 다시 확인해 주세요.');
  });

  Future<void> disconnect() async {
    final before = generation;
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('$name 연결을 해제할까요?'),
        content: Text(
          '소유자 맥의 포비에서 $name 연결을 해제해요. 공개 자료 조회는 기기에서 계속 사용할 수 있어요.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('취소'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('연결 해제'),
          ),
        ],
      ),
    );
    if (yes != true || !mounted || before != generation) return;
    await _run(() async {
      if (openclaw) {
        await widget.desk.disconnectOpenclawPlan();
      } else if (gemini) {
        await widget.desk.disconnectGeminiPlan();
      } else {
        await widget.desk.disconnectChatPlan();
      }
      return (false, '포비에서 $name 연결을 해제했어요.');
    });
  }

  @override
  Widget build(BuildContext context) {
    final paired = widget.desk.paired;
    final state = !paired
        ? '맥 등록 전'
        : active == true
        ? _withPlanLabel('연결됨', gemini ? widget.desk.geminiPlanLabel : null)
        : active == false
        ? (openclaw ? '연결 필요' : '로그인 필요')
        : '연결 확인 필요';
    return Scaffold(
      appBar: AppBar(title: Text('$name 연결')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(20, 18, 20, 28),
          children: [
            Text(
              openclaw
                  ? '내 맥의 OpenClaw 연결'
                  : gemini
                  ? '내 Google 계정으로 대화하기'
                  : '내 ChatGPT 플랜',
              style: const TextStyle(fontSize: 25, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 10),
            Text(
              state,
              style: const TextStyle(
                color: brandBlue,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 14),
            Text(
              openclaw
                  ? '소유자 맥에서 실행 중인 OpenClaw 게이트웨이를 포비 대화에 연결해 장기 기억·단골 노선 맥락을 함께 활용해요.'
                  : gemini
                  ? '소유자 맥에서 Google Antigravity에 로그인하면 이 채팅에서 Gemini가 답해요. 포비는 질문의 종류와 공개 자료만 Gemini에 보내요. 카드·보험은 휴대폰 전용 화면에서 확인해요.'
                  : '소유자 맥에서 ChatGPT 계정을 연결하면 쇼핑·공모전·열차의 공개 자료로 답변을 받을 수 있어요. ChatGPT에 보내는 내용은 정해진 질문 유형과 공개 자료로 제한해요.',
              style: const TextStyle(height: 1.5),
            ),
            const SizedBox(height: 10),
            Text(
              openclaw
                  ? 'OpenClaw가 설치되지 않은 오픈소스 환경에서는 Gemini 또는 ChatGPT 모드를 그대로 사용할 수 있어요.'
                  : gemini
                  ? '답변은 Google 계정의 Antigravity 플랜 한도를 사용해요. 한도 초과 시 추가 사용을 켜 두었다면 AI 크레딧이 차감될 수 있어요. 맥의 Antigravity 계정 설정에서 한도와 추가 사용 설정을 확인해 주세요.'
                  : '답변을 받으면 ChatGPT 구독 사용량에 반영돼요. 남은 한도와 재설정 시각은 계정에서 확인해 주세요.',
              style: const TextStyle(color: dim, height: 1.5),
            ),
            if (busy)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: LinearProgressIndicator(),
              ),
            if (!paired)
              const Padding(
                padding: EdgeInsets.only(top: 14),
                child: Note('홈에서 먼저 이 휴대폰을 맥에 등록해 주세요.'),
              ),
            if (message != null && paired)
              Padding(
                padding: const EdgeInsets.only(top: 14),
                child: Note(message!),
              ),
            if (paired) ...[
              const SizedBox(height: 12),
              if (active != true)
                FilledButton(
                  onPressed: busy ? null : connect,
                  child: Text(
                    openclaw
                        ? '맥의 OpenClaw 연결하기'
                        : gemini
                        ? '맥에서 Google 로그인'
                        : 'ChatGPT로 계속하기',
                  ),
                ),
              const SizedBox(height: 8),
              OutlinedButton(
                onPressed: busy ? null : check,
                child: const Text('연결 상태 다시 확인'),
              ),
            ],
            if (!gemini && !openclaw)
              TextButton.icon(
                onPressed: () =>
                    widget.open('https://chatgpt.com/settings/usage'),
                icon: const Icon(Icons.open_in_new),
                label: const Text('ChatGPT 사용량 열기'),
              ),
            if (paired && active == true)
              TextButton(
                onPressed: busy ? null : disconnect,
                child: Text('$name 연결 해제'),
              ),
          ],
        ),
      ),
    );
  }
}

class _ExploreSheet extends StatefulWidget {
  const _ExploreSheet({
    required this.paired,
    required this.initialTone,
    required this.initialName,
    required this.onSavePrefs,
  });

  final bool paired;
  final String initialTone;
  final String initialName;
  final Future<void> Function(String tone, String name) onSavePrefs;

  @override
  State<_ExploreSheet> createState() => _ExploreSheetState();
}

class _ExploreSheetState extends State<_ExploreSheet> {
  late String _tone = widget.initialTone;
  late final _nameCtrl = TextEditingController(text: widget.initialName);
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(
          20,
          18,
          20,
          20 + MediaQuery.viewInsetsOf(context).bottom,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              '둘러보기 · 추천 부탁 예시',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 6),
            const Text(
              '처음 사용하실 때는 아래 카드 중 하나를 눌러 바로 맡겨 보세요.',
              style: TextStyle(color: dim, fontSize: 13),
            ),
            const SizedBox(height: 12),
            for (final starter in const <(String, String)>[
              ('🤖 무료 AI · MCP 연결 · 사양 가이드 열기', '__open_ai_mcp_hub__'),
              ('🚌 고속·시외버스 예매 · 배차 감시', '고속·시외버스 예매 화면 열어 줘'),
              ('🛒 예산 3만 원 집들이 장바구니 준비', '오늘의집에서 3만 원 이하 집들이 선물 후보 찾아서 장바구니 준비해 줘. 결제 전 확인해 줘'),
              ('🍽 강남역 저녁 모임 식당 빈자리', '이번 주 금요일 저녁 7시 강남역 4명 식당 빈자리 확인해 줘'),
              ('🔁 매일 아침 8시 브리핑 루틴', '내일 오전 서울에서 부산 가는 열차'),
            ])
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: OutlinedButton(
                  onPressed: () => Navigator.pop(context, starter.$2),
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: Text(starter.$1),
                  ),
                ),
              ),
            if (widget.paired) ...[
              const Divider(height: 22),
              const Text(
                '비서 말투 · 호칭 설정',
                style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                children: [
                  ChoiceChip(
                    label: const Text('존댓말'),
                    selected: _tone == 'polite',
                    onSelected: (_) => setState(() => _tone = 'polite'),
                  ),
                  ChoiceChip(
                    label: const Text('친근한 말투'),
                    selected: _tone == 'friendly',
                    onSelected: (_) => setState(() => _tone = 'friendly'),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      key: const ValueKey('explore-assistant-name'),
                      controller: _nameCtrl,
                      enabled: !_saving,
                      maxLength: 16,
                      decoration: const InputDecoration(
                        labelText: '비서 별명',
                        counterText: '',
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    key: const ValueKey('explore-save-prefs'),
                    onPressed: _saving
                        ? null
                        : () async {
                            setState(() {
                              _saving = true;
                              _error = null;
                            });
                            try {
                              await widget.onSavePrefs(_tone, _nameCtrl.text.trim());
                              if (context.mounted) Navigator.pop(context);
                            } on Problem catch (e) {
                              if (mounted) {
                                setState(() {
                                  _saving = false;
                                  _error = e.message;
                                });
                              }
                            } catch (_) {
                              if (mounted) {
                                setState(() {
                                  _saving = false;
                                  _error = '설정을 저장하지 못했어요.';
                                });
                              }
                            }
                          },
                    child: const Text('저장'),
                  ),
                ],
              ),
              if (_error != null) ...[
                const SizedBox(height: 6),
                Text(
                  _error!,
                  style: TextStyle(color: Theme.of(context).colorScheme.error, fontSize: 12),
                ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
