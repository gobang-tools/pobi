import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'contest_feed.dart';
import 'design.dart';
import 'desk.dart';
import 'dacon_entry.dart';

Future<void> openAiContests(
  BuildContext context, {
  Desk? desk,
  Future<List<AiContest>> Function() load = loadContestFeed,
}) => Navigator.of(context).push<void>(
  MaterialPageRoute(
    builder: (_) => _ContestPage(load: load, desk: desk),
  ),
);

class AiContestsEntry extends StatelessWidget {
  const AiContestsEntry({super.key, this.desk, this.load = loadContestFeed});
  final Desk? desk;
  final Future<List<AiContest>> Function() load;

  @override
  Widget build(BuildContext context) => ListTile(
    leading: const Icon(Icons.emoji_events_outlined),
    title: const Text('AI 공모전'),
    subtitle: const Text('대회 마감 일정 · 관심 공고'),
    trailing: const Icon(Icons.chevron_right_rounded),
    onTap: () => openAiContests(context, load: load, desk: desk),
  );
}

class _ContestPage extends StatefulWidget {
  const _ContestPage({required this.load, this.desk});
  final Desk? desk;
  final Future<List<AiContest>> Function() load;

  @override
  State<_ContestPage> createState() => _ContestPageState();
}

enum _Filter {
  active('진행'),
  closed('종료'),
  saved('관심');

  const _Filter(this.label);
  final String label;
}

class _ContestPageState extends State<_ContestPage> {
  static const bridge = MethodChannel('pobi/private');
  var selected = _Filter.active;
  Map<String, AiContest>? live;
  Map<String, AiContest>? saved;
  bool fetching = false, reading = false, saving = false, feedFailed = false;
  Timer? nextChange;

  @override
  void initState() {
    super.initState();
    refresh();
  }

  @override
  void dispose() {
    nextChange?.cancel();
    super.dispose();
  }

  void refresh() {
    if (fetching || reading || saving) return;
    setState(() {
      fetching = true;
      reading = true;
    });
    unawaited(readSaved());
    unawaited(fetch());
  }

  Future<void> readSaved() async {
    Map<String, AiContest>? result;
    try {
      final raw = await bridge.invokeMethod<String>('readContestBookmarks');
      result = {for (final e in decodeContestBookmarks(raw)) e.url: e};
    } on Exception {
      // Retain the underlying store until it can be read successfully.
    }
    if (!mounted) return;
    setState(() {
      saved = result;
      reading = false;
    });
    scheduleClock();
  }

  Future<void> fetch() async {
    try {
      final entries = await widget.load();
      if (!mounted) return;
      setState(() {
        live = {for (final e in entries) e.url: e};
        feedFailed = false;
        fetching = false;
      });
    } on Exception {
      if (!mounted) return;
      setState(() {
        feedFailed = true;
        fetching = false;
      });
    }
    scheduleClock();
  }

  void scheduleClock() {
    nextChange?.cancel();
    final now = DateTime.now().toUtc();
    final kst = now.add(const Duration(hours: 9));
    var wake = DateTime.utc(
      kst.year,
      kst.month,
      kst.day + 1,
    ).subtract(const Duration(hours: 9));
    for (final e in [...?live?.values, ...?saved?.values]) {
      for (final due in [e.registrationUtc, e.submissionUtc, e.endUtc]) {
        if (due != null && due.isAfter(now) && due.isBefore(wake)) wake = due;
      }
    }
    nextChange = Timer(wake.difference(now), () {
      if (!mounted) return;
      setState(() {});
      scheduleClock();
    });
  }

