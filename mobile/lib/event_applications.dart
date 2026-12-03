import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'design.dart';
import 'desk.dart';

const _states = {
  'scheduled': '제출 예약됨',
  'submitting': '제출 중',
  'confirmed': '접수 확인됨',
  'unknown': '접수 여부 확인 필요',
  'needs_user': '내 확인 필요',
  'cancelled': '제출 예약 취소됨',
};
String eventApplicationLabel(String state) => _states[state] ?? '신청 상태 확인 필요';

const _filterLabels = {
  'all': '전체',
  'entry': '응모',
  'reservation': '예약',
  'mine': '내 신청',
};
const _kst = Duration(hours: 9);
String _pad(int n) => n.toString().padLeft(2, '0');
DateTime? _instant(dynamic value) =>
    value is String && RegExp(r'(?:Z|[+-]\d{2}:\d{2})$').hasMatch(value)
    ? DateTime.tryParse(value)?.toUtc()
    : null;

String _stamp(DateTime instant) {
  final d = instant.toUtc().add(_kst);
  return '${d.year}.${_pad(d.month)}.${_pad(d.day)}  ${_pad(d.hour)}:${_pad(d.minute)}';
}

String _deadline(Json event, DateTime end) {
  if (event['date_only'] == true) {
    final lastDay = end
        .toUtc()
        .subtract(const Duration(microseconds: 1))
        .add(_kst);
    return '${lastDay.year}.${_pad(lastDay.month)}.${_pad(lastDay.day)} · 시각 미공지';
  }
  return '${_stamp(end)} KST';
}

bool _officialLink(dynamic value) {
  if (value is! String ||
      !value.startsWith('https://') ||
      RegExp(r'[\s\\]').hasMatch(value)) {
    return false;
  }
  final uri = Uri.tryParse(value);
  return uri != null &&
      const {
        'health.kdca.go.kr',
        'www.goodprice.go.kr',
        'yeyak.seoul.go.kr',
      }.contains(uri.authority) &&
      uri.path.startsWith('/');
}

List<Json> publicEventsAt(String raw, DateTime now) {
  final catalog = jsonDecode(raw);
  if (catalog is! Json) throw const Problem('앱의 공개 행사 목록을 읽지 못했어요.');
  return [
    for (final item in catalog.entries)
      if (item.value is Json &&
          _instant(item.value['closes_at'])?.isAfter(now) == true)
        {...(item.value as Json), 'id': item.key, 'application': null},
  ];
}

Future<List<Json>> publicEventListings() async => publicEventsAt(
  await rootBundle.loadString('assets/public_events.json'),
  DateTime.now(),
);

String _error(Object e) => e is Problem ? e.message : '맥 연결을 확인하고 다시 시도해 주세요.';
String _kind(Json e) => e['kind'] == 'entry' ? '응모' : '예약';
String _applicationState(Json e) =>
    e['application']?['state']?.toString() ?? '';

class EventApplicationsPage extends StatefulWidget {
  const EventApplicationsPage({
    super.key,
    required this.desk,
    this.initialEventId,
  });
  final Desk desk;
  final String? initialEventId;
  @override
  State<EventApplicationsPage> createState() => _EventApplicationsPageState();
}

