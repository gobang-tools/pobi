import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'design.dart';
import 'desk.dart';
import 'web_session_page.dart';

const kobusOfficialUrl = 'https://www.kobus.co.kr/main.do';
const tmoneyBusOfficialUrl = 'https://txbus.t-money.co.kr/';

const _weekdayMap = <String, int>{
  '월요일': DateTime.monday,
  '월': DateTime.monday,
  '화요일': DateTime.tuesday,
  '화': DateTime.tuesday,
  '수요일': DateTime.wednesday,
  '수': DateTime.wednesday,
  '목요일': DateTime.thursday,
  '목': DateTime.thursday,
  '금요일': DateTime.friday,
  '금': DateTime.friday,
  '토요일': DateTime.saturday,
  '토': DateTime.saturday,
  '일요일': DateTime.sunday,
  '일': DateTime.sunday,
};

final _busKeyword = RegExp(
  r'버스|고속버스|시외버스|코버스|kobus|티머니\s*go|티머니고|터미널|단골\s*노선',
  caseSensitive: false,
);
final _gangneungSeoulRoute = RegExp(r'강릉.*서울|서울.*강릉');

bool isBusBookingRequest(String text) {
  final compact = text.replaceAll(RegExp(r'\s+'), '');
  if (_busKeyword.hasMatch(text) || _busKeyword.hasMatch(compact)) return true;
  if (_gangneungSeoulRoute.hasMatch(compact) &&
      !RegExp(r'기차|열차|ktx|srt|코레일', caseSensitive: false).hasMatch(compact)) {
    return true;
  }
  return false;
}

String _two(int v) => v.toString().padLeft(2, '0');

DateTime _kstNow() => DateTime.now().toUtc().add(const Duration(hours: 9));

String computeNextBusDate({
  String weekday = '금요일',
  String time = '18:00',
  DateTime? nowKst,
}) {
  final ref = nowKst ?? _kstNow();
  final targetWd = _weekdayMap[weekday.trim()] ?? DateTime.friday;
  var delta = (targetWd - ref.weekday) % 7;
  var hh = 18;
  var mm = 0;
  final m = RegExp(r'^(\d{1,2}):(\d{2})$').firstMatch(time.trim());
  if (m != null) {
    hh = int.tryParse(m[1]!) ?? 18;
    mm = int.tryParse(m[2]!) ?? 0;
  }
  if (delta == 0 && (ref.hour > hh || (ref.hour == hh && ref.minute >= mm))) {
    delta = 7;
  }
  final target = DateTime(ref.year, ref.month, ref.day + delta);
  return '${target.year}-${_two(target.month)}-${_two(target.day)}';
}

({
  String origin,
  String destination,
  String weekday,
  String date,
  String time,
  int party,
  String site,
}) parseBusRequest(String text, {DateTime? nowKst}) {
  final trimmed = text.trim();
  var origin = '강릉';
  var destination = '서울';
  var weekday = '금요일';
  var time = '18:00';
  var party = 1;
  var site = RegExp(r'시외|티머니', caseSensitive: false).hasMatch(trimmed)
      ? 'tmoney_bus'
      : 'kobus';

  final seoulToGangneung = RegExp(r'서울\s*(?:에서|발|→|->)\s*강릉|서울\s+강릉').firstMatch(trimmed);
  final gangneungToSeoul = RegExp(r'강릉\s*(?:에서|발|→|->)\s*서울|강릉\s+서울').firstMatch(trimmed);
  if (seoulToGangneung != null) {
    origin = '서울';
    destination = '강릉';
  } else if (gangneungToSeoul != null) {
    origin = '강릉';
    destination = '서울';
  }

  final wdMatch = RegExp(r'(월|화|수|목|금|토|일)요일?').firstMatch(trimmed);
  if (wdMatch != null) {
    weekday = '${wdMatch[1]}요일';
  }

  final colonTime = RegExp(r'(\d{1,2}):(\d{2})').firstMatch(trimmed);
  final krTime = RegExp(r'(\d{1,2})\s*시(?:\s*(\d{1,2})\s*분)?').firstMatch(trimmed);
  if (colonTime != null) {
    final h = int.tryParse(colonTime[1]!) ?? 18;
    final m = int.tryParse(colonTime[2]!) ?? 0;
    time = '${_two(h)}:${_two(m)}';
  } else if (krTime != null) {
    var h = int.tryParse(krTime[1]!) ?? 18;
    final m = int.tryParse(krTime[2] ?? '0') ?? 0;
    if ((trimmed.contains('오후') || trimmed.contains('저녁')) && h < 12) {
      h += 12;
    }
    time = '${_two(h)}:${_two(m)}';
  }

  final partyMatch = RegExp(r'(\d+)\s*(?:명|매|석|자리)').firstMatch(trimmed);
  if (partyMatch != null) {
    final p = int.tryParse(partyMatch[1]!) ?? 1;
    if (p >= 1 && p <= 10) party = p;
  }

  return (
    origin: origin,
    destination: destination,
    weekday: weekday,
    date: computeNextBusDate(weekday: weekday, time: time, nowKst: nowKst),
    time: time,
    party: party,
    site: site,
  );
}

