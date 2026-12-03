import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'desk.dart';
import 'design.dart';

const _mimeNotice = 'https://www.mimefestival.com/library/contestView?no=1249';
const _mimeTitle = '2027 춘천마임축제 메인포스터 디자인 공모';
final _mimeFirstDay = DateTime.utc(2026, 11, 10, 15);
final _mimeLastDay = DateTime.utc(2026, 12, 3, 15);
final _mimeAfter = DateTime.utc(2026, 12, 4, 15);
bool _mimeListed(DateTime now) =>
    !now.isBefore(_mimeFirstDay) && now.isBefore(_mimeAfter);
bool get mimePosterOpen => _mimeListed(DateTime.now());

const _states = {
  'draft': '맥 Mail 초안',
  'check_mail': '맥 Mail 확인 필요',
  'sent': '발송 확인 · 본인 기록',
  'received': '접수 확인 · 본인 기록',
};

DateTime? _deadline(String text) {
  final match = RegExp(
    r'^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)$',
  ).firstMatch(text.trim());
  if (match == null) return null;
  final v = [for (int i = 1; i <= 5; i++) int.parse(match[i]!)];
  final time = DateTime.utc(v[0], v[1], v[2], v[3], v[4]);
  if (time.month != v[1] ||
      time.day != v[2] ||
      time.hour != v[3] ||
      time.minute != v[4]) {
    return null;
  }
  return time.subtract(const Duration(hours: 9));
}

class CreativeEntryPage extends StatefulWidget {
  const CreativeEntryPage({
    super.key,
    required this.desk,
    this.onResult,
    this.clock,
  });
  final ValueChanged<String>? onResult;
  final Desk desk;
  final DateTime Function()? clock;
  @override
  State<CreativeEntryPage> createState() => _CreativeEntryPageState();
}

class _CreativeEntryPageState extends State<CreativeEntryPage> {
  final fields = {
    for (final key in [
      'organizer',
      'notice',
      'recipient',
      'deadline',
      'required_docs',
      'subject',
      'message',
    ])
      key: TextEditingController(),
  };
  final roles = <String, String>{};
  List<Json> files = [], entries = [];
  String? inbox, issue;
  bool editing = false, verified = false, busy = false;
  bool mime = false, eligible = false, deadlineConfirmed = false;
  Timer? catalogTimer;
  DateTime get now => widget.clock?.call() ?? DateTime.now();
  String requestId = Desk.key();
  int generation = 0;
  late (String?, String?) owner;
  (String?, String?) get currentOwner =>
      (widget.desk.deviceId, widget.desk.serverHost);
  @override
  void initState() {
    super.initState();
    owner = currentOwner;
    widget.desk.addListener(_ownerChanged);
    _load();
    _scheduleCatalog();
  }

  void _scheduleCatalog() {
    catalogTimer?.cancel();
    final current = now;
    for (final boundary in [_mimeFirstDay, _mimeLastDay, _mimeAfter]) {
      if (current.isBefore(boundary)) {
        catalogTimer = Timer(boundary.difference(current), () {
          if (!mounted) return;
          setState(() {
            verified = false;
            deadlineConfirmed = false;
          });
          _scheduleCatalog();
        });
        break;
      }
    }
  }

