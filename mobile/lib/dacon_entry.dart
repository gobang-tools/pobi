import 'package:flutter/material.dart';

import 'desk.dart';
import 'design.dart';

const _states = {
  'prepared': '제출 준비됨',
  'sending': '제출 결과 확인 중',
  'submitted': '접수됨',
  'rejected': '데이콘 제출 거절',
  'uncertain': '접수 여부 확인 필요',
};

String? daconContestNumber(String input) {
  final raw = input.trim();
  final number = RegExp(r'^[1-9][0-9]{0,11}$');
  if (number.hasMatch(raw)) return raw;
  final uri = Uri.tryParse(raw);
  if (uri == null ||
      uri.scheme != 'https' ||
      !{'dacon.io', 'www.dacon.io'}.contains(uri.authority) ||
      uri.pathSegments.length < 3) {
    return null;
  }
  final parts = uri.pathSegments;
  return parts[0] == 'competitions' &&
          parts[1] == 'official' &&
          number.hasMatch(parts[2])
      ? parts[2]
      : null;
}

class DaconEntryPage extends StatefulWidget {
  const DaconEntryPage({
    super.key,
    required this.desk,
    this.initialRequest = '',
    this.onResult,
  });
  final Desk desk;
  final String initialRequest;
  final ValueChanged<String>? onResult;
  @override
  State<DaconEntryPage> createState() => _DaconEntryPageState();
}

class _DaconEntryPageState extends State<DaconEntryPage> {
  final contest = TextEditingController(), team = TextEditingController();
  List<Json> files = [], history = [];
  Json? review;
  String inbox = '', kind = 'file';
  String? filename, issue, owner;
  bool busy = false, loaded = false;

  @override
  void initState() {
    super.initState();
    final link = RegExp(r'https?://[^\s]+').firstMatch(widget.initialRequest);
    contest.text = link == null
        ? RegExp(
                r'데이콘\s*([1-9][0-9]{0,11})(?![0-9])',
              ).firstMatch(widget.initialRequest)?.group(1) ??
              ''
        : daconContestNumber(link[0]!) ?? '';
    owner = widget.desk.deviceId;
    widget.desk.addListener(_ownerChanged);
    if (widget.desk.paired) _load();
  }

  void _ownerChanged() {
    if (owner == widget.desk.deviceId) return;
    owner = widget.desk.deviceId;
    team.clear();
    setState(() {
      files = [];
      history = [];
      review = null;
      filename = null;
      inbox = '';
      issue = null;
      loaded = false;
      busy = false;
    });
    if (widget.desk.paired) _load();
  }

  @override
  void dispose() {
    widget.desk.removeListener(_ownerChanged);
    contest.dispose();
    team.dispose();
    super.dispose();
  }

  bool _current(String? id) => mounted && id == widget.desk.deviceId;
  Future<void> _load() async {
    if (busy) return;
    final id = owner;
    setState(() {
      busy = true;
      issue = null;
    });
    try {
      final results = await Future.wait([
        widget.desk.daconEntry('files'),
        widget.desk.daconEntry('history'),
      ]);
      if (!_current(id)) return;
      final available = (results[0]['files'] as List).cast<Json>();
      final records = (results[1]['submissions'] as List).cast<Json>();
      setState(() {
        files = available;
        history = records;
        inbox = results[0]['inbox_path'] as String;
        loaded = true;
        if (!files.any((f) => f['name'] == filename)) filename = null;
      });
    } catch (e) {
      if (_current(id)) {
        setState(() {
          loaded = false;
          issue = e is Problem ? e.message : '맥에서 파일과 제출 내역을 읽지 못했어요.';
        });
      }
    } finally {
      if (_current(id)) setState(() => busy = false);
    }
  }

  Future<void> _prepare() async {
    final number = daconContestNumber(contest.text), name = team.text.trim();
    if (busy || filename == null || !loaded) return;
    if (number == null || name.isEmpty) {
      setState(() => issue = '공식 공고의 대회 번호와 참가 팀 이름을 입력해 주세요.');
      return;
    }
    final id = owner;
    setState(() {
      busy = true;
      issue = null;
    });
    try {
      final r = await widget.desk.daconEntry('prepare', {
        'contest_id': number,
        'team': name,
        'kind': kind,
        'filename': filename,
      });
      if (_current(id)) setState(() => review = r);
    } catch (e) {
      if (_current(id)) {
        setState(() => issue = e is Problem ? e.message : '제출 내용을 확인하지 못했어요.');
      }
    } finally {
      if (_current(id)) setState(() => busy = false);
    }
  }

