import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'desk.dart';
import 'design.dart';

const _official = 'https://www.korail.com/ticket/search/general';
// TAGO can retain other service or legacy grade names. Keep their timetable
// entries visible but never infer a matching reservation button from the label.
const _bookingGrades = {
  'KTX',
  'KTX-산천',
  'KTX-이음',
  'KTX-청룡',
  'ITX-새마을',
  'ITX-마음',
  'ITX-청춘',
  '새마을호',
  '무궁화호',
  '누리로',
};
typedef RailTimetableLookup =
    Future<Json> Function(
      String day,
      int start,
      int end,
      String origin,
      String destination,
    );
typedef RailReservationPress = Future<void> Function(Json selection);

String _digits(int value) => value.toString().padLeft(2, '0');
String _date(DateTime d) => '${d.year}-${_digits(d.month)}-${_digits(d.day)}';
DateTime _today() {
  final kst = DateTime.now().toUtc().add(const Duration(hours: 9));
  return DateTime(kst.year, kst.month, kst.day);
}

String _clock(int minutes) =>
    '${_digits(minutes ~/ 60)}:${_digits(minutes % 60)}';

Future<void> _openOfficial(BuildContext context) async {
  try {
    await const MethodChannel(
      'pobi/private',
    ).invokeMethod<void>('openSource', _official);
  } on PlatformException {
    if (context.mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('코레일 예매 화면을 열 수 없어요.')));
    }
  } on MissingPluginException {
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('이 환경에서는 외부 브라우저를 열 수 없어요.')),
      );
    }
  }
}

Future<bool> _openKorailPlus(BuildContext context) async {
  try {
    await const MethodChannel(
      'pobi/private',
    ).invokeMethod<void>('openKorailPlusApp');
    return true;
  } on PlatformException {
    if (context.mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('코레일+ 앱을 열 수 없어요.')));
    }
  } on MissingPluginException {
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('이 환경에서는 코레일+ 앱을 열 수 없어요.')),
      );
    }
  }
  return false;
}

Future<bool> launchKorailPlusApp(BuildContext context) => _openKorailPlus(context);

Future<void> openRailBooking(
  BuildContext context, {
  Desk? desk,
  RailTimetableLookup? lookup,
  RailReservationPress? press,
  String? initialOrigin,
  String? initialDestination,
  String? initialDay,
  int? initialStart,
  int? initialEnd,
}) => Navigator.push<void>(
  context,
  MaterialPageRoute(
    builder: (_) => _Search(
      lookup: lookup,
      press: press,
      initialOrigin: initialOrigin,
      initialDestination: initialDestination,
      initialDay: initialDay,
      initialStart: initialStart,
      initialEnd: initialEnd,
    ),
  ),
);

class RailBookingEntry extends StatelessWidget {
  const RailBookingEntry({
    super.key,
    this.desk,
    this.initialOrigin,
    this.initialDestination,
    this.initialDay,
    this.initialStart,
    this.initialEnd,
  }) : lookup = null,
       press = null;

  // The public site has no verified reservation-button integration. The fixture
  // constructor is used by tests to exercise the same confirmation and dispatch.
  @visibleForTesting
  const RailBookingEntry.fixture({
    super.key,
    required this.lookup,
    this.press,
    this.initialOrigin,
    this.initialDestination,
    this.initialDay,
    this.initialStart,
    this.initialEnd,
  }) : desk = null;

  final Desk? desk;
  final RailTimetableLookup? lookup;
  final RailReservationPress? press;
  final String? initialOrigin;
  final String? initialDestination;
  final String? initialDay;
  final int? initialStart;
  final int? initialEnd;

  @override
  Widget build(BuildContext context) => ListTile(
    leading: const Icon(Icons.train_outlined),
    title: const Text('기차표 예매'),
    subtitle: const Text('역·날짜·시간 선택 → 코레일+ 바로 열기'),
    trailing: const Icon(Icons.chevron_right_rounded),
    onTap: () => openRailBooking(
      context,
      desk: desk,
      lookup: lookup,
      press: press,
      initialOrigin: initialOrigin,
      initialDestination: initialDestination,
      initialDay: initialDay,
      initialStart: initialStart,
      initialEnd: initialEnd,
    ),
  );
}

