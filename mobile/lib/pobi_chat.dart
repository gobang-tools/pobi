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
import 'creator_connection.dart';
import 'event_chat_cards.dart';
import 'dacon_entry.dart';
import 'creative_entry.dart';
import 'dining_booking.dart';
import 'dining_agent.dart';
import 'popular_products.dart';
import 'desk.dart';
import 'design.dart';
import 'mini_apps_page.dart';
import 'rail_booking.dart';
import 'repurchase.dart';
import 'grocery_entry.dart';
import 'request_text.dart';
import 'product_search_chat.dart';
import 'shopping_rankings.dart';
import 'shop_comparison_chat.dart';
import 'voice_composer.dart';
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
    this.comparison,
  });
  final String author, text;
  final Future<void> Function()? action, secondAction;
  final String? label, secondLabel;
  final bool rail;
  final _Journey? railJourney;
  final Widget? comparison;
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
  static final _sensitive = RegExp(
    r'비밀번호|연락처|주민번호|주민등록|인증번호|비밀|이메일|문자메시지|내문자|카드번호|[\w.+-]+@[\w.-]+|\d{7}|010[- ]?\d{4}',
  );
  static final _freeSensitive = <RegExp>[
    RegExp(
      r'비밀번호|패스워드|주민번호|주민등록|인증번호|보안카드|카드번호|계좌번호|통장번호|'
      r'여권번호|연락처|카드\s*혜택|보유\s*카드|내\s*카드|내\s*보험|보험료|계좌\s*잔액|'
      r'\b(?:cvv|cvc|otp)\b',
      caseSensitive: false,
    ),
    RegExp(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
    RegExp(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    RegExp(r'(?<!\d)0(?:2|[3-6]\d)[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    RegExp(r'(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)'),
    RegExp(r'(?<!\d)(?:\d[- ]?){13,}(?!\d)'),
    RegExp(
      r'(?:sk-[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[po]_[A-Za-z0-9]{20,}|'
      r'xox[baprs]-[A-Za-z0-9-]{10,}|BEGIN [A-Z ]*PRIVATE KEY)',
    ),
  ];

  bool _isFreeBlocked(String text) {
    final compact = text.replaceAll(RegExp(r'\s+'), '');
    return _finance.hasMatch(compact) ||
        _freeSensitive.any((pattern) => pattern.hasMatch(text));
  }
  static final _transaction = RegExp(
    '결제|구매해|사줘|주문해|신청해|지원해|접수해|예약해|예매해|예매좀|예약좀|취소해|전달해|보내줘|제출해',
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

  Future<void> _openMiniAppsVault({String initialPrompt = ''}) {
    final providerId = switch (provider) {
      ChatProvider.chatgpt => 'chatgpt',
      ChatProvider.openclaw => 'openclaw',
      _ => 'gemini',
    };
    return _openEntryPage(
      MiniAppsVaultPage(
        desk: widget.desk,
        initialPrompt: initialPrompt,
        provider: providerId,
        onVaultChanged: _loadPinnedMiniApps,
      ),
    );
  }

  Future<void> _openPinnedMiniApp(Json app) => _openEntryPage(
    MiniAppRunnerPage(
      desk: widget.desk,
      initialApp: app,
      onUpdated: _loadPinnedMiniApps,
    ),
  );

  Future<void> _dismissBriefing() async {
    setState(() => _briefing = null);
    try {
      await widget.desk.dismissBriefing();
    } catch (_) {}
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
    if (mounted && selectedStarter != null && selectedStarter.isNotEmpty) {
      await _send(selectedStarter);
    }
  }

  Widget? _buildUrgentReadyBanner() {
    if (!widget.desk.paired || _briefing == null) return null;
    final urgent = (_briefing!['urgent_ready'] as List?)?.cast<Json>() ?? const <Json>[];
    final watches = _briefing!['watches'];
    final readyCount = watches is Map ? (watches['ready_for_approval'] as int?) ?? 0 : 0;
    final conflicts = (_briefing!['conflicts'] as List?)?.cast<Json>() ?? const <Json>[];
    if (urgent.isEmpty && readyCount <= 0 && conflicts.isEmpty) return null;
    final first = urgent.isNotEmpty ? urgent.first : null;
    final site = (first?['site'] as String?) ?? 'kobus';
    final title = (first?['title'] as String?) ?? '승인 대기 중인 예약·감시 $readyCount건이 있어요.';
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
      color: blueTint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: blueHighlight),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 10, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.wb_sunny_outlined, color: brandBlue, size: 18),
                const SizedBox(width: 6),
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
                  onPressed: Desk.openFinanceDocuments,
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
        freeChat = active && !_userDisabledFreeChat;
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

  void _add(_Line line) {
    if (!mounted) return;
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
      if (next == ChatProvider.chatgpt || next == ChatProvider.openclaw) {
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

  static final _nonRailDomain = RegExp(
    r'영화|콘서트|뮤지컬|공연|야구|전시|cgv|인터파크|yes24|메가박스|롯데시네마|쿠팡|컬리|네이버|토스|식당|맛집|캐치테이블|숙소|호텔|항공|비행기|바지|치마|옷|신발|날씨|비오|회의|알람',
    caseSensitive: false,
  );
  static final _railFollowUpCue = RegExp(
    r'기차|열차|ktx|srt|코레일|좌석|입석|구포|수원|출발|도착|착석|호차|일반실|특실|시간|짧은|빠른',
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
    final relative = RegExp('오늘|내일|모레').firstMatch(compact)?[0];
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
          : relative == '내일'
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
    } on Exception catch (failure) {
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
          );
        },
      ),
    );
  }

  Future<void> _openDiningAgent(String text, {bool history = false}) {
    final owner = currentSession;
    final details = diningRequestDetails(text, agent: true);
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
            initialQuery: details.venue,
            initialDate: details.day,
            initialParty: details.party,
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
        _finance.hasMatch(compact) ||
        _sensitive.hasMatch(compact) ||
        rail.hasMatch(compact) ||
        isDiningBookingRequest(text) ||
        useDiningAgent(text) ||
        isBusBookingRequest(text) ||
        RegExp(r'인기|순위|베스트|랭킹|장보기|장바구니|토스\s*쇼핑|공모전|데이콘').hasMatch(compact)) {
      return null;
    }
    final isEventWord = RegExp(r'응모|경품|체험단|추첨|선착순|팝업|티켓팅|행사|이벤트').hasMatch(compact);
    final isProductCue = RegExp(r'최저가|가격\s*비교|배송비|드라이기|에센스|제품|상품|사줘|구매').hasMatch(text);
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
      '기차|열차|기차표|승차권|코레일|ktx|srt|시간표|(?:서울|부산|동대구|대전)역?(?:에서|→)(?:서울|부산|동대구|대전)',
      caseSensitive: false,
    );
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
          _add(
            _Line(
              '포비 · 웹 에이전트',
              '맥의 격리된 전용 Chrome 프로필에서 사이트를 열고 원격으로 승인할 수 있어요.',
              label: '맥 전용 Chrome에서 열기',
              action: () => _openWebSession(
                site: isCatchTableRequest(text) ? 'catchtable' : 'naver_booking',
                query: diningRequestDetails(text, agent: true).venue,
              ),
            ),
          );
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
      _add(
        _Line(
          '포비 · 버스',
          '${parsed.origin} → ${parsed.destination} · ${parsed.date} (${parsed.weekday}) ${parsed.time} 조건으로 준비했어요. 맥 전용 Chrome 자동 탐색이나 티머니GO 조건 복사로 바로 이어갈 수 있어요.',
          label: '단골 버스 예매 열기',
          action: () => _openBusBooking(text),
          secondLabel: widget.desk.paired ? '맥 전용 Chrome에서 열기' : null,
          secondAction: widget.desk.paired
              ? () => _openWebSession(
                    site: parsed.site,
                    query: '${parsed.origin} ${parsed.destination}',
                    goal: _clipGoal(text),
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
    final artwork = RegExp('포스터|출품|작품|서약서|이메일.*공모전|공모전.*메일').hasMatch(compact);
    if (RegExp('제출|재출|출품|응모|접수|보내').hasMatch(compact) &&
        (dacon || artwork || compact.contains('공모전'))) {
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
        !_finance.hasMatch(compact) &&
        !_sensitive.hasMatch(compact) &&
        RegExp(
          r'미니앱|(?:체크리스트|더치페이|정산|n빵|계산기|트래커).*(?:만들|제작|열어)',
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
        final isVaultOnly = RegExp(r'보관함|목록|열어').hasMatch(compact) &&
            !RegExp(r'만들|제작').hasMatch(compact);
        _add(
          _Line(
            '포비 · 미니앱',
            isVaultOnly
                ? '저장해 둔 나만의 오프라인 미니앱 보관함을 열 수 있어요.'
                : '네트워크나 스크립트 없이 내 폰과 맥 안에서 바로 쓰는 맞춤 미니앱을 만들 준비가 됐어요.',
            label: isVaultOnly ? '미니앱 보관함 열기' : '미니앱 만들기 열기',
            action: () => _openMiniAppsVault(initialPrompt: isVaultOnly ? '' : _clipGoal(text)),
          ),
        );
      }
      return;
    }
    final naverHub = _detectNaverHubRoute(text, compact, rail);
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
    final event = RegExp(
      '응모|경품|체험단|추첨|선착순|예약|이벤트|티켓팅|팝업스토어|내신청|신청내역|신청현황|접수내역',
    );
    if (event.hasMatch(compact) &&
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
    if (_finance.hasMatch(compact) || request?.$1 == 'finance_portfolio') {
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
    if (RegExp('콘텐츠보관함|저장한글|릴스대본|블로그글|콘텐츠초안').hasMatch(compact)) {
      await _toolResponse(
        '내 맥에 저장한 글을 볼까요?',
        '콘텐츠 보관함',
        () => CreatorConnectionPage.open(context),
      );
      return;
    }
    if (RegExp('관심상품|관심어|찜한상품|저장한상품').hasMatch(compact)) {
      await _toolResponse(
        '어떤 관심 상품을 살펴볼까요?',
        '인기 상품',
        () => openShoppingInterests(context, catalog: widget.catalog),
      );
      return;
    }
    final repeat = GroceryRepeatRequest.parse(text);
    if (repeat != null || RegExp('장바구니|장보기|새벽배송|장본금액|장본기록').hasMatch(compact)) {
      _changeTopic(null);
      Future<void> open() => openGrocery(context, widget.desk, repeat: repeat);
      _add(
        _Line(
          '포비',
          repeat == null
              ? '쿠팡·컬리·네이버 주문서와 실제 장보기 기록을 내 맥에서 확인해요.'
              : '지난 주문에서 품목을 가져오고, 이번 쿠폰과 새벽배송 조건으로 비교해요.',
          label: repeat == null ? groceryTitle : '지난 주문으로 다시 비교',
          action: open,
        ),
      );
      await open();
      return;
    }
    if (RegExp('재구매|지난번.*다시사|다시사기|다시사고싶|또사고싶|자주산상품').hasMatch(compact)) {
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
    if (_transaction.hasMatch(compact)) {
      final railRequest = !_nonRailDomain.hasMatch(compact) &&
          (rail.hasMatch(compact) ||
              (topic == 'rail' &&
                  (compact.contains('예매') ||
                      compact.contains('예약') ||
                      _railFollowUpCue.hasMatch(compact))));
      final site = compact.toLowerCase().contains('srt') ? 'srt' : 'korail';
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
      final mergedGoal = _clipGoal(
        parsedJourney != null
            ? '${parsedJourney.day} ${parsedJourney.origin}→${parsedJourney.destination} ${_clock(parsedJourney.start)} 이후 · $text'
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
    if (compact.contains('쿠팡') && compact.contains('토스쇼핑')) {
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
    if (price != null) {
      _productSearch(canonicalProductQuery(price[1]!.trim()) ?? '');
      return;
    }
    if (provider == ChatProvider.gemini && items.isNotEmpty) {
      compact = _usePublicRowNumbers(compact);
    }
    if (compact.contains('쿠팡') && RegExp('네이버|스마트스토어').hasMatch(compact)) {
      _changeTopic(null);
      _add(
        const _Line(
          '포비 · 쇼핑',
          '네이버는 전체 일간 구매 순위에서 스마트스토어 상품을 보여줘요. 쿠팡은 베스트 어워즈의 베스트셀링 연속 수상 상품을 원문 순서대로 보여줘요. 어느 쪽 상품부터 볼까요?',
        ),
      );
      return;
    }
    final explicit =
        RegExp('공모전|대회|데이콘|DrivenData', caseSensitive: false).hasMatch(compact)
        ? 'contests'
        : compact.contains('쿠팡')
        ? 'coupang'
        : RegExp('네이버|스마트스토어').hasMatch(compact)
        ? 'naver'
        : RegExp(
            '열차|기차|ktx|srt|승차권|코레일|시간표|(?:서울|부산|동대구|대전)역?(?:에서|→)(?:서울|부산|동대구|대전)',
            caseSensitive: false,
          ).hasMatch(compact)
        ? 'rail'
        : RegExp('휴대폰|핸드폰|아이폰|안드로이드|연결한폰|연결된폰|내폰|기기|토스쇼핑').hasMatch(compact)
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
      _changeTopic(null);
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
    if (!mounted || id != generation || items.isEmpty) return;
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
              ? () => _openWebSession(
                    site: compact.toLowerCase().contains('srt') ? 'srt' : 'korail',
                    query: _clipQuery(text),
                    goal: _clipGoal(text),
                    autoRunGoal: true,
                  )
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

  (
    String? label,
    Future<void> Function()? action,
    String? secondLabel,
    Future<void> Function()? secondAction,
  )
  _agentButtons(Json? action, String text) {
    final tool = action?['tool'] as String?;
    final query =
        (action?['query'] as String?) ??
        (action?['venue'] as String?) ??
        diningRequestDetails(text, agent: true).venue;
    final goal = (action?['goal'] as String?) ?? '';
    final site =
        (action?['site'] as String?) ??
        (isCatchTableRequest(text) ? 'catchtable' : 'naver_booking');

    switch (tool) {
      case 'bus_booking':
      case 'watch_create':
        final busOrigin = (action?['origin'] as String?) ?? '강릉';
        final busDest = (action?['destination'] as String?) ?? '서울';
        final busSite = (action?['site'] as String?) ??
            (RegExp(r'시외|티머니', caseSensitive: false).hasMatch(text)
                ? 'tmoney_bus'
                : 'kobus');
        return (
          tool == 'watch_create' ? '배차·빈자리 감시 열기' : '단골 버스 예매 열기',
          () => _openBusBooking(text),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(
            site: busSite,
            query: '$busOrigin $busDest',
            goal: goal.isEmpty ? text : goal,
          ),
        );
      case 'web_session':
        return (
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: site, query: query, goal: goal),
          site == 'catchtable' ? '헤이유미로 지금 빈자리 확인' : null,
          site == 'catchtable' ? () => _openDiningAgent(text) : null,
        );
      case 'mini_app':
        final promptArg = (action?['prompt'] as String?) ?? text;
        return (
          '미니앱 만들기 열기',
          () => _openMiniAppsVault(initialPrompt: _clipGoal(promptArg)),
          '미니앱 보관함 열기',
          () => _openMiniAppsVault(),
        );
      case 'dining_heyyumi':
        return (
          '헤이유미로 지금 빈자리 확인',
          () => _openDiningAgent(query.isEmpty ? text : '$query 예약'),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: 'catchtable', query: query, goal: goal),
        );
      case 'dining_catchtable':
        final details = diningRequestDetails(text, agent: true);
        final summary = formatDiningSummary(
          venue: details.venue.isEmpty ? query : details.venue,
          party: (action?['party'] as int?) ?? details.party,
          day: details.day,
          time: details.time,
          unqualified: details.unqualified,
          hint: diningVisitHint(text),
        );
        return (
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: 'catchtable', query: query, goal: goal),
          summary.isNotEmpty ? '조건 복사하고 캐치테이블 열기' : '헤이유미로 지금 빈자리 확인',
          summary.isNotEmpty
              ? () async {
                  await launchCatchTableHandoff(
                    summary: summary,
                    platform: Theme.of(context).platform,
                  );
                }
              : () => _openDiningAgent(text),
        );
      case 'rail_korail':
        return (
          '기차표 예매 (코레일+)',
          () => openRailBooking(context, desk: widget.desk),
          '맥 전용 Chrome에서 열기',
          () => _openWebSession(site: 'korail', goal: goal),
        );
      case 'grocery':
        return (
          groceryTitle,
          () => openGrocery(context, widget.desk),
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
          () async => _productSearch(query),
          null,
          null,
        );
      case 'readiness':
        return widget.onDevices != null
            ? ('맥 서비스 준비 상태 보기', widget.onDevices!, null, null)
            : (null, null, null, null);
      default:
        if (isBusBookingRequest(text)) {
          final busSite = RegExp(r'시외|티머니', caseSensitive: false).hasMatch(text)
              ? 'tmoney_bus'
              : 'kobus';
          return (
            '단골 버스 예매 열기',
            () => _openBusBooking(text),
            '맥 전용 Chrome에서 열기',
            () => _openWebSession(site: busSite, goal: _clipGoal(text)),
          );
        }
        if (useDiningAgent(text) ||
            isDiningBookingRequest(text) ||
            _webAgentIntent.hasMatch(text)) {
          return (
            '맥 전용 Chrome에서 열기',
            () => _openWebSession(site: site, query: _clipQuery(query), goal: _clipGoal(text)),
            '헤이유미로 지금 빈자리 확인',
            () => _openDiningAgent(text),
          );
        }
        return (null, null, null, null);
    }
  }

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
    if (!plan || !widget.desk.paired) {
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
          _ => await widget.desk.chatFree(prompt: text, history: history),
        };
      } on UnimplementedError {
        rawAnswer = switch (target) {
          ChatProvider.gemini => await widget.desk.geminiFree(prompt: text, history: history),
          ChatProvider.openclaw => await widget.desk.openclawFree(prompt: text, history: history),
          _ => await widget.desk.chatFree(prompt: text, history: history),
        };
      } on Problem catch (e) {
        if (e.status != 404) rethrow;
        rawAnswer = switch (target) {
          ChatProvider.gemini => await widget.desk.geminiFree(prompt: text, history: history),
          ChatProvider.openclaw => await widget.desk.openclawFree(prompt: text, history: history),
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
        final blocked = failure is Problem && failure.status == 400;
        _add(
          _Line(
            limit ? target.label : '포비',
            failure is Problem
                ? failure.message
                : '${target.label} 답변을 받지 못했어요. 맥 연결을 확인해 주세요.',
            action: blocked
                ? null
                : limit && target == ChatProvider.chatgpt
                ? _usage
                : () => _settings(target),
            label: blocked
                ? null
                : limit
                ? (target == ChatProvider.chatgpt ? '사용량 확인하기' : 'Gemini 한도 안내')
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
        final sourceChanged =
            failure is Problem &&
            failure.status == 409 &&
            failure.message.contains('공식 목록');
        _add(
          _Line(
            limit ? target.label : '포비',
            failure is Problem
                ? failure.message
                : '${target.label} 답변을 받지 못했어요. 맥 연결을 확인해 주세요.',
            action: sourceChanged
                ? null
                : limit && target == ChatProvider.chatgpt
                ? _usage
                : () => _settings(target),
            label: limit
                ? (target == ChatProvider.chatgpt ? '사용량 확인하기' : 'Gemini 한도 안내')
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
                            const Align(
                              alignment: Alignment.centerLeft,
                              child: Mark(size: 32),
                            ),
                            const SizedBox(height: 8),
                            Semantics(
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
                                  label: const Text('단골 · 금 18시 강릉→서울 버스'),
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
                      : ListView.builder(
                          controller: scroll,
                          padding: const EdgeInsets.fromLTRB(18, 14, 18, 12),
                          itemCount: lines.length,
                          itemBuilder: (_, i) {
                            final l = lines[i], mine = l.author == '나';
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
                                    if (l.action != null)
                                      Wrap(
                                        spacing: 4,
                                        children: [
                                          TextButton(
                                            onPressed: sending
                                                ? null
                                                : l.action,
                                            child: Text(l.label!),
                                          ),
                                          if (l.secondAction != null)
                                            TextButton(
                                              onPressed: sending
                                                  ? null
                                                  : l.secondAction,
                                              child: Text(l.secondLabel!),
                                            ),
                                        ],
                                      ),
                                    if (l.rail)
                                      RailBookingEntry(
                                        desk: widget.desk,
                                        initialOrigin: l.railJourney?.origin,
                                        initialDestination:
                                            l.railJourney?.destination,
                                        initialDay: l.railJourney?.day,
                                        initialStart: l.railJourney?.start,
                                        initialEnd: l.railJourney?.end,
                                      ),
                                  ],
                                ),
                              ),
                            );
                          },
                        ),
                ),
                if (plan || provider == ChatProvider.gemini || provider == ChatProvider.openclaw)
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
                        if (widget.desk.paired && plan)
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
              ('🚌 단골 버스 배차·빈자리 감시', '단골 강릉 서울 금요일 18시 버스 배차 감시 등록해 줘'),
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
