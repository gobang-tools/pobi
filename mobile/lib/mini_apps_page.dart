import 'dart:convert';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'ai_mcp_hub_page.dart';
import 'design.dart';
import 'desk.dart';

String _formatKrw(int amount) {
  final sign = amount < 0 ? '-' : '';
  final digits = amount.abs().toString();
  final buf = StringBuffer();
  for (var i = 0; i < digits.length; i++) {
    if (i > 0 && (digits.length - i) % 3 == 0) buf.write(',');
    buf.write(digits[i]);
  }
  return '$sign${buf.toString()}원';
}

class _MiniPalette {
  const _MiniPalette({
    required this.bg,
    required this.border,
    required this.accent,
    required this.pillBg,
    required this.pillFg,
    required this.defaultEmoji,
  });

  final Color bg;
  final Color border;
  final Color accent;
  final Color pillBg;
  final Color pillFg;
  final String defaultEmoji;
}

const _palettes = <String, _MiniPalette>{
  'mint': _MiniPalette(
    bg: Color(0xffeffaf5),
    border: Color(0xffbfe6d3),
    accent: Color(0xff0f7b55),
    pillBg: Color(0xffdcf4e8),
    pillFg: Color(0xff0b5d40),
    defaultEmoji: '🌿',
  ),
  'peach': _MiniPalette(
    bg: Color(0xfffff5ef),
    border: Color(0xfff6d2bd),
    accent: Color(0xffc9532c),
    pillBg: Color(0xffffe5d6),
    pillFg: Color(0xff9c3c1b),
    defaultEmoji: '🍑',
  ),
  'lavender': _MiniPalette(
    bg: Color(0xfff5f3ff),
    border: Color(0xffd6cdfa),
    accent: Color(0xff5b45b8),
    pillBg: Color(0xffe8e2ff),
    pillFg: Color(0xff42308f),
    defaultEmoji: '✨',
  ),
  'butter': _MiniPalette(
    bg: Color(0xfffffaeb),
    border: Color(0xfff4df9d),
    accent: Color(0xff9a6700),
    pillBg: Color(0xffffefc1),
    pillFg: Color(0xff784f00),
    defaultEmoji: '💸',
  ),
  'sky': _MiniPalette(
    bg: Color(0xffeff7ff),
    border: Color(0xffc4dffb),
    accent: Color(0xff1960a8),
    pillBg: Color(0xffddecff),
    pillFg: Color(0xff134a84),
    defaultEmoji: '🧳',
  ),
  'rose': _MiniPalette(
    bg: Color(0xfffff1f5),
    border: Color(0xfff7c6d6),
    accent: Color(0xffb83260),
    pillBg: Color(0xffffdde8),
    pillFg: Color(0xff8c2246),
    defaultEmoji: '🌸',
  ),
};

_MiniPalette _paletteFor(Json item) {
  final rawTheme = '${item['theme'] ?? ''}'.trim().toLowerCase();
  if (_palettes.containsKey(rawTheme)) return _palettes[rawTheme]!;
  return switch ('${item['category'] ?? ''}'.trim().toLowerCase()) {
    'naver' => _palettes['mint']!,
    'travel' => _palettes['sky']!,
    'money' => _palettes['butter']!,
    _ => _palettes['lavender']!,
  };
}

String _emojiFor(Json item) {
  final raw = '${item['icon_emoji'] ?? ''}'.trim();
  if (raw.isNotEmpty) return raw;
  return _paletteFor(item).defaultEmoji;
}

String _blockTagLabel(String type) => switch (type) {
  'checklist' => '체크',
  'decision_picker' => '룰렛',
  'split_calc' => '정산',
  'tracker_log' => '스탬프',
  'comparison_table' => '비교표',
  'live_source_bind' => '실시간연동',
  _ => '블록',
};

int? _asInt(dynamic v) {
  if (v is int) return v;
  if (v is num) return v.round();
  if (v is String) return int.tryParse(v.trim());
  return null;
}

int? _resolvePickedIndex(dynamic raw, List<String> opts) {
  final asNum = _asInt(raw);
  if (asNum != null && asNum >= 0 && asNum < opts.length) return asNum;
  if (raw is String) {
    final idx = opts.indexOf(raw.trim());
    if (idx >= 0) return idx;
  }
  return null;
}

String? _summarizeAppState(Json app) {
  final rawBlocks = app['blocks'];
  final blocks = rawBlocks is List ? rawBlocks.whereType<Json>().toList() : const <Json>[];
  final state = app['state'] is Map ? app['state'] as Map : const <String, dynamic>{};
  final checked = state['checked'] is Map ? state['checked'] as Map : const <String, dynamic>{};
  final customItemsMap = state['custom_items'] is Map ? state['custom_items'] as Map : const <String, dynamic>{};
  var totalChecks = 0;
  var doneChecks = 0;
  for (final blk in blocks) {
    if (blk['type'] == 'checklist') {
      final bid = '${blk['id'] ?? ''}';
      final items = blk['items'] is List ? blk['items'] as List : const [];
      final custom = customItemsMap[bid] is List ? customItemsMap[bid] as List : const [];
      final count = items.length + custom.length;
      totalChecks += count;
      for (var i = 0; i < count; i++) {
        if (checked['$bid:$i'] == true) doneChecks++;
      }
    }
  }
  if (totalChecks > 0) return '체크 $doneChecks/$totalChecks 완료';
  final splitById = state['split_by_id'] is Map ? state['split_by_id'] as Map : const <String, dynamic>{};
  for (final blk in blocks) {
    if (blk['type'] == 'split_calc') {
      final bid = '${blk['id'] ?? ''}';
      final rawBid = splitById[bid];
      final rawSplit = state['split'];
      final split = rawBid is Map
          ? rawBid
          : rawSplit is Map
              ? rawSplit
              : blk;
      final total = _asInt(split['total_krw']) ?? 0;
      final people = (_asInt(split['people']) ?? 2).clamp(1, 50);
      if (total > 0) return '1인당 ${_formatKrw(total ~/ people)}';
    }
  }
  final logsById = state['logs_by_id'] is Map ? state['logs_by_id'] as Map : const <String, dynamic>{};
  for (final blk in blocks) {
    if (blk['type'] == 'tracker_log') {
      final bid = '${blk['id'] ?? ''}';
      final rawBidLogs = logsById[bid];
      final rawLogs = state['logs'];
      final logs = rawBidLogs is List
          ? rawBidLogs
          : rawLogs is List
              ? rawLogs
              : const [];
      if (logs.isNotEmpty) return '기록 ${logs.length}건';
    }
  }
  return null;
}