class _Search extends StatefulWidget {
  const _Search({
    this.lookup,
    this.press,
    this.initialOrigin,
    this.initialDestination,
    this.initialDay,
    this.initialStart,
    this.initialEnd,
  });
  final RailTimetableLookup? lookup;
  final RailReservationPress? press;
  final String? initialOrigin;
  final String? initialDestination;
  final String? initialDay;
  final int? initialStart;
  final int? initialEnd;
  @override
  State<_Search> createState() => _SearchState();
}

class _SearchState extends State<_Search> {
  late DateTime day = _today().add(const Duration(days: 1));
  late int start = 360, end = 720, adults = 1;
  late String origin = '서울', destination = '부산';

  @override
  void initState() {
    super.initState();
    if (widget.initialOrigin != null && stations.contains(widget.initialOrigin)) {
      origin = widget.initialOrigin!;
    }
    if (widget.initialDestination != null &&
        stations.contains(widget.initialDestination) &&
        widget.initialDestination != origin) {
      destination = widget.initialDestination!;
    }
    if (origin == destination) {
      destination = origin == '서울' ? '부산' : '서울';
    }
    final parsedDay =
        widget.initialDay != null ? DateTime.tryParse(widget.initialDay!) : null;
    final today = _today();
    if (parsedDay != null) {
      final candidate = DateTime(parsedDay.year, parsedDay.month, parsedDay.day);
      if (!candidate.isBefore(today)) day = candidate;
    }
    if (widget.initialStart != null &&
        widget.initialEnd != null &&
        0 <= widget.initialStart! &&
        widget.initialStart! <= widget.initialEnd! &&
        widget.initialEnd! <= 1439) {
      start = widget.initialStart!;
      end = widget.initialEnd!;
    }
  }
  static const stations = [
    '서울',
    '용산',
    '수원',
    '광명',
    '천안아산',
    '오송',
    '대전',
    '김천구미',
    '동대구',
    '경주',
    '울산',
    '부산',
    '강릉',
    '전주',
    '광주송정',
    '목포',
    '여수EXPO',
  ];
  List<Json>? trains;
  String? error;
  bool loading = false;
  final consumed = <String>{};

  String get _draftSummary =>
      '${_date(day)} · $origin → $destination\n출발 희망 ${_clock(start)}~${_clock(end)} · 성인 $adults명 · 일반실';