Future<void> openBusBooking(
  BuildContext context, {
  Desk? desk,
  String initialText = '',
  String provider = 'gemini',
  ValueChanged<String>? onResult,
}) => Navigator.push<void>(
  context,
  MaterialPageRoute(
    builder: (_) => BusBookingPage(
      desk: desk,
      initialText: initialText,
      provider: provider,
      onResult: onResult,
    ),
  ),
);

class BusBookingPage extends StatefulWidget {
  const BusBookingPage({
    super.key,
    this.desk,
    this.initialText = '',
    this.provider = 'gemini',
    this.onResult,
  });

  final Desk? desk;
  final String initialText;
  final String provider;
  final ValueChanged<String>? onResult;

  @override
  State<BusBookingPage> createState() => _BusBookingPageState();
}

class _BusBookingPageState extends State<BusBookingPage> {
  static const _channel = MethodChannel('pobi/private');

  late final _parsed = parseBusRequest(widget.initialText);
  late String _origin = _parsed.origin;
  late String _destination = _parsed.destination;
  late String _weekday = _parsed.weekday;
  late String _date = _parsed.date;
  late String _time = _parsed.time;
  late int _party = _parsed.party;
  late String _site = _parsed.site;

  bool _busy = false;
  String? _statusNote;
  List<Json> _watches = const [];

  @override
  void initState() {
    super.initState();
    if (widget.desk?.paired == true) {
      _loadRemoteState();
    }
  }

  Future<void> _loadRemoteState() async {
    final desk = widget.desk;
    if (desk == null || !desk.paired) return;
    try {
      final prefsRes = await desk.memoryPrefs();
      final nextBus = prefsRes['next_bus'];
      final watchesRes = await desk.watchesList();
      final list = (watchesRes['watches'] as List?)?.whereType<Json>().toList() ?? const <Json>[];
      if (!mounted) return;
      setState(() {
        if (widget.initialText.trim().isEmpty && nextBus is Json) {
          _origin = (nextBus['origin'] as String?) ?? _origin;
          _destination = (nextBus['destination'] as String?) ?? _destination;
          _weekday = (nextBus['weekday'] as String?) ?? _weekday;
          _date = (nextBus['date'] as String?) ?? _date;
          _time = (nextBus['time'] as String?) ?? _time;
          if (nextBus['party'] is int) _party = nextBus['party'] as int;
          _site = (nextBus['site'] as String?) ?? _site;
        }
        _watches = list;
      });
    } catch (_) {
      // Fall back gracefully when test mocks do not stub memory/watch routes.
    }
  }

  String get _conditionSummary =>
      '$_origin → $_destination · $_date ($_weekday) $_time · $_party명';

  String get _automationGoal =>
      '$_origin에서 $_destination로 가는 $_date ($_weekday) $_time 고속/시외버스 배차와 좌석 확인';

  void _swapRoute() {
    setState(() {
      final prev = _origin;
      _origin = _destination;
      _destination = prev;
    });
  }

