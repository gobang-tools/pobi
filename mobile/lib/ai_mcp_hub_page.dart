import 'dart:async' show unawaited;
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'design.dart';
import 'desk.dart';

Future<Json?> _pickAndParseReceipt(
  Desk desk,
  String kind, {
  TextEditingController? textCtrl,
}) async {
  final picked = await Desk.pickReceiptDocument(kind);
  if (picked == null) return null;
  final b64 = (picked['b64'] ?? '').toString();
  if (b64.isEmpty) {
    throw const Problem('선택한 파일이 비어 있어요.', 400);
  }
  final pickedKind = (picked['kind'] ?? kind).toString();
  if (pickedKind == 'text') {
    final decoded = utf8.decode(base64Decode(b64), allowMalformed: true);
    if (textCtrl != null) textCtrl.text = decoded;
    return desk.receiptParse({'text': decoded});
  }
  if (pickedKind == 'pdf') {
    return desk.receiptParse({'pdf_b64': b64});
  }
  return desk.receiptParse({'image_b64': b64});
}

const List<Map<String, dynamic>> _offlinePlatformGuides = [
  {
    'id': 'windows_pc',
    'title': '윈도우 PC 사양별 AI · 서버 추천',
    'badge': 'RTX 3060/4060 = 젬마 이포비(Gemma 4 E4B) 최적',
    'summary': '윈도우 컴퓨터는 외장 그래픽카드(VRAM) 유무에 따라 무료 API 체인과 로컬 Gemma 4 E4B를 자동 선택하면 끊김 없이 0원으로 쓸 수 있어요.',
    'six_w': {
      'who': '윈도우 데스크톱이나 노트북을 가진 일반 사용자·게이머',
      'when': '무료 API 한도가 찼거나 인터넷 없이도 내 PC에서 0원으로 쓰고 싶을 때',
      'where': '집/사무실 윈도우 PC의 Ollama(11434)와 개인 비서 서버',
      'what': 'VRAM 6~8GB면 젬마 이포비(Gemma 4 E4B), 내장GPU면 Groq·Gemini 무료 체인',
      'how': 'Ollama 설치 후 `ollama run gemma4:e4b` 실행 → 앱에서 원탭 감지',
      'why': 'VRAM 안에 모델이 통째로 올라가 응답이 빠르고 토큰 과금이 영구 0원이기 때문',
    },
    'cause_effect': [
      {
        'cause': 'VRAM 6~8GB(RTX 3060/4060급)에 4비트 압축 Gemma 4 E4B(~4.5~6GB)를 올림',
        'effect': '메모리 스왑 없이 GPU만으로 한국어 대화·영수증 정리·도구 JSON 출력을 빠르게 무제한 처리함',
        'fallback': '외장 GPU가 없으면 자동 감지해 Groq → Gemini → OpenRouter 무료 체인으로 전환',
      },
    ],
  },
  {
    'id': 'iphone_pro_max',
    'title': '아이폰 · 리모컨 역할 기준',
    'badge': '아이폰 = 리모컨 · AI와 브라우저는 맥/PC 서버에서 실행',
    'summary': '이 앱은 아이폰에서 AI를 돌리지 않는 리모컨이에요. 대화·AI·격리 Chrome은 모두 집의 맥이나 PC 서버에서 돌고, 아이폰은 지시하고 승인하고 결과를 받아요.',
    'six_w': {
      'who': '집의 맥·PC에 비서 서버를 켜 두고 밖에서 아이폰으로 쓰는 사용자',
      'when': '외출 중 비서에게 일을 맡기거나, 예매·결제 직전 승인 카드를 눌러야 할 때',
      'where': '아이폰 앱(리모컨) ↔ Tailscale HTTPS ↔ 집의 맥·PC 서버',
      'what': '대화·AI 호출·격리 Chrome 조작은 서버가 하고, 아이폰은 지시·승인·결과 확인만 함',
      'how': '서버와 한 번 기기 연결(페어링)한 뒤 앱에서 말로 지시하고, 멈춘 단계에서 승인',
      'why': 'iOS는 앱이 백그라운드로 가면 곧 멈추고 데스크톱 Chrome도 없어서, 24시간 일하는 쪽은 서버여야 하기 때문',
    },
    'cause_effect': [
      {
        'cause': 'iOS 운영체제가 앱 백그라운드 전환 약 30초 후 백그라운드 네트워크 소켓을 일시 정지함',
        'effect': '아이폰은 화면을 끈 채 24시간 빈자리 감시·텔레그램 봇 서버 역할을 할 수 없음',
        'fallback': '24시간 일은 집의 맥미니·윈도우 PC·남는 안드로이드 공기계 서버가 맡고, 아이폰은 리모컨으로 사용',
      },
      {
        'cause': '이 앱에는 폰 안에서 언어 모델을 돌리는 실행 엔진이 들어 있지 않음',
        'effect': '아이폰 사양(RAM)과 상관없이 AI 대화는 서버에 연결돼 있어야 동작함',
        'fallback': '서버가 꺼져 있으면 기기 연결 화면에서 상태를 확인하고 맥·PC를 켬',
      },
    ],
  },
  {
    'id': 'android_server',
    'title': '안드로이드 폰 · 남는 공기계 24시간 서버 기준',
    'badge': 'RAM 8GB 최소 / 12GB 권장 · 24시간 홈 서버 가능',
    'summary': '안드로이드는 포그라운드 상시 실행을 허용하므로 남는 플래그십 공기계를 월 전기세 수백 원짜리 24시간 AI 서버로 쓸 수 있어요.',
    'six_w': {
      'who': '서랍 속 안드로이드 공기계(갤럭시 S23/S24 울트라 등)를 홈 서버로 쓰려는 사용자',
      'when': 'PC를 24시간 켜두기 부담스럽고 조용한 초저전력 홈 서버가 필요할 때',
      'where': '충전기에 꽂힌 안드로이드 공기계 (배터리 제한 없음 설정)',
      'what': '무료 API 체인·텔레그램·캘린더·MCP 24시간 서버 (12GB RAM이면 Gemma 4 E4B 겸용)',
      'how': '상시 충전 + [배터리 사용량: 제한 없음] + 포그라운드 알림 고정 후 서버 구동',
      'why': '안드로이드 OS가 상시 백그라운드 데몬을 허용하고 소비전력이 3~5W로 매우 낮기 때문',
    },
    'cause_effect': [
      {
        'cause': 'Snapdragon 8 Gen 2+ · RAM 12GB 기기에서 배터리 최적화를 끄고 상시 충전 연결',
        'effect': '도즈(Doze) 절전 끊김 없이 24시간 텔레그램·MCP·브리핑 서버와 로컬 AI가 안정 동작함',
        'fallback': '데스크톱 Chrome 웹 클릭 자동화만 필요할 때 집 맥/윈도우 PC를 보조 노드로 추가',
      },
    ],
  },
  {
    'id': 'mac_server',
    'title': '맥미니 · 맥북 상시 서버 기준 (8GB vs 16GB+)',
    'badge': 'M1 8GB = 무료 체인+Chrome 절약 · M4 16GB+ = Gemma 4 E4B',
    'summary': '8GB 맥미니는 무료 API 체인 + Chrome 5분 자동 종료로 스왑 없이 쾌적하게 돌고, 16GB 이상 맥은 로컬 Gemma 4 E4B까지 함께 품을 수 있어요.',
    'six_w': {
      'who': '웹 자동화(코레일·네이버·캐치테이블)까지 24시간 다 쓰고 싶은 사용자',
      'when': '외부 아이폰·텔레그램으로 지시하면 집 맥이 격리 Chrome으로 대신 준비해 주길 원할 때',
      'where': 'macOS `launchd` 백그라운드 데몬 + `~/.openclaw/.env` 키 보관소',
      'what': '8GB는 무료 API 체인+Chrome 유휴 회수, 16GB+는 로컬 Gemma 4 E4B까지 풀스택 가동',
      'how': '`service.py install-launchd` 등록 + 잠자기 해제 후 폰에서 QR 1회 연결',
      'why': '가정용 IP + 데스크톱 Chrome 격리 프로필 조합이라 클라우드 봇 차단을 피하기 때문',
    },
    'cause_effect': [
      {
        'cause': '8GB 맥미니에서 Chrome 유휴 300초 자동 종료 + 무과금 무료 API 체인을 켬',
        'effect': '스왑 메모리 폭증 없이 상시 RAM 1GB 미만으로 24시간 쾌적하게 동작함',
        'fallback': '16GB+ 맥에서는 Ollama Gemma 4 E4B를 켜 오프라인 0원 보조 엔진 추가',
      },
    ],
  },
  {
    'id': 'opensource_selfhost',
    'title': '오픈소스 셀프호스팅 최소 · 권장 사양',
    'badge': 'API 중계 모드 RAM 4GB · 로컬 AI 완전체 RAM 16GB+',
    'summary': '직접 오픈소스로 호스팅할 때는 "무료 API 연결형"인지 "로컬 AI 내장형"인지에 따라 요구 사양이 나뉩니다.',
    'six_w': {
      'who': '오픈소스 코드를 직접 내려받아 집 서버·리눅스·미니PC에 호스팅하려는 사용자',
      'when': '내 데이터가 외부 플랫폼에 남지 않는 완전 독립 비서를 구축하고 싶을 때',
      'where': 'Python 3.11+ 환경 (Intel N100 미니PC / 라즈베리파이5 / 맥 / 윈도우)',
      'what': '표준 라이브러리 기반 경량 서버 + SQLite FTS5 기억 + Playwright(선택)',
      'how': '무료 API형은 4GB RAM부터 시작, 로컬 Gemma 4 E4B 자립형은 16GB RAM 이상 준비',
      'why': '무거운 Vector DB를 빼고 SQLite FTS5 + 온디맨드 MCP로 상시 메모리 점유를 최소화했기 때문',
    },
    'cause_effect': [
      {
        'cause': 'SQLite FTS5 검색과 온디맨드(호출 시 실행) MCP 구조를 채택함',
        'effect': '상시 대기 RAM 80~150MB로 4GB 저사양 미니PC에서도 24시간 안정 운영 가능',
        'fallback': '로컬 LLM 자립형으로 키울 때는 RAM 16GB+ 및 8GB VRAM 환경으로 확장',
      },
    ],
  },
];

