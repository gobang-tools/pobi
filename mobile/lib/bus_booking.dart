import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'bus_terminals.dart';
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
  r'고속버스|시외버스|코버스|kobus|티머니\s*go|티머니고|버스터미널|고속터미널|우등버스|프리미엄\s*버스|단골\s*노선',
  caseSensitive: false,
);
final _urbanOrTransitBusCue = RegExp(
  r'시내\s*버스|마을\s*버스|광역\s*버스|공항\s*버스|심야\s*버스|셔틀\s*버스|(?:^|\s|[^a-zA-Z0-9])n\d*\s*버스|'
  r'간선\s*버스|지선\s*버스|순환\s*버스|버스\s*노선|버스\s*정류장|기후\s*동행\s*카드',
  caseSensitive: false,
);
final _gangneungSeoulRoute = RegExp(r'강릉.*서울|서울.*강릉');

bool isBusBookingRequest(String text) {
  final compact = text.replaceAll(RegExp(r'\s+'), '');
  if (_urbanOrTransitBusCue.hasMatch(text) || _urbanOrTransitBusCue.hasMatch(compact)) {
    return false;
  }
  if (_busKeyword.hasMatch(text) || _busKeyword.hasMatch(compact)) return true;
  if (RegExp(r'(?<![a-zA-Z0-9])버스').hasMatch(compact) &&
      RegExp(r'예매|예약|예매해|터미널|시외|고속|승차권|매진|취소표|몇\s*시|시간표|열어').hasMatch(compact)) {
    return true;
  }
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

const _weekdayNames = ['월요일', '화요일', '수요일', '목요일', '금요일', '토요일', '일요일'];

const _stopSuffix = r'(?:도시|고속버스터미널|시외버스터미널|고속터미널|버스터미널|종합터미널|터미널|정류장|정류소|역)?';
final _busFromCue = RegExp('^$_stopSuffix(?:에서|발|출발|부터|→)');
final _busToCue = RegExp(
  '^$_stopSuffix(?:까지|행|도착|가는|에가는|으로가는|로가는|가려|올라가는|올라오는|내려가는|내려오는)',
);
final _busWeakToCue = RegExp('^$_stopSuffix(?:으로|로|갈|에갈)');
final _busAfterFrom = RegExp(r'(?:에서|→)$');

/// Places the sentence names, with the role the words around each one give it.
/// A place is a stop when it can only mean one, otherwise the word the owner
/// said plus the stops to choose from.
({String origin, List<String> originChoices, String destination, List<String> destinationChoices})
_readBusRoute(String text) {
  // Drop spaces and brackets so "강릉 개양" and "강릉(개양)" read alike, but remember
  // where a word began: "보여주세요" must not read as the city 여주.
  final letters = StringBuffer();
  final wordStart = <bool>[];
  var boundary = true;
  for (final rune in text.replaceAll('->', '→').runes) {
    final ch = String.fromCharCode(rune);
    if (RegExp(r'[\s()（）·.,~]').hasMatch(ch)) {
      boundary = true;
      continue;
    }
    letters.write(ch);
    wordStart.add(boundary);
    boundary = ch == '→';
  }
  final compact = letters.toString();

  (String, List<String>)? origin, destination;
  final loose = <(String, List<String>)>[];
  for (var i = 0; i < compact.length;) {
    final head = compact.substring(0, i);
    final afterFrom = _busAfterFrom.hasMatch(head);
    final word = (wordStart[i] || afterFrom)
        ? busPlaceWords.firstWhere((w) => compact.startsWith(w, i), orElse: () => '')
        : '';
    if (word.isEmpty) {
      i++;
      continue;
    }
    final tail = compact.substring(i + word.length);
    final isFrom = _busFromCue.hasMatch(tail);
    final strongTo = !isFrom && (_busToCue.hasMatch(tail) || afterFrom);
    final isTo = strongTo || (!isFrom && _busWeakToCue.hasMatch(tail));
    final stops = busStopsFor(word);
    final trusted = !busPlaceNeedsStrongCue(word) || isFrom || strongTo;
    if (stops.isNotEmpty && trusted) {
      final place = (word, stops);
      if (isFrom && origin == null) {
        origin = place;
      } else if (isTo && destination == null) {
        destination = place;
      } else if (!isFrom && !isTo) {
        loose.add(place);
      }
    }
    i += word.length;
  }
  // Two bare places ("서울 부산 버스") read as origin then destination.
  for (final place in loose) {
    if (origin == null && place.$1 != destination?.$1) {
      origin = place;
    } else if (destination == null && place.$1 != origin?.$1) {
      destination = place;
    }
  }
  if (origin != null && origin.$1 == destination?.$1) destination = null;

  String name((String, List<String>)? place) =>
      place == null ? '' : (place.$2.length == 1 ? place.$2.single : place.$1);
  List<String> open((String, List<String>)? place) =>
      place == null || place.$2.length == 1 ? const [] : place.$2;
  return (
    origin: name(origin),
    originChoices: open(origin),
    destination: name(destination),
    destinationChoices: open(destination),
  );
}

String? _busTimeWord(String text) {
  if (text.contains('심야')) return '23:00';
  if (text.contains('밤')) return '21:00';
  if (text.contains('저녁')) return '18:00';
  if (text.contains('오후')) return '14:00';
  if (text.contains('점심') || text.contains('낮')) return '12:00';
  if (text.contains('아침') || text.contains('오전')) return '09:00';
  if (text.contains('새벽')) return '05:00';
  return null;
}

({
  String origin,
  String destination,
  String weekday,
  String date,
  String time,
  int party,
  String site,
  List<String> originChoices,
  List<String> destinationChoices,
  bool routeRead,
  bool weekdayRead,
  bool timeRead,
}) parseBusRequest(String text, {DateTime? nowKst}) {
  final trimmed = text.trim();
  var weekday = '금요일';
  var time = '18:00';
  var party = 1;
  final site = RegExp(r'시외|티머니', caseSensitive: false).hasMatch(trimmed)
      ? 'tmoney_bus'
      : 'kobus';

  final route = _readBusRoute(trimmed);

  // A named weekday first, then 오늘 · 내일 · 모레, then a weekday letter standing alone ("금 18시").
  final ref = nowKst ?? _kstNow();
  String? fixedDate;
  final named = RegExp(r'(월|화|수|목|금|토|일)요일').firstMatch(trimmed);
  final relative = RegExp(r'오늘|내일|낼|모레').firstMatch(trimmed)?[0];
  final lone = RegExp(r'(?:^|\s)(월|화|수|목|금|토|일)(?=\s|$)').firstMatch(trimmed);
  if (named != null) {
    weekday = '${named[1]}요일';
  } else if (relative != null) {
    final day = DateTime(
      ref.year,
      ref.month,
      ref.day + (relative == '오늘' ? 0 : (relative == '모레' ? 2 : 1)),
    );
    weekday = _weekdayNames[day.weekday - 1];
    fixedDate = '${day.year}-${_two(day.month)}-${_two(day.day)}';
  } else if (lone != null) {
    weekday = '${lone[1]}요일';
  }
  final weekdayRead = named != null || relative != null || lone != null;

  final colonTime = RegExp(r'(\d{1,2}):(\d{2})').firstMatch(trimmed);
  final krTime = RegExp(r'(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분)?').firstMatch(trimmed);
  final wordTime = (colonTime == null && krTime == null) ? _busTimeWord(trimmed) : null;
  var validClockRead = false;
  if (colonTime != null) {
    var h = int.tryParse(colonTime[1]!) ?? 18;
    var m = int.tryParse(colonTime[2]!) ?? 0;
    if ((trimmed.contains('오후') || trimmed.contains('저녁') || trimmed.contains('밤')) && h < 12) {
      h += 12;
    } else if ((trimmed.contains('오전') || trimmed.contains('새벽')) && h == 12) {
      h = 0;
    }
    if (h >= 0 && h <= 23 && m >= 0 && m <= 59) {
      time = '${_two(h)}:${_two(m)}';
      validClockRead = true;
    }
  } else if (krTime != null) {
    var h = int.tryParse(krTime[1]!) ?? 18;
    final m = int.tryParse(krTime[2] ?? '0') ?? 0;
    if ((trimmed.contains('오후') || trimmed.contains('저녁') || trimmed.contains('밤')) && h < 12) {
      h += 12;
    } else if ((trimmed.contains('오전') || trimmed.contains('새벽')) && h == 12) {
      h = 0;
    }
    if (h >= 0 && h <= 23 && m >= 0 && m <= 59) {
      time = '${_two(h)}:${_two(m)}';
      validClockRead = true;
    }
  } else if (wordTime != null) {
    time = wordTime;
    validClockRead = true;
  }

  final partyMatch = RegExp(r'(\d+)\s*(?:명|매|석|자리)').firstMatch(trimmed);
  if (partyMatch != null) {
    final p = int.tryParse(partyMatch[1]!) ?? 1;
    if (p >= 1 && p <= 10) party = p;
  }

  return (
    origin: route.origin,
    destination: route.destination,
    weekday: weekday,
    date: fixedDate ?? computeNextBusDate(weekday: weekday, time: time, nowKst: nowKst),
    time: time,
    party: party,
    site: site,
    originChoices: route.originChoices,
    destinationChoices: route.destinationChoices,
    routeRead: route.origin.isNotEmpty || route.destination.isNotEmpty,
    weekdayRead: weekdayRead,
    timeRead: validClockRead,
  );
}

/// "출발지 → 도착지" with whatever is known filled in.
String busRouteLabel(String origin, String destination) =>
    '${origin.isEmpty ? '출발지' : origin} → ${destination.isEmpty ? '도착지' : destination}';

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
  // Stops still to choose from when the sentence named a city with several.
  late List<String> _originChoices = _parsed.originChoices;
  late List<String> _destinationChoices = _parsed.destinationChoices;
  late String _weekday = _parsed.weekday;
  late String _date = _parsed.date;
  late String _time = _parsed.time;
  late bool _weekdayPicked = _parsed.weekdayRead;
  late bool _timePicked = _parsed.timeRead;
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
        // The saved favorite fills the route only when the sentence named none, and
        // never overrides a weekday or time the owner did say.
        if (nextBus is Json) {
          final matchesSavedRoute =
              _origin == nextBus['origin'] && _destination == nextBus['destination'];
          final wantsSavedSchedule =
              !_parsed.routeRead ||
              widget.initialText.contains('단골') ||
              matchesSavedRoute;
          if (!_parsed.routeRead) {
            _origin = (nextBus['origin'] as String?) ?? _origin;
            _destination = (nextBus['destination'] as String?) ?? _destination;
            _originChoices = const [];
            _destinationChoices = const [];
            if (nextBus['party'] is int) _party = nextBus['party'] as int;
            _site = (nextBus['site'] as String?) ?? _site;
          }
          if (wantsSavedSchedule) {
            if (!_parsed.timeRead &&
                nextBus['time'] is String &&
                (nextBus['time'] as String).trim().isNotEmpty) {
              _time = (nextBus['time'] as String).trim();
              _timePicked = true;
            }
            if (!_parsed.weekdayRead &&
                nextBus['weekday'] is String &&
                (nextBus['weekday'] as String).trim().isNotEmpty) {
              _weekday = (nextBus['weekday'] as String).trim();
              _date = (nextBus['date'] as String?) ??
                  computeNextBusDate(weekday: _weekday, time: _time);
              _weekdayPicked = true;
            } else if (_weekdayPicked && _timePicked && !_parsed.timeRead) {
              _date = computeNextBusDate(weekday: _weekday, time: _time);
            }
          }
        }
        _watches = list;
      });
    } catch (_) {
      // Fall back gracefully when test mocks do not stub memory/watch routes.
    }
  }

  String get _routeLabel => busRouteLabel(_origin, _destination);

  bool get _routeMissing => _origin.isEmpty || _destination.isEmpty;

  bool get _schedulePicked => _weekdayPicked && _timePicked;

  // The stop list is KOBUS's own, so only the express-bus site waits for the pick.
  bool get _stopPickOpen =>
      _site == 'kobus' && (_originChoices.isNotEmpty || _destinationChoices.isNotEmpty);

  String get _conditionSummary =>
      '$_routeLabel · ${_weekdayPicked ? '$_date ($_weekday)' : '요일 미선택'} '
      '${_timePicked ? _time : '시각 미선택'} · $_party명';

  Future<void> _pickStop({required bool origin}) async {
    final picked = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => _BusStopSheet(title: origin ? '출발 정류장' : '도착 정류장'),
    );
    if (picked == null || !mounted) return;
    _setStop(picked, origin: origin);
  }

  void _setStop(String stop, {required bool origin}) {
    setState(() {
      if (origin) {
        _origin = stop;
        _originChoices = const [];
      } else {
        _destination = stop;
        _destinationChoices = const [];
      }
    });
  }

  String get _automationGoal =>
      '$_origin에서 $_destination로 가는 $_date ($_weekday) $_time 고속/시외버스 배차와 좌석 확인';

  void _swapRoute() {
    setState(() {
      final prev = _origin;
      _origin = _destination;
      _destination = prev;
      final prevChoices = _originChoices;
      _originChoices = _destinationChoices;
      _destinationChoices = prevChoices;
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
    } on Problem catch (e) {
      if (mounted) setState(() => _statusNote = e.message);
    } catch (_) {
      if (mounted) setState(() => _statusNote = '감시 항목을 삭제하지 못했어요. 잠시 후 다시 시도해 주세요.');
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
                              _routeLabel,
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
                        '${_weekdayPicked ? '$_date ($_weekday)' : '요일·날짜 미선택'} · '
                        '${_timePicked ? '$_time 출발' : '출발 시각 미선택'} · $_party명',
                        style: const TextStyle(color: dim, fontWeight: FontWeight.w600),
                      ),
                      if (_routeMissing) ...[
                        const SizedBox(height: 8),
                        Text(
                          _origin.isEmpty && _destination.isEmpty
                              ? '출발지와 도착지를 골라 주세요.'
                              : (_origin.isEmpty ? '출발지를 골라 주세요.' : '도착지를 골라 주세요.'),
                          style: const TextStyle(fontWeight: FontWeight.w700),
                        ),
                      ],
                      if (_site == 'kobus')
                        for (final (isOrigin, choices) in [(true, _originChoices), (false, _destinationChoices)])
                          if (choices.isNotEmpty) ...[
                            const SizedBox(height: 10),
                            Text(
                              isOrigin ? '출발 정류장을 골라 주세요' : '도착 정류장을 골라 주세요',
                              style: const TextStyle(fontWeight: FontWeight.w700),
                            ),
                            const SizedBox(height: 4),
                            Wrap(
                              spacing: 8,
                              runSpacing: 6,
                              children: [
                                for (final stop in choices)
                                  ChoiceChip(
                                    label: Text(stop),
                                    selected: false,
                                    onSelected: _busy ? null : (_) => _setStop(stop, origin: isOrigin),
                                  ),
                              ],
                            ),
                          ],
                      Wrap(
                        spacing: 6,
                        children: [
                          TextButton(
                            onPressed: _busy ? null : () => _pickStop(origin: true),
                            child: const Text('출발 고르기'),
                          ),
                          TextButton(
                            onPressed: _busy ? null : () => _pickStop(origin: false),
                            child: const Text('도착 고르기'),
                          ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          for (final fullDay in _weekdayNames)
                            ChoiceChip(
                              visualDensity: VisualDensity.compact,
                              label: Text(fullDay.substring(0, 1)),
                              selected: _weekdayPicked && _weekday == fullDay,
                              onSelected: _busy
                                  ? null
                                  : (_) => setState(() {
                                      _weekday = fullDay;
                                      _weekdayPicked = true;
                                      _date = computeNextBusDate(
                                        weekday: fullDay,
                                        time: _time,
                                      );
                                    }),
                            ),
                        ],
                      ),
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          for (final t in <String>{
                            if (_timePicked) _time,
                            '09:00',
                            '14:00',
                            '18:00',
                            '21:00',
                          })
                            ChoiceChip(
                              label: Text(t),
                              selected: _timePicked && _time == t,
                              onSelected: _busy ? null : (_) => setState(() {
                                _time = t;
                                _timePicked = true;
                                if (_weekdayPicked) {
                                  _date = computeNextBusDate(weekday: _weekday, time: t);
                                }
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
                              onPressed: (_busy || _routeMissing || !_schedulePicked)
                                  ? null
                                  : _saveFavorite,
                              icon: const Icon(Icons.bookmark_add_outlined, size: 18),
                              label: const Text('현재 조건을 내 단골로 저장'),
                            ),
                            TextButton.icon(
                              onPressed: _origin.isEmpty
                                  ? null
                                  : () => launchOrNotify(
                                      context,
                                      () => Desk.openNaverMap(query: '$_origin 고속버스터미널'),
                                      '네이버 지도를 열 수 없어요.',
                                    ),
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
                  onPressed: (!paired || _busy || _routeMissing || _stopPickOpen || !_schedulePicked)
                      ? null
                      : () => _openWebAgent(_site),
                  icon: const Icon(Icons.auto_awesome_outlined),
                  label: const Text('맥 전용 Chrome으로 KOBUS 자동 탐색'),
                ),
                if (paired && (_routeMissing || _stopPickOpen || !_schedulePicked)) ...[
                  const SizedBox(height: 6),
                  Text(
                    (_routeMissing || _stopPickOpen)
                        ? '정류장을 고르면 맥 전용 Chrome 탐색을 시작할 수 있어요.'
                        : '요일과 출발 시각을 고르면 맥 전용 Chrome 탐색을 시작할 수 있어요.',
                    style: const TextStyle(color: dim),
                  ),
                ],
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: (_busy || _routeMissing || !_schedulePicked)
                      ? null
                      : _openTmoneyGoApp,
                  icon: const Icon(Icons.directions_bus_filled_outlined),
                  label: const Text('조건 복사하고 티머니GO 앱 열기'),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton(
                      onPressed: (!paired || _busy || _routeMissing || !_schedulePicked)
                          ? null
                          : () => _openWebAgent('tmoney_bus'),
                      child: const Text('시외버스(티머니) 웹 에이전트'),
                    ),
                    TextButton(
                      onPressed: (_busy || _routeMissing || !_schedulePicked)
                          ? null
                          : () => _openOfficialWeb(kobusOfficialUrl),
                      child: const Text('KOBUS 공식 웹 열기'),
                    ),
                  ],
                ),
                const Heading('배차·취소표 백그라운드 감시'),
                FilledButton.tonalIcon(
                  onPressed: (!paired || _busy || _routeMissing || !_schedulePicked)
                      ? null
                      : _createWatch,
                  icon: const Icon(Icons.notifications_active_outlined),
                  label: Text(_schedulePicked ? '$_weekday $_time 감시 켜기' : '요일·시간을 고르면 감시 켜기'),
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
                            if (w['last_summary'] is String && (w['last_summary'] as String).isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text('${w['last_summary']}', style: const TextStyle(color: dim)),
                            ],
                            const SizedBox(height: 6),
                            Wrap(
                              spacing: 8,
                              children: [
                                if (w['id'] is String)
                                  TextButton(
                                    onPressed: _busy ? null : () => _checkWatchNow(w['id'] as String),
                                    child: const Text('지금 확인'),
                                  ),
                                if (w['id'] is String)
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

/// Searchable list of every stop the express-bus site lists.
class _BusStopSheet extends StatefulWidget {
  const _BusStopSheet({required this.title});
  final String title;

  @override
  State<_BusStopSheet> createState() => _BusStopSheetState();
}

class _BusStopSheetState extends State<_BusStopSheet> {
  String _query = '';

  @override
  Widget build(BuildContext context) {
    final key = busPlaceKey(_query);
    final stops = key.isEmpty
        ? kobusStops
        : kobusStops.where((s) => busPlaceKey(s).contains(key)).toList();
    return SafeArea(
      child: Padding(
        padding: EdgeInsets.fromLTRB(16, 0, 16, MediaQuery.viewInsetsOf(context).bottom + 12),
        child: SizedBox(
          height: MediaQuery.sizeOf(context).height * 0.7,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(widget.title, style: Theme.of(context).textTheme.titleMedium),
              const SizedBox(height: 8),
              TextField(
                key: const ValueKey('bus-stop-search'),
                autofocus: true,
                decoration: const InputDecoration(
                  hintText: '정류장 이름 (예: 동서울)',
                  prefixIcon: Icon(Icons.search),
                ),
                onChanged: (v) => setState(() => _query = v),
              ),
              const SizedBox(height: 4),
              Expanded(
                child: stops.isEmpty
                    ? const Center(child: Text('고속버스 정류장 목록에 없는 이름이에요.'))
                    : ListView.builder(
                        itemCount: stops.length,
                        itemBuilder: (context, i) => ListTile(
                          dense: true,
                          title: Text(stops[i]),
                          onTap: () => Navigator.of(context).pop(stops[i]),
                        ),
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