  Future<void> _openCall() async {
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>('openSource', _mimeNotice);
    } on Exception {
      if (mounted) {
        setState(
          () => issue = '공식 공고를 열지 못했어요. 주소를 복사해 브라우저에서 확인해 주세요. $_mimeNotice',
        );
      }
    }
  }

  void _startForm({bool festival = false}) {
    setState(() {
      _clearForm();
      editing = true;
      mime = festival;
      issue = null;
      if (festival) {
        for (final pair in {
          'organizer': '(사)춘천마임축제',
          'notice': _mimeNotice,
          'recipient': 'pr@mimefestival.com',
          'deadline': '2026-12-04',
          'required_docs': '지정 양식의 참가신청서 및 디자인 설명 1부',
          'subject': '[2027_춘천마임축제_메인포스터_참가자명]',
          'message': '2027 춘천마임축제 메인 포스터 디자인 공모에 작품과 참가신청서를 제출합니다.',
        }.entries) {
          fields[pair.key]!.text = pair.value;
        }
      }
    });
  }

  void _ownerChanged() {
    if (owner == currentOwner) return;
    owner = currentOwner;
    _clearForm();
    editing = false;
    entries = [];
    files = [];
    inbox = null;
    _load();
  }

  void _clearForm() {
    for (final field in fields.values) {
      field.clear();
    }
    roles.clear();
    mime = false;
    eligible = false;
    deadlineConfirmed = false;
    verified = false;
    requestId = Desk.key();
  }

  @override
  void dispose() {
    catalogTimer?.cancel();
    widget.desk.removeListener(_ownerChanged);
    for (final field in fields.values) {
      field.dispose();
    }
    super.dispose();
  }

  Future<void> _load() async {
    final seq = ++generation;
    if (!widget.desk.paired) {
      setState(() {
        busy = false;
        issue = null;
        inbox = null;
        files = [];
        entries = [];
      });
      return;
    }
    setState(() {
      busy = true;
      issue = null;
    });
    try {
      final result = await widget.desk.creativeEntry('list');
      final nextFiles = List<Json>.from(result['files'] as List);
      final nextEntries = List<Json>.from(result['entries'] as List);
      if (!mounted || seq != generation) return;
      setState(() {
        files = nextFiles;
        entries = nextEntries;
        inbox = result['inbox'] as String;
        roles.clear();
        verified = false;
        requestId = Desk.key();
      });
    } catch (e) {
      if (mounted && seq == generation) {
        setState(() {
          issue = _error(e);
          inbox = null;
          files = [];
          entries = [];
        });
      }
    } finally {
      if (mounted && seq == generation) setState(() => busy = false);
    }
  }

  String _error(Object e) =>
      e is Problem ? e.message : '맥에 다시 연결한 뒤 제출 기록을 확인해 주세요.';
  String _value(String field) => fields[field]!.text.trim();

  void _changed() {
    setState(() {
      verified = false;
      eligible = false;
      deadlineConfirmed = false;
      issue = null;
      requestId = Desk.key();
    });
  }

  Future<void> _compose() async {
    final closes = _deadline(_value('deadline'));
    final notice = Uri.tryParse(_value('notice'));
    if (notice == null ||
        notice.scheme != 'https' ||
        notice.userInfo.isNotEmpty ||
        !notice.host.contains('.') ||
        notice.path.length <= 1 ||
        _value('organizer').isEmpty ||
        !RegExp(r'^\S+@[^\s@]+\.[^\s@]+$').hasMatch(_value('recipient'))) {
      setState(() => issue = '주최자, 공식 공고 상세 주소(https), 공고에 적힌 이메일을 입력해 주세요.');
      return;
    }
    if (mime &&
        (!_mimeListed(now) ||
            !eligible ||
            (!now.isBefore(_mimeLastDay) && !deadlineConfirmed))) {
      setState(() => issue = '공고의 지원 자격과 현재 접수 가능 여부를 확인해 주세요.');
      return;
    }
    if (mime &&
        (_value('subject').contains('참가자명') ||
            !RegExp(
              r'^\[2027_춘천마임축제_메인포스터_[^\[\]]+\]$',
            ).hasMatch(_value('subject')))) {
      setState(() => issue = '공고 양식의 참가자명을 본인 또는 팀 이름으로 바꿔 주세요.');
      return;
    }
    if (!mime && (closes == null || !closes.isAfter(now))) {
      setState(() => issue = '마감 시각을 한국시간으로 입력해 주세요. 예: 2027-02-15 17:00');
      return;
    }
    if (_value('subject').isEmpty ||
        _value('message').isEmpty ||
        !roles.containsValue('artwork') ||
        (_value('required_docs').isNotEmpty &&
            !roles.containsValue('document'))) {
      setState(() => issue = '메일 제목과 본문을 쓰고 최종 작품과 필수 서류를 선택해 주세요.');
      return;
    }
    await _write('compose', {
      for (final k in fields.keys)
        if (k != 'deadline') k: _value(k),
      'closes_at': mime ? '2026-12-04' : closes!.toIso8601String(),
      if (mime) ...{
        'eligible': eligible,
        'deadline_confirmed': deadlineConfirmed,
      },
      'verified': verified,
      'request_id': requestId,
      'files': [
        for (final f in files)
          if (roles.containsKey(f['name'])) {...f, 'role': roles[f['name']]},
      ],
    });
  }

  Future<void> _write(String action, Json payload) async {
    final seq = ++generation;
    setState(() {
      busy = true;
      issue = null;
    });
    try {
      final result = await widget.desk.creativeEntry(action, payload);
      if (!mounted || seq != generation) return;
      if (!_states.containsKey(result['state']) || result['id'] is! String) {
        throw const Problem('맥의 제출 기록을 새로 읽어 주세요.');
      }
      setState(() {
        entries = [result, ...entries.where((e) => e['id'] != result['id'])];
        editing = false;
        _clearForm();
      });
      widget.onResult?.call(switch (result['state']) {
        'draft' => '선택한 파일을 첨부한 초안을 맥 Mail에 만들었어요. 맥에서 확인하고 직접 보내세요.',
        'sent' => '보낸 편지함에서 발송을 확인했다고 기록했어요. 주최 측 접수는 확인 대기 중이에요.',
        'received' => '주최 측의 접수 근거를 직접 확인했다고 기록했어요.',
        _ => '초안 생성 여부를 확인할 수 없어요. 맥 Mail에서 확인해 주세요.',
      });
    } catch (e) {
      if (mounted && seq == generation) setState(() => issue = _error(e));
    } finally {
      if (mounted && seq == generation) setState(() => busy = false);
    }
  }

  Future<void> _record(Json entry, String next) async {
    final seq = generation;
    final received = next == 'received';
    String evidence = '';
    final value = await showDialog<String>(
      context: context,
      builder: (dialog) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: Text(received ? '주최 측 접수 근거' : '보낸 편지함 확인'),
          content: TextField(
            key: const ValueKey('evidence'),
            autofocus: true,
            maxLength: 300,
            decoration: InputDecoration(
              labelText: received ? '접수번호 또는 주최 측 회신' : '보낸 편지 날짜·시각 등',
            ),
            onChanged: (v) => update(() => evidence = v.trim()),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialog),
              child: const Text('취소'),
            ),
            FilledButton(
              key: const ValueKey('save-evidence'),
              onPressed: evidence.isEmpty
                  ? null
                  : () => Navigator.pop(dialog, evidence),
              child: const Text('확인 기록'),
            ),
          ],
        ),
      ),
    );
    if (!mounted || seq != generation || value == null) return;
    await _write('record', {
      'id': entry['id'],
      'state': next,
      'evidence': value,
    });
  }

  Widget _field(
    String key,
    String label, {
    String? hint,
    int lines = 1,
    TextInputType? keyboard,
  }) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: TextField(
      key: ValueKey(key),
      controller: fields[key],
      enabled: !busy,
      readOnly: mime && key != 'subject' && key != 'message',
      keyboardType: keyboard,
      maxLines: lines,
      onChanged: (_) => _changed(),
      decoration: InputDecoration(
        labelText: label,
        hintText: hint,
        alignLabelWithHint: true,
      ),
    ),
  );

  Widget _heading(String label) => Padding(
    padding: const EdgeInsets.only(top: 12, bottom: 10),
    child: Text(
      label,
      style: Theme.of(
        context,
      ).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
    ),
  );

  Widget _fileRow(Json file) {
    final name = file['name'] as String;
    return Padding(
      padding: const EdgeInsets.only(bottom: 9),
      child: Wrap(
        spacing: 8,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(name),
          for (final (role, label) in [('artwork', '작품'), ('document', '서류')])
            ChoiceChip(
              key: ValueKey('$role-$name'),
              label: Text(label),
              selected: roles[name] == role,
              onSelected: busy
                  ? null
                  : (on) {
                      if (on) {
                        roles[name] = role;
                      } else {
                        roles.remove(name);
                      }
                      _changed();
                    },
            ),
        ],
      ),
    );
  }

  Iterable<Widget> _form() sync* {
    if (mime) {
      yield _heading(_mimeTitle);
      yield TextButton.icon(
        onPressed: _openCall,
        icon: const Icon(Icons.open_in_new),
        label: const Text('공식 공고와 HWP 지원서 열기'),
      );
      yield const Text(
        '공고 PDF 기준 · 12월 4일 마감, 시각 미공지. 메인 포스터는 A2 세로형에 300dpi 이상이며, 프로그램별 변형 시안을 3종 이상 내야 해요.',
      );
      yield const Text(
        '대한민국 국민이 개인·팀으로 참여할 수 있어요. 미발표 본인 창작물만 가능하며 생성형 AI를 사용한 작품은 출품할 수 없어요. 원작 활용, 저작권과 폰트 조건도 공고에서 확인해 주세요.',
      );
      if (inbox == null) yield const Text('첨부 초안을 만들려면 홈에서 개인 맥을 연결해 주세요.');
    } else {
      yield const Text('이메일로 접수하는 공모의 공식 공고를 열고 접수 조건을 옮겨 주세요.');
    }
    yield _heading('공고와 접수처');
    yield _field('organizer', '주최자');
    yield _field(
      'notice',
      '공식 공고 상세 주소',
      hint: 'https://',
      keyboard: TextInputType.url,
    );
    yield _field(
      'recipient',
      '공고에 적힌 이메일',
      keyboard: TextInputType.emailAddress,
    );
    yield _field(
      'deadline',
      mime ? '접수 마감일 · 시각 미공지' : '접수 마감 · 한국시간',
      hint: 'YYYY-MM-DD HH:MM',
    );
    yield _field(
      'required_docs',
      '공고의 필수 서류',
      hint: '예: 서명한 참가신청서 · 없으면 비워 두세요',
    );
    yield _heading('제출 파일');
    yield const Text(
      '맥에서 최종 파일을 아래 폴더에 넣고 새로고침하세요. 각 파일이 작품인지 서류인지 선택해 주세요. 총 25MB까지 첨부할 수 있어요.',
    );
    if (inbox != null) {
      yield Padding(
        padding: const EdgeInsets.symmetric(vertical: 8),
        child: SelectableText(inbox!),
      );
    }
    if (files.isEmpty) yield const Text('선택 가능한 파일이 없어요.');
    for (final f in files) {
      yield _fileRow(f);
    }
    yield _heading('제출 메일');
    yield _field('subject', '공고 양식에 맞춘 메일 제목');
    yield _field('message', '본문', lines: 3);
    if (mime) {
      yield CheckboxListTile(
        key: const ValueKey('eligible'),
        contentPadding: EdgeInsets.zero,
        controlAffinity: ListTileControlAffinity.leading,
        title: const Text(
          '지원 자격을 충족하며 생성형 AI를 쓰지 않은 미발표 본인 작품입니다. 메인 포스터, 변형 시안 3종 이상, 지정 양식을 갖췄어요.',
        ),
        value: eligible,
        onChanged: busy ? null : (v) => setState(() => eligible = v == true),
      );
      if (!now.isBefore(_mimeLastDay) && now.isBefore(_mimeAfter)) {
        yield CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          controlAffinity: ListTileControlAffinity.leading,
          title: const Text('마감일인 오늘, 주최 측이 아직 접수 중임을 직접 확인했어요.'),
          value: deadlineConfirmed,
          onChanged: busy
              ? null
              : (v) => setState(() => deadlineConfirmed = v == true),
        );
      }
    }
    yield CheckboxListTile(
      key: const ValueKey('verified'),
      contentPadding: EdgeInsets.zero,
      controlAffinity: ListTileControlAffinity.leading,
      title: const Text('공식 공고에서 이메일 접수, 마감, 작품 규격과 필수 서류를 확인했어요.'),
      value: verified,
      onChanged: busy ? null : (v) => setState(() => verified = v == true),
    );
    yield FilledButton.icon(
      key: const ValueKey('compose'),
      onPressed:
          verified &&
              !busy &&
              inbox != null &&
              (!mime ||
                  (_mimeListed(now) &&
                      eligible &&
                      (now.isBefore(_mimeLastDay) || deadlineConfirmed)))
          ? _compose
          : null,
      icon: const Icon(Icons.edit_outlined),
      label: const Text('맥 Mail에 첨부 초안 만들기'),
    );
    yield const Padding(
      padding: EdgeInsets.only(top: 8),
      child: Text('맥 Mail에서 받는 사람과 첨부를 최종 확인한 뒤 직접 보내세요.'),
    );
  }

  Widget _entry(Json row) {
    final state = row['state'];
    final files = (row['files'] as List?)?.whereType<Json>() ?? [];
    return Card(
      color: Colors.white,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              _states[state] ?? '상태 확인 필요',
              style: const TextStyle(
                color: brandBlue,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '${row['subject']}',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            Text('${row['organizer']} · ${row['recipient']}'),
            const SizedBox(height: 8),
            for (final f in files)
              Text("${f['role'] == 'artwork' ? '작품' : '서류'} · ${f['name']}"),
            SelectableText('${row['notice']}'),
            if (state == 'check_mail') ...[
              const Text(
                '맥 Mail의 임시 보관함과 보낸 편지함을 확인해 주세요. 두 곳에 모두 없으면 위의 수신처와 첨부 파일, 아래 본문으로 직접 작성할 수 있어요.',
              ),
              if (row['message'] is String) SelectableText(row['message']),
            ],
            if (state == 'draft')
              const Text('맥에서 첨부와 수신 주소를 확인한 뒤 Mail에서 직접 보내세요.'),
            if (row['sent_evidence'] != null)
              Text('발송 근거 · ${row['sent_evidence']}'),
            if (row['receipt_evidence'] != null)
              Text('접수 근거 · ${row['receipt_evidence']}'),
            if (state == 'draft' || state == 'check_mail')
              OutlinedButton(
                key: const ValueKey('record-sent'),
                onPressed: busy ? null : () => _record(row, 'sent'),
                child: const Text('보낸 편지함 확인 기록'),
              ),
            if (state == 'sent')
              OutlinedButton(
                key: const ValueKey('record-received'),
                onPressed: busy ? null : () => _record(row, 'received'),
                child: const Text('주최 측 접수 확인 기록'),
              ),
          ],
        ),
      ),
    );
  }

  void _list() => setState(() {
    editing = false;
    issue = null;
  });

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: !editing,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && editing && !busy) _list();
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(editing ? '작품 제출 준비' : '그림·포스터 응모'),
          leading: editing ? BackButton(onPressed: busy ? null : _list) : null,
          actions: [
            IconButton(
              tooltip: '맥 폴더와 기록 새로고침',
              onPressed: busy ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        body: SafeArea(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 600),
              child: SingleChildScrollView(
                key: ValueKey(editing),
                padding: const EdgeInsets.fromLTRB(20, 12, 20, 32),
                keyboardDismissBehavior:
                    ScrollViewKeyboardDismissBehavior.onDrag,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (busy) const LinearProgressIndicator(),
                    if (editing)
                      ..._form()
                    else ...[
                      const AssistantPrompt(
                        '공식 공고에 이메일 접수처가 있으면 최종 작품과 필수 서류를 첨부해 맥 Mail에서 보낼 수 있어요.',
                      ),
                      if (_mimeListed(now))
                        Card(
                          color: Colors.white,
                          child: Padding(
                            padding: const EdgeInsets.all(16),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                const Text(
                                  '(사)춘천마임축제 · 공식 공고',
                                  style: TextStyle(
                                    color: brandBlue,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                const SizedBox(height: 6),
                                Text(
                                  _mimeTitle,
                                  style: Theme.of(
                                    context,
                                  ).textTheme.titleMedium,
                                ),
                                const SizedBox(height: 6),
                                const Text('2026년 12월 4일 마감 · 시각 미공지'),
                                const Text('미발표 창작 포스터 · 생성형 AI 사용 작품 제외'),
                                TextButton.icon(
                                  key: const ValueKey('open-poster-call'),
                                  onPressed: _openCall,
                                  icon: const Icon(Icons.open_in_new),
                                  label: const Text('공식 공고와 HWP 지원서'),
                                ),
                                FilledButton(
                                  key: const ValueKey('prepare-poster'),
                                  onPressed: () => _startForm(festival: true),
                                  child: const Text('이 공모로 제출 준비'),
                                ),
                              ],
                            ),
                          ),
                        ),
                      FilledButton.icon(
                        key: const ValueKey('new-entry'),
                        onPressed: busy || inbox == null
                            ? null
                            : () => _startForm(),
                        icon: const Icon(Icons.add),
                        label: const Text('다른 이메일 공모 입력'),
                      ),
                      _heading('이 기기의 제출 기록'),
                      if (!widget.desk.paired)
                        const Text('맥을 연결하면 첨부 파일과 내 기록을 볼 수 있어요.'),
                      if (entries.isEmpty && inbox != null)
                        const Text('아직 만든 제출 초안이 없어요.'),
                      for (final e in entries) _entry(e),
                    ],
                    if (issue != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 12),
                        child: Text(
                          issue!,
                          style: TextStyle(
                            color: Theme.of(context).colorScheme.error,
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
