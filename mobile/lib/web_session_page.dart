import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'browser_turn_note.dart';
import 'design.dart';
import 'desk.dart';
import 'rail_booking.dart';
import 'web_handoff.dart';

const _defaultSitePresets = <(String id, String label, bool custom, bool loggedIn)>[
  ('catchtable', '캐치테이블', false, false),
  ('naver_booking', '네이버 예약·플레이스', false, false),
  ('naver_shopping', '네이버 쇼핑·가격비교', false, false),
  ('korail', '코레일 예매', false, false),
  ('srt', 'SRT 예매', false, false),
  ('kobus', '고속버스(KOBUS)', false, false),
  ('tmoney_bus', '시외버스(티머니)', false, false),
  ('naver_search', '네이버 검색·정보', false, false),
  ('coupang', '쿠팡', false, false),
  ('11st', '11번가', false, false),
  ('gmarket', 'G마켓', false, false),
  ('kurly', '컬리', false, false),
  ('daisomall', '다이소몰', false, false),
  ('oliveyoung', '올리브영', false, false),
  ('musinsa', '무신사', false, false),
  ('ohouse', '오늘의집', false, false),
  ('cgv', 'CGV 영화', false, false),
  ('yes24_ticket', 'YES24 티켓', false, false),
  ('interpark_ticket', '인터파크 티켓', false, false),
  ('gov24', '정부24', false, false),
  ('yeyak_seoul', '서울시 공공예약', false, false),
  ('tabling', '테이블링', false, false),
  ('kakao_map', '카카오맵', false, false),
  ('kakao_booking', '카카오 예약하기', false, false),
];

/// The name the app shows for a web-agent site id ('naver_booking' → '네이버 예약·플레이스').
String webSiteLabel(String id) {
  for (final s in _defaultSitePresets) {
    if (s.$1 == id) return s.$2;
  }
  return id.startsWith('custom_') ? '등록한 사이트' : id;
}

const _siteCategories = <(String title, List<String> ids)>[
  ('네이버·포털', ['naver_booking', 'naver_shopping', 'naver_search', 'kakao_booking', 'kakao_map']),
  ('예약·교통', ['catchtable', 'tabling', 'korail', 'srt', 'kobus', 'tmoney_bus']),
  ('장보기·커머스', ['coupang', '11st', 'gmarket', 'kurly', 'daisomall', 'oliveyoung', 'musinsa', 'ohouse']),
  ('티켓·공공', ['cgv', 'yes24_ticket', 'interpark_ticket', 'gov24', 'yeyak_seoul']),
];

class WebSessionPage extends StatefulWidget {
  const WebSessionPage({
    super.key,
    required this.desk,
    this.initialSite = 'catchtable',
    this.initialQuery = '',
    this.initialGoal = '',
    this.provider = 'gemini',
    this.autoRunGoal = false,
    this.onResult,
    this.onStopped,
    this.canCheckRemoteScreen,
    this.openRemoteScreenFn,
    this.gatePollInterval = const Duration(seconds: 3),
  });

  final Desk desk;
  final String initialSite;
  final String initialQuery;
  final String initialGoal;
  final String provider;
  final bool autoRunGoal;
  final ValueChanged<String>? onResult;

  /// Called once for each new way a run stops short of done (a gate, a changed
  /// screen, a confirm step, a sold-out train or a Layer-3 refusal).
  final ValueChanged<Layer3Stop>? onStopped;
  final Future<bool> Function()? canCheckRemoteScreen;
  final Future<bool> Function(String host)? openRemoteScreenFn;
  final Duration gatePollInterval;

  @override
  State<WebSessionPage> createState() => _WebSessionPageState();
}

class _WebSessionPageState extends State<WebSessionPage> {
  List<({String id, String label, bool custom, bool loggedIn})> _sites = [
    for (final s in _defaultSitePresets)
      (id: s.$1, label: s.$2, custom: s.$3, loggedIn: s.$4),
  ];
  late String _site = _defaultSitePresets.any((s) => s.$1 == widget.initialSite) ||
          widget.initialSite.startsWith('custom_')
      ? widget.initialSite
      : 'catchtable';
  static String _clip(String value, int maxLen) {
    final trimmed = value.trim();
    return trimmed.length <= maxLen ? trimmed : trimmed.substring(0, maxLen);
  }

  late final _query = TextEditingController(text: _clip(widget.initialQuery, 80));
  late final _goal = TextEditingController(text: _clip(widget.initialGoal, 160));
  final _steer = TextEditingController();
  bool _busy = false;
  bool _steering = false;
  bool _canLaunchVnc = false;
  int _ttlDays = 14;
  String _preferredPay = 'naver_pay';
  String? _error, _acted, _reason, _stepsSummary;
  Json? _observation;
  // Set while a server makes this open wait for its turn at the Mac Chrome.
  int? _waitPosition;
  bool _waitCancelled = false;

  Timer? _gateTimer;
  Timer? _progressTimer;
  Json? _liveProgress;
  bool _progressPollInFlight = false;
  int _gateTicks = 0;
  bool _gatePollingPaused = false;
  bool _gatePollInFlight = false;
  bool _showAllSites = false;
  bool _showSitesWhenOpen = false;
  bool _autoGoalTriggered = false;
  Layer3Stop? _stop;
  final _reportedStops = <String>{};

  /// Reads [res] for a stop, keeps it for the phone button, and tells the chat once.
  void _noteStop(Json res) {
    final stop = layer3StopFrom(res, site: _site, query: _query.text.trim());
    setState(() => _stop = stop);
    if (stop != null && _reportedStops.add(layer3StopKey(stop))) {
      widget.onStopped?.call(stop);
    }
  }