Future<void> showReceiptQuickSheet(
  BuildContext context,
  Desk desk, {
  VoidCallback? onCreated,
}) async {
  await showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    showDragHandle: true,
    builder: (ctx) => _ReceiptQuickSheet(desk: desk, onCreated: onCreated),
  );
}

class _ReceiptQuickSheet extends StatefulWidget {
  const _ReceiptQuickSheet({required this.desk, this.onCreated});
  final Desk desk;
  final VoidCallback? onCreated;

  @override
  State<_ReceiptQuickSheet> createState() => _ReceiptQuickSheetState();
}

class _ReceiptQuickSheetState extends State<_ReceiptQuickSheet> {
  final _textCtrl = TextEditingController();
  bool _busy = false;
  String? _error;
  Json? _parsed;

  @override
  void dispose() {
    _textCtrl.dispose();
    super.dispose();
  }

  Future<void> _parse() async {
    final text = _textCtrl.text.trim();
    if (text.isEmpty || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final res = await widget.desk.receiptParse({'text': text});
      if (mounted) setState(() => _parsed = res);
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (e) {
      if (mounted) {
        setState(
          () => _error = isNetworkError(e)
              ? describeNetworkError(e, host: widget.desk.serverPureHost)
              : '영수증을 분석하지 못했어요.',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pick(String kind) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final res = await _pickAndParseReceipt(widget.desk, kind, textCtrl: _textCtrl);
      if (mounted && res != null) setState(() => _parsed = res);
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (e) {
      if (mounted) {
        setState(
          () => _error = isNetworkError(e)
              ? describeNetworkError(e, host: widget.desk.serverPureHost)
              : '영수증 파일을 분석하지 못했어요.',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _apply(String target) async {
    if (_parsed == null || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.desk.receiptApply({..._parsed!, 'target': target});
      widget.onCreated?.call();
      if (mounted) {
        Navigator.pop(context);
        ScaffoldMessenger.maybeOf(context)?.showSnackBar(
          SnackBar(
            content: Text(
              target == 'mini_app'
                  ? 'N빵 정산 미니앱을 만들었어요!'
                  : '일정 원장에 예약을 등록했어요!',
            ),
          ),
        );
      }
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (e) {
      if (mounted) {
        setState(
          () => _error = isNetworkError(e)
              ? describeNetworkError(e, host: widget.desk.serverPureHost)
              : '영수증 결과를 반영하지 못했어요.',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.fromLTRB(
        20,
        6,
        20,
        20 + MediaQuery.viewInsetsOf(context).bottom,
      ),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              '영수증·예약 붙여넣기 → 자동 정산',
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
            ),
            const SizedBox(height: 6),
            const Text(
              '카드번호·전화번호는 로컬에서 먼저 가리고 금액·인원·일시만 추출해요.',
              style: TextStyle(fontSize: 12.5, color: dim),
            ),
            const SizedBox(height: 10),
            TextField(
              key: const ValueKey('receipt-sheet-field'),
              controller: _textCtrl,
              maxLines: 4,
              decoration: const InputDecoration(
                labelText: '영수증 또는 예약 확정 문자 붙여넣기',
                hintText: '예) 성수 파스타 3명 합계 72,000원',
              ),
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton.icon(
                  onPressed: _busy || !widget.desk.paired ? null : _parse,
                  icon: const Icon(Icons.document_scanner_outlined, size: 18),
                  label: const Text('로컬 안전 분석'),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('sheet-pick-photo-btn'),
                  onPressed: _busy || !widget.desk.paired ? null : () => _pick('photo'),
                  icon: const Icon(Icons.photo_library_outlined, size: 17),
                  label: const Text('사진 선택'),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('sheet-pick-pdf-btn'),
                  onPressed: _busy || !widget.desk.paired ? null : () => _pick('pdf'),
                  icon: const Icon(Icons.picture_as_pdf_outlined, size: 17),
                  label: const Text('PDF 선택'),
                ),
              ],
            ),
            if (_parsed != null) ...[
              const SizedBox(height: 10),
              Card(
                color: blueTint,
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${_parsed!['title']} · 총 ${_parsed!['total_krw']}원 (${_parsed!['party_size']}명 / 1인 ${_parsed!['per_person_krw']}원)',
                        style: const TextStyle(fontWeight: FontWeight.w700),
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          FilledButton(
                            onPressed: _busy ? null : () => _apply('mini_app'),
                            child: const Text('N빵 미니앱 바로 만들기'),
                          ),
                          if (_parsed!['start_at'] != null)
                            OutlinedButton(
                              onPressed: _busy ? null : () => _apply('reservation'),
                              child: const Text('일정 원장에 등록'),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            ],
            if (_error != null) ...[
              const SizedBox(height: 8),
              Text(
                _error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error, fontSize: 12),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class AiMcpHubPage extends StatefulWidget {
  const AiMcpHubPage({
    super.key,
    required this.desk,
    this.initialTab = 0,
    this.initialPreset,
    this.autoShowcaseEval3000 = false,
  });

  final Desk desk;
  final int initialTab;
  final String? initialPreset;
  final bool autoShowcaseEval3000;

  @override
  State<AiMcpHubPage> createState() => _AiMcpHubPageState();
}

class _AiMcpHubPageState extends State<AiMcpHubPage> {
  bool _loading = false;
  bool _busy = false;
  String? _statusMsg;
  String? _error;

  Json? _models;
  Json? _mcp;
  Json? _calendar;
  Json? _telegram;
  Json? _ops;
  Json? _evalReport;
  Json? _eval3000Report;
  int _eval3000Offset = 0;
  String _eval3000Category = '';
  String _eval3000Provider = '';
  Json? _mcpPrepared;
  Json? _parsedReceipt;
  Json? _gcalOAuth;
  Json? _delegations;
  List<Json> _memoryHits = const [];
  Json? _memoryDreamReport;
  bool _mcpAllowLan = false;

  final _mcpPromptCtrl = TextEditingController();
  final _mcpTokenCtrl = TextEditingController();
  final _icsCtrl = TextEditingController();
  final _gcalClientIdCtrl = TextEditingController();
  final _gcalEventTitleCtrl = TextEditingController();
  final _gcalEventStartCtrl = TextEditingController(text: '2026-12-06T14:00:00+09:00');
  final _tgTokenCtrl = TextEditingController();
  final _tgOwnerCtrl = TextEditingController();
  final _receiptCtrl = TextEditingController();
  final _memoryQueryCtrl = TextEditingController();
  final _eval3000SearchCtrl = TextEditingController();
  final _delegationCtrl = TextEditingController();
  final _customLabelCtrl = TextEditingController();
  final _customUrlCtrl = TextEditingController();
  final _customModelCtrl = TextEditingController();
  final _customKeyCtrl = TextEditingController();
  final Map<String, TextEditingController> _presetKeyCtrls = {};
  String _customProtocol = 'openai';
  String _customTier = 'free';

  @override
  void initState() {
    super.initState();
    if (widget.initialPreset != null && widget.initialPreset!.isNotEmpty) {
      _mcpPromptCtrl.text = widget.initialPreset!;
    }
    if (widget.desk.paired) {
      _loadAll();
      if (widget.autoShowcaseEval3000) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) unawaited(_runAutoShowcaseEval3000());
        });
      }
    }
  }

  @override
  void dispose() {
    _mcpPromptCtrl.dispose();
    _mcpTokenCtrl.dispose();
    _icsCtrl.dispose();
    _gcalClientIdCtrl.dispose();
    _gcalEventTitleCtrl.dispose();
    _gcalEventStartCtrl.dispose();
    _tgTokenCtrl.dispose();
    _tgOwnerCtrl.dispose();
    _receiptCtrl.dispose();
    _memoryQueryCtrl.dispose();
    _eval3000SearchCtrl.dispose();
    _delegationCtrl.dispose();
    _customLabelCtrl.dispose();
    _customUrlCtrl.dispose();
    _customModelCtrl.dispose();
    _customKeyCtrl.dispose();
    for (final c in _presetKeyCtrls.values) {
      c.dispose();
    }
    super.dispose();
  }

  TextEditingController _keyCtrlFor(String id) =>
      _presetKeyCtrls.putIfAbsent(id, TextEditingController.new);

  Future<Json?> _safeLoadDelegations() async {
    try {
      return await widget.desk.delegationsStatus();
    } on NoSuchMethodError {
      return null;
    } on UnimplementedError {
      return null;
    } on Problem catch (e) {
      if (e.status == 404) return null;
      rethrow;
    }
  }

  Future<void> _loadAll() async {
    if (!widget.desk.paired) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait([
        widget.desk.modelsStatus(),
        widget.desk.mcpStatus(),
        widget.desk.calendarStatus(),
        widget.desk.telegramStatus(),
        widget.desk.opsStatus(),
        _safeLoadDelegations(),
      ]);
      if (!mounted) return;
      setState(() {
        _models = results[0];
        _mcp = results[1];
        _calendar = results[2];
        _telegram = results[3];
        _ops = results[4];
        _delegations = results[5];
        final ownerId = _telegram?['owner_user_id'];
        if (ownerId != null && _tgOwnerCtrl.text.isEmpty) {
          _tgOwnerCtrl.text = '$ownerId';
        }
        _loading = false;
      });
    } on Problem catch (e) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = e.message;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = isNetworkError(e)
              ? describeNetworkError(e, host: widget.desk.serverPureHost)
              : '허브 상태를 불러오지 못했어요.';
        });
      }
    }
  }

  Future<void> _runAction(Future<void> Function() task, {String? successMsg}) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _statusMsg = null;
    });
    try {
      await task();
      if (mounted && successMsg != null) {
        setState(() => _statusMsg = successMsg);
      }
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (e) {
      if (mounted) {
        setState(
          () => _error = isNetworkError(e)
              ? describeNetworkError(e, host: widget.desk.serverPureHost)
              : '요청을 처리하지 못했어요.',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Json _offlinePrepareMcp(String prompt) {
    final lower = prompt.toLowerCase();
    final isGithub = lower.contains('깃허브') || lower.contains('github');
    final isLinear = lower.contains('리니어') || lower.contains('linear');
    final isBrave = lower.contains('브레이브') || lower.contains('brave');
    final draft = {
      'name': isGithub
          ? '깃허브'
          : isLinear
          ? '리니어'
          : isBrave
          ? '브레이브 검색'
          : '노션',
      'url': isGithub
          ? 'https://api.githubcopilot.com/mcp/'
          : isLinear
          ? 'https://mcp.linear.app/mcp'
          : isBrave
          ? 'https://mcp.brave.com/mcp'
          : 'https://mcp.notion.com/mcp',
      'kind': 'mcp_http',
      'default_policy': isBrave ? 'read_only' : 'ask_before_write',
    };
    return {
      'ready_to_save': true,
      'draft': draft,
      'explanation':
          '[AI가 정리한 ${draft['name']} 연결 방법]\n'
          '• 육하원칙: 소유자가 대화 중 ${draft['url']} 도구를 쓸 때, 읽기는 즉시 실행하고 쓰기는 휴대폰 승인을 거칩니다.\n'
          '• 원인→결과: 원격 HTTPS MCP + R/W 분리 게이트 덕분에 무료/로컬 AI가 실수로 데이터를 수정하지 못합니다.',
    };
  }

  @override
  Widget build(BuildContext context) {
    final safeInitial = widget.initialTab.clamp(0, 4);
    return DefaultTabController(
      length: 5,
      initialIndex: safeInitial,
      child: Scaffold(
        appBar: AppBar(
          title: const Text('AI · MCP · 사양 허브'),
          actions: [
            if (widget.desk.paired)
              IconButton(
                tooltip: '새로고침',
                onPressed: _loading ? null : _loadAll,
                icon: const Icon(Icons.refresh_rounded),
              ),
          ],
          bottom: const TabBar(
            isScrollable: true,
            tabs: [
              Tab(text: '무료 AI·모델'),
              Tab(text: 'AI로 MCP 연결'),
              Tab(text: '캘린더·봇·영수증'),
              Tab(text: '사양·8GB 가이드'),
              Tab(text: 'CEO 위임·야간'),
            ],
          ),
        ),
        body: Column(
          children: [
            if (_loading) const LinearProgressIndicator(minHeight: 2),
            if (_error != null)
              Container(
                width: double.infinity,
                color: const Color(0xFFFFEFEF),
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                child: Text(
                  _error!,
                  style: TextStyle(
                    color: Theme.of(context).colorScheme.error,
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            if (_statusMsg != null)
              Container(
                width: double.infinity,
                color: blueTint,
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                child: Text(
                  _statusMsg!,
                  style: const TextStyle(
                    color: brandBlue,
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            Expanded(
              child: TabBarView(
                children: [
                  _buildModelsTab(),
                  _buildMcpTab(),
                  _buildCalendarTelegramReceiptTab(),
                  _buildSpecsOpsTab(),
                  _buildCeoDelegationTab(),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildModelsTab() {
    final providers = ((_models?['providers'] as List?) ?? const []).whereType<Json>().toList();
    final zeroLock = _models?['zero_cost_lock'] == true;
    final macMiniMode = _models?['mac_mini_low_ram_mode'] == true;

    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          color: zeroLock ? const Color(0xFFEAF7EE) : blueTint,
          child: SwitchListTile(
            key: const ValueKey('zero-cost-lock-switch'),
            value: zeroLock,
            onChanged: !widget.desk.paired || _busy
                ? null
                : (val) => _runAction(() async {
                      final next = await widget.desk.modelsUpdateConfig({'zero_cost_lock': val});
                      if (mounted) setState(() => _models = next);
                    }, successMsg: val ? '무과금·구독 보호 잠금을 켰어요.' : '무과금 잠금을 껐어요.'),
            title: const Text(
              '무과금·구독 보호 잠금 (월 비용 0원)',
              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14),
            ),
            subtitle: const Text(
              '원인: 무료 API(Groq·Gemini·OpenRouter)와 로컬 Gemma만 허용 → 결과: 기존 ChatGPT/Claude 유료 쿼터 차감 및 API 과금 0원 보장',
              style: TextStyle(fontSize: 12),
            ),
          ),
        ),
        SwitchListTile(
          value: macMiniMode,
          onChanged: !widget.desk.paired || _busy
              ? null
              : (val) => _runAction(() async {
                    final next = await widget.desk.modelsUpdateConfig({'mac_mini_low_ram_mode': val});
                    if (mounted) setState(() => _models = next);
                  }, successMsg: val ? '8GB 맥미니 절약 프리셋을 적용했어요.' : '8GB 절약 프리셋을 해제했어요.'),
          title: const Text('8GB 맥미니 절약 모드 (로컬 LLM 생략 + Chrome 5분 자동 회수)', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700)),
          subtitle: const Text('8GB RAM에서 스왑 없이 24시간 쾌적하게 무료 체인을 이어달립니다.', style: TextStyle(fontSize: 12)),
        ),
        const SizedBox(height: 8),
        const Text('내장 프리셋 & 무료 이어달리기', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
        const SizedBox(height: 6),
        if (!widget.desk.paired)
          const Card(
            child: Padding(
              padding: EdgeInsets.all(14),
              child: Text('먼저 홈에서 맥/PC 서버를 연결하면 Groq 무료 · Gemini 무료 · 로컬 Gemma 4 E4B 키와 상태를 바로 편집할 수 있어요.'),
            ),
          ),
        for (final p in providers)
          Card(
            margin: const EdgeInsets.only(bottom: 8),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(
                        p['configured'] == true ? Icons.check_circle : Icons.radio_button_unchecked,
                        size: 18,
                        color: p['configured'] == true ? const Color(0xFF1A7F37) : dim,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          '${p['label']} (${p['tier']})',
                          style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    '모델: ${p['model']} · 키 출처: ${p['key_source']} ${p['masked_key'] ?? ''}',
                    style: const TextStyle(fontSize: 11.5, color: dim),
                  ),
                  if ((p['note'] ?? '').toString().isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text('${p['note']}', style: const TextStyle(fontSize: 12)),
                  ],
                  if (p['needs_key'] == true) ...[
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: TextField(
                            controller: _keyCtrlFor('${p['id']}'),
                            obscureText: true,
                            decoration: const InputDecoration(
                              isDense: true,
                              labelText: 'API 키 입력 (선택)',
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        FilledButton.tonal(
                          onPressed: _busy
                              ? null
                              : () => _runAction(() async {
                                    final key = _keyCtrlFor('${p['id']}').text.trim();
                                    if (key.isEmpty) return;
                                    final next = await widget.desk.modelsUpdateConfig({
                                      'preset_keys': {'${p['id']}': key},
                                    });
                                    _keyCtrlFor('${p['id']}').clear();
                                    if (mounted) setState(() => _models = next);
                                  }, successMsg: '${p['label']} 키를 0600 금고에 저장했어요.'),
                          child: const Text('저장'),
                        ),
                      ],
                    ),
                  ],
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 8,
                    children: [
                      OutlinedButton(
                        onPressed: _busy
                            ? null
                            : () => _runAction(() async {
                                  final res = await widget.desk.modelsTest('${p['id']}');
                                  if (mounted) {
                                    setState(() {
                                      _statusMsg = res['ok'] == true
                                          ? "${p['label']} 테스트 성공 (${res['latency_ms']}ms): ${res['reply']}"
                                          : "${p['label']} 테스트 실패: ${res['error']}";
                                    });
                                  }
                                }),
                        child: const Text('1회 연결 테스트'),
                      ),
                      if (p['builtin'] == false)
                        TextButton(
                          onPressed: _busy
                              ? null
                              : () => _runAction(() async {
                                    await widget.desk.modelsDeleteCustom('${p['id']}');
                                    final next = await widget.desk.modelsStatus();
                                    if (mounted) setState(() => _models = next);
                                  }, successMsg: '커스텀 모델을 삭제했어요.'),
                          child: const Text('삭제'),
                        ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        const Divider(height: 24),
        const Text('커스텀 LLM / 사설 엔드포인트 직접 추가', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
        const SizedBox(height: 8),
        TextField(
          controller: _customLabelCtrl,
          decoration: const InputDecoration(isDense: true, labelText: '표시 이름 (예: 내 윈도우 Gemma 4 E4B)'),
        ),
        const SizedBox(height: 6),
        TextField(
          controller: _customUrlCtrl,
          decoration: const InputDecoration(isDense: true, labelText: 'Base URL (예: https://api.groq.com/openai/v1 또는 http://127.0.0.1:11434/v1)'),
        ),
        const SizedBox(height: 6),
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _customModelCtrl,
                decoration: const InputDecoration(isDense: true, labelText: '모델 ID (예: gemma4:e4b)'),
              ),
            ),
            const SizedBox(width: 8),
            DropdownButton<String>(
              value: _customProtocol,
              items: const [
                DropdownMenuItem(value: 'openai', child: Text('OpenAI 호환')),
                DropdownMenuItem(value: 'anthropic', child: Text('Anthropic')),
                DropdownMenuItem(value: 'gemini', child: Text('Gemini')),
              ],
              onChanged: (v) {
                if (v != null) setState(() => _customProtocol = v);
              },
            ),
            const SizedBox(width: 6),
            DropdownButton<String>(
              value: _customTier,
              items: const [
                DropdownMenuItem(value: 'free', child: Text('무료')),
                DropdownMenuItem(value: 'local', child: Text('로컬')),
                DropdownMenuItem(value: 'paid', child: Text('유료')),
              ],
              onChanged: (v) {
                if (v != null) setState(() => _customTier = v);
              },
            ),
          ],
        ),
        const SizedBox(height: 6),
        TextField(
          controller: _customKeyCtrl,
          obscureText: true,
          decoration: const InputDecoration(isDense: true, labelText: 'API 키 (로컬 모델은 비워 두세요)'),
        ),
        const SizedBox(height: 8),
        FilledButton(
          onPressed: !widget.desk.paired || _busy
              ? null
              : () => _runAction(() async {
                    final next = await widget.desk.modelsUpsertCustom({
                      'label': _customLabelCtrl.text.trim(),
                      'base_url': _customUrlCtrl.text.trim(),
                      'model': _customModelCtrl.text.trim(),
                      'protocol': _customProtocol,
                      'tier': _customTier,
                      'api_key': _customKeyCtrl.text.trim(),
                    });
                    _customLabelCtrl.clear();
                    _customUrlCtrl.clear();
                    _customModelCtrl.clear();
                    _customKeyCtrl.clear();
                    if (mounted) setState(() => _models = next);
                  }, successMsg: '커스텀 AI 엔드포인트를 등록했어요.'),
          child: const Text('커스텀 AI 등록'),
        ),
      ],
    );
  }

  // call id -> scope the owner picked on its card ('once' until they pick another)
  final Map<String, String> _approvalScope = {};

  static const _scopeLabels = {'once': '이번만', 'hour': '1시간 동안', 'always': '항상'};

  static String _shortTime(Object? iso) {
    final at = DateTime.tryParse('${iso ?? ''}')?.toLocal();
    if (at == null) return '';
    String two(int v) => v.toString().padLeft(2, '0');
    return '${at.month}/${at.day} ${two(at.hour)}:${two(at.minute)}';
  }

  static String _decisionLabel(Json d) {
    final failed = d['outcome'] == 'error'
        ? ' (실행 실패)'
        : d['outcome'] == 'tool_error'
            ? ' (도구가 오류로 답함)'
            : '';
    return switch ('${d['decision']}') {
      'approved' => d['scope'] == 'always'
          ? '승인 · 항상 허용$failed'
          : d['scope'] == 'hour'
              ? '승인 · 1시간 허용$failed'
              : '승인$failed',
      'denied' => '거절',
      'expired' => '응답 없이 만료',
      'auto_allowed' => '허용 규칙으로 실행$failed',
      'rule_revoked' => '허용 취소',
      'rule_voided' => '도구가 바뀌어 허용 해제',
      _ => '${d['decision']}',
    };
  }

  Widget _buildPendingCallCard(Json c) {
    final callId = '${c['id']}';
    final options = ((c['scope_options'] as List?) ?? const ['once']).map((o) => '$o').where(_scopeLabels.containsKey).toList();
    final picked = options.contains(_approvalScope[callId]) ? _approvalScope[callId]! : 'once';
    return Card(
      color: const Color(0xFFFFF4E5),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 10, 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('${c['summary']}', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
            const SizedBox(height: 2),
            Text('${c['args_preview']}', style: const TextStyle(fontSize: 11.5)),
            const SizedBox(height: 6),
            if (options.length > 1)
              Wrap(
                spacing: 6,
                children: [
                  for (final o in options)
                    ChoiceChip(
                      key: ValueKey('mcp-scope-$callId-$o'),
                      label: Text(_scopeLabels[o]!, style: const TextStyle(fontSize: 12)),
                      selected: picked == o,
                      onSelected: _busy ? null : (_) => setState(() => _approvalScope[callId] = o),
                    ),
                ],
              )
            else
              const Text('매번 승인이 필요한 도구예요.', style: TextStyle(fontSize: 11.5, color: Color(0xFF9E4700))),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  key: ValueKey('mcp-deny-$callId'),
                  onPressed: _busy
                      ? null
                      : () => _runAction(() async {
                            await widget.desk.mcpApprove(callId, false);
                            final st = await widget.desk.mcpStatus();
                            if (mounted) setState(() => _mcp = st);
                          }, successMsg: '쓰기 요청을 거절했어요.'),
                  child: const Text('거절'),
                ),
                const SizedBox(width: 6),
                FilledButton(
                  key: ValueKey('mcp-approve-$callId'),
                  onPressed: _busy
                      ? null
                      : () => _runAction(() async {
                            await widget.desk.mcpApprove(callId, true, scope: picked);
                            _approvalScope.remove(callId);
                            final st = await widget.desk.mcpStatus();
                            if (mounted) setState(() => _mcp = st);
                          }, successMsg: picked == 'once' ? '승인된 MCP 작업을 실행했어요.' : '실행했고, ${_scopeLabels[picked]} 묻지 않고 허용해요.'),
                  child: Text(picked == 'once' ? '승인' : '승인 · ${_scopeLabels[picked]}'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildMcpTab() {
    final remotes = ((_mcp?['remote'] as List?) ?? const []).whereType<Json>().toList();
    final stdioList = ((_mcp?['stdio'] as List?) ?? const []).whereType<Json>().toList();
    final pendingCalls = ((_mcp?['pending_calls'] as List?) ?? const []).whereType<Json>().toList();
    final allowRules = ((_mcp?['allow_rules'] as List?) ?? const []).whereType<Json>().toList();
    final recentDecisions = ((_mcp?['recent_decisions'] as List?) ?? const []).whereType<Json>().toList();
    final templates = ((_mcp?['templates'] as List?) ?? const []).whereType<Json>().toList();

    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          color: blueTint,
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  '내장 AI에게 말 걸어 MCP 플러그인 연결하기',
                  style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14.5),
                ),
                const SizedBox(height: 4),
                const Text(
                  '원하는 도구 이름이나 주소를 적으면 AI가 육하원칙 + 원인과 결과로 정리하고 1탭 등록 초안을 만들어 드려요.',
                  style: TextStyle(fontSize: 12, color: dim),
                ),
                const SizedBox(height: 8),
                TextField(
                  key: const ValueKey('mcp-ai-prompt-field'),
                  controller: _mcpPromptCtrl,
                  decoration: const InputDecoration(
                    isDense: true,
                    filled: true,
                    fillColor: Colors.white,
                    labelText: '연결하고 싶은 도구 또는 MCP 주소',
                    hintText: '예) 노션 연결해줘, 깃허브 붙여줘, https://...',
                  ),
                ),
                const SizedBox(height: 6),
                TextField(
                  controller: _mcpTokenCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(
                    isDense: true,
                    filled: true,
                    fillColor: Colors.white,
                    labelText: '인증 토큰 (선택 · 0600 금고 저장)',
                  ),
                ),
                SwitchListTile.adaptive(
                  key: const ValueKey('mcp-allow-lan-switch'),
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  value: _mcpAllowLan,
                  onChanged: _busy ? null : (v) => setState(() => _mcpAllowLan = v),
                  title: const Text(
                    '집/사내 LAN 주소 허용 (allow_lan)',
                    style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
                  ),
                  subtitle: const Text(
                    '로컬 NAS·홈랩 MCP를 연결할 때만 켜세요 (기본 차단).',
                    style: TextStyle(fontSize: 11.5, color: dim),
                  ),
                ),
                const SizedBox(height: 4),
                FilledButton.icon(
                  key: const ValueKey('mcp-ai-prepare-btn'),
                  onPressed: _busy
                      ? null
                      : () async {
                          final prompt = _mcpPromptCtrl.text.trim();
                          if (prompt.isEmpty) return;
                          if (!widget.desk.paired) {
                            setState(() => _mcpPrepared = _offlinePrepareMcp(prompt));
                            return;
                          }
                          await _runAction(() async {
                            final res = await widget.desk.mcpPrepare(prompt);
                            if (mounted) setState(() => _mcpPrepared = res);
                          });
                        },
                  icon: const Icon(Icons.auto_awesome, size: 18),
                  label: const Text('AI 연결 안내 받기'),
                ),
                if (_mcpPrepared != null) ...[
                  const SizedBox(height: 10),
                  Container(
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: Colors.white,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: line),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('${_mcpPrepared!['explanation']}', style: const TextStyle(fontSize: 12.5, height: 1.45)),
                        if (_mcpPrepared!['ready_to_save'] == true && _mcpPrepared!['draft'] is Map) ...[
                          const SizedBox(height: 8),
                          FilledButton(
                            key: const ValueKey('mcp-ai-quick-save-btn'),
                            onPressed: !widget.desk.paired || _busy
                                ? null
                                : () => _runAction(() async {
                                      final draft = Map<String, dynamic>.from(_mcpPrepared!['draft'] as Map);
                                      draft.remove('template_id');
                                      draft['allow_lan'] = _mcpAllowLan;
                                      final tok = _mcpTokenCtrl.text.trim();
                                      if (tok.isNotEmpty) draft['bearer_token'] = tok;
                                      await widget.desk.mcpRegister(draft);
                                      _mcpTokenCtrl.clear();
                                      final st = await widget.desk.mcpStatus();
                                      if (mounted) {
                                        setState(() {
                                          _mcp = st;
                                          _mcpPrepared = null;
                                        });
                                      }
                                    }, successMsg: 'AI 초안으로 MCP 플러그인을 등록했어요!'),
                            child: const Text('이 설정으로 바로 등록'),
                          ),
                        ],
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
        if (pendingCalls.isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('승인 대기 중인 MCP 쓰기 작업', style: TextStyle(fontWeight: FontWeight.w800, color: Color(0xFF9E4700))),
          for (final c in pendingCalls) _buildPendingCallCard(c),
        ],
        if (allowRules.isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('묻지 않고 허용 중인 도구', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
          for (final r in allowRules)
            Card(
              child: ListTile(
                dense: true,
                title: Text('${r['server_name']} · ${r['tool']}', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
                subtitle: Text(
                  r['scope'] == 'hour' ? '1시간 동안 허용 · ${_shortTime(r['expires_at'])}까지' : '항상 허용 · 한 시간에 10번까지',
                  style: const TextStyle(fontSize: 11.5),
                ),
                trailing: TextButton(
                  key: ValueKey('mcp-rule-revoke-${r['id']}'),
                  onPressed: _busy
                      ? null
                      : () => _runAction(() async {
                            await widget.desk.mcpRevokeRule('${r['id']}');
                            final st = await widget.desk.mcpStatus();
                            if (mounted) setState(() => _mcp = st);
                          }, successMsg: '허용을 취소했어요. 다음부터 다시 물어봐요.'),
                  child: const Text('허용 취소'),
                ),
              ),
            ),
        ],
        if (recentDecisions.isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('최근 승인 기록', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
          for (final d in recentDecisions.take(8))
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Text(
                '${_shortTime(d['at'])} · ${_decisionLabel(d)} · ${d['server_name']} · ${d['tool']}'
                '${'${d['args_preview'] ?? ''}'.isEmpty ? '' : '\n${d['args_preview']}'}',
                style: const TextStyle(fontSize: 11.5, color: Color(0xFF555555)),
              ),
            ),
        ],
        const SizedBox(height: 12),
        const Text('등록된 원격 MCP · 웹훅', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
        if (remotes.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 8),
            child: Text('아직 등록된 원격 MCP가 없어요. 위 입력창에 "노션 연결해줘"처럼 물어보세요.', style: TextStyle(fontSize: 12.5, color: dim)),
          ),
        for (final r in remotes)
          Card(
            child: ListTile(
              title: Text('${r['name']} (${r['default_policy']})', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
              subtitle: Text('${r['url']} · 도구 ${(r['tools'] as List?)?.length ?? 0}개', style: const TextStyle(fontSize: 11.5)),
              trailing: Wrap(
                spacing: 4,
                children: [
                  IconButton(
                    tooltip: '도구 불러오기',
                    icon: const Icon(Icons.search_rounded),
                    onPressed: _busy
                        ? null
                        : () => _runAction(() async {
                              final res = await widget.desk.mcpDiscover('${r['id']}');
                              final st = await widget.desk.mcpStatus();
                              if (mounted) {
                                setState(() {
                                  _mcp = st;
                                  _statusMsg = '${r['name']} 도구 ${res['count']}개를 불러왔어요.';
                                });
                              }
                            }),
                  ),
                  IconButton(
                    tooltip: '삭제',
                    icon: const Icon(Icons.delete_outline),
                    onPressed: _busy
                        ? null
                        : () => _runAction(() async {
                              await widget.desk.mcpDelete('${r['id']}');
                              final st = await widget.desk.mcpStatus();
                              if (mounted) setState(() => _mcp = st);
                            }, successMsg: 'MCP 서버를 삭제했어요.'),
                  ),
                ],
              ),
            ),
          ),
        if (stdioList.isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('맥 파일 기반 로컬 stdio MCP (호출 시만 실행)', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
          for (final s in stdioList)
            SwitchListTile(
              value: s['enabled'] == true,
              onChanged: _busy
                  ? null
                  : (v) => _runAction(() async {
                        await widget.desk.mcpToggleStdio('${s['id']}', v);
                        final st = await widget.desk.mcpStatus();
                        if (mounted) setState(() => _mcp = st);
                      }),
              title: Text('${s['name']}', style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
              subtitle: Text('${s['source_file']}', style: const TextStyle(fontSize: 11.5)),
            ),
        ],
        if (templates.isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('빠른 추천 템플릿 (원탭 채우기)', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final tpl in templates)
                ActionChip(
                  label: Text('${tpl['name']}'),
                  onPressed: () {
                    _mcpPromptCtrl.text = '${tpl['name']} 연결해줘';
                  },
                ),
            ],
          ),
        ],
      ],
    );
  }

  Widget _buildCalendarTelegramReceiptTab() {
    return ListView(
      key: const ValueKey('hub-tab2-list'),
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('캘린더 ±2시간 충돌 연동 (.ics)', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                const SizedBox(height: 4),
                Text(
                  _calendar?['ics_configured'] == true
                      ? "연결됨 (${_calendar?['masked_ics_url']}) · 동기화된 일정 ${_calendar?['last_count'] ?? 0}건"
                      : '구글/애플 캘린더의 비공개 .ics 주소 또는 내용을 넣으면 예약과 겹치는 일정을 아침 브리핑에 경고해 줍니다.',
                  style: const TextStyle(fontSize: 12, color: dim),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _icsCtrl,
                  decoration: const InputDecoration(isDense: true, labelText: 'https://... .ics 주소 또는 VEVENT 텍스트'),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  children: [
                    FilledButton.tonal(
                      onPressed: !widget.desk.paired || _busy
                          ? null
                          : () => _runAction(() async {
                                final raw = _icsCtrl.text.trim();
                                final body = raw.startsWith('http') ? {'ics_url': raw} : {'ics_text': raw};
                                final res = await widget.desk.calendarSaveIcs(body);
                                if (mounted) {
                                  setState(() {
                                    _calendar = res['status'] as Json?;
                                    _statusMsg = '캘린더 일정 ${res['synced']}건을 동기화했어요.';
                                  });
                                }
                              }),
                      child: const Text('캘린더 저장 · 동기화'),
                    ),
                    OutlinedButton(
                      onPressed: !widget.desk.paired || _busy
                          ? null
                          : () => _runAction(() async {
                                final res = await widget.desk.calendarSyncNow();
                                if (mounted) {
                                  setState(() {
                                    _calendar = res['status'] as Json?;
                                    _statusMsg = '최신 일정 ${res['synced']}건을 반영했어요.';
                                  });
                                }
                              }),
                      child: const Text('지금 새로고침'),
                    ),
                  ],
                ),
                const Divider(height: 22),
                const Text('Google Calendar 공식 OAuth (PKCE) · 일정 등록', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5)),
                const SizedBox(height: 4),
                Text(
                  _calendar?['google_connected'] == true
                      ? 'Google OAuth 연결됨 · 토큰 자동 갱신 활성화'
                      : 'Client ID를 넣고 OAuth 인증을 완료하면 원격 구글 캘린더에 승인된 일정을 직접 등록할 수 있어요.',
                  style: const TextStyle(fontSize: 12, color: dim),
                ),
                const SizedBox(height: 8),
                TextField(
                  key: const ValueKey('gcal-client-id-field'),
                  controller: _gcalClientIdCtrl,
                  decoration: const InputDecoration(isDense: true, labelText: 'Google OAuth Client ID (PKCE)'),
                ),
                const SizedBox(height: 8),
                FilledButton.tonalIcon(
                  key: const ValueKey('gcal-oauth-start-btn'),
                  onPressed: !widget.desk.paired || _busy
                      ? null
                      : () => _runAction(() async {
                            final cid = _gcalClientIdCtrl.text.trim();
                            if (cid.isEmpty) {
                              throw const Problem('Google Client ID를 먼저 입력해 주세요.', 400);
                            }
                            final res = await widget.desk.calendarStartOAuth(cid);
                            if (mounted) setState(() => _gcalOAuth = res);
                          }, successMsg: 'Google OAuth 인증 URL을 생성했어요.'),
                  icon: const Icon(Icons.login_rounded, size: 17),
                  label: const Text('Google OAuth 시작'),
                ),
                if (_gcalOAuth != null) ...[
                  const SizedBox(height: 8),
                  Container(
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(
                      color: blueTint,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        SelectableText('${_gcalOAuth!['auth_url'] ?? ''}', style: const TextStyle(fontSize: 11.5)),
                        if ((_gcalOAuth!['redirect_uri'] ?? '').toString().isNotEmpty)
                          Text('리디렉트: ${_gcalOAuth!['redirect_uri']}', style: const TextStyle(fontSize: 11, color: dim)),
                      ],
                    ),
                  ),
                ],
                const SizedBox(height: 10),
                TextField(
                  key: const ValueKey('gcal-event-title-field'),
                  controller: _gcalEventTitleCtrl,
                  decoration: const InputDecoration(isDense: true, labelText: '등록할 일정 제목 (승인 후 등록)'),
                ),
                const SizedBox(height: 6),
                TextField(
                  key: const ValueKey('gcal-event-start-field'),
                  controller: _gcalEventStartCtrl,
                  decoration: const InputDecoration(isDense: true, labelText: '시작 시각 (ISO · 예: 2026-12-06T14:00:00+09:00)'),
                ),
                const SizedBox(height: 8),
                FilledButton.icon(
                  key: const ValueKey('gcal-create-event-btn'),
                  onPressed: !widget.desk.paired || _busy
                      ? null
                      : () => _runAction(() async {
                            final title = _gcalEventTitleCtrl.text.trim();
                            final startAt = _gcalEventStartCtrl.text.trim();
                            if (title.isEmpty || startAt.isEmpty) {
                              throw const Problem('일정 제목과 시작 시각을 모두 입력해 주세요.', 400);
                            }
                            final res = await widget.desk.calendarCreateEvent({
                              'title': title,
                              'start_at': startAt,
                              'approved': true,
                            });
                            if (mounted) {
                              setState(() {
                                _statusMsg = res['remote_synced'] == true
                                    ? '구글 캘린더와 원장에 일정을 등록했어요!'
                                    : '로컬 일정 원장에 등록했어요 (Google OAuth 미연결 상태).';
                              });
                            }
                          }),
                  icon: const Icon(Icons.event_available_outlined, size: 17),
                  label: const Text('승인 후 일정 등록'),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('텔레그램 공식 봇 (본인 숫자 ID 1:1 잠금)', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                const SizedBox(height: 4),
                Text(
                  _telegram?['configured'] == true
                      ? "소유자 ID ${_telegram?['owner_user_id']} · 토큰 ${_telegram?['masked_token']} · 처리 ${_telegram?['handled_owner'] ?? 0}건"
                      : '그룹방과 타인 메시지는 100% 자동 폐기하고, 등록된 본인 숫자 ID와만 대화합니다.',
                  style: const TextStyle(fontSize: 12, color: dim),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _tgOwnerCtrl,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(isDense: true, labelText: '본인 텔레그램 숫자 ID (owner_user_id)'),
                ),
                const SizedBox(height: 6),
                TextField(
                  controller: _tgTokenCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(isDense: true, labelText: 'BotFather 토큰 (선택)'),
                ),
                const SizedBox(height: 8),
                FilledButton.tonal(
                  onPressed: !widget.desk.paired || _busy
                      ? null
                      : () => _runAction(() async {
                            final body = <String, dynamic>{'enabled': true};
                            if (_tgOwnerCtrl.text.trim().isNotEmpty) body['owner_user_id'] = _tgOwnerCtrl.text.trim();
                            if (_tgTokenCtrl.text.trim().isNotEmpty) body['bot_token'] = _tgTokenCtrl.text.trim();
                            final res = await widget.desk.telegramConfigure(body);
                            _tgTokenCtrl.clear();
                            if (mounted) setState(() => _telegram = res);
                          }, successMsg: '텔레그램 봇 설정을 저장했어요.'),
                  child: const Text('텔레그램 저장'),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('영수증 · 예약 문자 로컬 파서 → N빵 미니앱', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                const SizedBox(height: 4),
                const Text(
                  '원본 영수증을 클라우드에 보내지 않고 맥에서 카드·전화번호를 먼저 마스킹한 뒤 총액·인원만 계산합니다.',
                  style: TextStyle(fontSize: 12, color: dim),
                ),
                const SizedBox(height: 8),
                TextField(
                  key: const ValueKey('receipt-text-field'),
                  controller: _receiptCtrl,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: '영수증 또는 예약 문자 붙여넣기',
                    hintText: '예) 을지로 고깃집 4명 합계 96,000원',
                  ),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton(
                      onPressed: !widget.desk.paired || _busy
                          ? null
                          : () => _runAction(() async {
                                final res = await widget.desk.receiptParse({'text': _receiptCtrl.text.trim()});
                                if (mounted) setState(() => _parsedReceipt = res);
                              }),
                      child: const Text('안전 분석하기'),
                    ),
                    OutlinedButton.icon(
                      key: const ValueKey('receipt-pick-photo-btn'),
                      onPressed: !widget.desk.paired || _busy
                          ? null
                          : () => _runAction(() async {
                                final res = await _pickAndParseReceipt(widget.desk, 'photo', textCtrl: _receiptCtrl);
                                if (mounted && res != null) setState(() => _parsedReceipt = res);
                              }),
                      icon: const Icon(Icons.photo_library_outlined, size: 17),
                      label: const Text('사진 선택'),
                    ),
                    OutlinedButton.icon(
                      key: const ValueKey('receipt-pick-pdf-btn'),
                      onPressed: !widget.desk.paired || _busy
                          ? null
                          : () => _runAction(() async {
                                final res = await _pickAndParseReceipt(widget.desk, 'pdf', textCtrl: _receiptCtrl);
                                if (mounted && res != null) setState(() => _parsedReceipt = res);
                              }),
                      icon: const Icon(Icons.picture_as_pdf_outlined, size: 17),
                      label: const Text('PDF 선택'),
                    ),
                  ],
                ),
                if (_parsedReceipt != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    "${_parsedReceipt!['title']} · 총 ${_parsedReceipt!['total_krw']}원 (${_parsedReceipt!['party_size']}명 · 1인 ${_parsedReceipt!['per_person_krw']}원)",
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 6),
                  FilledButton.tonal(
                    key: const ValueKey('receipt-apply-miniapp-btn'),
                    onPressed: _busy
                        ? null
                        : () => _runAction(() async {
                              await widget.desk.receiptApply({..._parsedReceipt!, 'target': 'mini_app'});
                            }, successMsg: '미니앱 보관함에 N빵 정산 보드를 만들었어요!'),
                    child: const Text('N빵 미니앱 바로 만들기'),
                  ),
                ],
              ],
            ),
          ),
        ),
      ],
    );
  }

  static String _providerBadgeLabel(String id) => switch (id) {
    'gemini' => 'Gemini',
    'chatgpt' => 'ChatGPT',
    'openclaw' => 'OpenClaw',
    'groq_free' => 'Groq 무료',
    'gemini_free' => 'Gemini 무료',
    'openrouter_free' => 'OpenRouter 무료',
    'ollama_gemma_e4b' => 'Gemma 4 E4B',
    'local_rule' => '보안·규칙',
    _ => id,
  };

  static String _categoryBadgeLabel(String id) => switch (id) {
    'Cat1_교통단어x5모델' => '교통×5모델',
    'Cat2_생활쇼핑x5모델' => '생활·쇼핑×5모델',
    'Cat3_허브폴백x무과금잠금' => '허브폴백·잠금',
    'Cat4_CEO병렬야간위임' => 'CEO 위임·야간',
    'Cat5_ZeroVault보안vs정상' => 'Zero-Vault',
    'Cat6_0토큰가이드vsMCP게이트' => '가이드·MCP',
    'Cat7_영수증캘린더웹드리프트' => '영수증·웹',
    _ => id,
  };

  Future<void> _fetchEval3000({
    bool run = false,
    int? offset,
    int limit = 20,
    String? category,
    String? provider,
    String? query,
  }) async {
    final nextOffset = math.max(0, offset ?? _eval3000Offset);
    final nextCat = category ?? _eval3000Category;
    final nextProv = provider ?? _eval3000Provider;
    final nextQuery = query ?? _eval3000SearchCtrl.text.trim();
    final res = await widget.desk.opsRunEval3000(
      run: run,
      offset: nextOffset,
      limit: limit,
      query: nextQuery,
      category: nextCat,
      provider: nextProv,
    );
    if (!mounted) return;
    setState(() {
      _eval3000Report = res;
      _eval3000Offset = (res['offset'] as num?)?.toInt() ?? nextOffset;
      _eval3000Category = nextCat;
      _eval3000Provider = nextProv;
    });
  }

  Future<void> _runAutoShowcaseEval3000() async {
    try {
      await Future<void>.delayed(const Duration(milliseconds: 600));
      if (!mounted) return;
      await _runAction(() => _fetchEval3000(run: true, offset: 0, limit: 20, category: '', provider: '', query: ''));
      await Future<void>.delayed(const Duration(milliseconds: 2800));
      if (!mounted) return;
      _eval3000SearchCtrl.text = '올영';
      await _runAction(() => _fetchEval3000(run: false, offset: 0, limit: 20, category: '', provider: '', query: '올영'));
      await Future<void>.delayed(const Duration(milliseconds: 2400));
      if (!mounted) return;
      _eval3000SearchCtrl.text = '';
      await _runAction(() => _fetchEval3000(run: false, offset: 0, limit: 20, category: '', provider: 'ollama_gemma_e4b', query: ''));
      await Future<void>.delayed(const Duration(milliseconds: 2400));
      if (!mounted) return;
      await _runAction(() => _fetchEval3000(run: false, offset: 2997, limit: 3, category: '', provider: '', query: ''));
      await Future<void>.delayed(const Duration(milliseconds: 2800));
      await widget.desk.memorySearch('SHOWCASE_3000_DONE');
    } catch (_) {
      try {
        await widget.desk.memorySearch('SHOWCASE_3000_DONE');
      } catch (_) {}
    }
  }

  static String _fmtCommaInt(int n) {
    final s = n.toString();
    return s.replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[1]},');
  }

  Widget _buildEval3000Card() {
    final rep = _eval3000Report;
    final total = (rep?['total'] as num?)?.toInt() ?? 0;
    final passed = (rep?['passed_count'] as num?)?.toInt() ?? 0;
    final unique = (rep?['unique_prompts'] as num?)?.toInt() ?? 0;
    final elapsed = rep?['elapsed_sec'];
    final filteredTotal = (rep?['filtered_total'] as num?)?.toInt() ?? 0;
    final offset = (rep?['offset'] as num?)?.toInt() ?? 0;
    final cats = ((rep?['categories'] as List?) ?? const []).whereType<Map>().toList();
    final provs = ((rep?['providers'] as List?) ?? const []).whereType<Map>().toList();
    final scenarios = ((rep?['scenarios'] as List?) ?? const []).whereType<Map>().toList();

    return Card(
      key: const ValueKey('eval-3000-card'),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              '포비 3,000개 시나리오 · 단어·모델 전환 전수 검증',
              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14.5),
            ),
            const SizedBox(height: 4),
            const Text(
              '중복 없는 한국어 구어체·동의어 3,000문장을 5종 AI·로컬 Gemma·Zero-Vault·CEO 위임·MCP·웹 409/403 경로로 실제 실행하고 검색·페이징합니다.',
              style: TextStyle(fontSize: 12, color: Color(0xFF475569)),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton.icon(
                  key: const ValueKey('run-eval-3000-btn'),
                  onPressed: _busy
                      ? null
                      : () => _runAction(
                            () => _fetchEval3000(run: true, offset: 0, category: '', provider: '', query: ''),
                            successMsg: '3,000개 시나리오 전수 검증을 완료했어요.',
                          ),
                  icon: const Icon(Icons.fact_check_outlined, size: 18),
                  label: const Text('3,000건 단어·모델 전환 전수 검증 실행'),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('run-eval-5-btn'),
                  onPressed: _busy
                      ? null
                      : () => _runAction(() async {
                            final ev = await widget.desk.opsRunEval();
                            if (mounted) setState(() => _evalReport = ev);
                          }),
                  icon: const Icon(Icons.verified_user_outlined, size: 17),
                  label: const Text('기본 5대 점검'),
                ),
              ],
            ),
            if (rep != null) ...[
              const SizedBox(height: 10),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: blueTint,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '결과: ${_fmtCommaInt(passed)} / ${_fmtCommaInt(total)} 통과 (${total > 0 ? ((passed * 100) ~/ total) : 0}%) · 고유 문장 ${_fmtCommaInt(unique)}건 · $elapsed초',
                      style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5, color: brandBlue),
                    ),
                    const SizedBox(height: 6),
                    SingleChildScrollView(
                      scrollDirection: Axis.horizontal,
                      child: Row(
                        children: [
                          for (final p in provs)
                            Padding(
                              padding: const EdgeInsets.only(right: 6),
                              child: FilterChip(
                                visualDensity: VisualDensity.compact,
                                selected: _eval3000Provider == p['id'],
                                label: Text(
                                  '${_providerBadgeLabel("${p['id']}")} ${p['passed']}/${p['total']}',
                                  style: const TextStyle(fontSize: 11),
                                ),
                                onSelected: _busy
                                    ? null
                                    : (sel) => _runAction(
                                          () => _fetchEval3000(
                                            run: false,
                                            offset: 0,
                                            provider: sel ? '${p['id']}' : '',
                                          ),
                                        ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 6),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: ChoiceChip(
                        visualDensity: VisualDensity.compact,
                        label: Text('전체 $total', style: const TextStyle(fontSize: 11)),
                        selected: _eval3000Category.isEmpty,
                        onSelected: _busy
                            ? null
                            : (_) => _runAction(() => _fetchEval3000(run: false, offset: 0, category: '')),
                      ),
                    ),
                    for (final c in cats)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          visualDensity: VisualDensity.compact,
                          label: Text('${_categoryBadgeLabel("${c['id']}")} ${c['passed']}/${c['total']}', style: const TextStyle(fontSize: 11)),
                          selected: _eval3000Category == c['id'],
                          onSelected: _busy
                              ? null
                              : (sel) => _runAction(
                                    () => _fetchEval3000(run: false, offset: 0, category: sel ? '${c['id']}' : ''),
                                  ),
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      key: const ValueKey('eval-3000-search'),
                      controller: _eval3000SearchCtrl,
                      decoration: const InputDecoration(
                        isDense: true,
                        labelText: '단어·모델 검색 (기차표, 올영, gemma, 비번)',
                      ),
                      onSubmitted: (v) => _runAction(() => _fetchEval3000(run: false, offset: 0, query: v)),
                    ),
                  ),
                  const SizedBox(width: 6),
                  FilledButton.tonal(
                    onPressed: _busy
                        ? null
                        : () => _runAction(() => _fetchEval3000(run: false, offset: 0)),
                    child: const Text('검색'),
                  ),
                  const SizedBox(width: 4),
                  TextButton(
                    onPressed: _busy
                        ? null
                        : () {
                            _eval3000SearchCtrl.clear();
                            _runAction(() => _fetchEval3000(run: false, offset: 0, category: '', provider: '', query: ''));
                          },
                    child: const Text('초기화'),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    Text(
                      '표시: ${scenarios.isEmpty ? 0 : offset + 1}~${offset + scenarios.length} / $filteredTotal건',
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                    ),
                    const SizedBox(width: 6),
                    TextButton(
                      style: TextButton.styleFrom(visualDensity: VisualDensity.compact, padding: const EdgeInsets.symmetric(horizontal: 8)),
                      onPressed: _busy || offset <= 0
                          ? null
                          : () => _runAction(() => _fetchEval3000(run: false, offset: 0)),
                      child: const Text('처음'),
                    ),
                    TextButton(
                      style: TextButton.styleFrom(visualDensity: VisualDensity.compact, padding: const EdgeInsets.symmetric(horizontal: 8)),
                      onPressed: _busy || offset <= 0
                          ? null
                          : () => _runAction(() => _fetchEval3000(run: false, offset: math.max(0, offset - 20))),
                      child: const Text('이전'),
                    ),
                    TextButton(
                      style: TextButton.styleFrom(visualDensity: VisualDensity.compact, padding: const EdgeInsets.symmetric(horizontal: 8)),
                      onPressed: _busy || offset + 20 >= filteredTotal
                          ? null
                          : () => _runAction(() => _fetchEval3000(run: false, offset: offset + 20)),
                      child: const Text('다음'),
                    ),
                    OutlinedButton(
                      key: const ValueKey('eval-3000-last-btn'),
                      style: OutlinedButton.styleFrom(visualDensity: VisualDensity.compact, padding: const EdgeInsets.symmetric(horizontal: 8)),
                      onPressed: _busy || filteredTotal <= 20 || offset + 20 >= filteredTotal
                          ? null
                          : () => _runAction(() => _fetchEval3000(run: false, offset: math.max(0, filteredTotal - 20))),
                      child: Text('끝(SC-$filteredTotal)'),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 6),
              for (final s in scenarios)
                Container(
                  margin: const EdgeInsets.only(bottom: 6),
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFFFBEB),
                    border: Border.all(color: const Color(0xFFFDE68A)),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        "${s['passed'] == true ? '✅' : '❌'} ${s['id']} · [${_providerBadgeLabel("${s['provider']}")}] ${s['prompt']}",
                        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        "변형: ${s['variant']} → 기대: ${s['expected']} · 실제: ${s['actual']} (${s['latency_ms']}ms)",
                        style: const TextStyle(fontSize: 11, color: Color(0xFF475569)),
                      ),
                    ],
                  ),
                ),
            ],
            if (_evalReport != null) ...[
              const SizedBox(height: 8),
              Text(
                "기본 점검 결과: ${_evalReport!['passed_count']}/${_evalReport!['total']} 통과",
                style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 12.5),
              ),
              for (final s in ((_evalReport!['scenarios'] as List?) ?? const []).whereType<Json>())
                Text(
                  "${s['passed'] == true ? '✅' : '❌'} ${s['title']}",
                  style: const TextStyle(fontSize: 11.5),
                ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildTailscaleOpsCard(Map<dynamic, dynamic> ts) {
    final running = ts['running'] == true;
    final httpsReady = ts['https_ready'] == true;
    final domain = '${ts['cert_domain'] ?? ''}'.trim();
    final ipv4 = '${ts['ipv4'] ?? ''}'.trim();
    final cert = ts['cert'] is Map ? ts['cert'] as Map : const <String, dynamic>{};
    final certExists = cert['exists'] == true;
    final expired = cert['expired'] == true;
    final expiringSoon = cert['expiring_soon'] == true;
    final daysRem = cert['days_remaining'];
    final hint = '${ts['hint'] ?? ''}'.trim();
    final healthy = running && httpsReady && (!certExists || !expired);
    final certLine = certExists && daysRem != null
        ? (expired
              ? 'TLS 인증서: 만료됨 (맥에서 renew 실행 필요)'
              : 'TLS 인증서: ${expiringSoon ? '곧 만료 · ' : '유효 · '}$daysRem일 남음')
        : 'TLS 인증서: 확인 필요';
    return Card(
      key: const ValueKey('ops-tailscale-card'),
      color: healthy ? blueTint : const Color(0xFFFFF4E5),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  healthy ? Icons.verified_user_outlined : Icons.warning_amber_rounded,
                  size: 18,
                  color: healthy ? brandBlue : const Color(0xFF9A5B00),
                ),
                const SizedBox(width: 6),
                const Expanded(
                  child: Text(
                    'Tailscale HTTPS 원격 연결 진단',
                    style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              '사설망 VPN: ${running ? '켜짐' : '꺼짐'}${ipv4.isNotEmpty ? ' ($ipv4)' : ''}',
              style: const TextStyle(fontSize: 12),
            ),
            if (domain.isNotEmpty)
              Text('도메인: $domain', style: const TextStyle(fontSize: 12)),
            Text(certLine, style: const TextStyle(fontSize: 12)),
            if (hint.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                hint,
                style: const TextStyle(fontSize: 11.5, color: Color(0xFF9A5B00), fontWeight: FontWeight.w600),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildSpecsOpsTab() {
    final hw = _ops?['hardware'] as Json?;
    final rec = hw?['recommendation'] as Json?;
    final ts = _ops?['tailscale'] is Map ? _ops!['tailscale'] as Map : null;
    final profiles = ((hw?['platforms'] as List?) ?? _offlinePlatformGuides).whereType<Map>().toList();

    return ListView(
      key: const ValueKey('hub-tab3-list'),
      padding: const EdgeInsets.all(14),
      children: [
        if (widget.desk.paired) ...[
          _buildEval3000Card(),
          const SizedBox(height: 8),
        ],
        if (ts != null) ...[
          _buildTailscaleOpsCard(ts),
          const SizedBox(height: 8),
        ],
        if (rec != null)
          Card(
            color: blueTint,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('내 서버 실시간 진단 · ${rec['title']}', style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                  const SizedBox(height: 4),
                  Text('원인: ${rec['cause']}', style: const TextStyle(fontSize: 12.5)),
                  Text('결과: ${rec['effect']}', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600)),
                  Text('권장 실행: ${rec['suggested_command']}', style: const TextStyle(fontSize: 12, color: brandBlue)),
                ],
              ),
            ),
          ),
        if (widget.desk.paired) ...[
          const SizedBox(height: 8),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('8GB 운영 · 보안 자가진단 (Eval)', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                  const SizedBox(height: 6),
                  Row(
                    children: [
                      const Expanded(
                        child: Text(
                          '유휴 브라우저 자동 종료 (RAM 절약)',
                          style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
                        ),
                      ),
                      DropdownButton<int>(
                        key: const ValueKey('chrome-idle-timeout-dropdown'),
                        value: const [60, 300, 900, 0].contains(_models?['browser_idle_timeout_sec'])
                            ? (_models?['browser_idle_timeout_sec'] as int)
                            : 300,
                        onChanged: _busy
                            ? null
                            : (v) {
                                if (v == null) return;
                                _runAction(() async {
                                  final res = await widget.desk.modelsUpdateConfig({'browser_idle_timeout_sec': v});
                                  if (mounted) setState(() => _models = res);
                                }, successMsg: v == 0 ? '유휴 브라우저 자동 종료를 껐어요.' : '유휴 브라우저 자동 종료를 $v초로 저장했어요.');
                              },
                        items: const [
                          DropdownMenuItem(value: 60, child: Text('1분 (60초)')),
                          DropdownMenuItem(value: 300, child: Text('5분 (300초)')),
                          DropdownMenuItem(value: 900, child: Text('15분 (900초)')),
                          DropdownMenuItem(value: 0, child: Text('끄기 (0초)')),
                        ],
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 8),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('과거 대화 기억 검색 (SQLite FTS5) & 야간 정제', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                  const SizedBox(height: 6),
                  TextField(
                    key: const ValueKey('memory-search-field'),
                    controller: _memoryQueryCtrl,
                    decoration: const InputDecoration(
                      isDense: true,
                      labelText: '기억 키워드 검색 (예: 부산, KTX, 곱창)',
                    ),
                  ),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      FilledButton.tonalIcon(
                        key: const ValueKey('memory-search-btn'),
                        onPressed: _busy
                            ? null
                            : () => _runAction(() async {
                                  final q = _memoryQueryCtrl.text.trim();
                                  if (q.isEmpty) return;
                                  final res = await widget.desk.memorySearch(q);
                                  if (mounted) {
                                    setState(() {
                                      _memoryHits = ((res['results'] as List?) ?? const []).whereType<Json>().toList();
                                    });
                                  }
                                }),
                        icon: const Icon(Icons.manage_search_rounded, size: 18),
                        label: const Text('기억 검색'),
                      ),
                      OutlinedButton.icon(
                        key: const ValueKey('memory-dream-btn'),
                        onPressed: _busy
                            ? null
                            : () => _runAction(() async {
                                  final res = await widget.desk.memoryDream();
                                  if (mounted) setState(() => _memoryDreamReport = res);
                                }, successMsg: '야간 기억 정제를 실행했어요.'),
                        icon: const Icon(Icons.cleaning_services_outlined, size: 17),
                        label: const Text('야간 정제 실행 (Dream)'),
                      ),
                    ],
                  ),
                  if (_memoryDreamReport != null) ...[
                    const SizedBox(height: 8),
                    Text(
                      "정제 결과 · 유지 ${_memoryDreamReport!['kept_entries'] ?? 0}건 / 만료 정리 ${_memoryDreamReport!['pruned_expired'] ?? 0}건",
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                    ),
                  ],
                  if (_memoryHits.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    for (final h in _memoryHits)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 4),
                        child: Text(
                          "• ${h['fact'] ?? ''} (${h['tool'] ?? ''} · ${h['ts'] ?? ''})",
                          style: const TextStyle(fontSize: 12),
                        ),
                      ),
                  ],
                ],
              ),
            ),
          ),
        ],
        const SizedBox(height: 10),
        const Text(
          '기기별 사양 · 서버 역할 기준 가이드 (육하원칙 × 원인/결과)',
          style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15),
        ),
        const SizedBox(height: 6),
        for (final prof in profiles)
          Card(
            margin: const EdgeInsets.only(bottom: 10),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${prof['title']}', style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                  if ((prof['badge'] ?? '').toString().isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Chip(
                      visualDensity: VisualDensity.compact,
                      label: Text('${prof['badge']}', style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700)),
                    ),
                  ],
                  Text('${prof['summary']}', style: const TextStyle(fontSize: 12.5, height: 1.4)),
                  if (prof['six_w'] is Map) ...[
                    const SizedBox(height: 8),
                    const Text('[육하원칙]', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5, color: brandBlue)),
                    Text(
                      '• 누가: ${(prof['six_w'] as Map)['who']}\n'
                      '• 언제: ${(prof['six_w'] as Map)['when']}\n'
                      '• 어디서: ${(prof['six_w'] as Map)['where']}\n'
                      '• 무엇을: ${(prof['six_w'] as Map)['what']}\n'
                      '• 어떻게: ${(prof['six_w'] as Map)['how']}\n'
                      '• 왜: ${(prof['six_w'] as Map)['why']}',
                      style: const TextStyle(fontSize: 12, height: 1.4),
                    ),
                  ],
                  if (prof['cause_effect'] is List) ...[
                    const SizedBox(height: 6),
                    const Text('[원인과 결과]', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5, color: brandBlue)),
                    for (final ce in (prof['cause_effect'] as List).whereType<Map>())
                      Text(
                        "• 원인: ${ce['cause']} → 결과: ${ce['effect']}\n  (대안: ${ce['fallback']})",
                        style: const TextStyle(fontSize: 12, height: 1.4),
                      ),
                  ],
                ],
              ),
            ),
          ),
      ],
    );
  }

