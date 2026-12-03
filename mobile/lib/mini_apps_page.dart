import 'dart:convert';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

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

class MiniAppsVaultPage extends StatefulWidget {
  const MiniAppsVaultPage({
    super.key,
    required this.desk,
    this.initialPrompt = '',
    this.provider = 'gemini',
    this.onVaultChanged,
  });

  final Desk desk;
  final String initialPrompt;
  final String provider;
  final VoidCallback? onVaultChanged;

  @override
  State<MiniAppsVaultPage> createState() => _MiniAppsVaultPageState();
}

class _MiniAppsVaultPageState extends State<MiniAppsVaultPage> {
  late final _promptCtrl = TextEditingController(text: widget.initialPrompt);
  bool _loading = true;
  bool _busy = false;
  String? _error;
  List<Json> _apps = const <Json>[];
  List<Json> _templates = const <Json>[];
  int _maxApps = 32;

  @override
  void initState() {
    super.initState();
    _load();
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
        _apps = ((res['apps'] as List?) ?? const []).cast<Json>();
        _templates = ((res['templates'] as List?) ?? const []).cast<Json>();
        _maxApps = (res['max_apps'] as int?) ?? 32;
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

  Future<void> _deleteApp(String id) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await widget.desk.miniAppDelete(id);
      await _load();
      widget.onVaultChanged?.call();
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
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

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('미니앱 보관함'),
        actions: [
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
                    padding: const EdgeInsets.fromLTRB(16, 10, 16, 32),
                    children: [
                      AssistantPrompt(
                        '네트워크나 스크립트 없이 내 폰과 맥 안에서만 실행되는 나만의 미니앱(${_apps.length}/$_maxApps)을 만들어 써요.',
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
                            icon: const Icon(Icons.auto_awesome_outlined, size: 18),
                            label: const Text('만들기'),
                          ),
                        ],
                      ),
                      if (_error != null) ...[
                        const SizedBox(height: 8),
                        Note(_error!, attention: true),
                      ],
                      if (_apps.isNotEmpty) ...[
                        Heading('저장된 미니앱 (${_apps.length}개)'),
                        for (final app in _apps)
                          Card(
                            margin: const EdgeInsets.only(bottom: 8),
                            child: ListTile(
                              leading: Icon(
                                app['pinned'] == true
                                    ? Icons.push_pin_rounded
                                    : Icons.widgets_outlined,
                                color: brandBlue,
                              ),
                              title: Text(
                                '${app['title'] ?? ''}',
                                style: const TextStyle(fontWeight: FontWeight.w700),
                              ),
                              subtitle: Text(
                                '${app['description'] ?? ''}',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                              ),
                              trailing: IconButton(
                                tooltip: '삭제',
                                onPressed: _busy ? null : () => _deleteApp('${app['id']}'),
                                icon: const Icon(Icons.delete_outline_rounded, size: 20),
                              ),
                              onTap: () => _openRunner(app),
                            ),
                          ),
                      ],
                      if (_templates.isNotEmpty) ...[
                        const Heading('오프라인 바로 시작 템플릿 (3종)'),
                        for (final tpl in _templates)
                          Card(
                            color: blueTint,
                            margin: const EdgeInsets.only(bottom: 8),
                            child: ListTile(
                              title: Text(
                                '${tpl['title'] ?? ''}',
                                style: const TextStyle(fontWeight: FontWeight.w700),
                              ),
                              subtitle: Text('${tpl['description'] ?? ''}'),
                              trailing: FilledButton.tonal(
                                key: ValueKey('starter-use-${tpl['template_id']}'),
                                onPressed: _busy || !widget.desk.paired
                                    ? null
                                    : () => _create(templateId: '${tpl['template_id']}'),
                                child: const Text('사용'),
                              ),
                            ),
                          ),
                      ],
                    ],
                  ),
          ),
        ),
      ),
    );
  }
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
  late Json _app = Map<String, dynamic>.from(widget.initialApp);
  late Json _state = Map<String, dynamic>.from(
    (widget.initialApp['state'] as Map?) ?? const <String, dynamic>{},
  );
  final _random = Random();
  bool _saving = false;
  bool _pendingSave = false;
  bool? _pendingPinned;
  String? _statusMsg;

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
      setState(() {
        _app = res;
        if (!_pendingSave) {
          _state = Map<String, dynamic>.from((res['state'] as Map?) ?? const <String, dynamic>{});
        }
      });
      widget.onUpdated?.call();
    } on Problem catch (e) {
      if (mounted) setState(() => _statusMsg = e.message);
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
      final encoded = const JsonEncoder.withIndent('  ').convert(tpl);
      await Clipboard.setData(ClipboardData(text: encoded));
      if (!mounted) return;
      setState(() => _statusMsg = '개인 기록이 제거된 .pobiapp 템플릿을 클립보드에 복사했어요.');
    } on Problem catch (e) {
      if (mounted) setState(() => _statusMsg = e.message);
    }
  }

  Widget _buildChecklist(Json blk) {
    final bid = '${blk['id']}';
    final items = (blk['items'] as List?)?.cast<String>() ?? const <String>[];
    final checked = Map<String, dynamic>.from((_state['checked'] as Map?) ?? const <String, dynamic>{});
    return SheetBox(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('${blk['title']}', style: const TextStyle(fontWeight: FontWeight.w800)),
          for (var i = 0; i < items.length; i++)
            CheckboxListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: Text(items[i]),
              value: checked['$bid:$i'] == true,
              onChanged: (val) {
                setState(() {
                  checked['$bid:$i'] = val == true;
                  _state['checked'] = checked;
                });
                _saveState();
              },
            ),
        ],
      ),
    );
  }

  Widget _buildDecisionPicker(Json blk) {
    final bid = '${blk['id']}';
    final opts = (blk['options'] as List?)?.cast<String>() ?? const <String>[];
    final pickedMap = Map<String, dynamic>.from((_state['picked'] as Map?) ?? const <String, dynamic>{});
    final pickedIdx = pickedMap[bid] as int?;
    return SheetBox(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(child: Text('${blk['title']}', style: const TextStyle(fontWeight: FontWeight.w800))),
              FilledButton.tonalIcon(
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
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (var i = 0; i < opts.length; i++)
                ChoiceChip(
                  label: Text(opts[i]),
                  selected: pickedIdx == i,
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

  Widget _buildSplitCalc(Json blk) {
    final splitMap = Map<String, dynamic>.from((_state['split'] as Map?) ?? const <String, dynamic>{});
    final total = (splitMap['total_krw'] as int?) ?? (blk['total_krw'] as int?) ?? 0;
    final people = ((splitMap['people'] as int?) ?? (blk['people'] as int?) ?? 2).clamp(1, 50);
    final perPerson = people > 0 ? total ~/ people : total;
    final remainder = people > 0 ? total % people : 0;
    return SheetBox(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('${blk['title']}', style: const TextStyle(fontWeight: FontWeight.w800)),
          const SizedBox(height: 6),
          Text(
            '총 ${_formatKrw(total)} ÷ $people명 → 1인당 ${_formatKrw(perPerson)}'
            '${remainder > 0 ? ' (자투리 ${_formatKrw(remainder)})' : ''}',
            style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: brandBlue),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            children: [
              OutlinedButton(
                onPressed: () {
                  setState(() => _state['split'] = {'total_krw': total + 10000, 'people': people});
                  _saveState();
                },
                child: const Text('+1만원'),
              ),
              OutlinedButton(
                onPressed: people <= 1
                    ? null
                    : () {
                        setState(() => _state['split'] = {'total_krw': total, 'people': people - 1});
                        _saveState();
                      },
                child: const Text('인원 -1'),
              ),
              OutlinedButton(
                onPressed: () {
                  setState(() => _state['split'] = {'total_krw': total, 'people': people + 1});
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

  Widget _buildTrackerLog(Json blk) {
    final logs = ((_state['logs'] as List?) ?? const []).whereType<Json>().toList();
    return SheetBox(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(child: Text('${blk['title']} (${logs.length}건)', style: const TextStyle(fontWeight: FontWeight.w800))),
              TextButton.icon(
                onPressed: () {
                  final nextLogs = [
                    ...logs,
                    {'note': '기록 #${logs.length + 1}', 'unit': '${blk['unit'] ?? '회'}'},
                  ];
                  setState(() => _state['logs'] = nextLogs);
                  _saveState();
                },
                icon: const Icon(Icons.add_rounded, size: 17),
                label: const Text('기록 추가'),
              ),
            ],
          ),
          for (final item in logs.reversed.take(4))
            Text('• ${item['note'] ?? ''} (${item['unit'] ?? ''})', style: const TextStyle(fontSize: 13)),
        ],
      ),
    );
  }

  Widget _buildComparisonTable(Json blk) {
    final cols = (blk['columns'] as List?)?.cast<String>() ?? const <String>[];
    final rows = (blk['rows'] as List?) ?? const <dynamic>[];
    return SheetBox(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('${blk['title']}', style: const TextStyle(fontWeight: FontWeight.w800)),
          const SizedBox(height: 6),
          Text(cols.join('  |  '), style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: dim)),
          const Divider(height: 10),
          for (final row in rows)
            if (row is List)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Text(row.join('  |  '), style: const TextStyle(fontSize: 13)),
              ),
        ],
      ),
    );
  }

  Widget _buildLiveBind(Json blk) {
    final live = blk['live_data'] as Json?;
    final summary = '${live?['summary'] ?? '로컬 데이터 연동 대기'}';
    return Card(
      color: blueTint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: blueHighlight),
      ),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          children: [
            const Icon(Icons.sync_rounded, color: brandBlue, size: 18),
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${blk['title']}', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
                  Text(summary, style: const TextStyle(fontSize: 12, color: ink)),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBlock(Json blk) => switch (blk['type']) {
    'checklist' => _buildChecklist(blk),
    'decision_picker' => _buildDecisionPicker(blk),
    'split_calc' => _buildSplitCalc(blk),
    'tracker_log' => _buildTrackerLog(blk),
    'comparison_table' => _buildComparisonTable(blk),
    'live_source_bind' => _buildLiveBind(blk),
    _ => const SizedBox.shrink(),
  };

  @override
  Widget build(BuildContext context) {
    final blocks = (_app['blocks'] as List?)?.cast<Json>() ?? const <Json>[];
    final pinned = _app['pinned'] == true;
    return Scaffold(
      appBar: AppBar(
        title: Text('${_app['title'] ?? '미니앱'}'),
        actions: [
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
                if ((_app['description'] as String?)?.isNotEmpty == true)
                  AssistantPrompt('${_app['description']}'),
                if (_statusMsg != null) ...[
                  const SizedBox(height: 8),
                  Note(_statusMsg!),
                ],
                const SizedBox(height: 10),
                for (final blk in blocks) ...[
                  _buildBlock(blk),
                  const SizedBox(height: 10),
                ],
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