const _inspirationPrompts = <(String label, String prompt)>[
  ('💧 물 8잔 루틴', '하루 물 8잔 마시기 습관 스탬프와 체크리스트 만들어줘'),
  ('🏝️ 2박3일 여행 짐', '제주도 2박3일 여행 짐 체크리스트와 숙소 N빵 정산 보드 만들어줘'),
  ('🎲 오늘 점심 룰렛', '직장인 점심 메뉴 랜덤 룰렛과 가격대 비교표 만들어줘'),
  ('💸 모임 총무 보드', '친구들 모임 N빵 정산 계산기와 2차 장소 고르기 보드 만들어줘'),
];

class MiniAppsVaultPage extends StatefulWidget {
  const MiniAppsVaultPage({
    super.key,
    required this.desk,
    this.initialPrompt = '',
    this.provider = 'gemini',
    this.autoGenerate = false,
    this.onVaultChanged,
  });

  final Desk desk;
  final String initialPrompt;
  final String provider;
  final bool autoGenerate;
  final VoidCallback? onVaultChanged;

  @override
  State<MiniAppsVaultPage> createState() => _MiniAppsVaultPageState();
}

class _MiniAppsVaultPageState extends State<MiniAppsVaultPage> {
  late final _promptCtrl = TextEditingController(text: widget.initialPrompt);
  bool _loading = true;
  bool _busy = false;
  bool _autoGenRan = false;
  String? _error;
  List<Json> _apps = const <Json>[];
  List<Json> _templates = const <Json>[];
  int _maxApps = 32;

  @override
  void initState() {
    super.initState();
    _initLoad();
  }

  Future<void> _initLoad() async {
    await _load();
    if (!mounted ||
        _autoGenRan ||
        !widget.autoGenerate ||
        !widget.desk.paired ||
        widget.initialPrompt.trim().isEmpty) {
      return;
    }
    _autoGenRan = true;
    await _create(prompt: widget.initialPrompt.trim());
  }