  Future<void> _submit() async {
    final r = review;
    if (busy || r == null || r['state'] != 'prepared') return;
    final id = owner;
    setState(() {
      busy = true;
      issue = null;
    });
    try {
      final result = await widget.desk.daconEntry('submit', {
        'id': r['id'],
        'sha256': r['sha256'],
        'approved': true,
      });
      if (_current(id)) {
        setState(() => review = result);
        widget.onResult?.call(
          '데이콘 대회 ${result['contest_id']} · ${_label(result)}',
        );
      }
    } catch (e) {
      if (_current(id)) {
        setState(() {
          review = null;
          issue = e is Problem
              ? e.message
              : '응답을 받지 못했어요. 제출 내역과 데이콘에서 접수 여부를 확인해 주세요.';
        });
      }
    } finally {
      if (_current(id)) {
        try {
          final data = await widget.desk.daconEntry('history');
          if (_current(id)) {
            setState(
              () => history = (data['submissions'] as List).cast<Json>(),
            );
            final latest = history
                .where((entry) => entry['id'] == r['id'])
                .firstOrNull;
            if (review == null && latest != null) {
              widget.onResult?.call(
                '데이콘 대회 ${latest['contest_id']} · ${_label(latest)}',
              );
            }
          }
        } catch (_) {
          if (_current(id)) {
            setState(() => issue = issue ?? '제출 내역을 다시 불러와 주세요.');
          }
        }
        if (_current(id)) setState(() => busy = false);
      }
    }
  }

  String _label(Json r) => _states[r['state']] ?? '상태 확인 필요';

  Widget _review(Json r) => SheetBox(
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(_label(r), style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        Text('대회 ${r['contest_id']} · ${r['team']}'),
        SelectableText('${r['filename']} · ${r['size']}바이트'),
        Text(r['kind'] == 'code' ? '코드 제출' : '일반 파일 제출'),
        if (r['state'] == 'prepared') ...[
          const SizedBox(height: 12),
          const Text(
            '승인하면 맥에 보관한 이 버전을 데이콘에 보냅니다. 대회의 제출 가능 횟수가 1회 줄어들 수 있어요.',
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: busy ? null : _submit,
            child: const Text('이 파일 1건 제출'),
          ),
        ] else if ('${r['detail'] ?? ''}'.isNotEmpty)
          Text('${r['detail']}'),
        TextButton(
          onPressed: busy ? null : () => setState(() => review = null),
          child: const Text('파일 목록으로'),
        ),
      ],
    ),
  );

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('데이콘에 제출'),
      actions: [
        if (widget.desk.paired)
          IconButton(
            onPressed: busy ? null : _load,
            icon: const Icon(Icons.refresh),
            tooltip: '제출 내역 새로고침',
          ),
      ],
    ),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
        children: [
          AssistantPrompt(
            !widget.desk.paired
                ? '개인 맥을 연결하면 대회에 보낼 파일을 고를 수 있어요.'
                : review != null
                ? '대회와 팀, 보낼 파일을 확인해 주세요.'
                : '어느 대회에 어떤 파일을 보낼까요? 맥에 둔 최종 파일을 골라 주세요.',
          ),
          if (busy) const LinearProgressIndicator(),
          if (issue != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 8),
              child: Text(issue!, semanticsLabel: '안내. $issue'),
            ),
          if (review case final r?)
            _review(r)
          else if (loaded && widget.desk.paired) ...[
            TextField(
              key: const Key('contestId'),
              controller: contest,
              enabled: !busy,
              keyboardType: TextInputType.url,
              decoration: const InputDecoration(
                labelText: '데이콘 대회 번호 또는 공식 주소',
              ),
            ),
            TextField(
              key: const Key('teamName'),
              controller: team,
              enabled: !busy,
              maxLength: 100,
              decoration: const InputDecoration(labelText: '참가 팀 이름'),
            ),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'file', label: Text('일반 파일')),
                ButtonSegment(value: 'code', label: Text('코드')),
              ],
              selected: {kind},
              onSelectionChanged: busy
                  ? null
                  : (v) => setState(() => kind = v.single),
            ),
            const Heading('맥의 제출 파일'),
            SelectableText(inbox),
            if (files.isEmpty)
              const Text('맥에서 이 폴더에 최종 파일을 넣고 상단 새로고침을 눌러 주세요.'),
            for (final f in files)
              ListTile(
                enabled: !busy,
                contentPadding: EdgeInsets.zero,
                title: Text(f['name'] as String),
                subtitle: Text('${f['size']}바이트'),
                trailing: Icon(
                  filename == f['name']
                      ? Icons.check_circle
                      : Icons.circle_outlined,
                ),
                onTap: () => setState(() => filename = f['name']),
              ),
            FilledButton(
              onPressed: busy || filename == null ? null : _prepare,
              child: const Text('제출 내용 확인'),
            ),
          ],
          if (history.isNotEmpty && review == null) ...[
            const Heading('내 제출 내역'),
            for (final h in history)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(_label(h)),
                subtitle: Text(
                  '${h['contest_id']} · ${h['team']} · ${h['filename']}',
                ),
                onTap: busy ? null : () => setState(() => review = h),
              ),
          ],
        ],
      ),
    ),
  );
}