  Future<void> _openKorailPlusWithSummary() async {
    if (start > end) {
      setState(() => error = '종료 시각은 시작 시각 이후로 골라 주세요.');
      return;
    }
    setState(() => error = null);
    await Clipboard.setData(ClipboardData(text: _draftSummary));
    if (!mounted) return;
    final opened = await _openKorailPlus(context);
    if (opened && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('예매 조건을 복사하고 코레일+를 열었어요.')),
      );
    }
  }

  void change(VoidCallback update) => setState(() {
    update();
    trains = null;
    error = null;
  });

  Future<void> pickDay() async {
    final today = _today();
    final result = await showDatePicker(
      context: context,
      initialDate: day.isBefore(today) ? today : day,
      firstDate: today,
      lastDate: DateTime(today.year + 2, 12, 31),
    );
    if (mounted && result != null) change(() => day = result);
  }

  Future<void> pickTime(bool from) async {
    final value = from ? start : end;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay(hour: value ~/ 60, minute: value % 60),
    );
    if (mounted && time != null) {
      change(() {
        final minutes = time.hour * 60 + time.minute;
        if (from) {
          start = minutes;
        } else {
          end = minutes;
        }
      });
    }
  }

  Future<void> search() async {
    if (loading) return;
    setState(() {
      trains = null;
      error = null;
      loading = true;
    });
    try {
      if (start > end) throw const Problem('종료 시각은 시작 시각 이후로 골라 주세요.');
      final lookup = widget.lookup;
      if (lookup == null) throw const Problem('시간표를 보려면 홈에서 맥을 먼저 연결해 주세요.');
      final date = _date(day);
      final data = await lookup(date, start, end, origin, destination);
      final rows = readRailTrains(data, date, start, end, origin, destination);
      if (mounted) setState(() => trains = rows);
    } on Problem catch (failure) {
      if (mounted) setState(() => error = failure.message);
    } catch (_) {
      if (mounted) {
        setState(
          () => error = '선택한 일정의 시간표를 확인할 수 없어요. 맥 연결과 TAGO 응답을 확인해 주세요.',
        );
      }
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  void select(Json row) {
    final selection = <String, dynamic>{
      ...row,
      'day': _date(day),
      'start': start,
      'end': end,
      'origin': origin,
      'destination': destination,
      'seat': '일반실',
      'adults': 1,
    };
    final identity =
        '$origin/$destination/${selection['day']}/${int.parse(selection['number'])}';
    Navigator.push(
      context,
      MaterialPageRoute<void>(
        builder: (_) => _Selected(
          selection: selection,
          press: _bookingGrades.contains(row['grade']) ? widget.press : null,
          wasUsed: consumed.contains(identity),
          claim: () => consumed.add(identity),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('기차표 예매')),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
        children: [
          const AssistantPrompt(
            '어디에서 어디로 가세요? 역·날짜·시간과 인원을 고르면 조건을 복사해 코레일+에서 바로 예매할 수 있어요.',
          ),
          Row(
            children: [
              for (final from in [true, false])
                Expanded(
                  child: Padding(
                    padding: EdgeInsets.only(
                      right: from ? 8 : 0,
                      left: from ? 0 : 8,
                    ),
                    child: InputDecorator(
                      decoration: InputDecoration(
                        labelText: from ? '출발역' : '도착역',
                      ),
                      child: DropdownButtonHideUnderline(
                        child: DropdownButton<String>(
                          isExpanded: true,
                          isDense: true,
                          value: from ? origin : destination,
                          items: [
                            for (final station in stations)
                              DropdownMenuItem(
                                value: station,
                                child: Text(station),
                              ),
                          ],
                          onChanged: loading
                              ? null
                              : (station) {
                                  if (station == null) return;
                                  change(() {
                                    if (from) {
                                      if (station == destination) {
                                        destination = origin;
                                      }
                                      origin = station;
                                    } else {
                                      if (station == origin) {
                                        origin = destination;
                                      }
                                      destination = station;
                                    }
                                  });
                                },
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 12),
          SheetBox(
            child: Column(
              children: [
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('출발 날짜'),
                  subtitle: Text(_date(day)),
                  trailing: const Icon(Icons.calendar_month_outlined),
                  onTap: loading ? null : pickDay,
                ),
                const Divider(),
                Row(
                  children: [
                    for (final from in [true, false])
                      Expanded(
                        child: ListTile(
                          contentPadding: EdgeInsets.zero,
                          title: Text(from ? '시작 시각' : '종료 시각'),
                          subtitle: Text(_clock(from ? start : end)),
                          onTap: loading ? null : () => pickTime(from),
                        ),
                      ),
                  ],
                ),
                const Divider(),
                Row(
                  children: [
                    const Text('승객 인원'),
                    const Spacer(),
                    IconButton(
                      tooltip: '인원 줄이기',
                      onPressed: loading || adults <= 1
                          ? null
                          : () => change(() => adults--),
                      icon: const Icon(Icons.remove_circle_outline),
                    ),
                    Text(
                      '성인 $adults명',
                      style: const TextStyle(fontWeight: FontWeight.w600),
                    ),
                    IconButton(
                      tooltip: '인원 늘리기',
                      onPressed: loading || adults >= 4
                          ? null
                          : () => change(() => adults++),
                      icon: const Icon(Icons.add_circle_outline),
                    ),
                  ],
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          SheetBox(
            child: SelectableText(
              _draftSummary,
              style: const TextStyle(fontSize: 15, height: 1.5),
            ),
          ),
          const SizedBox(height: 12),
          FilledButton.icon(
            onPressed: loading ? null : _openKorailPlusWithSummary,
            icon: const Icon(Icons.open_in_new),
            label: const Text('조건 복사하고 코레일+ 열기'),
          ),
          const SizedBox(height: 8),
          OutlinedButton(
            onPressed: () => _openOfficial(context),
            child: const Text('코레일 공식 예매 열기'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => Desk.openNaverMap(query: '$origin역'),
            icon: const Icon(Icons.map_outlined, size: 18),
            label: Text('네이버 지도로 $origin역 위치 보기'),
          ),
          if (widget.lookup != null) ...[
            const SizedBox(height: 8),
            OutlinedButton(
              onPressed: loading ? null : search,
              child: Text(loading ? '시간표 조회 중…' : '시간표 조회'),
            ),
          ],
          if (error != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Note(error!, attention: true),
            ),
          if (trains != null) ...[
            Heading('출발 열차 ${trains!.length}편'),
            const Text(
              '국토교통부 TAGO 시간표 · 좌석은 코레일에서 확인해 주세요.',
              style: TextStyle(color: dim),
            ),
            if (trains!.isEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 16),
                child: Text('선택한 시간대에 출발하는 열차가 없어요.'),
              ),
            for (final row in trains!)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text("${row['grade']} ${row['number']}"),
                subtitle: Text(
                  "${row['departure']} 출발 · ${row['arrival_day'] != _date(day) ? "${row['arrival_day']} " : ''}${row['arrival']} 도착${_bookingGrades.contains(row['grade']) ? '' : '\n예매 화면 대조 필요'}",
                ),
                trailing: const Icon(Icons.chevron_right),
                onTap: () => select(row),
              ),
          ],
        ],
      ),
    ),
  );
}

List<Json> readRailTrains(
  Json data,
  String day,
  int start,
  int end,
  String origin,
  String destination,
) {
  final rows = data['trains'];
  if (data['day'] != day ||
      data['start'] != start ||
      data['end'] != end ||
      data['origin'] != origin ||
      data['destination'] != destination ||
      rows is! List ||
      rows.length > 500) {
    throw const FormatException();
  }
  final clock = RegExp(r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$');
  final seen = <int>{};
  final result = <Json>[];
  for (final row in rows) {
    if (row is! Json) throw const FormatException();
    final rawGrade = row['grade'];
    final grade =
        rawGrade is String &&
            rawGrade.trim().isNotEmpty &&
            rawGrade.length <= 64 &&
            !RegExp(
              r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f]',
            ).hasMatch(rawGrade)
        ? rawGrade.trim()
        : '열차 종류 미확인';
    final number = row['number'],
        depart = row['departure'],
        arrive = row['arrival'],
        arrivalDay = row['arrival_day'];
    if (number is! String ||
        !RegExp(r'^[0-9]{1,6}$').hasMatch(number) ||
        int.parse(number) <= 0 ||
        !seen.add(int.parse(number)) ||
        depart is! String ||
        !clock.hasMatch(depart) ||
        arrive is! String ||
        !clock.hasMatch(arrive) ||
        arrivalDay is! String) {
      throw const FormatException();
    }
    final parsed = DateTime.tryParse(arrivalDay);
    if (parsed == null ||
        _date(parsed) != arrivalDay ||
        arrivalDay.compareTo(day) < 0 ||
        (arrivalDay == day && arrive.compareTo(depart) <= 0) ||
        depart.compareTo(_clock(start)) < 0 ||
        depart.compareTo(_clock(end)) > 0) {
      throw const FormatException();
    }
    result.add({
      'grade': grade,
      'number': number,
      'departure': depart,
      'arrival': arrive,
      'arrival_day': arrivalDay,
    });
  }
  return result;
}

class _Selected extends StatefulWidget {
  const _Selected({
    required this.selection,
    required this.press,
    required this.claim,
    required this.wasUsed,
  });
  final Json selection;
  final RailReservationPress? press;
  final bool Function() claim;
  final bool wasUsed;
  @override
  State<_Selected> createState() => _SelectedState();
}

class _SelectedState extends State<_Selected> {
  bool confirming = false, used = false;
  String? message;
  String get summary {
    final s = widget.selection;
    final arrivalDay = s['arrival_day'] == s['day']
        ? ''
        : "${s['arrival_day']} ";
    return "${s['day']} · ${s['origin']} → ${s['destination']}\n${s['grade']} ${s['number']} · ${s['departure']} 출발 · $arrivalDay${s['arrival']} 도착\n성인 1명 · 일반실\n조회한 출발 시간대 ${_clock(s['start'])}~${_clock(s['end'])}";
  }

  Future<void> confirm() async {
    final press = widget.press;
    if (confirming || used || widget.wasUsed || press == null) return;
    setState(() => confirming = true);
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('이 열차의 예약 버튼을 누를까요?'),
        content: Text(summary),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('돌아가기'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('이 열차 한 번 누르기'),
          ),
        ],
      ),
    );
    if (!mounted) return;
    if (yes != true || !widget.claim()) {
      setState(() => confirming = false);
      return;
    }
    setState(() {
      used = true;
      confirming = false;
      message = '예약 버튼 처리 중…';
    });
    try {
      await press(Map.unmodifiable(widget.selection));
      if (mounted) {
        setState(() => message = '예약 버튼을 한 번 눌렀어요. 예약 내역은 코레일에서 확인해 주세요.');
      }
    } catch (_) {
      if (mounted) {
        setState(
          () => message = '예약 버튼의 처리 결과를 확인할 수 없어요. 코레일에서 예약 내역을 확인해 주세요.',
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('선택한 열차')),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          SheetBox(
            child: SelectableText(
              summary,
              style: const TextStyle(fontSize: 18, height: 1.6),
            ),
          ),
          const SizedBox(height: 16),
          if (!_bookingGrades.contains(widget.selection['grade']))
            const Note('시간표에 표시된 이름입니다. 코레일 예매 화면의 열차명과 번호를 대조해 주세요.')
          else if (widget.press == null)
            const AssistantPrompt(
              '코레일 자동 조회가 제한되어 있어요. 공식 예매 화면에서 위 날짜와 열차번호를 선택해 주세요.',
            ),
          if (message != null) Note(message!),
          FilledButton(
            onPressed:
                widget.press == null || used || confirming || widget.wasUsed
                ? null
                : confirm,
            child: const Text('예약 버튼 누르기'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => _openKorailPlus(context),
            icon: const Icon(Icons.open_in_new),
            label: const Text('코레일+ 앱 열기'),
          ),
          const SizedBox(height: 8),
          OutlinedButton(
            onPressed: () => _openOfficial(context),
            child: const Text('코레일 공식 예매 열기'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => Desk.openNaverMap(
              query: '${widget.selection['origin'] ?? '서울'}역',
            ),
            icon: const Icon(Icons.map_outlined, size: 18),
            label: Text('네이버 지도로 ${widget.selection['origin'] ?? '출발'}역 위치 보기'),
          ),
          TextButton.icon(
            onPressed: () async {
              await Clipboard.setData(ClipboardData(text: summary));
              if (context.mounted) {
                ScaffoldMessenger.of(
                  context,
                ).showSnackBar(const SnackBar(content: Text('선택한 일정을 복사했어요.')));
              }
            },
            icon: const Icon(Icons.copy, size: 16),
            label: const Text('선택한 일정 복사'),
          ),
        ],
      ),
    ),
  );
}