  Future<void> _saveFavorite() async {
    final desk = widget.desk;
    if (desk == null || !desk.paired || _busy) return;
    setState(() {
      _busy = true;
      _statusNote = null;
    });
    try {
      final res = await desk.saveMemoryPrefs({
        'favorite_bus': {
          'origin': _origin,
          'destination': _destination,
          'weekday': _weekday,
          'time': _time,
          'party': _party,
          'site': _site,
        },
      });
      final nextBus = res['next_bus'];
      if (!mounted) return;
      setState(() {
        if (nextBus is Json && nextBus['date'] is String) {
          _date = nextBus['date'] as String;
        }
        _statusNote = '단골 노선($_conditionSummary)을 내 맥 기억에 저장했어요.';
      });
    } on Problem catch (e) {
      if (mounted) setState(() => _statusNote = e.message);
    } catch (_) {
      if (mounted) setState(() => _statusNote = '단골 설정을 저장하지 못했어요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createWatch() async {
    final desk = widget.desk;
    if (desk == null || !desk.paired || _busy) return;
    setState(() {
      _busy = true;
      _statusNote = null;
    });
    try {
      final created = await desk.watchAction('create', {
        'site': _site,
        'origin': _origin,
        'destination': _destination,
        'weekday': _weekday,
        'date': _date,
        'time': _time,
        'goal': _automationGoal,
        'interval_min': 15,
      });
      if (!mounted) return;
      setState(() {
        _watches = [..._watches, created];
        _statusNote = '백그라운드 감시 시작: ${created['title'] ?? _conditionSummary} (승인 전 자동 예매·결제 안 함)';
      });
      widget.onResult?.call('감시 등록 · $_conditionSummary');
    } on Problem catch (e) {
      if (mounted) setState(() => _statusNote = e.message);
    } catch (_) {
      if (mounted) setState(() => _statusNote = '감시를 등록하지 못했어요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _checkWatchNow(String id) async {
    final desk = widget.desk;
    if (desk == null || !desk.paired || _busy) return;
    setState(() {
      _busy = true;
      _statusNote = null;
    });
    try {
      final updated = await desk.watchAction('check_now', {'id': id});
      if (!mounted) return;
      setState(() {
        _watches = _watches.map((w) => w['id'] == id ? updated : w).toList();
        _statusNote = '${updated['last_summary'] ?? '확인 완료'}';
      });
    } on Problem catch (e) {
      if (mounted) setState(() => _statusNote = e.message);
    } catch (_) {
      if (mounted) setState(() => _statusNote = '감시 상태를 확인하지 못했어요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _deleteWatch(String id) async {
    final desk = widget.desk;
    if (desk == null || !desk.paired || _busy) return;
    setState(() => _busy = true);
    try {
      await desk.watchAction('delete', {'id': id});
      if (!mounted) return;
      setState(() => _watches = _watches.where((w) => w['id'] != id).toList());
    } catch (_) {
      // Ignore transient errors cleanly
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openWebAgent(String siteId) async {
    final desk = widget.desk;
    if (desk == null || !desk.paired) return;
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) => WebSessionPage(
          desk: desk,
          initialSite: siteId,
          initialQuery: '$_origin $_destination',
          initialGoal: _automationGoal,
          provider: widget.provider,
          onResult: widget.onResult,
        ),
      ),
    );
  }

  Future<void> _openTmoneyGoApp() async {
    await Clipboard.setData(ClipboardData(text: _conditionSummary));
    try {
      await _channel.invokeMethod<void>('openTmoneyGoApp');
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('조건($_conditionSummary)을 복사하고 티머니GO를 열었어요.')),
        );
      }
    } on PlatformException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(e.message ?? '조건을 복사했어요. 티머니GO 앱에서 붙여넣어 예매해 주세요.')),
        );
      }
    } on MissingPluginException {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('조건($_conditionSummary)을 클립보드에 복사했어요.')),
        );
      }
    }
  }

  Future<void> _openOfficialWeb(String url) async {
    await Clipboard.setData(ClipboardData(text: _conditionSummary));
    try {
      await _channel.invokeMethod<void>('openSource', url);
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('조건($_conditionSummary)을 복사했어요. 공식 예매 사이트에서 확인해 주세요.')),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final paired = widget.desk?.paired == true;
    return Scaffold(
      appBar: AppBar(title: const Text('단골 버스 · 배차 예매')),
      body: SafeArea(
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
              children: [
                if (_busy) const LinearProgressIndicator(semanticsLabel: '처리 중'),
                const AssistantPrompt(
                  '단골 노선과 출발 요일·시간을 기억해 두고, 맥 전용 Chrome 탐색·티머니GO 조건 복사·백그라운드 배차 감시까지 한 번에 연결해요.',
                ),
                const SizedBox(height: 8),
                SheetBox(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              '$_origin → $_destination',
                              style: Theme.of(context).textTheme.titleLarge?.copyWith(
                                fontWeight: FontWeight.w800,
                              ),
                            ),
                          ),
                          OutlinedButton.icon(
                            onPressed: _busy ? null : _swapRoute,
                            icon: const Icon(Icons.swap_horiz_rounded, size: 18),
                            label: const Text('방향 바꾸기'),
                          ),
                        ],
                      ),
                      const SizedBox(height: 8),
                      Text(
                        '$_date ($_weekday) · $_time 출발 · $_party명',
                        style: const TextStyle(color: dim, fontWeight: FontWeight.w600),
                      ),
                      const SizedBox(height: 12),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          for (final t in const ['17:30', '18:00', '18:30', '19:00'])
                            ChoiceChip(
                              label: Text(t),
                              selected: _time == t,
                              onSelected: _busy ? null : (_) => setState(() {
                                _time = t;
                                _date = computeNextBusDate(weekday: _weekday, time: t);
                              }),
                            ),
                          ChoiceChip(
                            label: const Text('고속버스 (KOBUS)'),
                            selected: _site == 'kobus',
                            onSelected: _busy ? null : (_) => setState(() => _site = 'kobus'),
                          ),
                          ChoiceChip(
                            label: const Text('시외버스 (티머니)'),
                            selected: _site == 'tmoney_bus',
                            onSelected: _busy ? null : (_) => setState(() => _site = 'tmoney_bus'),
                          ),
                        ],
                      ),
                      if (paired) ...[
                        const SizedBox(height: 10),
                        Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          children: [
                            TextButton.icon(
                              onPressed: _busy ? null : _saveFavorite,
                              icon: const Icon(Icons.bookmark_add_outlined, size: 18),
                              label: const Text('현재 조건을 내 단골로 저장'),
                            ),
                            TextButton.icon(
                              onPressed: () => Desk.openNaverMap(query: '$_origin 고속버스터미널'),
                              icon: const Icon(Icons.map_outlined, size: 18),
                              label: const Text('네이버 지도 길찾기'),
                            ),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
                if (_statusNote != null) ...[
                  const SizedBox(height: 10),
                  Note(_statusNote!),
                ],
                const Heading('실행 방법'),
                FilledButton.icon(
                  onPressed: (!paired || _busy) ? null : () => _openWebAgent(_site),
                  icon: const Icon(Icons.auto_awesome_outlined),
                  label: const Text('맥 전용 Chrome으로 KOBUS 자동 탐색'),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: _busy ? null : _openTmoneyGoApp,
                  icon: const Icon(Icons.directions_bus_filled_outlined),
                  label: const Text('조건 복사하고 티머니GO 앱 열기'),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton(
                      onPressed: (!paired || _busy) ? null : () => _openWebAgent('tmoney_bus'),
                      child: const Text('시외버스(티머니) 웹 에이전트'),
                    ),
                    TextButton(
                      onPressed: _busy ? null : () => _openOfficialWeb(kobusOfficialUrl),
                      child: const Text('KOBUS 공식 웹 열기'),
                    ),
                  ],
                ),
                const Heading('배차·취소표 백그라운드 감시'),
                FilledButton.tonalIcon(
                  onPressed: (!paired || _busy) ? null : _createWatch,
                  icon: const Icon(Icons.notifications_active_outlined),
                  label: Text('$_weekday $_time 감시 켜기'),
                ),
                if (_watches.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  for (final w in _watches)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: SheetBox(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              '${w['title'] ?? '버스 감시'} · ${w['state'] ?? 'watching'}',
                              style: const TextStyle(fontWeight: FontWeight.w700),
                            ),
                            if ((w['last_summary'] as String?)?.isNotEmpty == true) ...[
                              const SizedBox(height: 4),
                              Text('${w['last_summary']}', style: const TextStyle(color: dim)),
                            ],
                            const SizedBox(height: 6),
                            Wrap(
                              spacing: 8,
                              children: [
                                TextButton(
                                  onPressed: _busy ? null : () => _checkWatchNow(w['id'] as String),
                                  child: const Text('지금 확인'),
                                ),
                                TextButton(
                                  onPressed: _busy ? null : () => _deleteWatch(w['id'] as String),
                                  child: const Text('삭제'),
                                ),
                              ],
                            ),
                          ],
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