  Widget _buildCeoDelegationTab() {
    final stats = (_delegations?['stats'] as Json?) ?? const <String, dynamic>{};
    final onboarding = (_delegations?['onboarding'] as Json?) ?? const <String, dynamic>{};
    final batches = ((_delegations?['batches'] as List?) ?? const []).whereType<Json>().toList();
    final currentStyle = '${_delegations?['work_style'] ?? 'ceo_delegate'}';
    final multiplier = stats['delegation_multiplier'] ?? 1.0;
    final completed = stats['tasks_completed'] ?? 0;
    final savedMin = stats['estimated_minutes_saved'] ?? 0;
    final overnightQueued = stats['overnight_queued'] ?? 0;

    final rawPromises = ((onboarding['trust_promises'] as List?) ?? const []).whereType<Json>().toList();
    final promises = rawPromises.isNotEmpty
        ? rawPromises
        : const [
            {
              'title': 'Zero-Vault (비번·카드·OTP 0 저장)',
              'detail': '비밀번호·카드·OTP는 묻지도 저장하지 않고(403) 내 맥에만 남습니다.',
            },
            {
              'title': 'Zero-Bypass (결제·확정 직접 인계)',
              'detail': '예약·주문은 준비까지만 대신하고 최종 승인과 3대 페이 결제는 직접 마무리합니다.',
            },
          ];

    final styles = const [
      ('ceo_delegate', '대표 위임 모드'),
      ('warm_partner', '다정 파트너 모드'),
      ('concise_exec', '초압축 실무 모드'),
    ];

    Future<void> submitDelegation(String mode) async {
      final raw = _delegationCtrl.text.trim();
      if (raw.isEmpty) return;
      await _runAction(() async {
        await widget.desk.delegationsCreate({'prompt': raw, 'mode': mode});
        _delegationCtrl.clear();
        final st = await widget.desk.delegationsStatus();
        if (mounted) setState(() => _delegations = st);
      }, successMsg: mode == 'overnight' ? '자기 전 야간 자동 위임을 예약했어요!' : '병렬 위임 배치를 실행했어요!');
    }

    return ListView(
      key: const ValueKey('hub-tab4-list'),
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          color: blueTint,
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${onboarding['headline'] ?? '첫 만남 신뢰 안내 · 내 맥에서 대표처럼 병렬 위임하기'}',
                  style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14),
                ),
                const SizedBox(height: 6),
                for (final pr in promises)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 4),
                    child: Text('• ${pr['title']}: ${pr['detail']}', style: const TextStyle(fontSize: 12, height: 1.35)),
                  ),
                const SizedBox(height: 8),
                const Text('비서와 맞추는 일 호흡 (Work Style)', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5)),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    for (final item in styles)
                      ChoiceChip(
                        key: ValueKey('work-style-${item.$1}'),
                        label: Text(item.$2, style: const TextStyle(fontSize: 12)),
                        selected: currentStyle == item.$1,
                        onSelected: !widget.desk.paired || _busy
                            ? null
                            : (sel) {
                                if (!sel) return;
                                _runAction(() async {
                                  await widget.desk.delegationsSetStyle(item.$1);
                                  final st = await widget.desk.delegationsStatus();
                                  if (mounted) setState(() => _delegations = st);
                                }, successMsg: '${item.$2}로 맞췄어요.');
                              },
                      ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceAround,
              children: [
                Column(
                  children: [
                    Text('${multiplier}x', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900, color: brandBlue)),
                    const Text('에이전트 배수', style: TextStyle(fontSize: 11.5, color: dim)),
                  ],
                ),
                Column(
                  children: [
                    Text('$completed건', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900)),
                    const Text('완료 작업', style: TextStyle(fontSize: 11.5, color: dim)),
                  ],
                ),
                Column(
                  children: [
                    Text('$savedMin분', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900)),
                    const Text('절약 시간', style: TextStyle(fontSize: 11.5, color: dim)),
                  ],
                ),
                Column(
                  children: [
                    Text('$overnightQueued건', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900)),
                    const Text('야간 대기', style: TextStyle(fontSize: 11.5, color: dim)),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('병렬 · 자기 전 야간 위임 지휘', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
                const SizedBox(height: 4),
                const Text(
                  '줄바꿈이나 번호로 여러 일을 한 번에 적어 보세요. 4개 워커가 동시에 처리하고 예약·결제는 승인 큐에서 멈춥니다.',
                  style: TextStyle(fontSize: 12, color: dim),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    ActionChip(
                      label: const Text('자기 전 3종 야간 세팅'),
                      onPressed: () {
                        _delegationCtrl.text = '내일 일정 충돌 브리핑 정리\n단골 이동편 예매 준비\n주간 기억 정제 및 체크리스트';
                      },
                    ),
                    ActionChip(
                      label: const Text('아침 5분 지휘 패키지'),
                      onPressed: () {
                        _delegationCtrl.text = '오늘 일정 브리핑 확인\n고속버스 빈자리 감시 초안\n오늘 할 일 3줄 요약';
                      },
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                TextField(
                  key: const ValueKey('delegation-prompt-field'),
                  controller: _delegationCtrl,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: '한 번에 위임할 일 여러 개 적기',
                    hintText: '예)\n오늘 일정 브리핑 정리\n이번 주 부산 KTX 예매 준비\n영수증 정산 미니앱 만들기',
                  ),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton.icon(
                      key: const ValueKey('delegation-run-now-btn'),
                      onPressed: !widget.desk.paired || _busy ? null : () => submitDelegation('now'),
                      icon: const Icon(Icons.bolt_rounded, size: 18),
                      label: const Text('지금 병렬 실행'),
                    ),
                    OutlinedButton.icon(
                      key: const ValueKey('delegation-overnight-btn'),
                      onPressed: !widget.desk.paired || _busy ? null : () => submitDelegation('overnight'),
                      icon: const Icon(Icons.nightlight_round, size: 17),
                      label: const Text('자기 전 야간 예약'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        const Text('위임 배치 · 승인 대기 큐', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14)),
        const SizedBox(height: 6),
        if (batches.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 8),
            child: Text('아직 실행된 위임 배치가 없어요. 위 지휘창에서 여러 일을 동시에 시켜 보세요.', style: TextStyle(fontSize: 12.5, color: dim)),
          ),
        for (final b in batches)
          Card(
            margin: const EdgeInsets.only(bottom: 10),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          "${b['title'] ?? '위임 배치'} (${b['mode'] == 'overnight' ? '야간' : '즉시'} · ${b['state']})",
                          style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                        ),
                      ),
                      if (b['state'] == 'scheduled')
                        TextButton(
                          onPressed: _busy
                              ? null
                              : () => _runAction(() async {
                                    await widget.desk.delegationsRunNow('${b['id']}');
                                    final st = await widget.desk.delegationsStatus();
                                    if (mounted) setState(() => _delegations = st);
                                  }, successMsg: '예약 배치를 지금 실행했어요.'),
                          child: const Text('지금 실행'),
                        ),
                    ],
                  ),
                  Text(
                    "배수 ${b['delegation_multiplier'] ?? 1.0}x · 절약 ${b['estimated_minutes_saved'] ?? 0}분",
                    style: const TextStyle(fontSize: 11.5, color: dim),
                  ),
                  const SizedBox(height: 6),
                  for (final t in ((b['tasks'] as List?) ?? const []).whereType<Json>())
                    Container(
                      margin: const EdgeInsets.only(bottom: 6),
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(
                        color: t['state'] == 'needs_approval' ? const Color(0xFFFFF4E5) : blueTint,
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            "[${t['state']}] ${t['title']} (시도 ${t['attempts'] ?? 1}회)",
                            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5),
                          ),
                          if ((t['summary'] ?? '').toString().isNotEmpty)
                            Text('${t['summary']}', style: const TextStyle(fontSize: 12, height: 1.35)),
                          if (t['state'] == 'needs_approval') ...[
                            const SizedBox(height: 6),
                            Wrap(
                              spacing: 8,
                              children: [
                                FilledButton(
                                  key: ValueKey('delegation-approve-${t['id']}'),
                                  onPressed: _busy
                                      ? null
                                      : () => _runAction(() async {
                                            await widget.desk.delegationsApprove('${b['id']}', '${t['id']}', true);
                                            final st = await widget.desk.delegationsStatus();
                                            if (mounted) setState(() => _delegations = st);
                                          }, successMsg: '위임 작업을 승인했어요.'),
                                  child: const Text('승인'),
                                ),
                                TextButton(
                                  onPressed: _busy
                                      ? null
                                      : () => _runAction(() async {
                                            await widget.desk.delegationsApprove('${b['id']}', '${t['id']}', false);
                                            final st = await widget.desk.delegationsStatus();
                                            if (mounted) setState(() => _delegations = st);
                                          }, successMsg: '위임 작업을 거절했어요.'),
                                  child: const Text('거절'),
                                ),
                              ],
                            ),
                          ],
                        ],
                      ),
                    ),
                ],
              ),
            ),
          ),
      ],
    );
  }
}