  @override
  void initState() {
    super.initState();
    _initMetadata();
    if (widget.initialQuery.trim().isNotEmpty ||
        widget.initialGoal.trim().isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _openSite();
      });
    }
  }

  Future<void> _initMetadata() async {
    try {
      final vncOk = await (widget.canCheckRemoteScreen?.call() ?? Desk.canOpenRemoteScreen());
      if (mounted) setState(() => _canLaunchVnc = vncOk);
    } catch (_) {}
    if (!widget.desk.paired) return;
    await Future.wait([
      _loadSites(),
      _loadPayPrefs(),
    ]);
  }

  Future<void> _loadPayPrefs() async {
    try {
      final res = await widget.desk.memoryPrefs();
      final prefs = res['prefs'];
      if (mounted && prefs is Map && prefs['preferred_pay'] is String) {
        setState(() => _preferredPay = prefs['preferred_pay'] as String);
      }
    } catch (_) {}
  }

  Future<void> _loadSites() async {
    try {
      final res = await widget.desk.webSession('sites');
      if (!mounted) return;
      final raw = res['sites'];
      if (raw is List && raw.isNotEmpty) {
        final loaded = <({String id, String label, bool custom, bool loggedIn})>[];
        for (final item in raw) {
          if (item is Map) {
            final id = item['id']?.toString() ?? '';
            final label = item['label']?.toString() ?? id;
            if (id.isNotEmpty) {
              loaded.add((
                id: id,
                label: label,
                custom: item['custom'] == true,
                loggedIn: item['logged_in'] == true,
              ));
            }
          }
        }
        if (loaded.isNotEmpty) {
          setState(() {
            _sites = loaded;
            if (res['ttl_days'] is int) _ttlDays = res['ttl_days'] as int;
            if (!_sites.any((s) => s.id == _site)) _site = _sites.first.id;
          });
        }
      }
    } catch (_) {
      // Legacy mocks or offline states safely fall back to built-in 18 presets.
    }
  }

  @override
  void dispose() {
    _stopGatePolling();
    _progressTimer?.cancel();
    _progressTimer = null;
    _progressPollInFlight = false;
    _liveProgress = null;
    _query.dispose();
    _goal.dispose();
    _steer.dispose();
    super.dispose();
  }

  void _startProgressPolling() {
    _progressTimer?.cancel();
    _progressTimer = Timer.periodic(const Duration(seconds: 1), (_) => _pollProgress());
  }

  void _stopProgressPolling() {
    _progressTimer?.cancel();
    _progressTimer = null;
    _progressPollInFlight = false;
    if (mounted && _liveProgress != null) {
      setState(() => _liveProgress = null);
    } else {
      _liveProgress = null;
    }
  }

  Future<void> _pollProgress() async {
    if (!mounted || !_busy || _progressTimer == null || _progressPollInFlight) return;
    _progressPollInFlight = true;
    try {
      final res = await widget.desk.webSession('progress');
      if (!mounted || !_busy || _progressTimer == null) return;
      if (res['active'] == true) {
        setState(() => _liveProgress = res);
      }
    } catch (_) {
      // Ignore transient progress poll error.
    } finally {
      _progressPollInFlight = false;
    }
  }

  Future<void> _backTab() => _run(() async {
    final res = await widget.desk.webSession('back_tab', {});
    if (!mounted) return;
    if (res['backed'] == true && res['snapshot_id'] is String) {
      setState(() {
        _observation = res;
        _acted = '가격비교 목록으로 돌아왔어요.';
        _reason = null;
      });
      _syncGateWatcher(res);
    } else {
      setState(() {
        _reason = '돌아갈 이전 탭이 없어요.';
      });
    }
  });

  void _syncGateWatcher(Json? obs) {
    final gate = obs?['gate'] as String?;
    if (gate == 'login' || gate == 'captcha' || gate == 'payment') {
      if (_gateTimer == null && !_gatePollingPaused) {
        _gateTicks = 0;
        _gateTimer = Timer.periodic(widget.gatePollInterval, (_) => _pollGateStatus());
      }
    } else {
      _stopGatePolling();
      _gatePollingPaused = false;
    }
  }

  void _stopGatePolling() {
    _gateTimer?.cancel();
    _gateTimer = null;
  }

  Future<void> _pollGateStatus() async {
    if (!mounted || _gatePollInFlight || _busy || _gateTimer == null) return;
    if (_gateTicks >= 30) {
      _stopGatePolling();
      if (mounted) setState(() => _gatePollingPaused = true);
      return;
    }
    _gateTicks++;
    _gatePollInFlight = true;
    try {
      final res = await widget.desk.webSession('gate_status');
      if (!mounted || _gateTimer == null) return;
      if (res['gate'] == null) {
        _stopGatePolling();
        _gatePollingPaused = false;
        if (res['running'] == true) {
          await _observe();
        } else {
          setState(() {});
        }
      } else {
        setState(() {});
      }
    } catch (_) {
      // Ignore transient poll glitches; user can always press '직접 완료했어요 · 다시 확인'.
    } finally {
      _gatePollInFlight = false;
    }
  }

  Future<void> _run(Future<void> Function() task) async {
    if (_busy) return;
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await task();
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = '맥 전용 Chrome에서 응답을 받지 못했어요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openSite() async {
    Json? opened;
    await _run(() async {
      final goalText = _goal.text.trim();
      _waitCancelled = false;
      final Json res;
      try {
        res = await widget.desk.openWebSession(
          {
            'site': _site,
            if (_query.text.trim().isNotEmpty) 'query': _query.text.trim(),
            if (goalText.isNotEmpty)
              'goal': goalText.length <= 200
                  ? goalText
                  : goalText.substring(0, 200),
          },
          onWait: (position) {
            if (mounted) setState(() => _waitPosition = position);
          },
          isCancelled: () => _waitCancelled || !mounted,
        );
      } finally {
        if (mounted && _waitPosition != null) {
          setState(() => _waitPosition = null);
        }
      }
      if (!mounted) return;
      opened = res;
      setState(() {
        _observation = res;
        _acted = null;
        _reason = null;
        _stepsSummary = null;
        _gatePollingPaused = false;
        _showSitesWhenOpen = false;
      });
      _syncGateWatcher(res);
      _noteStop(res);
      unawaited(_loadSites());
    });
    if (mounted &&
        widget.autoRunGoal &&
        !_autoGoalTriggered &&
        opened != null &&
        opened!['gate'] == null &&
        _goal.text.trim().isNotEmpty) {
      _autoGoalTriggered = true;
      await _aiStep(autoLoop: true);
    }
  }

  Future<void> _observe() => _run(() async {
    final res = await widget.desk.webSession('observe', {});
    if (!mounted) return;
    setState(() {
      _observation = res;
      _reason = null;
    });
    _syncGateWatcher(res);
    unawaited(_loadSites());
  });

  Future<void> _closeTab() => _run(() async {
    await widget.desk.webSession('close_tab', {});
    if (!mounted) return;
    _stopGatePolling();
    setState(() {
      _observation = null;
      _acted = '전용 Chrome 탭을 닫았어요. 로그인 세션은 내 맥 프로필에 그대로 보관돼요.';
      _reason = null;
      _gatePollingPaused = false;
    });
  });

  Future<void> _clearCookies() async {
    final result = await showDialog<({bool clear, int ttlDays})>(
      context: context,
      builder: (ctx) => _SessionManageDialog(initialTtlDays: _ttlDays),
    );
    if (!mounted || result == null) return;
    if (result.ttlDays != _ttlDays) {
      await _run(() async {
        await widget.desk.saveMemoryPrefs({'session_ttl_days': result.ttlDays});
        if (!mounted) return;
        setState(() {
          _ttlDays = result.ttlDays;
          if (!result.clear) {
            _acted = '쿠키 보관 주기를 ${result.ttlDays}일로 저장했어요.';
          }
        });
      });
    }
    if (!mounted || !result.clear) return;
    await _run(() async {
      await widget.desk.webSession('clear_cookies', {});
      if (!mounted) return;
      _stopGatePolling();
      setState(() {
        _observation = null;
        _acted = '전용 Chrome 로그인 세션을 모두 비웠어요.';
        _reason = null;
        _gatePollingPaused = false;
      });
      await _loadSites();
    });
  }

  Future<void> _focusChromeWindow() => _run(() async {
    final res = await widget.desk.webSession('focus', {});
    if (!mounted) return;
    final ok = res['focused'] == true;
    setState(() {
      _acted = ok
          ? '맥 화면에서 전용 Chrome 창을 맨 앞으로 가져왔어요.'
          : '현재 열려 있는 전용 Chrome 창을 확인해 주세요.';
    });
  });

  Future<void> _copyMacHost() async {
    final host = widget.desk.serverPureHost;
    if (host == null || host.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: host));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('맥 접속 주소($host)를 복사했어요. macOS 화면 공유 또는 VNC에서 연결해 주세요.')),
    );
  }

  Future<void> _openVncScreen() async {
    final host = widget.desk.serverPureHost;
    if (host == null || host.isEmpty) return;
    final opened = await (widget.openRemoteScreenFn?.call(host) ?? Desk.openRemoteScreen(host));
    if (!mounted) return;
    if (!opened) {
      await _copyMacHost();
    }
  }

  Future<void> _openAddSiteSheet() async {
    final added = await showModalBottomSheet<Json>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => _CustomSiteSheet(desk: widget.desk),
    );
    if (!mounted || added == null) return;
    await _loadSites();
    final created = added['site'];
    if (created is Map && created['id'] is String) {
      setState(() {
        _site = created['id'] as String;
        _acted = '“${created['label'] ?? created['id']}” 사이트를 허용 목록에 추가했어요.';
      });
    }
  }

  Future<void> _deleteCustomSite(String id, String label) async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('“$label” 사이트를 목록에서 뺄까요?'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('취소'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('삭제'),
          ),
        ],
      ),
    );
    if (!mounted || confirm != true) return;
    await _run(() async {
      await widget.desk.webSession('sites_delete', {'id': id});
      await _loadSites();
      if (!mounted) return;
      setState(() => _acted = '“$label” 사이트를 목록에서 뺐어요.');
    });
  }

  Future<void> _registerRoutine() async {
    final siteLabel = _sites.where((s) => s.id == _site).firstOrNull?.label ?? _site;
    final res = await showDialog<({String schedule, String goal})>(
      context: context,
      builder: (ctx) => _RoutineDialog(siteLabel: siteLabel),
    );
    if (!mounted || res == null) return;
    await _run(() async {
      await widget.desk.watchAction('create', {
        'site': _site,
        'schedule_kind': res.schedule,
        'run_hour_kst': 8,
        'run_minute_kst': 0,
        if (_query.text.trim().isNotEmpty) 'query': _query.text.trim(),
        if (res.goal.isNotEmpty) 'goal': res.goal,
      });
      if (!mounted) return;
      setState(() => _acted = '“$siteLabel” 반복 감시 루틴을 등록했어요 (확정·결제 전 승인 대기).');
    });
  }

  Future<void> _clickButton(Json btn, {bool forceConfirm = false}) async {
    final obs = _observation;
    if (obs == null || btn['payment'] == true) return;
    final snap = obs['snapshot_id'];
    if (snap is! String || snap.isEmpty) return;

    var approved = false;
    if (btn['commit'] == true || forceConfirm) {
      final yes = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('이 버튼을 실행할까요?'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('${obs['title'] ?? ''}'),
              const SizedBox(height: 8),
              Text(
                '선택 버튼 · “${btn['label']}”',
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 10),
              const Text('실제 예약·신청·제출 동작일 수 있어요. 내용을 확인한 뒤 승인할 때만 눌러요.'),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('취소'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('승인하고 실행'),
            ),
          ],
        ),
      );
      if (!mounted || yes != true) return;
      approved = true;
    }

    await _run(() async {
      final res = await widget.desk.webSession('act', {
        'kind': 'click',
        'snapshot_id': snap,
        'target_id': btn['id'],
        if (approved) 'approved': true,
      });
      if (!mounted) return;
      final rawObs = res['observation'];
      final fresh = rawObs is Map ? Map<String, dynamic>.from(rawObs) : null;
      final acted = res['acted'] is String ? res['acted'] as String : null;
      setState(() {
        if (fresh != null) _observation = fresh;
        _acted = acted;
        _reason = res['reason'] is String ? res['reason'] as String : null;
      });
      _syncGateWatcher(fresh);
      if (approved && acted != null) {
        widget.onResult?.call(
          '${fresh?['title'] ?? obs['title'] ?? '웹'} · $acted',
        );
      }
    });
  }

  Future<void> _fillInput(Json inp) async {
    final obs = _observation;
    final snap = obs?['snapshot_id'];
    if (obs == null || snap is! String || snap.isEmpty) return;
    final value = await showDialog<String>(
      context: context,
      builder: (ctx) => _FillInputDialog(title: '${inp['label'] ?? '입력'}'),
    );
    if (!mounted || value == null || value.isEmpty) return;

    await _run(() async {
      final res = await widget.desk.webSession('act', {
        'kind': 'fill',
        'snapshot_id': snap,
        'target_id': inp['id'],
        'value': value,
        'submit': true,
      });
      if (!mounted) return;
      final rawObs = res['observation'];
      final fresh = rawObs is Map ? Map<String, dynamic>.from(rawObs) : null;
      setState(() {
        _observation = fresh ?? _observation;
        _acted = res['acted'] is String ? res['acted'] as String : null;
        _reason = res['reason'] is String ? res['reason'] as String : null;
      });
      _syncGateWatcher(fresh);
    });
  }

  Future<void> _aiStep({bool autoLoop = false}) async {
    final obs = _observation;
    final snap = obs?['snapshot_id'];
    final goal = _clip(_goal.text, 160);
    if (obs == null || snap is! String || snap.isEmpty || goal.isEmpty) return;

    Json? pendingApproval;
    await _run(() async {
      if (autoLoop) {
        _liveProgress = null;
        _startProgressPolling();
      }
      try {
        final res = await widget.desk.webSession('act', {
          'kind': autoLoop ? 'auto_loop' : 'ai_step',
          'snapshot_id': snap,
          'goal': goal,
          'provider': widget.provider,
          if (autoLoop) 'max_steps': 4,
          'site': _site,
        });
        if (!mounted) return;
        final steps = res['steps'];
        String? summary;
        if (steps is List && steps.isNotEmpty) {
          final lines = <String>[];
          for (final item in steps) {
            if (item is Map) {
              final num = item['step'] ?? '';
              final desc = item['acted'] ?? item['reason'] ?? '';
              if ('$desc'.isNotEmpty) lines.add('$num단계: $desc');
            }
          }
          if (lines.isNotEmpty) summary = '진행 단계 · ${lines.join(' / ')}';
        }
        final rawObs = res['observation'];
        final fresh = rawObs is Map ? Map<String, dynamic>.from(rawObs) : null;
        setState(() {
          _observation = fresh ?? _observation;
          _acted = res['acted'] is String ? res['acted'] as String : null;
          _reason = res['reason'] is String ? res['reason'] as String : null;
          _stepsSummary = summary;
          _liveProgress = null;
        });
        _syncGateWatcher(fresh ?? _observation);
        _noteStop(res);
        if (res['pending_approval'] is Map) {
          pendingApproval = Map<String, dynamic>.from(res['pending_approval'] as Map);
        }
      } finally {
        _stopProgressPolling();
      }
    });

    if (mounted && pendingApproval != null) {
      await _clickButton({
        'id': pendingApproval!['target_id'],
        'label': pendingApproval!['label'] ?? '확정 실행',
        'commit': true,
        'payment': false,
      }, forceConfirm: true);
    }
  }

  Future<void> _sendSteer() async {
    final note = _steer.text.trim();
    if (_steering || note.isEmpty) return;
    setState(() {
      _steering = true;
      _error = null;
    });
    try {
      await widget.desk.webSession('steer', {'note': note});
      if (!mounted) return;
      _steer.clear();
      setState(() {
        _acted = '실행 중 변경 지시를 반영했어요: $note';
      });
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = '지시 변경을 전달하지 못했어요.');
    } finally {
      if (mounted) setState(() => _steering = false);
    }
  }

  String _gateMessage(String gate) => switch (gate) {
    'captcha' =>
      '사이트 보안 확인(Cloudflare/CAPTCHA)이 열려 있어요. 맥의 전용 Chrome 창에서 직접 통과한 뒤 아래 ‘다시 확인’을 눌러 주세요.',
    'login' =>
      '로그인이 필요한 화면이에요. 맥의 전용 Chrome 창에서 1회 로그인한 뒤 ‘다시 확인’을 눌러 주세요. (로그인 정보는 내 맥 격리 프로필에만 보관돼요)',
    'payment' => '결제·보증금 화면이에요. 금액과 취소 규정을 맥 전용 Chrome에서 직접 확인해 진행해 주세요.',
    _ => '금융·인증 등 보호된 화면이에요. 맥 전용 Chrome에서 직접 확인해 주세요.',
  };

  Uint8List? _decodeShot(Object? raw) {
    if (raw is! String || raw.isEmpty) return null;
    try {
      return base64Decode(raw);
    } on FormatException {
      return null;
    }
  }

  Widget _buildRailAnalysisCard(Json rail, List<Json> buttons) {
    final status = '${rail['status'] ?? ''}';
    final headline = '${rail['headline'] ?? '열차 조회 요약'}';
    final soldOutReason = rail['sold_out_reason'] is String ? rail['sold_out_reason'] as String : null;
    final summary = rail['summary'] is String ? rail['summary'] as String : null;
    final deadline = rail['payment_deadline'] is String ? (rail['payment_deadline'] as String).trim() : '';
    final seatDetail = rail['seat_detail'] is String ? (rail['seat_detail'] as String).trim() : '';
    final multiHoldWarn = rail['multi_hold_warning'] is String ? (rail['multi_hold_warning'] as String).trim() : '';
    final nextAvail = rail['next_available'] is Map ? Map<String, dynamic>.from(rail['next_available'] as Map) : null;
    final alts = (rail['alternatives'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
    final isSoldOut = status == 'sold_out' || status == 'waitlist_only';
    final isPreCheckout = status == 'pre_checkout';
    final hostRaw = _observation?['host'];
    final hostLower = (hostRaw is String ? hostRaw : '').toLowerCase();
    final isSrt = _site == 'srt' || hostLower.contains('srail');

    Json? matchedButton;
    final targetId = nextAvail?['button_id'];
    if (targetId is int) {
      matchedButton = buttons.where((b) => b['id'] == targetId).firstOrNull;
    }

    return Card(
      key: ValueKey(isPreCheckout ? 'rail-precheckout-card' : 'rail-sold-out-card'),
      color: isSoldOut ? const Color(0xFFFFF8E1) : blueTint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(
          color: isSoldOut ? const Color(0xFFFFB300) : blueHighlight,
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  isSoldOut ? Icons.event_busy_rounded : Icons.train_rounded,
                  color: isSoldOut ? const Color(0xFFE65100) : brandBlue,
                  size: 18,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    headline,
                    style: const TextStyle(fontWeight: FontWeight.w700, color: ink),
                  ),
                ),
              ],
            ),
            if (soldOutReason != null && soldOutReason.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(soldOutReason, style: const TextStyle(color: ink, height: 1.45)),
            ] else if (summary != null && summary.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(summary, style: const TextStyle(color: ink, height: 1.45)),
            ],
            if (isPreCheckout) ...[
              if (seatDetail.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text(
                  '좌석: $seatDetail',
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: ink,
                  ),
                ),
              ],
              if (deadline.isNotEmpty) ...[
                const SizedBox(height: 8),
                Container(
                  key: const ValueKey('rail-payment-deadline-banner'),
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFFF3CD),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: const Color(0xFFFFB300)),
                  ),
                  child: Text(
                    '결제기한: $deadline · 기한 내 미결제 시 자동 취소',
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      color: Color(0xFF8A4B00),
                    ),
                  ),
                ),
              ],
              if (multiHoldWarn.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text(
                  multiHoldWarn,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                    color: Color(0xFFB71C1C),
                  ),
                ),
              ],
              const SizedBox(height: 8),
              Text(
                isSrt
                    ? '예매 앞단(결제대기) 화면과 스크린샷을 확인했어요. SRT 계정에 잡힌 예약은 휴대폰 SRT 앱이나 맥 전용 Chrome에서 직접 결제해 주세요.'
                    : '예매 앞단(결제대기) 화면과 스크린샷을 확인했어요. 코레일 계정에 잡힌 예약은 휴대폰 코레일톡 앱 [승차권 확인 > 예약승차권]이나 맥 전용 Chrome에서 직접 결제해 주세요.',
                style: const TextStyle(fontSize: 12.5, color: dim, height: 1.4),
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  if (!isSrt)
                    FilledButton.icon(
                      key: const ValueKey('rail-open-korailtalk-btn'),
                      onPressed: _busy ? null : () => launchKorailPlusApp(context),
                      icon: const Icon(Icons.phone_iphone_rounded, size: 16),
                      label: const Text('코레일톡 앱 열어서 결제하기'),
                    ),
                  OutlinedButton.icon(
                    onPressed: _busy ? null : _focusChromeWindow,
                    icon: const Icon(Icons.open_in_new_rounded, size: 16),
                    label: const Text('맥에서 창 앞으로'),
                  ),
                ],
              ),
            ],
            if (alts.isNotEmpty) ...[
              const SizedBox(height: 10),
              const Text(
                '예매 가능한 다음 열차',
                style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: ink),
              ),
              const SizedBox(height: 4),
              for (final alt in alts)
                Padding(
                  padding: const EdgeInsets.only(bottom: 3),
                  child: Text(
                    '• ${alt['departure'] ?? ''}→${alt['arrival'] ?? ''} ${alt['train'] ?? ''} · ${alt['seat_summary'] ?? ''} ${(alt['fare'] ?? '').toString().isEmpty ? '' : '· ${alt['fare']}'}',
                    style: const TextStyle(fontSize: 13, color: ink),
                  ),
                ),
            ],
            if (!isPreCheckout && (nextAvail != null || isSoldOut)) ...[
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  if (matchedButton != null && matchedButton['payment'] != true)
                    FilledButton.icon(
                      key: const ValueKey('rail-next-train-btn'),
                      onPressed: _busy ? null : () => _clickButton(matchedButton!),
                      icon: const Icon(Icons.arrow_forward_rounded, size: 16),
                      label: Text(
                        status == 'available'
                            ? '선택 열차(${nextAvail?['train'] ?? ''} ${nextAvail?['departure'] ?? ''}) 예매 앞단으로 이동'
                            : '다음 열차(${nextAvail?['train'] ?? ''} ${nextAvail?['departure'] ?? ''}) 예매 앞단으로 이동',
                      ),
                    ),
                  if (isSoldOut)
                    OutlinedButton.icon(
                      onPressed: _busy ? null : _registerRoutine,
                      icon: const Icon(Icons.notifications_active_outlined, size: 16),
                      label: const Text('매진 열차 취소표 감시 등록'),
                    ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildNaverBookingCard(Json booking) {
    final venue = '${booking['venue'] ?? '네이버 예약'}';
    final dateStr = '${booking['selected_date'] ?? ''}'.trim();
    final timeStr = '${booking['selected_time'] ?? ''}'.trim();
    final staff = '${booking['staff_or_seat'] ?? ''}'.trim();
    final isPreConfirm = booking['status'] == 'pre_confirm';
    final npay = booking['npay_badge'] == true;
    return Card(
      key: const ValueKey('naver-booking-card'),
      color: isPreConfirm ? const Color(0xFFEAF7EE) : blueTint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: isPreConfirm ? const Color(0xFF4CAF50) : blueHighlight),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.event_available_rounded, color: brandBlue, size: 19),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    isPreConfirm ? '$venue · 예약 확정 직전' : '$venue · 네이버 예약',
                    style: const TextStyle(fontWeight: FontWeight.w800, color: ink),
                  ),
                ),
                if (npay)
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                    decoration: BoxDecoration(
                      color: const Color(0xFF03C75A),
                      borderRadius: BorderRadius.circular(6),
                    ),
                    child: const Text(
                      'N Pay',
                      style: TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.w700),
                    ),
                  ),
              ],
            ),
            if (dateStr.isNotEmpty || timeStr.isNotEmpty || staff.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                [if (dateStr.isNotEmpty) dateStr, if (timeStr.isNotEmpty) timeStr, if (staff.isNotEmpty) staff].join(' · '),
                style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: ink),
              ),
            ],
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('naver-map-open-btn'),
                  onPressed: () => launchOrNotify(
                    context,
                    () => Desk.openNaverMap(query: venue),
                    '네이버 지도를 열 수 없어요. 기기에 앱이나 브라우저가 있는지 확인해 주세요.',
                  ),
                  icon: const Icon(Icons.map_outlined, size: 17),
                  label: const Text('네이버 지도로 위치·길찾기'),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('kakao-map-open-btn'),
                  onPressed: () => launchOrNotify(
                    context,
                    () => Desk.openKakaoMap(query: venue),
                    '카카오맵을 열 수 없어요. 기기에 앱이나 브라우저가 있는지 확인해 주세요.',
                  ),
                  icon: const Icon(Icons.place_outlined, size: 17),
                  label: const Text('카카오맵 열기'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildNaverShoppingCard(Json shop, List<Json> buttons) {
    final adCount = shop['sponsored_filtered_count'] is num ? (shop['sponsored_filtered_count'] as num).toInt() : 0;
    final rawOffers = (shop['offers'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
    final offers = rawOffers.where((o) => o['is_sponsored'] != true).take(4).toList();
    return Card(
      key: const ValueKey('naver-shopping-card'),
      color: blueTint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: blueHighlight),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.shopping_bag_outlined, color: brandBlue, size: 19),
                const SizedBox(width: 6),
                const Expanded(
                  child: Text(
                    '네이버 쇼핑 가격비교 (총액순)',
                    style: TextStyle(fontWeight: FontWeight.w800, color: ink),
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                  decoration: BoxDecoration(
                    color: paper,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: line),
                  ),
                  child: Text(
                    '광고 $adCount건 제외',
                    style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: dim),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            for (final o in offers)
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        '${o['vendor'] ?? '판매처'} · ${o['effective_total_krw'] ?? o['price_krw']}원'
                        '${o['delivery_badge'] is String && (o['delivery_badge'] as String).isNotEmpty ? ' (${o['delivery_badge']})' : ''}'
                        '${(o['npay_points_krw'] is num ? (o['npay_points_krw'] as num).toInt() : 0) > 0 ? ' · N페이 +${o['npay_points_krw']}원' : ''}',
                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                      ),
                    ),
                    if (o['button_id'] is int)
                      TextButton(
                        onPressed: _busy
                            ? null
                            : () {
                                final b = buttons.where((btn) => btn['id'] == o['button_id']).firstOrNull;
                                if (b != null) _clickButton(b);
                              },
                        child: const Text('열기'),
                      ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildNaverSearchCard(Json search) {
    final adCount = search['ad_filtered_count'] is num ? (search['ad_filtered_count'] as num).toInt() : 0;
    final cards = (search['cards'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
    return Card(
      key: const ValueKey('naver-search-card'),
      color: paper,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: line),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.search_rounded, color: brandBlue, size: 19),
                const SizedBox(width: 6),
                const Expanded(
                  child: Text('네이버 검색 핵심 요약', style: TextStyle(fontWeight: FontWeight.w800)),
                ),
                Text('광고 $adCount건 제외', style: const TextStyle(fontSize: 11, color: dim)),
              ],
            ),
            const SizedBox(height: 8),
            for (final c in cards.take(4))
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '[${c['source_kind'] ?? 'web'}] ${c['title'] ?? ''}',
                      style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                    ),
                    if ((c['snippet'] as String?)?.isNotEmpty == true)
                      Text(
                        '${c['date'] ?? ''} ${c['snippet'] ?? ''}'.trim(),
                        style: const TextStyle(fontSize: 12, color: dim),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildPayCompanionBar() {
    final ordered = <(String id, String label, String emoji)>[
      ('naver_pay', '네이버페이 열기', '🟢'),
      ('kakao_pay', '카카오페이 열기', '🟡'),
      ('toss_pay', '토스페이 열기', '🔵'),
    ]..sort((a, b) => a.$1 == _preferredPay ? -1 : b.$1 == _preferredPay ? 1 : 0);

    return Container(
      key: const ValueKey('pay-companion-bar'),
      margin: const EdgeInsets.only(top: 10),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: paper,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: blueHighlight),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            '결제 비밀번호·카드 저장 없음 · 내 폰 간편결제 바로 열기',
            style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: ink),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final item in ordered)
                item.$1 == _preferredPay
                    ? FilledButton.tonal(
                        key: ValueKey('pay-handoff-${item.$1}'),
                        onPressed: () => launchOrNotify(
                          context,
                          () => Desk.openPayCompanion(item.$1),
                          '해당 페이 앱을 열 수 없어요. 기기에 앱이 설치되어 있는지 확인해 주세요.',
                        ),
                        child: Text('${item.$3} ${item.$2} (선호)'),
                      )
                    : OutlinedButton(
                        key: ValueKey('pay-handoff-${item.$1}'),
                        onPressed: () => launchOrNotify(
                          context,
                          () => Desk.openPayCompanion(item.$1),
                          '해당 페이 앱을 열 수 없어요. 기기에 앱이 설치되어 있는지 확인해 주세요.',
                        ),
                        child: Text('${item.$3} ${item.$2}'),
                      ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildHumanHandoffCard(String gate, String? host, {Json? obs}) {
    final pureHost = widget.desk.serverPureHost;
    final remaining = (90 - _gateTicks * 3).clamp(0, 90);
    final isCoupangAntiBot = obs?['anti_bot_vendor'] == 'coupang';
    final fallbackVendors = (obs?['fallback_vendors'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
    return Card(
      key: const ValueKey('human-handoff-card'),
      color: blueTint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: blueHighlight),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.shield_outlined, color: brandBlue, size: 20),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    '직접 확인 필요 · ${gate == 'login' ? '로그인' : gate == 'captcha' ? '보안 문자' : gate == 'payment' ? '결제 확인' : '보호 주소'}${host != null && host.isNotEmpty ? ' ($host)' : ''}',
                    style: const TextStyle(fontWeight: FontWeight.w700, color: ink),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Text(_gateMessage(gate), style: const TextStyle(fontSize: 13, height: 1.4)),
            if (gate == 'payment') _buildPayCompanionBar(),
            if (isCoupangAntiBot) ...[
              const SizedBox(height: 10),
              Container(
                key: const ValueKey('coupang-fallback-card'),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: const Color(0xFFFFF8E6),
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: const Color(0xFFE0A800)),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      '쿠팡 접근 제한 감지 · 네이버 쇼핑 다른 판매처 추천',
                      style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12),
                    ),
                    for (final v in fallbackVendors.take(2))
                      Text(
                        '• ${v['vendor'] ?? '대안몰'}: ${v['effective_total_krw'] ?? v['price_krw']}원',
                        style: const TextStyle(fontSize: 12),
                      ),
                    if (obs?['has_back_tab'] == true) ...[
                      const SizedBox(height: 6),
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _backTab,
                        icon: const Icon(Icons.arrow_back_rounded, size: 16),
                        label: const Text('가격비교 목록에서 차순위 몰 고르기'),
                      ),
                    ],
                  ],
                ),
              ),
            ],
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton.icon(
                  key: const ValueKey('handoff-focus-btn'),
                  onPressed: _busy ? null : _focusChromeWindow,
                  icon: const Icon(Icons.open_in_new_rounded, size: 18),
                  label: const Text('맥에서 창 앞으로'),
                ),
                if (pureHost != null && pureHost.isNotEmpty)
                  OutlinedButton.icon(
                    key: const ValueKey('handoff-copy-host-btn'),
                    onPressed: _copyMacHost,
                    icon: const Icon(Icons.copy_rounded, size: 18),
                    label: const Text('접속 주소 복사'),
                  ),
                if (_canLaunchVnc && pureHost != null && pureHost.isNotEmpty)
                  OutlinedButton.icon(
                    key: const ValueKey('handoff-vnc-btn'),
                    onPressed: _openVncScreen,
                    icon: const Icon(Icons.desktop_mac_rounded, size: 18),
                    label: const Text('VNC 앱으로 맥 화면 열기'),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              _gatePollingPaused
                  ? '자동 감지를 잠시 멈췄어요. 완료 후 아래 버튼을 눌러 주세요.'
                  : '3초마다 해제 여부를 확인하고 있어요… (남은 대기 $remaining초)',
              style: const TextStyle(color: dim, fontSize: 12),
            ),
            const SizedBox(height: 8),
            SizedBox(
              width: double.infinity,
              child: FilledButton.tonalIcon(
                key: const ValueKey('handoff-verify-btn'),
                onPressed: _busy ? null : _observe,
                icon: const Icon(Icons.check_circle_outline_rounded),
                label: const Text('직접 완료했어요 · 다시 확인'),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final obs = _observation;
    final gate = obs?['gate'] as String?;
    final shot = _decodeShot(obs?['screenshot_b64']);
    final buttons = (obs?['buttons'] as List?)?.cast<Json>() ?? const <Json>[];
    final inputs = (obs?['inputs'] as List?)?.cast<Json>() ?? const <Json>[];
    final builtin = _sites.where((s) => !s.custom).toList();
    final custom = _sites.where((s) => s.custom).toList();
    final collapsedPool = [
      ...builtin.where((s) => s.id == _site),
      ...builtin.where((s) => s.id != _site && s.loggedIn),
      ...builtin.where((s) => s.id != _site && !s.loggedIn),
    ];
    final visibleBuiltin = _showAllSites ? builtin : collapsedPool.take(6).toList();
    final hiddenBuiltinCount = builtin.length - visibleBuiltin.length;
    final activeSiteLabel = _sites.where((s) => s.id == _site).firstOrNull?.label ?? _site;
    final showSiteGrid = obs == null || _showSitesWhenOpen;

    return Scaffold(
      appBar: AppBar(
        title: const Text('맥 전용 Chrome'),
        actions: [
          if (widget.desk.paired)
            TextButton(
              key: const ValueKey('web-session-clear-cookies'),
              onPressed: _busy ? null : _clearCookies,
              child: const Text('세션 비우기'),
            ),
        ],
      ),
      body: SafeArea(
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
              children: [
                if (_busy) const LinearProgressIndicator(semanticsLabel: '처리 중'),
                ...browserTurnNote(
                  position: _waitPosition,
                  cancelled: _waitCancelled,
                  onCancel: () => setState(() => _waitCancelled = true),
                ),
                if (_liveProgress != null && _liveProgress!['active'] == true) ...[
                  const SizedBox(height: 8),
                  Container(
                    key: const ValueKey('web-session-progress-banner'),
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                    decoration: BoxDecoration(
                      color: blueTint,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: blueHighlight),
                    ),
                    child: Text(
                      '진행 중 (${_liveProgress!['step'] ?? 1}/${_liveProgress!['max_steps'] ?? 4}단계) · ${_liveProgress!['detail'] ?? '화면 확인 중'}',
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: brandBlue),
                    ),
                  ),
                ],
                if (showSiteGrid) ...[
                  AssistantPrompt(
                    '일상 Chrome이 아닌 맥의 격리된 전용 Chrome 프로필에서 열어요. 1회 로그인 후 원격으로 화면을 보고 한 단계씩 승인할 수 있어요. (쿠키 보관 주기 $_ttlDays일)',
                  ),
                  const SizedBox(height: 8),
                  if (_showAllSites) ...[
                    for (final group in _siteCategories) ...[
                      Padding(
                        padding: const EdgeInsets.only(top: 6, bottom: 4),
                        child: Text(
                          group.$1,
                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: dim),
                        ),
                      ),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          for (final item in builtin.where((s) => group.$2.contains(s.id)))
                            ChoiceChip(
                              avatar: item.loggedIn
                                  ? const Icon(Icons.verified_user_rounded, size: 15, color: brandBlue)
                                  : null,
                              label: Text(item.label, maxLines: 1, overflow: TextOverflow.ellipsis),
                              selected: _site == item.id,
                              onSelected: _busy ? null : (_) => setState(() => _site = item.id),
                            ),
                        ],
                      ),
                    ],
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        if (builtin.length > 6)
                          ActionChip(
                            key: const ValueKey('toggle-all-sites-chip'),
                            label: const Text('접기'),
                            onPressed: () => setState(() => _showAllSites = false),
                          ),
                        if (widget.desk.paired)
                          ActionChip(
                            key: const ValueKey('add-custom-site-chip'),
                            avatar: const Icon(Icons.add_rounded, size: 18, color: brandBlue),
                            label: const Text('사이트 추가'),
                            onPressed: _busy ? null : _openAddSiteSheet,
                          ),
                      ],
                    ),
                  ] else
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        for (final item in visibleBuiltin)
                          ChoiceChip(
                            avatar: item.loggedIn
                                ? const Icon(Icons.verified_user_rounded, size: 15, color: brandBlue)
                                : null,
                            label: Text(item.label, maxLines: 1, overflow: TextOverflow.ellipsis),
                            selected: _site == item.id,
                            onSelected: _busy ? null : (_) => setState(() => _site = item.id),
                          ),
                        if (hiddenBuiltinCount > 0)
                          ActionChip(
                            key: const ValueKey('toggle-all-sites-chip'),
                            label: Text('사이트 더보기 (+$hiddenBuiltinCount)'),
                            onPressed: () => setState(() => _showAllSites = true),
                          ),
                        if (widget.desk.paired)
                          ActionChip(
                            key: const ValueKey('add-custom-site-chip'),
                            avatar: const Icon(Icons.add_rounded, size: 18, color: brandBlue),
                            label: const Text('사이트 추가'),
                            onPressed: _busy ? null : _openAddSiteSheet,
                          ),
                      ],
                    ),
                  if (custom.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        for (final item in custom)
                          InputChip(
                            avatar: item.loggedIn
                                ? const Icon(Icons.verified_user_rounded, size: 15, color: brandBlue)
                                : const Icon(Icons.public_rounded, size: 15, color: dim),
                            label: Text(item.label, maxLines: 1, overflow: TextOverflow.ellipsis),
                            selected: _site == item.id,
                            onSelected: _busy ? null : (_) => setState(() => _site = item.id),
                            onDeleted: _busy ? null : () => _deleteCustomSite(item.id, item.label),
                          ),
                      ],
                    ),
                  ],
                  const SizedBox(height: 12),
                  TextField(
                    controller: _query,
                    enabled: !_busy,
                    maxLength: 80,
                    decoration: const InputDecoration(
                      labelText: '검색 키워드 (선택 · 개인정보 제외)',
                      hintText: '예) 성수동 파스타',
                      counterText: '',
                    ),
                  ),
                  const SizedBox(height: 10),
                ] else ...[
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '현재 사이트 · $activeSiteLabel (보관 $_ttlDays일)',
                          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: dim),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      TextButton(
                        onPressed: () => setState(() => _showSitesWhenOpen = true),
                        child: const Text('사이트 변경'),
                      ),
                    ],
                  ),
                ],
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton.icon(
                      onPressed: _busy || !widget.desk.paired ? null : _openSite,
                      icon: const Icon(Icons.open_in_browser_outlined),
                      label: const Text('맥 전용 Chrome에서 열기'),
                    ),
                    OutlinedButton.icon(
                      onPressed: _busy || !widget.desk.paired ? null : _observe,
                      icon: const Icon(Icons.refresh),
                      label: const Text('다시 확인'),
                    ),
                    if (widget.desk.paired)
                      OutlinedButton.icon(
                        key: const ValueKey('register-routine-btn'),
                        onPressed: _busy ? null : _registerRoutine,
                        icon: const Icon(Icons.event_repeat_rounded),
                        label: const Text('반복 루틴 등록'),
                      ),
                    if (obs != null && obs['has_back_tab'] == true)
                      OutlinedButton.icon(
                        key: const ValueKey('web-session-back-tab-btn'),
                        onPressed: _busy ? null : _backTab,
                        icon: const Icon(Icons.arrow_back_rounded, size: 17),
                        label: const Text('← 가격비교 목록으로 돌아가기'),
                      ),
                    if (obs != null)
                      TextButton(
                        onPressed: _busy ? null : _closeTab,
                        child: const Text('탭 닫기'),
                      ),
                  ],
                ),
                if (_error != null) ...[
                  const SizedBox(height: 10),
                  Semantics(
                    liveRegion: true,
                    child: Note(_error!, attention: true),
                  ),
                ],
                if (_acted != null || _reason != null || _stepsSummary != null) ...[
                  const SizedBox(height: 10),
                  Note([?_acted, ?_reason, ?_stepsSummary].join('\n')),
                ],
                if (_stop?.handoffUrl case final url?) ...[
                  const SizedBox(height: 10),
                  OutlinedButton.icon(
                    key: const ValueKey('web-session-phone-handoff'),
                    onPressed: () => openWebHandoffOrTell(context, url),
                    icon: const Icon(Icons.smartphone_rounded, size: 18),
                    label: Text(phoneHandoffLabel),
                  ),
                ],
                if (obs != null) ...[
                  const SizedBox(height: 14),
                  if (gate != null) ...[
                    Semantics(
                      liveRegion: true,
                      child: _buildHumanHandoffCard(gate, obs['host'] as String?, obs: obs),
                    ),
                    const SizedBox(height: 10),
                  ],
                  SheetBox(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${obs['title'] ?? ''}',
                          style: Theme.of(context).textTheme.titleMedium?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        if (obs['host'] is String && (obs['host'] as String).isNotEmpty)
                          Text(
                            '${obs['host']}',
                            style: const TextStyle(color: dim, fontSize: 12),
                          ),
                        if (shot != null) ...[
                          const SizedBox(height: 10),
                          Container(
                            decoration: BoxDecoration(
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: blueHighlight),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                                  decoration: const BoxDecoration(
                                    color: blueTint,
                                    borderRadius: BorderRadius.vertical(top: Radius.circular(9)),
                                  ),
                                  child: const Row(
                                    children: [
                                      Icon(Icons.screenshot_monitor_rounded, size: 15, color: brandBlue),
                                      SizedBox(width: 6),
                                      Expanded(
                                        child: Text(
                                          '맥 전용 Chrome 실시간 화면 스냅샷',
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: brandBlue),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                ClipRRect(
                                  borderRadius: const BorderRadius.vertical(bottom: Radius.circular(9)),
                                  child: Image.memory(
                                    shot,
                                    fit: BoxFit.contain,
                                    gaplessPlayback: true,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                        if (obs['excerpt'] is String && (obs['excerpt'] as String).isNotEmpty) ...[
                          const SizedBox(height: 10),
                          Text(
                            '${obs['excerpt']}',
                            style: const TextStyle(height: 1.45),
                          ),
                        ],
                      ],
                    ),
                  ),
                  if (obs['rail_analysis'] is Map) ...[
                    const SizedBox(height: 10),
                    _buildRailAnalysisCard(Map<String, dynamic>.from(obs['rail_analysis'] as Map), buttons),
                  ],
                  if (obs['naver_booking_analysis'] is Map) ...[
                    const SizedBox(height: 10),
                    _buildNaverBookingCard(Map<String, dynamic>.from(obs['naver_booking_analysis'] as Map)),
                  ],
                  if (obs['naver_shopping_analysis'] is Map) ...[
                    const SizedBox(height: 10),
                    _buildNaverShoppingCard(Map<String, dynamic>.from(obs['naver_shopping_analysis'] as Map), buttons),
                  ],
                  if (obs['naver_search_analysis'] is Map) ...[
                    const SizedBox(height: 10),
                    _buildNaverSearchCard(Map<String, dynamic>.from(obs['naver_search_analysis'] as Map)),
                  ],
                  if (gate == null) ...[
                    const Heading('AI로 다음 단계 진행'),
                    TextField(
                      key: const ValueKey('web-session-goal'),
                      controller: _goal,
                      enabled: !_busy,
                      maxLength: 160,
                      onChanged: (_) => setState(() {}),
                      decoration: const InputDecoration(
                        labelText: '원하는 작업',
                        hintText: '예) 오후 7시 2명 자리 찾기',
                        counterText: '',
                      ),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        FilledButton.icon(
                          onPressed: _busy || _goal.text.trim().isEmpty
                              ? null
                              : () => _aiStep(autoLoop: true),
                          icon: const Icon(Icons.playlist_play_rounded),
                          label: const Text('확정 직전까지 AI 자동 진행'),
                        ),
                        OutlinedButton.icon(
                          onPressed: _busy || _goal.text.trim().isEmpty
                              ? null
                              : _aiStep,
                          icon: const Icon(Icons.auto_awesome_outlined),
                          label: const Text('AI에게 다음 단계 진행 맡기기'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        Expanded(
                          child: TextField(
                            key: const ValueKey('web-session-steer'),
                            controller: _steer,
                            maxLength: 160,
                            onChanged: (_) => setState(() {}),
                            decoration: const InputDecoration(
                              labelText: '실행 중 지시 변경 (Steer)',
                              hintText: '예) 18시 30분 우등으로 변경',
                              counterText: '',
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        OutlinedButton(
                          onPressed: _steering || _steer.text.trim().isEmpty
                              ? null
                              : _sendSteer,
                          child: const Text('지시 반영'),
                        ),
                      ],
                    ),
                    if (inputs.isNotEmpty) ...[
                      const Heading('입력칸'),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          for (final inp in inputs)
                            OutlinedButton.icon(
                              onPressed: _busy ? null : () => _fillInput(inp),
                              icon: const Icon(Icons.edit_outlined, size: 16),
                              label: Text('${inp['label']}'),
                            ),
                        ],
                      ),
                    ],
                    if (buttons.isNotEmpty) ...[
                      const Heading('화면 버튼'),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          for (final btn in buttons)
                            btn['payment'] == true
                                ? OutlinedButton(
                                    onPressed: null,
                                    child: Text('${btn['label']} (맥에서 직접 결제)'),
                                  )
                                : ActionChip(
                                    label: Text(
                                      btn['commit'] == true
                                          ? '${btn['label']} (승인 필요)'
                                          : '${btn['label']}',
                                    ),
                                    onPressed: _busy
                                        ? null
                                        : () => _clickButton(btn),
                                  ),
                        ],
                      ),
                    ],
                  ],
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _CustomSiteSheet extends StatefulWidget {
  const _CustomSiteSheet({required this.desk});

  final Desk desk;

  @override
  State<_CustomSiteSheet> createState() => _CustomSiteSheetState();
}

class _CustomSiteSheetState extends State<_CustomSiteSheet> {
  final _urlCtrl = TextEditingController();
  final _labelCtrl = TextEditingController();
  String? _inlineError;
  bool _saving = false;

  @override
  void dispose() {
    _urlCtrl.dispose();
    _labelCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final rawUrl = _urlCtrl.text.trim();
    if (rawUrl.isEmpty) {
      setState(() => _inlineError = '도메인 주소를 입력해 주세요.');
      return;
    }
    setState(() {
      _saving = true;
      _inlineError = null;
    });
    try {
      final res = await widget.desk.webSession('sites_add', {
        'url': rawUrl,
        if (_labelCtrl.text.trim().isNotEmpty) 'label': _labelCtrl.text.trim(),
      });
      if (mounted) Navigator.pop(context, res);
    } on Problem catch (e) {
      if (mounted) {
        setState(() {
          _saving = false;
          _inlineError = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _saving = false;
          _inlineError = '사이트를 추가하지 못했어요.';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(
          20,
          20,
          20,
          20 + MediaQuery.viewInsetsOf(context).bottom,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              '자주 쓰는 웹 사이트 추가',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 6),
            const Text(
              '일반 쇼핑몰·예매 사이트(https://)만 등록할 수 있으며, 취소표 감시에도 바로 쓸 수 있어요.',
              style: TextStyle(color: dim, fontSize: 13),
            ),
            const SizedBox(height: 14),
            TextField(
              key: const ValueKey('custom-site-url'),
              controller: _urlCtrl,
              enabled: !_saving,
              keyboardType: TextInputType.url,
              maxLength: 160,
              decoration: const InputDecoration(
                labelText: '도메인 또는 https:// 주소',
                hintText: '예) ohou.se 또는 https://ohou.se',
                counterText: '',
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              key: const ValueKey('custom-site-label'),
              controller: _labelCtrl,
              enabled: !_saving,
              maxLength: 24,
              decoration: const InputDecoration(
                labelText: '표시 이름 (선택 · 최대 24자)',
                hintText: '예) 오늘의집',
                counterText: '',
              ),
            ),
            if (_inlineError != null) ...[
              const SizedBox(height: 8),
              Text(
                _inlineError!,
                style: TextStyle(color: Theme.of(context).colorScheme.error, fontSize: 13),
              ),
            ],
            const SizedBox(height: 14),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  onPressed: _saving ? null : () => Navigator.pop(context),
                  child: const Text('취소'),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  key: const ValueKey('custom-site-submit'),
                  onPressed: _saving ? null : _submit,
                  child: Text(_saving ? '확인 중…' : '허용 목록 추가'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _SessionManageDialog extends StatefulWidget {
  const _SessionManageDialog({required this.initialTtlDays});

  final int initialTtlDays;

  @override
  State<_SessionManageDialog> createState() => _SessionManageDialogState();
}

class _SessionManageDialogState extends State<_SessionManageDialog> {
  late int _ttlDays = widget.initialTtlDays;

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('전용 Chrome 세션 관리'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text(
            '전용 브라우저의 사이트 로그인 쿠키만 깔끔히 지워져요. 평소 쓰는 내 Chrome 프로필과 단골 노선은 유지돼요.',
          ),
          const SizedBox(height: 12),
          const Text(
            '쿠키 보관 주기',
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            children: [
              for (final days in const [7, 14, 30])
                ChoiceChip(
                  key: ValueKey('ttl-days-$days'),
                  label: Text('$days일'),
                  selected: _ttlDays == days,
                  onSelected: (_) => setState(() => _ttlDays = days),
                ),
            ],
          ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('취소'),
        ),
        if (_ttlDays != widget.initialTtlDays)
          OutlinedButton(
            key: const ValueKey('save-ttl-only-btn'),
            onPressed: () => Navigator.pop(context, (clear: false, ttlDays: _ttlDays)),
            child: const Text('주기만 저장'),
          ),
        FilledButton(
          onPressed: () => Navigator.pop(context, (clear: true, ttlDays: _ttlDays)),
          child: const Text('세션 비우기'),
        ),
      ],
    );
  }
}

class _RoutineDialog extends StatefulWidget {
  const _RoutineDialog({required this.siteLabel});

  final String siteLabel;

  @override
  State<_RoutineDialog> createState() => _RoutineDialogState();
}

class _RoutineDialogState extends State<_RoutineDialog> {
  String _schedule = 'daily';
  late final _goalCtrl = TextEditingController(
    text: '${widget.siteLabel} 빈자리·재입고 확인',
  );

  @override
  void dispose() {
    _goalCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('${widget.siteLabel} 반복 루틴 등록'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 6,
            children: [
              for (final entry in const [
                ('daily', '매일'),
                ('weekly', '매주 금'),
                ('monthly', '매월 1일'),
              ])
                ChoiceChip(
                  label: Text(entry.$2),
                  selected: _schedule == entry.$1,
                  onSelected: (_) => setState(() => _schedule = entry.$1),
                ),
            ],
          ),
          const SizedBox(height: 10),
          TextField(
            controller: _goalCtrl,
            maxLength: 120,
            decoration: const InputDecoration(
              labelText: '확인 목표',
              counterText: '',
            ),
          ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('취소'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(
            context,
            (schedule: _schedule, goal: _goalCtrl.text.trim()),
          ),
          child: const Text('루틴 등록'),
        ),
      ],
    );
  }
}

class _FillInputDialog extends StatefulWidget {
  const _FillInputDialog({required this.title});

  final String title;

  @override
  State<_FillInputDialog> createState() => _FillInputDialogState();
}

class _FillInputDialogState extends State<_FillInputDialog> {
  final _ctrl = TextEditingController();

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(widget.title),
      content: TextField(
        controller: _ctrl,
        maxLength: 80,
        autofocus: true,
        decoration: const InputDecoration(
          hintText: '검색어나 조건 입력 (개인정보 제외)',
          counterText: '',
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('취소'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(context, _ctrl.text.trim()),
          child: const Text('입력'),
        ),
      ],
    );
  }
}