class _EventApplicationsPageState extends State<EventApplicationsPage>
    with WidgetsBindingObserver {
  List<Json> events = [];
  String filter = 'all';
  String? selected, issue, fingerprint, summary;
  DateTime? due;
  bool busy = false, stale = true, foreground = true;
  int revision = 0;
  bool initialSelectionUsed = false;
  late (String?, String?) owner;
  Timer? timer;
  Json? get event => events.where((e) => e['id'] == selected).firstOrNull;

  @override
  void initState() {
    super.initState();
    owner = (widget.desk.deviceId, widget.desk.serverHost);
    widget.desk.addListener(_ownerChanged);
    WidgetsBinding.instance.addObserver(this);
    _reload();
  }

  void _ownerChanged() {
    final next = (widget.desk.deviceId, widget.desk.serverHost);
    if (next == owner) return;
    owner = next;
    selected = null;
    events = [];
    filter = 'all';
    _reload();
  }

  @override
  void dispose() {
    widget.desk.removeListener(_ownerChanged);
    WidgetsBinding.instance.removeObserver(this);
    timer?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      if (!foreground) {
        foreground = true;
        _reload();
      }
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      foreground = false;
      revision++;
      timer?.cancel();
      _clearReview();
    }
  }

  void _clearReview() {
    fingerprint = null;
    summary = null;
    due = null;
  }

  bool _active(int sequence) => mounted && foreground && sequence == revision;

  Future<void> _reload({bool discover = false}) async {
    if (discover && (busy || !foreground || !widget.desk.paired)) return;
    final hadSnapshot = !stale;
    final sequence = ++revision;
    timer?.cancel();
    setState(() {
      busy = true;
      stale = true;
      issue = null;
      _clearReview();
    });
    try {
      late final dynamic rows;
      if (widget.desk.paired) {
        final reply = discover
            ? await widget.desk.discoverEvents()
            : await widget.desk.eventList();
        rows = reply['events'];
      } else {
        rows = await publicEventListings();
      }
      if (rows is! List ||
          rows.any(
            (e) =>
                e is! Json ||
                e['id'] is! String ||
                e['title'] is! String ||
                (e['announcement'] != null && e['announcement'] is! String) ||
                (e['application'] is Json &&
                    (e['application']['state'] is! String ||
                        (e['application']['detail'] != null &&
                            e['application']['detail'] is! String))) ||
                !const {'entry', 'reservation'}.contains(e['kind']) ||
                (e['application'] != null && e['application'] is! Json),
          )) {
        throw const Problem('행사 목록을 읽지 못했어요. 다시 불러와 주세요.');
      }
      if (!_active(sequence)) return;
      setState(() {
        events = rows.cast<Json>();
        if (!initialSelectionUsed) {
          initialSelectionUsed = true;
          selected = widget.initialEventId;
        }
        if (discover) filter = 'reservation';
        if (event == null) selected = null;
        stale = false;
      });
    } catch (e) {
      if (_active(sequence)) {
        setState(() {
          if (discover && hadSnapshot) stale = false;
          issue = _error(e);
        });
      }
    } finally {
      if (_active(sequence)) {
        setState(() => busy = false);
        if (!stale &&
            events.any(
              (e) => const {
                'scheduled',
                'submitting',
              }.contains(_applicationState(e)),
            )) {
          timer = Timer(const Duration(seconds: 15), () {
            if (mounted && !busy && fingerprint == null) _reload();
          });
        }
      }
    }
  }

  bool _canPrepare(Json e) {
    final form = e['form_url'] is String ? Uri.tryParse(e['form_url']) : null;
    return widget.desk.paired &&
        form != null &&
        form.scheme == 'https' &&
        form.host.isNotEmpty &&
        form.userInfo.isEmpty &&
        form.path.length > 1 &&
        e['auto_supported'] == true &&
        _officialLink(e['source_url']) &&
        _instant(e['closes_at'])?.isAfter(DateTime.now()) == true &&
        const {'', 'cancelled', 'needs_user'}.contains(_applicationState(e));
  }

  Future<void> _prepare(Json e) async {
    if (!foreground || busy || stale || !_canPrepare(e) || event != e) return;
    final sequence = ++revision;
    setState(() {
      busy = true;
      issue = null;
      _clearReview();
    });
    try {
      final reply = await widget.desk.prepareEvent(e['id']);
      if (!_active(sequence)) return;
      final fp = reply['fingerprint'], description = reply['summary'];
      if (fp is! String ||
          fp.isEmpty ||
          description is! String ||
          description.trim().isEmpty) {
        throw const Problem('맥의 전용 Chrome에서 답변을 입력한 뒤 다시 확인해 주세요.');
      }
      setState(() {
        fingerprint = fp;
        summary = description;
      });
    } catch (err) {
      if (_active(sequence)) setState(() => issue = _error(err));
    } finally {
      if (_active(sequence)) setState(() => busy = false);
    }
  }

  Future<void> _pickDue(Json e) async {
    final seq = revision;
    final now = DateTime.now().toUtc().add(_kst);
    final last = _instant(
      e['closes_at'],
    )?.subtract(const Duration(microseconds: 1)).add(_kst);
    if (last == null || !last.isAfter(now)) return;
    final chosen = due?.toUtc().add(_kst);
    final initial = chosen != null && chosen.isAfter(now) ? chosen : now;
    final date = await showDatePicker(
      context: context,
      helpText: '제출 날짜 · 한국시간',
      initialDate: DateTime(initial.year, initial.month, initial.day),
      firstDate: DateTime(now.year, now.month, now.day),
      lastDate: DateTime(last.year, last.month, last.day),
    );
    if (!mounted || !_active(seq) || date == null || event != e) return;
    final time = await showTimePicker(
      context: context,
      helpText: '제출 시각 · 한국시간',
      initialTime: TimeOfDay(hour: initial.hour, minute: initial.minute),
    );
    if (!_active(seq) || time == null || event != e) return;
    final value = DateTime.utc(
      date.year,
      date.month,
      date.day,
      time.hour,
      time.minute,
    ).subtract(_kst);
    if (!value.isAfter(DateTime.now()) ||
        !value.isBefore(_instant(e['closes_at'])!)) {
      setState(() => issue = '지금부터 접수 마감 전까지의 시각을 선택해 주세요.');
      return;
    }
    setState(() {
      due = value;
      issue = null;
    });
  }

  Future<void> _changeApplication(Json e, {required bool cancel}) async {
    if (!foreground || busy || stale || event != e) return;
    final fp = fingerprint, at = due ?? DateTime.now().toUtc();
    if (cancel) {
      if (_applicationState(e) != 'scheduled') return;
    } else {
      if (fp == null) return;
      if (!_canPrepare(e)) {
        setState(() {
          _clearReview();
          issue = '접수 마감 시각과 신청 상태를 다시 확인해 주세요.';
        });
        return;
      }
      if (due != null && !due!.isAfter(DateTime.now())) {
        setState(() => issue = '예약 시각이 지났어요. 제출할 시각을 다시 선택해 주세요.');
        return;
      }
    }
    final seq = ++revision;
    setState(() {
      busy = true;
      stale = true;
      issue = null;
      _clearReview();
    });
    try {
      final reply = cancel
          ? await widget.desk.cancelEvent(e['id'])
          : await widget.desk.authorizeEvent(e['id'], fp!, at);
      if (!_active(seq)) return;
      if (!_states.containsKey(reply['state'])) {
        throw const Problem('맥의 접수 상태를 다시 확인해 주세요.');
      }
      setState(
        () => e['application'] = {
          'state': reply['state'],
          'detail': reply['detail'],
          'due_at': cancel
              ? (e['application']?['due_at'])
              : at.toUtc().toIso8601String(),
        },
      );
      await _reload();
    } catch (err) {
      if (_active(seq)) {
        setState(() {
          busy = false;
          issue = '${_error(err)} 맥에서 접수 상태를 다시 불러와 주세요.';
        });
      }
    }
  }

  Future<void> _open(dynamic url) async {
    if (!_officialLink(url)) return;
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>('openEventSource', url);
    } catch (_) {
      if (mounted) setState(() => issue = '공식 페이지를 열 수 없어요. 브라우저 연결을 확인해 주세요.');
    }
  }

  void _select(String? id) {
    setState(() {
      revision++;
      selected = id;
      issue = null;
      busy = false;
      _clearReview();
    });
  }

  @override
  Widget build(BuildContext context) {
    final e = event;
    return PopScope(
      canPop: e == null,
      onPopInvokedWithResult: (popped, result) {
        if (!popped && e != null) {
          _select(null);
          _reload();
        }
      },
      child: Scaffold(
        appBar: AppBar(
          backgroundColor: paper,
          leading: e == null
              ? null
              : BackButton(
                  onPressed: () {
                    _select(null);
                    _reload();
                  },
                ),
          title: const Text(
            '예약·응모',
            style: TextStyle(fontWeight: FontWeight.w700),
          ),
          actions: [
            IconButton(
              tooltip: '상태 새로고침',
              onPressed: busy ? null : _reload,
              icon: const Icon(Icons.refresh_rounded),
            ),
          ],
        ),
        body: SafeArea(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 620),
              child: ListView(
                key: ValueKey(selected),
                padding: const EdgeInsets.fromLTRB(20, 10, 20, 32),
                keyboardDismissBehavior:
                    ScrollViewKeyboardDismissBehavior.onDrag,
                children: [
                  if (e == null)
                    ..._list()
                  else ...[
                    Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: _detail(e),
                    ),
                    ..._feedback(),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  List<Widget> _feedback() => [
    if (busy)
      const Padding(
        padding: EdgeInsets.symmetric(vertical: 12),
        child: LinearProgressIndicator(semanticsLabel: '맥에 확인 중'),
      ),
    if (issue != null) ...[
      const SizedBox(height: 12),
      Semantics(liveRegion: true, child: _message(issue!)),
      if (stale && !busy)
        TextButton(onPressed: _reload, child: const Text('상태 다시 불러오기')),
    ],
  ];

  List<Widget> _list() {
    final rows = events.where(
      (e) =>
          filter == 'all' ||
          filter == e['kind'] ||
          (filter == 'mine' && e['application'] != null),
    );
    return [
      const Row(
        children: [
          Mark(size: 28),
          SizedBox(width: 8),
          Text('포비', style: TextStyle(fontWeight: FontWeight.w700)),
        ],
      ),
      const SizedBox(height: 8),
      _message(
        widget.desk.paired
            ? '어떤 행사에 참여할까요?\n하나 고르면 신청 방법과 발표 일정을 알려드릴게요.'
            : '공개 공고를 먼저 살펴보세요. 홈에서 맥을 연결하면 무료 예약을 더 찾고 내 신청도 확인할 수 있어요.',
      ),
      const SizedBox(height: 18),
      Wrap(
        spacing: 6,
        runSpacing: 4,
        children: [
          for (final option in _filterLabels.entries)
            if (option.key != 'mine' || widget.desk.paired)
              ChoiceChip(
                label: Text(option.value),
                selected: filter == option.key,
                onSelected: (_) => setState(() => filter = option.key),
              ),
        ],
      ),
      if (widget.desk.paired)
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: busy ? null : () => _reload(discover: true),
            icon: const Icon(Icons.search_rounded, size: 18),
            label: const Text('서울시 무료 예약 찾기'),
          ),
        ),
      ..._feedback(),
      const SizedBox(height: 4),
      if (!busy && !stale && rows.isEmpty)
        _message(filter == 'mine' ? '아직 포비에 맡긴 신청이 없어요.' : '지금 표시할 행사가 없어요.'),
      for (final item in rows)
        Padding(
          padding: const EdgeInsets.only(bottom: 10),
          child: Material(
            color: Colors.white,
            shape: RoundedRectangleBorder(
              side: const BorderSide(color: line),
              borderRadius: BorderRadius.circular(14),
            ),
            child: InkWell(
              borderRadius: BorderRadius.circular(14),
              onTap: busy || stale ? null : () => _select(item['id']),
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Row(
                  children: [
                    Container(
                      width: 40,
                      height: 40,
                      decoration: BoxDecoration(
                        color: blueTint,
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Icon(
                        item['kind'] == 'entry'
                            ? Icons.confirmation_number_outlined
                            : Icons.calendar_month_outlined,
                        color: brandBlue,
                        size: 21,
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            _applicationState(item).isNotEmpty
                                ? eventApplicationLabel(_applicationState(item))
                                : [
                                    _kind(item),
                                    if (item['organizer'] is String)
                                      item['organizer'],
                                  ].join(' · '),
                            style: const TextStyle(
                              color: brandBlue,
                              fontWeight: FontWeight.w700,
                              fontSize: 13,
                            ),
                          ),
                          const SizedBox(height: 3),
                          Text(
                            item['title'],
                            style: const TextStyle(
                              fontSize: 16,
                              fontWeight: FontWeight.w700,
                              color: ink,
                            ),
                          ),
                          if (_instant(item['closes_at']) case final end?)
                            Text(
                              '마감 ${_deadline(item, end)}',
                              style: const TextStyle(color: dim, fontSize: 13),
                            ),
                        ],
                      ),
                    ),
                    const Icon(
                      Icons.chevron_right_rounded,
                      color: dim,
                      size: 20,
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
    ];
  }

  List<Widget> _detail(Json e) {
    final state = _applicationState(e), app = e['application'];
    final reviewed = fingerprint, reviewedTime = due;
    final version = revision;
    final close = _instant(e['closes_at']);
    final expired = close != null && !close.isAfter(DateTime.now());
    return [
      _message('${e['title']}\n${_kind(e)} 방법을 알려줘.', mine: true),
      const SizedBox(height: 16),
      const Row(
        children: [
          Mark(size: 28),
          SizedBox(width: 8),
          Text('포비', style: TextStyle(fontWeight: FontWeight.w700)),
        ],
      ),
      const SizedBox(height: 8),
      _message(
        [
          if (e['detail'] is String && e['detail'].isNotEmpty) e['detail'],
          close == null
              ? '마감 시각은 공식 안내를 확인해 주세요.'
              : '접수 마감  ${_deadline(e, close)}',
          '결과 발표  ${(e['announcement'] as String?)?.trim().isNotEmpty == true ? e['announcement'] : '주최 측 공지 확인'}',
        ].join('\n\n'),
      ),
      if (_officialLink(e['source_url']))
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: busy ? null : () => _open(e['source_url']),
            icon: const Icon(Icons.open_in_new, size: 16),
            label: const Text('주최 측 공지 열기'),
          ),
        ),
      if (state.isNotEmpty) ...[
        const SizedBox(height: 8),
        _message(
          [
            eventApplicationLabel(state),
            if (_instant(app['due_at']) case final time?)
              '제출 예정 시각  ${_stamp(time)} KST',
            if ((app['detail'] as String?)?.isNotEmpty == true) app['detail'],
            if (state == 'unknown')
              '중복 신청을 막기 위해 제출을 멈췄어요. 주최 측에서 접수 내역을 확인해 주세요.',
          ].join('\n'),
        ),
        if (state == 'scheduled')
          TextButton(
            onPressed: busy || stale
                ? null
                : () => _changeApplication(e, cancel: true),
            child: const Text('제출 예약 취소'),
          ),
      ],
      if (state.isEmpty ||
          const {'needs_user', 'cancelled'}.contains(state)) ...[
        const SizedBox(height: 12),
        if (expired)
          _message('접수가 마감됐어요.')
        else if (!_canPrepare(e)) ...[
          _message(
            !widget.desk.paired && e['auto_supported'] == true
                ? '주최 측 페이지에서 직접 신청할 수 있어요. 포비에 제출을 맡기려면 홈에서 맥을 연결해 주세요.'
                : '이 행사는 주최 측 페이지에서 직접 신청해 주세요.',
          ),
          if (_officialLink(e['form_url']))
            TextButton.icon(
              onPressed: busy ? null : () => _open(e['form_url']),
              icon: const Icon(Icons.open_in_new, size: 16),
              label: const Text('공식 신청 화면 열기'),
            ),
        ] else if (fingerprint == null) ...[
          _message(
            '연결한 맥에서 신청서를 열어볼까요? 전용 Chrome에서 답변과 동의를 직접 입력한 뒤 여기서 제출 내용을 확인해 주세요.',
          ),
          const SizedBox(height: 10),
          FilledButton.icon(
            onPressed: busy || stale ? null : () => _prepare(e),
            icon: const Icon(Icons.description_outlined, size: 18),
            label: const Text('신청서 열기 · 답변 확인'),
          ),
        ] else ...[
          SheetBox(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '맥에서 확인한 신청서',
                  style: const TextStyle(
                    fontWeight: FontWeight.bold,
                    fontSize: 18,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  e['title'],
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
                SelectableText(
                  e['form_url']?.toString() ?? '',
                  style: const TextStyle(color: dim, fontSize: 13),
                ),
                const Divider(height: 22),
                SelectableText(summary!),
                const SizedBox(height: 8),
                const Text(
                  '맥 화면에서 입력한 답변과 동의 내용을 직접 확인해 주세요.',
                  style: TextStyle(color: dim),
                ),
              ],
            ),
          ),
          const SizedBox(height: 14),
          _message(
            due == null
                ? '지금 승인하면 이 신청서 한 건을 맥에서 제출해요.'
                : '${_stamp(due!)} KST에 이 신청서 한 건을 맥에서 제출해요.',
          ),
          Wrap(
            spacing: 8,
            children: [
              TextButton.icon(
                onPressed: busy ? null : () => _pickDue(e),
                icon: const Icon(Icons.schedule, size: 17),
                label: Text(due == null ? '시각 예약' : '시각 변경'),
              ),
              if (due != null)
                TextButton(
                  onPressed: () => setState(() {
                    due = null;
                    issue = null;
                  }),
                  child: const Text('지금 제출로 변경'),
                ),
              TextButton(
                onPressed: busy ? null : () => _prepare(e),
                child: const Text('답변 다시 확인'),
              ),
            ],
          ),
          FilledButton(
            onPressed: busy || stale
                ? null
                : () {
                    if (version == revision &&
                        fingerprint == reviewed &&
                        due == reviewedTime) {
                      _changeApplication(e, cancel: false);
                    }
                  },
            child: Text(due == null ? '이 신청 1건 지금 제출 승인' : '이 신청 1건 예약 제출 승인'),
          ),
        ],
      ],
    ];
  }

  Widget _message(String text, {bool mine = false}) => Align(
    alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
    child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 13),
      decoration: BoxDecoration(
        color: mine ? brandBlue : Colors.white,
        border: mine ? null : Border.all(color: line),
        borderRadius: BorderRadius.only(
          topLeft: Radius.circular(mine ? 16 : 4),
          topRight: Radius.circular(mine ? 4 : 16),
          bottomLeft: const Radius.circular(16),
          bottomRight: const Radius.circular(16),
        ),
      ),
      child: Text(
        text,
        style: TextStyle(
          color: mine ? Colors.white : ink,
          fontSize: 15,
          height: 1.5,
        ),
      ),
    ),
  );
}