  void message(String text) {
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
    }
  }

  Future<void> toggle(AiContest entry) async {
    if (saving || reading || saved == null) return;
    final next = {...saved!};
    if (next.containsKey(entry.url)) {
      next.remove(entry.url);
    } else {
      next[entry.url] = entry;
    }
    setState(() => saving = true);
    try {
      await bridge.invokeMethod<void>(
        'writeContestBookmarks',
        encodeContestBookmarks(next.values),
      );
      if (!mounted) return;
      setState(() => saved = next);
      scheduleClock();
    } on Exception {
      message('관심 목록을 저장하지 못했어요.');
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  Future<void> open(String url) async {
    if (!isContestSource(url)) return;
    try {
      await bridge.invokeMethod<void>('openContestSource', url);
    } on Exception {
      message('공식 페이지를 열 수 없어요.');
    }
  }

  List<AiContest> visible(DateTime now) {
    final latest = live ?? const <String, AiContest>{};
    final result = switch (selected) {
      _Filter.saved => [
        for (final e in saved?.values ?? const <AiContest>[])
          latest[e.url] ?? e,
      ],
      _Filter.closed => latest.values.where((e) => e.isClosed(now)).toList(),
      _Filter.active => latest.values.where((e) => !e.isClosed(now)).toList(),
    };
    if (selected != _Filter.closed) {
      result.sort((a, b) {
        if (a.isClosed(now) != b.isClosed(now)) return a.isClosed(now) ? 1 : -1;
        final aDue = a.nextDeadline(now);
        final bDue = b.nextDeadline(now);
        if (aDue == null) return bDue == null ? a.title.compareTo(b.title) : 1;
        return bDue == null ? -1 : aDue.compareTo(bDue);
      });
    }
    return result;
  }

  @override
  Widget build(BuildContext context) {
    final now = DateTime.now().toUtc();
    final rows = visible(now);
    final loading = selected == _Filter.saved
        ? reading
        : fetching && live == null;
    final refreshEnabled = !fetching && !reading && !saving;

    return Scaffold(
      appBar: AppBar(
        title: const Text('AI 공모전'),
        actions: [
          IconButton(
            tooltip: '목록 새로고침',
            onPressed: refreshEnabled ? refresh : null,
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(16, 2, 16, 24),
          children: [
            const AssistantPrompt(
              '어떤 대회를 찾으세요? 관심 있는 공고를 저장해 두면 마감을 다시 볼 수 있어요.',
            ),
            Wrap(
              alignment: WrapAlignment.spaceBetween,
              children: [
                TextButton.icon(
                  onPressed: () => open(contestDirectory),
                  icon: const Icon(Icons.open_in_new, size: 16),
                  label: const Text('DrivenData 상금 대회'),
                ),
                TextButton.icon(
                  onPressed: () => open(daconDirectory),
                  icon: const Icon(Icons.open_in_new, size: 16),
                  label: const Text('데이콘 국내 대회'),
                ),
                if (widget.desk case final desk?)
                  TextButton.icon(
                    onPressed: () => Navigator.of(context).push<void>(
                      MaterialPageRoute(
                        builder: (_) => DaconEntryPage(desk: desk),
                      ),
                    ),
                    icon: const Icon(Icons.outbox_outlined, size: 16),
                    label: const Text('데이콘에 파일 제출'),
                  ),
              ],
            ),
            const SizedBox(height: 4),
            SegmentedButton<_Filter>(
              segments: [
                for (final f in _Filter.values)
                  ButtonSegment(value: f, label: Text(f.label)),
              ],
              selected: {selected},
              showSelectedIcon: false,
              onSelectionChanged: (v) => setState(() => selected = v.single),
            ),
            const SizedBox(height: 12),
            if (feedFailed)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Text(
                  live == null
                      ? '공식 목록을 불러올 수 없어요.'
                      : '최신 조회에 실패해 이전 목록을 표시해요.',
                  style: const TextStyle(color: dim),
                ),
              ),
            if (!reading && saved == null)
              const Padding(
                padding: EdgeInsets.only(bottom: 12),
                child: Text('관심 목록을 읽을 수 없어요. 새로고침해 주세요.'),
              ),
            if (loading)
              const Center(
                child: CircularProgressIndicator(semanticsLabel: '대회 조회 중'),
              )
            else if (rows.isEmpty &&
                (selected == _Filter.saved ? saved != null : live != null))
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 30),
                child: Center(
                  child: Text(switch (selected) {
                    _Filter.saved => '관심에 저장한 대회가 없어요.',
                    _Filter.active => '현재 목록에 진행 중인 대회가 없어요.',
                    _Filter.closed => '현재 목록에 종료된 대회가 없어요.',
                  }),
                ),
              )
            else
              for (final entry in rows)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _ContestCard(
                    entry: entry,
                    now: now,
                    bookmarked: saved?.containsKey(entry.url) ?? false,
                    savedOnly:
                        selected == _Filter.saved &&
                        (live?[entry.url] == null || feedFailed),
                    onSave: saved == null || reading || saving
                        ? null
                        : () => toggle(entry),
                    onOpen: () => open(entry.url),
                  ),
                ),
          ],
        ),
      ),
    );
  }
}

class _ContestCard extends StatelessWidget {
  const _ContestCard({
    required this.entry,
    required this.now,
    required this.bookmarked,
    required this.savedOnly,
    required this.onSave,
    required this.onOpen,
  });
  final AiContest entry;
  final DateTime now;
  final bool bookmarked, savedOnly;
  final VoidCallback? onSave;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      color: Colors.white,
      border: Border.all(color: line),
      borderRadius: BorderRadius.circular(12),
    ),
    child: Padding(
      padding: const EdgeInsets.fromLTRB(16, 4, 12, 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  savedOnly ? '저장 당시 일정 · 원문 확인' : entry.status(now),
                  style: TextStyle(
                    color: entry.isClosed(now) || savedOnly ? dim : brandBlue,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              IconButton(
                tooltip: bookmarked ? '관심에서 삭제' : '관심에 저장',
                onPressed: onSave,
                icon: Icon(
                  bookmarked ? Icons.bookmark : Icons.bookmark_border_rounded,
                  color: bookmarked ? brandBlue : dim,
                ),
              ),
            ],
          ),
          Text(
            entry.title,
            style: Theme.of(context).textTheme.titleMedium?.copyWith(
              fontWeight: FontWeight.w700,
              color: ink,
            ),
          ),
          if (entry.summary.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 5),
              child: Text(
                entry.summary,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: dim),
              ),
            ),
          const SizedBox(height: 12),
          for (final detail in entry.deadlineLines) Text(detail),
          TextButton.icon(
            onPressed: onOpen,
            label: const Text('공식 공고'),
            icon: const Icon(Icons.open_in_new, size: 16),
          ),
        ],
      ),
    ),
  );
}