  @override
  void dispose() {
    _promptCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    if (!widget.desk.paired) {
      if (mounted) setState(() => _loading = false);
      return;
    }
    try {
      final res = await widget.desk.miniAppsList();
      if (!mounted) return;
      setState(() {
        _apps = ((res['apps'] as List?) ?? const []).whereType<Json>().toList();
        _templates = ((res['templates'] as List?) ?? const []).whereType<Json>().toList();
        _maxApps = _asInt(res['max_apps']) ?? 32;
        _loading = false;
        _error = null;
      });
    } on Problem catch (e) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '미니앱 보관함을 불러오지 못했어요.';
        });
      }
    }
  }

  Future<void> _create({String? templateId, String? prompt}) async {
    if (_busy || !widget.desk.paired) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final created = await widget.desk.miniAppGenerate(
        templateId: templateId,
        prompt: prompt,
        provider: widget.provider,
      );
      if (!mounted) return;
      _promptCtrl.clear();
      await _load();
      widget.onVaultChanged?.call();
      if (!mounted) return;
      await _openRunner(created);
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = '미니앱을 만들지 못했어요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _togglePin(Json app) async {
    if (_busy || !widget.desk.paired) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.desk.miniAppUpdateState(
        '${app['id']}',
        pinned: app['pinned'] != true,
      );
      await _load();
      widget.onVaultChanged?.call();
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = '고정 설정을 바꾸지 못했어요. 잠시 후 다시 시도해 주세요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _deleteApp(String id) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.desk.miniAppDelete(id);
      await _load();
      widget.onVaultChanged?.call();
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = '미니앱을 삭제하지 못했어요. 잠시 후 다시 시도해 주세요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openRunner(Json app) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => MiniAppRunnerPage(
          desk: widget.desk,
          initialApp: app,
          onUpdated: () {
            _load();
            widget.onVaultChanged?.call();
          },
        ),
      ),
    );
  }

  Future<void> _openImportDialog() async {
    final imported = await showDialog<bool>(
      context: context,
      builder: (_) => _MiniAppImportDialog(desk: widget.desk),
    );
    if (imported == true && mounted) {
      await _load();
      widget.onVaultChanged?.call();
    }
  }

  Widget _buildPromptStudio() {
    final studioPalette = _palettes['lavender']!;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: studioPalette.bg,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: studioPalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 6,
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Mark.briefing(
                    key: ValueKey('miniapps-briefing-mascot'),
                    size: 28,
                  ),
                  const SizedBox(width: 6),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    decoration: BoxDecoration(
                      color: studioPalette.pillBg,
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.auto_awesome_rounded, size: 14, color: studioPalette.pillFg),
                        const SizedBox(width: 4),
                        Text(
                          '맞춤 미니앱 스튜디오 (${_apps.length}/$_maxApps)',
                          style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700, color: studioPalette.pillFg),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              const Text('Zero-Network · 로컬 전용', style: TextStyle(fontSize: 11, color: dim)),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: TextField(
                  key: const ValueKey('miniapp-prompt-field'),
                  controller: _promptCtrl,
                  enabled: !_busy && widget.desk.paired,
                  maxLength: 200,
                  decoration: const InputDecoration(
                    isDense: true,
                    labelText: '원하는 미니앱 설명',
                    hintText: '예) 제주도 2박3일 준비물 + 더치페이',
                    counterText: '',
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton.icon(
                key: const ValueKey('miniapp-create-btn'),
                onPressed: _busy || !widget.desk.paired
                    ? null
                    : () {
                        final p = _promptCtrl.text.trim();
                        if (p.isNotEmpty) _create(prompt: p);
                      },
                icon: const Icon(Icons.auto_awesome_outlined, size: 17),
                label: const Text('만들기'),
              ),
            ],
          ),
          if (_busy) ...[
            const SizedBox(height: 8),
            Row(
              children: [
                const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2)),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '아기자기한 맞춤 미니앱을 조립하고 있어요…',
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: studioPalette.pillFg),
                  ),
                ),
              ],
            ),
          ] else ...[
            const SizedBox(height: 8),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (final item in _inspirationPrompts)
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: ActionChip(
                        visualDensity: VisualDensity.compact,
                        label: Text(item.$1, style: const TextStyle(fontSize: 12)),
                        onPressed: !widget.desk.paired
                            ? null
                            : () {
                                _promptCtrl.text = item.$2;
                                _create(prompt: item.$2);
                              },
                      ),
                    ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildSavedCard(Json app) {
    final pal = _paletteFor(app);
    final emoji = _emojiFor(app);
    final pinned = app['pinned'] == true;
    final blocks = ((app['blocks'] as List?) ?? const []).whereType<Json>().toList();
    final stateSummary = _summarizeAppState(app);
    final isAi = '${app['generated_by'] ?? ''}' == 'gemini' ||
        '${app['generated_by'] ?? ''}' == 'chatgpt' ||
        '${app['generated_by'] ?? ''}' == 'openclaw';

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: pal.border, width: 1.3),
        boxShadow: const [BoxShadow(color: Color(0x09171b2c), blurRadius: 8, offset: Offset(0, 2))],
      ),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(18),
        child: InkWell(
          borderRadius: BorderRadius.circular(18),
          onTap: () => _openRunner(app),
          child: Padding(
            padding: const EdgeInsets.all(13),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 46,
                  height: 46,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: pal.bg,
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: pal.border),
                  ),
                  child: Text(emoji, style: const TextStyle(fontSize: 22)),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              '${app['title'] ?? ''}',
                              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: ink),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                          if (pinned)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                              decoration: BoxDecoration(
                                color: pal.pillBg,
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                '📌 홈',
                                style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w700, color: pal.pillFg),
                              ),
                            ),
                        ],
                      ),
                      if ('${app['description'] ?? ''}'.isNotEmpty) ...[
                        const SizedBox(height: 3),
                        Text(
                          '${app['description'] ?? ''}',
                          style: const TextStyle(fontSize: 12.5, color: dim, height: 1.35),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 5,
                        runSpacing: 4,
                        children: [
                          if (stateSummary != null)
                            _MicroPill(label: stateSummary, bg: pal.pillBg, fg: pal.pillFg),
                          if (isAi)
                            _MicroPill(label: '✨ AI 맞춤', bg: blueTint, fg: brandBlue),
                          for (final blk in blocks.take(3))
                            _MicroPill(
                              label: _blockTagLabel('${blk['type'] ?? ''}'),
                              bg: paper,
                              fg: dim,
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 4),
                Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: pinned ? '홈 고정 해제' : '홈에 고정',
                      onPressed: _busy ? null : () => _togglePin(app),
                      icon: Icon(
                        pinned ? Icons.push_pin_rounded : Icons.push_pin_outlined,
                        size: 18,
                        color: pinned ? pal.accent : dim,
                      ),
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: '삭제',
                      onPressed: _busy ? null : () => _deleteApp('${app['id']}'),
                      icon: const Icon(Icons.delete_outline_rounded, size: 18, color: dim),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildStarterCard(Json tpl) {
    final pal = _paletteFor(tpl);
    final emoji = _emojiFor(tpl);
    final blocks = ((tpl['blocks'] as List?) ?? const []).whereType<Json>().toList();
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: pal.bg,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: pal.border),
      ),
      child: Row(
        children: [
          Container(
            width: 38,
            height: 38,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: pal.border),
            ),
            child: Text(emoji, style: const TextStyle(fontSize: 19)),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${tpl['title'] ?? ''}',
                  style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 14, color: ink),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 2),
                Text(
                  '${tpl['description'] ?? ''}',
                  style: const TextStyle(fontSize: 12, color: dim, height: 1.3),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                if (blocks.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Wrap(
                    spacing: 4,
                    children: [
                      for (final blk in blocks.take(3))
                        _MicroPill(
                          label: _blockTagLabel('${blk['type'] ?? ''}'),
                          bg: Colors.white,
                          fg: pal.pillFg,
                        ),
                    ],
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(width: 8),
          FilledButton.tonal(
            key: ValueKey('starter-use-${tpl['template_id']}'),
            onPressed: _busy || !widget.desk.paired
                ? null
                : () => _create(templateId: '${tpl['template_id']}'),
            child: const Text('사용'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('미니앱 보관함'),
        actions: [
          if (widget.desk.paired)
            IconButton(
              key: const ValueKey('miniapp-receipt-open-btn'),
              tooltip: '영수증으로 N빵 자동 만들기',
              onPressed: _busy
                  ? null
                  : () => showReceiptQuickSheet(
                        context,
                        widget.desk,
                        onCreated: () {
                          _load();
                          widget.onVaultChanged?.call();
                        },
                      ),
              icon: const Icon(Icons.receipt_long_rounded),
            ),
          if (widget.desk.paired)
            IconButton(
              key: const ValueKey('miniapp-import-open-btn'),
              tooltip: '템플릿 가져오기',
              onPressed: _busy ? null : _openImportDialog,
              icon: const Icon(Icons.file_download_outlined),
            ),
        ],
      ),
      body: SafeArea(
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : ListView(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
                    children: [
                      _buildPromptStudio(),
                      if (_error != null) ...[
                        const SizedBox(height: 8),
                        Note(_error!, attention: true),
                      ],
                      if (_apps.isEmpty && _templates.isEmpty) ...[
                        const SizedBox(height: 12),
                        const SheetBox(
                          child: Row(
                            children: [
                              Mark.briefing(
                                key: ValueKey('miniapps-empty-mascot'),
                                size: 44,
                              ),
                              SizedBox(width: 12),
                              Expanded(
                                child: Text(
                                  '맥에 연결하거나 새 미니앱을 만들면 이곳에 보관돼요.',
                                  style: TextStyle(color: dim, height: 1.5),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                      if (_apps.isNotEmpty) ...[
                        Heading('저장된 미니앱 (${_apps.length}개)'),
                        for (final app in _apps) _buildSavedCard(app),
                      ],
                      if (_templates.isNotEmpty) ...[
                        const Heading('오프라인 바로 시작 템플릿 (3종)'),
                        for (final tpl in _templates) _buildStarterCard(tpl),
                      ],
                    ],
                  ),
          ),
        ),
      ),
    );
  }
}

class _MicroPill extends StatelessWidget {
  const _MicroPill({required this.label, required this.bg, required this.fg});

  final String label;
  final Color bg;
  final Color fg;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
    decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(999)),
    child: Text(label, style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w700, color: fg)),
  );
}

class MiniAppRunnerPage extends StatefulWidget {
  const MiniAppRunnerPage({
    super.key,
    required this.desk,
    required this.initialApp,
    this.onUpdated,
  });

  final Desk desk;
  final Json initialApp;
  final VoidCallback? onUpdated;

  @override
  State<MiniAppRunnerPage> createState() => _MiniAppRunnerPageState();
}

class _MiniAppRunnerPageState extends State<MiniAppRunnerPage> {
  late Json _app;
  late Json _state;
  late Json _committedState;
  final _random = Random();
  bool _saving = false;
  bool _pendingSave = false;
  bool? _pendingPinned;
  String? _statusMsg;

  @override
  void initState() {
    super.initState();
    _loadInitialApp(widget.initialApp);
  }

  @override
  void didUpdateWidget(covariant MiniAppRunnerPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.initialApp['id'] != oldWidget.initialApp['id'] ||
        !identical(widget.initialApp, oldWidget.initialApp)) {
      _loadInitialApp(widget.initialApp);
    }
  }

  void _loadInitialApp(Json source) {
    _app = Map<String, dynamic>.from(source);
    final rawState = source['state'];
    _state = rawState is Map
        ? jsonDecode(jsonEncode(rawState)) as Json
        : <String, dynamic>{};
    _committedState = jsonDecode(jsonEncode(_state)) as Json;
  }

  Future<void> _saveState({bool? pinned}) async {
    if (_saving) {
      _pendingSave = true;
      if (pinned != null) _pendingPinned = pinned;
      return;
    }
    setState(() => _saving = true);
    bool shouldReplay = false;
    bool? replayPinned;
    try {
      final res = await widget.desk.miniAppUpdateState(
        '${_app['id']}',
        state: _state,
        pinned: pinned,
      );
      if (!mounted) return;
      if (res['blocks'] is List) {
        final nextState = res['state'] is Map
            ? Map<String, dynamic>.from(res['state'] as Map)
            : <String, dynamic>{};
        _committedState = jsonDecode(jsonEncode(nextState)) as Json;
        setState(() {
          _app = res;
          if (!_pendingSave) {
            _state = nextState;
          }
        });
        widget.onUpdated?.call();
      } else if (res['error'] is String && (res['error'] as String).isNotEmpty) {
        setState(() {
          if (!_pendingSave) _state = jsonDecode(jsonEncode(_committedState)) as Json;
          _statusMsg = '${res['error']}';
        });
      }
    } on Problem catch (e) {
      if (mounted) {
        setState(() {
          if (!_pendingSave) _state = jsonDecode(jsonEncode(_committedState)) as Json;
          _statusMsg = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          if (!_pendingSave) _state = jsonDecode(jsonEncode(_committedState)) as Json;
          _statusMsg = '변경 사항을 저장하지 못했어요. 잠시 후 다시 시도해 주세요.';
        });
      }
    } finally {
      if (_pendingSave && mounted) {
        shouldReplay = true;
        replayPinned = _pendingPinned;
        _pendingSave = false;
        _pendingPinned = null;
      }
      if (mounted) setState(() => _saving = false);
    }
    if (shouldReplay && mounted) {
      await _saveState(pinned: replayPinned);
    }
  }

  Future<void> _exportTemplate() async {
    try {
      final res = await widget.desk.miniAppExportTemplate('${_app['id']}');
      final tpl = res['template'];
      if (tpl is! Map) {
        if (mounted) setState(() => _statusMsg = '내보낼 템플릿 데이터를 확인하지 못했어요.');
        return;
      }
      final encoded = const JsonEncoder.withIndent('  ').convert(tpl);
      await Clipboard.setData(ClipboardData(text: encoded));
      if (!mounted) return;
      setState(() => _statusMsg = '개인 기록이 제거된 .pobiapp 템플릿을 클립보드에 복사했어요.');
    } on Problem catch (e) {
      if (mounted) setState(() => _statusMsg = e.message);
    } catch (_) {
      if (mounted) setState(() => _statusMsg = '템플릿을 내보내지 못했어요. 잠시 후 다시 시도해 주세요.');
    }
  }

  String _buildShareSummaryText() {
    final buf = StringBuffer();
    final emoji = '${_app['icon_emoji'] ?? '✨'}'.trim();
    final title = '${_app['title'] ?? '맞춤 미니앱'}'.trim();
    buf.writeln('$emoji $title');
    final blocks = ((_app['blocks'] as List?) ?? const []).whereType<Json>().toList();
    final checked = (_state['checked'] as Map?) ?? const <String, dynamic>{};
    final customItemsMap = (_state['custom_items'] as Map?) ?? const <String, dynamic>{};
    final splitById = (_state['split_by_id'] as Map?) ?? const <String, dynamic>{};
    final pickedMap = (_state['picked'] as Map?) ?? const <String, dynamic>{};

    for (final blk in blocks) {
      final type = '${blk['type'] ?? ''}';
      final bid = '${blk['id'] ?? ''}';
      final btitle = '${blk['title'] ?? ''}';
      if (type == 'checklist') {
        final base = ((blk['items'] as List?) ?? const []).whereType<String>().toList();
        final custom = ((customItemsMap[bid] as List?) ?? const []).whereType<String>().toList();
        final items = [...base, ...custom];
        final done = [for (var i = 0; i < items.length; i++) if (checked['$bid:$i'] == true) items[i]];
        final todo = [for (var i = 0; i < items.length; i++) if (checked['$bid:$i'] != true) items[i]];
        buf.writeln('• $btitle (${done.length}/${items.length} 완료)');
        if (todo.isNotEmpty) buf.writeln('  남은 항목: ${todo.take(3).join(', ')}');
      } else if (type == 'split_calc') {
        final sp = (splitById[bid] as Map?) ?? (_state['split'] as Map?) ?? blk;
        final total = _asInt(sp['total_krw']) ?? _asInt(blk['total_krw']) ?? 0;
        final people = (_asInt(sp['people']) ?? _asInt(blk['people']) ?? 2).clamp(1, 50);
        final per = total ~/ people;
        buf.writeln('• $btitle: 총 ${_formatKrw(total)} ÷ $people명 = 1인당 ${_formatKrw(per)}');
      } else if (type == 'decision_picker') {
        final opts = ((blk['options'] as List?) ?? const []).whereType<String>().toList();
        final idx = _resolvePickedIndex(pickedMap[bid], opts);
        if (idx != null) buf.writeln('• $btitle: ${opts[idx]}');
      }
    }
    return buf.toString().trim();
  }

  Future<void> _shareSummaryToKakao() async {
    final text = _buildShareSummaryText();
    if (text.isEmpty) return;
    final shared = await Desk.shareText(text, subject: '${_app['title'] ?? '포비 미니앱'}');
    if (!mounted) return;
    setState(() {
      _statusMsg = shared
          ? '공유 창을 열었어요. 카카오톡이나 원하는 방을 골라 바로 보내 보세요!'
          : '카톡·메신저에 바로 붙여넣을 수 있게 요약 내용을 복사했어요.';
    });
  }

  Widget _blockHeader(Json blk, _MiniPalette pal, {Widget? trailing}) {
    final icon = '${blk['icon'] ?? ''}'.trim();
    final subtitle = '${blk['subtitle'] ?? ''}'.trim();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            if (icon.isNotEmpty) ...[
              Container(
                width: 26,
                height: 26,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: pal.bg,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: pal.border),
                ),
                child: Text(icon, style: const TextStyle(fontSize: 14)),
              ),
              const SizedBox(width: 8),
            ],
            Expanded(
              child: Text(
                '${blk['title']}',
                style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: ink),
              ),
            ),
            ?trailing,
          ],
        ),
        if (subtitle.isNotEmpty) ...[
          const SizedBox(height: 3),
          Text(subtitle, style: const TextStyle(fontSize: 12, color: dim)),
        ],
      ],
    );
  }

  Widget _cozyCard(_MiniPalette pal, Widget child) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(15),
    decoration: BoxDecoration(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      border: Border.all(color: pal.border, width: 1.2),
      boxShadow: const [BoxShadow(color: Color(0x08171b2c), blurRadius: 8, offset: Offset(0, 2))],
    ),
    child: child,
  );

  Widget _buildHero(_MiniPalette pal) {
    final emoji = _emojiFor(_app);
    final summary = _summarizeAppState(_app);
    final gen = '${_app['generated_by'] ?? ''}'.trim().toLowerCase();
    final sourceLabel = switch (gen) {
      'gemini' => '✨ Gemini 제작',
      'chatgpt' => '✨ ChatGPT 제작',
      'openclaw' => '✨ OpenClaw 제작',
      'hub' => '✨ 무료·로컬 AI 제작',
      'offline' => '🧩 기본 틀로 만듦 (AI가 설계를 끝내지 못했어요)',
      'import' => '📥 가져온 보드',
      _ => '🔒 오프라인 실행',
    };
    return Container(
      padding: const EdgeInsets.all(15),
      decoration: BoxDecoration(
        color: pal.bg,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: pal.border, width: 1.3),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 50,
            height: 50,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(16),
              border: Border.all(color: pal.border),
            ),
            child: Text(emoji, style: const TextStyle(fontSize: 24)),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  children: [
                    _MicroPill(label: sourceLabel, bg: Colors.white, fg: pal.pillFg),
                    if (summary != null)
                      _MicroPill(label: summary, bg: pal.pillBg, fg: pal.pillFg),
                  ],
                ),
                if ((_app['description'] as String?)?.isNotEmpty == true) ...[
                  const SizedBox(height: 6),
                  Text(
                    '${_app['description']}',
                    style: const TextStyle(fontSize: 13, color: ink, height: 1.4),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }

  Future<void> _promptAddChecklistItem(String bid) async {
    final added = await showDialog<String>(
      context: context,
      builder: (_) => const TextPromptDialog(
        title: '할 일 항목 추가',
        confirmLabel: '추가',
        hintText: '예) 보조배터리 케이블 챙기기',
        maxLength: 50,
      ),
    );
    if (added == null || !mounted) return;
    final customMap = _state['custom_items'] is Map
        ? Map<String, dynamic>.from(_state['custom_items'] as Map)
        : <String, dynamic>{};
    final list = (customMap[bid] is List ? customMap[bid] as List : const []).whereType<String>().toList();
    if (list.length >= 10) {
      setState(() => _statusMsg = '직접 추가 항목은 최대 10개까지 넣을 수 있어요.');
      return;
    }
    list.add(added);
    customMap[bid] = list;
    setState(() => _state['custom_items'] = customMap);
    await _saveState();
  }

  Widget _buildChecklist(Json blk, _MiniPalette pal) {
    final bid = '${blk['id']}';
    final baseItems = ((blk['items'] as List?) ?? const []).whereType<String>().toList();
    final customMap = Map<String, dynamic>.from((_state['custom_items'] as Map?) ?? const <String, dynamic>{});
    final customItems = ((customMap[bid] as List?) ?? const []).whereType<String>().toList();
    final items = [...baseItems, ...customItems];
    final checked = Map<String, dynamic>.from((_state['checked'] as Map?) ?? const <String, dynamic>{});
    final doneCount = [for (var i = 0; i < items.length; i++) checked['$bid:$i'] == true].where((v) => v).length;
    final ratio = items.isEmpty ? 0.0 : doneCount / items.length;

    return _cozyCard(
      pal,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _blockHeader(
            blk,
            pal,
            trailing: _MicroPill(label: '$doneCount/${items.length} 완료', bg: pal.pillBg, fg: pal.pillFg),
          ),
          const SizedBox(height: 8),
          ClipRRect(
            borderRadius: BorderRadius.circular(999),
            child: LinearProgressIndicator(
              value: ratio,
              minHeight: 6,
              backgroundColor: pal.bg,
              valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
            ),
          ),
          const SizedBox(height: 10),
          for (var i = 0; i < items.length; i++)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: InkWell(
                borderRadius: BorderRadius.circular(12),
                onTap: () {
                  setState(() {
                    checked['$bid:$i'] = !(checked['$bid:$i'] == true);
                    _state['checked'] = checked;
                  });
                  _saveState();
                },
                child: AnimatedContainer(
                  duration: const Duration(milliseconds: 160),
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                  decoration: BoxDecoration(
                    color: checked['$bid:$i'] == true ? pal.bg : paper,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: checked['$bid:$i'] == true ? pal.border : line,
                    ),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        checked['$bid:$i'] == true
                            ? Icons.check_circle_rounded
                            : Icons.radio_button_unchecked_rounded,
                        size: 20,
                        color: checked['$bid:$i'] == true ? pal.accent : dim,
                      ),
                      const SizedBox(width: 9),
                      Expanded(
                        child: Text(
                          items[i],
                          style: TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w600,
                            color: checked['$bid:$i'] == true ? dim : ink,
                            decoration: checked['$bid:$i'] == true ? TextDecoration.lineThrough : null,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          Align(
            alignment: Alignment.centerRight,
            child: TextButton.icon(
              onPressed: () => _promptAddChecklistItem(bid),
              icon: Icon(Icons.add_circle_outline_rounded, size: 16, color: pal.accent),
              label: Text('항목 추가', style: TextStyle(color: pal.accent, fontSize: 12.5)),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDecisionPicker(Json blk, _MiniPalette pal) {
    final bid = '${blk['id']}';
    final opts = ((blk['options'] as List?) ?? const []).whereType<String>().toList();
    final pickedMap = Map<String, dynamic>.from((_state['picked'] as Map?) ?? const <String, dynamic>{});
    final pickedIdx = _resolvePickedIndex(pickedMap[bid], opts);
    final hasPicked = pickedIdx != null && pickedIdx >= 0 && pickedIdx < opts.length;

    return _cozyCard(
      pal,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _blockHeader(
            blk,
            pal,
            trailing: FilledButton.tonalIcon(
              onPressed: opts.isEmpty
                  ? null
                  : () {
                      setState(() {
                        pickedMap[bid] = _random.nextInt(opts.length);
                        _state['picked'] = pickedMap;
                      });
                      _saveState();
                    },
              icon: const Icon(Icons.casino_outlined, size: 17),
              label: const Text('골라주기'),
            ),
          ),
          if (hasPicked) ...[
            const SizedBox(height: 10),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: pal.bg,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: pal.border),
              ),
              child: Text(
                '✨ 오늘의 PICK: ${opts[pickedIdx]}',
                style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5, color: pal.pillFg),
              ),
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 7,
            runSpacing: 7,
            children: [
              for (var i = 0; i < opts.length; i++)
                ChoiceChip(
                  label: Text(opts[i]),
                  selected: pickedIdx == i,
                  selectedColor: pal.pillBg,
                  onSelected: (_) {
                    setState(() {
                      pickedMap[bid] = i;
                      _state['picked'] = pickedMap;
                    });
                    _saveState();
                  },
                ),
            ],
          ),
        ],
      ),
    );
  }

  Map<String, dynamic> _readSplitFor(String bid) {
    final splitById = (_state['split_by_id'] as Map?) ?? const <String, dynamic>{};
    if (splitById[bid] is Map) return Map<String, dynamic>.from(splitById[bid] as Map);
    if (_state['split'] is Map) return Map<String, dynamic>.from(_state['split'] as Map);
    return <String, dynamic>{};
  }

  void _writeSplitFor(String bid, int total, int people) {
    final splitById = Map<String, dynamic>.from((_state['split_by_id'] as Map?) ?? const <String, dynamic>{});
    splitById[bid] = {'total_krw': total, 'people': people};
    _state['split_by_id'] = splitById;
  }

  Future<void> _promptCustomSplitAmount(String bid, int currentTotal, int people) async {
    final raw = await showDialog<String>(
      context: context,
      builder: (_) => TextPromptDialog(
        title: '총 금액 입력 (원)',
        confirmLabel: '적용',
        initialValue: currentTotal > 0 ? '$currentTotal' : '',
        hintText: '예) 84000',
        keyboardType: TextInputType.number,
        validator: (txt) {
          final parsed = int.tryParse(txt.replaceAll(RegExp(r'[^0-9]'), ''));
          return (parsed != null && parsed >= 0 && parsed <= 100000000) ? '$parsed' : null;
        },
      ),
    );
    final nextVal = raw == null ? null : int.tryParse(raw);
    if (nextVal == null || !mounted) return;
    setState(() => _writeSplitFor(bid, nextVal, people));
    await _saveState();
  }

  Widget _buildSplitCalc(Json blk, _MiniPalette pal) {
    final bid = '${blk['id']}';
    final splitMap = _readSplitFor(bid);
    final total = (_asInt(splitMap['total_krw']) ?? _asInt(blk['total_krw']) ?? 0).clamp(0, 100000000);
    final people = (_asInt(splitMap['people']) ?? _asInt(blk['people']) ?? 2).clamp(1, 50);
    final labels = ((blk['labels'] as List?) ?? const []).whereType<String>().toList();
    final perPerson = people > 0 ? total ~/ people : total;
    final remainder = people > 0 ? total % people : 0;

    return _cozyCard(
      pal,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _blockHeader(blk, pal, trailing: _MicroPill(label: '$people명 정산', bg: pal.pillBg, fg: pal.pillFg)),
          const SizedBox(height: 10),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.bg,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: pal.border),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '총 ${_formatKrw(total)} ÷ $people명 → 1인당 ${_formatKrw(perPerson)}'
                  '${remainder > 0 ? ' (자투리 ${_formatKrw(remainder)})' : ''}',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.w800, color: pal.pillFg),
                ),
                if (labels.isNotEmpty) ...[
                  const SizedBox(height: 7),
                  Wrap(
                    spacing: 5,
                    runSpacing: 4,
                    children: [
                      for (final name in labels.take(8))
                        _MicroPill(label: '👤 $name · ${_formatKrw(perPerson)}', bg: Colors.white, fg: ink),
                    ],
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              OutlinedButton(
                onPressed: total < 10000
                    ? null
                    : () {
                        setState(() => _writeSplitFor(bid, total - 10000, people));
                        _saveState();
                      },
                child: const Text('-1만원'),
              ),
              OutlinedButton(
                onPressed: () {
                  setState(() => _writeSplitFor(bid, total + 10000, people));
                  _saveState();
                },
                child: const Text('+1만원'),
              ),
              OutlinedButton(
                onPressed: () => _promptCustomSplitAmount(bid, total, people),
                child: const Text('금액 입력'),
              ),
              OutlinedButton(
                onPressed: people <= 1
                    ? null
                    : () {
                        setState(() => _writeSplitFor(bid, total, people - 1));
                        _saveState();
                      },
                child: const Text('인원 -1'),
              ),
              OutlinedButton(
                onPressed: () {
                  setState(() => _writeSplitFor(bid, total, people + 1));
                  _saveState();
                },
                child: const Text('인원 +1'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  List<Json> _readLogsFor(String bid) {
    final byId = (_state['logs_by_id'] as Map?) ?? const <String, dynamic>{};
    if (byId[bid] is List) return (byId[bid] as List).whereType<Json>().toList();
    return ((_state['logs'] as List?) ?? const []).whereType<Json>().toList();
  }

  void _writeLogsFor(String bid, List<Json> nextLogs) {
    final byId = Map<String, dynamic>.from((_state['logs_by_id'] as Map?) ?? const <String, dynamic>{});
    byId[bid] = nextLogs;
    _state['logs_by_id'] = byId;
  }

  Future<void> _promptAddLogNote(String bid, String unit, List<Json> logs) async {
    final note = await showDialog<String>(
      context: context,
      builder: (_) => TextPromptDialog(
        title: '직접 기록 남기기',
        confirmLabel: '저장',
        hintText: '예) 점심 식대 ($unit)',
        maxLength: 40,
      ),
    );
    if (note == null || !mounted) return;
    final nextLogs = [...logs, {'note': note, 'unit': unit}];
    setState(() => _writeLogsFor(bid, nextLogs));
    await _saveState();
  }

  Widget _buildTrackerLog(Json blk, _MiniPalette pal) {
    final bid = '${blk['id']}';
    final logs = _readLogsFor(bid);
    final unit = '${blk['unit'] ?? '회'}';
    final target = _asInt(blk['target']);
    final doneCount = logs.length;

    return _cozyCard(
      pal,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _blockHeader(
            blk,
            pal,
            trailing: _MicroPill(
              label: target != null ? '$doneCount/$target $unit' : '$doneCount건',
              bg: pal.pillBg,
              fg: pal.pillFg,
            ),
          ),
          if (target != null && target > 0) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (var i = 0; i < target.clamp(1, 10); i++)
                  Container(
                    width: 24,
                    height: 24,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      color: i < doneCount ? pal.accent : pal.bg,
                      shape: BoxShape.circle,
                      border: Border.all(color: i < doneCount ? pal.accent : pal.border),
                    ),
                    child: Icon(
                      i < doneCount ? Icons.check_rounded : Icons.circle_outlined,
                      size: 13,
                      color: i < doneCount ? Colors.white : pal.border,
                    ),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 10),
          Row(
            children: [
              FilledButton.tonalIcon(
                onPressed: () {
                  final nextLogs = [
                    ...logs,
                    {'note': '기록 #${logs.length + 1}', 'unit': unit},
                  ];
                  setState(() => _writeLogsFor(bid, nextLogs));
                  _saveState();
                },
                icon: const Icon(Icons.add_rounded, size: 17),
                label: const Text('기록 추가'),
              ),
              const SizedBox(width: 8),
              OutlinedButton.icon(
                onPressed: () => _promptAddLogNote(bid, unit, logs),
                icon: const Icon(Icons.edit_note_rounded, size: 17),
                label: const Text('메모 남기기'),
              ),
            ],
          ),
          if (logs.isNotEmpty) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final item in logs.reversed.take(6))
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                    decoration: BoxDecoration(
                      color: pal.bg,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: pal.border),
                    ),
                    child: Text(
                      '• ${item['note'] ?? ''} (${item['unit'] ?? unit})',
                      style: const TextStyle(fontSize: 12.5, color: ink),
                    ),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildComparisonTable(Json blk, _MiniPalette pal) {
    final cols = ((blk['columns'] as List?) ?? const []).whereType<String>().toList();
    final rows = ((blk['rows'] as List?) ?? const []).whereType<List>().toList();

    return _cozyCard(
      pal,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _blockHeader(blk, pal),
          const SizedBox(height: 10),
          Container(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: pal.border),
            ),
            clipBehavior: Clip.antiAlias,
            child: Column(
              children: [
                Container(
                  color: pal.bg,
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  child: Row(
                    children: [
                      for (final c in cols)
                        Expanded(
                          child: Text(
                            c,
                            style: TextStyle(fontSize: 12, fontWeight: FontWeight.w800, color: pal.pillFg),
                          ),
                        ),
                    ],
                  ),
                ),
                for (var idx = 0; idx < rows.length; idx++)
                  Container(
                    color: idx.isEven ? Colors.white : paper,
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                    child: Row(
                      children: [
                        for (var cIdx = 0; cIdx < cols.length; cIdx++)
                          Expanded(
                            child: Text(
                              cIdx < rows[idx].length ? '${rows[idx][cIdx]}' : '',
                              style: const TextStyle(fontSize: 12.5, color: ink),
                            ),
                          ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildLiveBind(Json blk, _MiniPalette pal) {
    final live = blk['live_data'] is Map ? Map<String, dynamic>.from(blk['live_data'] as Map) : null;
    final summary = '${live?['summary'] ?? '로컬 데이터 연동 대기'}';
    final items = ((live?['items'] as List?) ?? const []).whereType<Json>().toList();
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: pal.bg,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: pal.border, width: 1.2),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _blockHeader(
            blk,
            pal,
            trailing: Icon(Icons.sync_rounded, color: pal.accent, size: 18),
          ),
          const SizedBox(height: 6),
          Text(summary, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: pal.pillFg)),
          if (items.isNotEmpty) ...[
            const SizedBox(height: 8),
            for (final it in items.take(3))
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Container(
                  width: double.infinity,
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: pal.border),
                  ),
                  child: Text(
                    [
                      if ('${it['message'] ?? ''}'.isNotEmpty) '${it['message']}',
                      if ('${it['title'] ?? ''}'.isNotEmpty) '${it['title']}',
                      if ('${it['start_at'] ?? ''}'.isNotEmpty) '${it['start_at']}'.split('T').first,
                      if ('${it['state'] ?? ''}'.isNotEmpty) '${it['state']}',
                      if ('${it['origin'] ?? ''}'.isNotEmpty && '${it['destination'] ?? ''}'.isNotEmpty)
                        '${it['origin']}→${it['destination']} ${it['time'] ?? ''}'.trim(),
                    ].join(' · '),
                    style: const TextStyle(fontSize: 12, color: ink, fontWeight: FontWeight.w600),
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _buildBlock(Json blk, _MiniPalette pal) => switch (blk['type']) {
    'checklist' => _buildChecklist(blk, pal),
    'decision_picker' => _buildDecisionPicker(blk, pal),
    'split_calc' => _buildSplitCalc(blk, pal),
    'tracker_log' => _buildTrackerLog(blk, pal),
    'comparison_table' => _buildComparisonTable(blk, pal),
    'live_source_bind' => _buildLiveBind(blk, pal),
    _ => const SizedBox.shrink(),
  };

  @override
  Widget build(BuildContext context) {
    final pal = _paletteFor(_app);
    final blocks = ((_app['blocks'] as List?) ?? const []).whereType<Json>().toList();
    final pinned = _app['pinned'] == true;
    return Scaffold(
      appBar: AppBar(
        title: Text('${_app['title'] ?? '미니앱'}'),
        actions: [
          IconButton(
            tooltip: '카톡·메신저로 공유',
            onPressed: _shareSummaryToKakao,
            icon: const Icon(Icons.share_rounded),
          ),
          IconButton(
            tooltip: pinned ? '홈 고정 해제' : '홈에 고정 (최대 2개)',
            onPressed: _saving ? null : () => _saveState(pinned: !pinned),
            icon: Icon(pinned ? Icons.push_pin_rounded : Icons.push_pin_outlined),
          ),
        ],
      ),
      body: SafeArea(
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 32),
              children: [
                _buildHero(pal),
                if (_statusMsg != null) ...[
                  const SizedBox(height: 10),
                  Note(_statusMsg!),
                ],
                const SizedBox(height: 12),
                for (final blk in blocks) ...[
                  _buildBlock(blk, pal),
                  const SizedBox(height: 12),
                ],
                FilledButton.tonalIcon(
                  key: const ValueKey('miniapp-share-summary-btn'),
                  onPressed: _shareSummaryToKakao,
                  icon: const Icon(Icons.chat_bubble_outline_rounded, size: 18),
                  label: const Text('💬 카톡·단톡방에 결과 공유하기'),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  key: const ValueKey('miniapp-export-btn'),
                  onPressed: _exportTemplate,
                  icon: const Icon(Icons.ios_share_rounded, size: 18),
                  label: const Text('템플릿 복사 (.pobiapp · 개인기록 제외)'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _MiniAppImportDialog extends StatefulWidget {
  const _MiniAppImportDialog({required this.desk});

  final Desk desk;

  @override
  State<_MiniAppImportDialog> createState() => _MiniAppImportDialogState();
}

class _MiniAppImportDialogState extends State<_MiniAppImportDialog> {
  final _ctrl = TextEditingController();
  String? _localErr;
  bool _submitting = false;

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_submitting) return;
    setState(() {
      _submitting = true;
      _localErr = null;
    });
    try {
      final raw = jsonDecode(_ctrl.text.trim());
      if (raw is! Map<String, dynamic>) {
        setState(() {
          _submitting = false;
          _localErr = '올바른 JSON 객체가 아니에요.';
        });
        return;
      }
      await widget.desk.miniAppImportTemplate(raw);
      if (mounted) Navigator.pop(context, true);
    } on Problem catch (e) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _localErr = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _localErr = '템플릿 JSON 형식을 확인해 주세요.';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      scrollable: true,
      title: const Text('.pobiapp 템플릿 가져오기'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text(
            '개인 체크 기록·메모가 빠진 안전한 선언형 JSON 템플릿만 가져옵니다.',
            style: TextStyle(fontSize: 12, color: dim),
          ),
          const SizedBox(height: 8),
          TextField(
            key: const ValueKey('miniapp-import-field'),
            controller: _ctrl,
            maxLines: 5,
            decoration: InputDecoration(
              hintText: '{"format":"pobi-miniapp-v1","title":"...","blocks":[...]}',
              errorText: _localErr,
            ),
          ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: _submitting ? null : () => Navigator.pop(context, false),
          child: const Text('취소'),
        ),
        FilledButton(
          key: const ValueKey('miniapp-import-submit-btn'),
          onPressed: _submitting ? null : _submit,
          child: const Text('가져오기'),
        ),
      ],
    );
  }
}
