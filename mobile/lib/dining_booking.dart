import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'design.dart';

enum _Mode {
  reservation('시간 예약'),
  queue('원격 줄서기');

  const _Mode(this.label);
  final String label;
}

// The developers publish these consumer URLs. The Palsun page itself offers
// reservations, with venue-specific membership, deposit and refund terms.
enum _Source {
  tabling('테이블링', 'https://www.tabling.co.kr/'),
  catchtable('캐치테이블', 'https://app.catchtable.co.kr/'),
  palsun(
    '식당 홈페이지',
    'https://www.shillahotels.com/ko/theshilla/seoul/dining/restaurant/palsun.do',
  );

  const _Source(this.label, this.url);
  final String label;
  final String url;
}

final _queueWord = RegExp(r'줄\s*(?:을\s*)?(?:서|세워)|웨이팅|대기\s*(?:등록|접수|걸)');
final _venueWebsite = RegExp(r'(?:공식\s*)?(?:홈페이지|사이트)(?:에서|로)?|직접(?=\s*예약)');
final _restaurant = RegExp(r'테이블링|캐치테이블|식당|레스토랑|맛집|다이닝|팔선|식사|저녁\s*자리');
final _partyPattern = RegExp(
  r'(?:(?:성인|어른|어린이|아이|아동|유아)\s*)?(\d+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:명|분|인)',
);
final _timePattern = RegExp(
  r'(오전|오후|아침|저녁|밤)?\s*(\d{1,2})\s*(?:시\s*(?:(\d{1,2})\s*분|(반))?|:(\d{2}))(?:에)?',
);
final _datePattern = RegExp(
  r'(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일|(\d{4})-(\d{2})-(\d{2})|모레|내일|오늘|(?:(이번|다음)\s*주\s*)?([월화수목금토일])요일',
);

bool isDiningBookingRequest(String input) {
  if (input.length > 500) return false;
  return _queueWord.hasMatch(input) &&
          (_restaurant.hasMatch(input) ||
              RegExp(
                r'^\s*(?:원격\s*)?(?:줄\s*(?:을\s*)?(?:서|세워)|웨이팅)',
              ).hasMatch(input)) ||
      _restaurant.hasMatch(input) &&
          (input.contains('예약') ||
              RegExp(r'빈\s*(?:자리|접도)|자리\s*(?:있|확인|보|찾)').hasMatch(input));
}

bool isCatchTableRequest(String input) => input.contains('캐치테이블');

bool isDiningQueueRequest(String input) =>
    _queueWord.hasMatch(input) || input.contains('줄서기');

bool isVagueDiningVenue(String venue) {
  final cleaned = venue.trim().replaceAll(RegExp(r'\s+'), ' ');
  if (cleaned.isEmpty) return true;
  return RegExp(
    r'^(?:서울|부산|대구|인천|광주|대전|울산|경기|국내)?\s*(?:어디|어딘가|근처|주변|아무데나|아무\s*곳|괜찮은\s*곳|좋은\s*곳|추천|식당|레스토랑|맛집)?$',
  ).hasMatch(cleaned);
}

DateTime _today() {
  final kst = DateTime.now().toUtc().add(const Duration(hours: 9));
  return DateTime(kst.year, kst.month, kst.day);
}

DateTime? _readDate(RegExpMatch? m) {
  if (m == null) return null;
  final today = _today();
  final offset = {'오늘': 0, '내일': 1, '모레': 2}[m[0]];
  if (offset != null) return today.add(Duration(days: offset));
  if (m[8] != null) {
    final weekday = '월화수목금토일'.indexOf(m[8]!) + 1;
    final delta = weekday - today.weekday;
    if (m[7] == '이번' && delta < 0) return null;
    final days = m[7] == '다음' ? 7 + delta : delta % 7;
    return today.add(Duration(days: days));
  }
  final yearText = m[1] ?? m[4];
  final month = int.parse((m[2] ?? m[5])!);
  final day = int.parse((m[3] ?? m[6])!);
  var value = DateTime(int.tryParse(yearText ?? '') ?? today.year, month, day);
  if (yearText == null && value.isBefore(today)) {
    value = DateTime(today.year + 1, month, day);
  }
  return value.month == month && value.day == day && !value.isBefore(today)
      ? value
      : null;
}

final _otherDiningPlatform = RegExp(
  r'(?:네이버(?:예약)?|카카오(?:예약하기)?|전화)(?:으로|로|에서)',
);

String? diningVisitHint(String request) {
  final day = _datePattern.firstMatch(request);
  final clock = _timePattern.firstMatch(request);
  final fuzzy = RegExp(
    r'(?:이번|다음|다다음)\s*(?:주말|주|달)|주말|저녁|점심|아침|오전|오후|밤|나중|잠시\s*후|\d+\s*(?:분|시간)\s*(?:뒤|후)',
  ).firstMatch(request);
  final hint = [
    day?[0],
    clock?[0],
    fuzzy?[0],
  ].nonNulls.toSet().join(' ').trim();
  return hint.isEmpty ? null : hint;
}

bool useDiningAgent(String request) {
  if (request.length > 500 ||
      RegExp(r'테이블링|캐치테이블|네이버|카카오|전화|홈페이지|사이트').hasMatch(request) ||
      _queueWord.hasMatch(request) ||
      request.contains('줄서기')) {
    return false;
  }
  if (RegExp(r'헤이유미|heyyumi', caseSensitive: false).hasMatch(request)) {
    return true;
  }
  if (isDiningBookingRequest(request)) return true;
  if (RegExp(
    r'기차|열차|승차권|코레일|KTX|SRT|숙소|숙박|항공|공연|티켓|주차|병원',
    caseSensitive: false,
  ).hasMatch(request)) {
    return false;
  }
  return RegExp(r'빈\s*(?:자리|접도)').hasMatch(request) &&
      (_restaurant.hasMatch(request) ||
          _partyPattern.hasMatch(request) ||
          RegExp(r'^\s*(?:지금\s*)?빈\s*(?:자리|접도)\s*(?:찾|보여|확인|보)').hasMatch(request));
}

({
  String venue,
  int? party,
  DateTime? day,
  TimeOfDay? time,
  TimeOfDay? unqualified,
})
diningRequestDetails(String request, {bool agent = false}) {
  String venue = '';
  int? party;
  TimeOfDay? time, unqualified;
  final dateMatch = _datePattern.firstMatch(request);
  final day = _readDate(dateMatch);
  final timeMatch = _timePattern.firstMatch(request);
  var remaining = request;
  if (timeMatch != null) {
    // Remove the time before parsing headcount so that e.g. "30분" is not a guest count.
    remaining = remaining.replaceFirst(timeMatch[0]!, ' ');
    final hour = int.parse(timeMatch[2]!);
    final minute =
        int.tryParse(timeMatch[3] ?? timeMatch[5] ?? '') ??
        (timeMatch[4] != null ? 30 : 0);
    final part = timeMatch[1];
    if (minute < 60 && hour < 24 && (part == null || hour >= 1 && hour <= 12)) {
      if (part == null && timeMatch[5] == null && hour >= 1 && hour <= 12) {
        unqualified = TimeOfDay(hour: hour, minute: minute);
      } else {
        final h = part == null
            ? hour
            : hour % 12 + (['오후', '저녁', '밤'].contains(part) ? 12 : 0);
        time = TimeOfDay(hour: h, minute: minute);
      }
    }
  }
  final parties = _partyPattern.allMatches(remaining).toList();
  if (parties.length == 1) {
    final p = parties.single;
    const words = {
      '한': 1,
      '두': 2,
      '세': 3,
      '네': 4,
      '다섯': 5,
      '여섯': 6,
      '일곱': 7,
      '여덟': 8,
      '아홉': 9,
      '열': 10,
    };
    party = words[p[1]] ?? int.tryParse(p[1]!);
  }
  if (agent) {
    remaining = remaining.replaceAll(
      RegExp(r'(?:헤이유미|포비)(?:에서|로|가)?|지금|대신|근처|예약\s*기록.*'),
      ' ',
    );
  }
  remaining = remaining
      .replaceAll(_venueWebsite, ' ')
      .replaceAll(_otherDiningPlatform, ' ')
      .replaceAll(_partyPattern, ' ')
      .replaceAll(_datePattern, ' ')
      .replaceAll(
        RegExp(
          r'(?:테이블링|캐치테이블)(?:\s*앱)?(?:을\s*통해|를\s*통해|통해|으로|로|에서|을|를)?(?:\s*(?:또는|혹은))?',
        ),
        ' ',
      )
      .replaceAll(
        RegExp(
          r'빈\s*(?:자리|접도)(?:를|가|을)?\s*(?:보고|확인하고|찾고|알아보고|보여주고|확인해|찾아|봐|알아봐|있으면)?(?:\s*줘)?|빈\s*(?:자리|접도).*|알아서|버튼\s*(?:을\s*)?눌러서?|직접\s*눌러서?|자동으로|어딘가|어디|좀',
        ),
        ' ',
      )
      .replaceAll(
        RegExp(
          r'(?:시간\s*)?예약.*|(?:원격\s*)?줄\s*(?:을\s*)?(?:서|세워).*|웨이팅.*|대기\s*(?:등록|접수|걸).*',
        ),
        ' ',
      )
      .trim()
      .replaceFirst(RegExp(r'(?:에서|에|으로|을|를)$'), '')
      .trim()
      .replaceAll(RegExp(r'\s+'), ' ');
  remaining = remaining
      .replaceFirst(RegExp(r'\s+(?:식당|레스토랑|맛집)$'), '')
      .trim();
  if (remaining.length <= 80 &&
      !{'식당', '레스토랑', '맛집', '저녁 식당', '저녁', '식사', '원격'}.contains(remaining)) {
    venue = remaining;
  }
  return (
    venue: venue,
    party: party,
    day: day,
    time: time,
    unqualified: unqualified,
  );
}

String _dateLabel(DateTime d) => d.toIso8601String().substring(0, 10);
String _clock(TimeOfDay t) =>
    '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';

String formatDiningSummary({
  required String venue,
  int? party,
  DateTime? day,
  TimeOfDay? time,
  TimeOfDay? unqualified,
  String? hint,
  bool queue = false,
}) {
  final visit = queue
      ? '현재 대기'
      : [
          if (day != null) _dateLabel(day),
          if (time != null)
            _clock(time)
          else if (unqualified != null)
            '${unqualified.hour}시${unqualified.minute == 0 ? '' : ' ${unqualified.minute}분'}',
        ].join(' ');
  final trimmedHint = hint?.trim() ?? '';
  return [
    if (venue.trim().isNotEmpty) venue.trim(),
    if (visit.isNotEmpty) visit else if (trimmedHint.isNotEmpty) trimmedHint,
    if (party != null) '$party명',
  ].join(' · ');
}

Future<bool> launchCatchTableHandoff({
  required String summary,
  required TargetPlatform platform,
}) async {
  if (summary.trim().isNotEmpty) {
    await Clipboard.setData(ClipboardData(text: summary.trim()));
  }
  const channel = MethodChannel('pobi/private');
  if (platform == TargetPlatform.iOS || platform == TargetPlatform.android) {
    try {
      await channel.invokeMethod<void>('openCatchTableApp');
      return true;
    } on Exception {
      // Fall back to CatchTable's official web URL when the app route cannot open.
    }
  }
  try {
    await channel.invokeMethod<void>('openSource', 'https://app.catchtable.co.kr/');
  } on Exception {
    return false;
  }
  return false;
}

class DiningBookingPage extends StatefulWidget {
  const DiningBookingPage({
    super.key,
    required this.initialRequest,
    this.onResult,
  });
  final String initialRequest;
  final ValueChanged<String>? onResult;

  @override
  State<DiningBookingPage> createState() => _DiningBookingPageState();
}

class _DiningBookingPageState extends State<DiningBookingPage> {
  static const _channel = MethodChannel('pobi/private');
  final venue = TextEditingController();
  final party = TextEditingController();
  final proof = TextEditingController();
  _Mode? mode;
  _Source? source;
  DateTime? day;
  TimeOfDay? time;
  TimeOfDay? unqualified;
  bool busy = false, opened = false, storageReady = false;
  String? error, storageError;
  Map<String, String>? last;
  int edits = 0;
  bool appHandoff = false;
  bool requestedVenueWebsite = false;

  bool get isQueue => mode == _Mode.queue;
  bool get supportsDirect =>
      mode == _Mode.reservation &&
      {
        '서울신라호텔팔선',
        '신라호텔서울팔선',
      }.contains(venue.text.replaceAll(RegExp(r'\s+'), ''));

  @override
  void initState() {
    super.initState();
    final request = widget.initialRequest.trim();
    final hasQueue = _queueWord.hasMatch(request);
    final hasReservation = request.contains('예약');
    mode = hasQueue && hasReservation
        ? null
        : hasQueue
        ? _Mode.queue
        : _Mode.reservation;
    final tabling = request.contains('테이블링');
    final catchtable = request.contains('캐치테이블');
    if (tabling != catchtable && !_otherDiningPlatform.hasMatch(request)) {
      source = tabling ? _Source.tabling : _Source.catchtable;
    }
    final details = diningRequestDetails(request);
    day = details.day;
    time = details.time;
    unqualified = details.unqualified;
    party.text = details.party?.toString() ?? '';
    venue.text = details.venue;
    requestedVenueWebsite =
        _venueWebsite.hasMatch(request) &&
        !request.contains('테이블링') &&
        !request.contains('캐치테이블');
    if (requestedVenueWebsite) source = supportsDirect ? _Source.palsun : null;
    _load();
  }

  @override
  void dispose() {
    venue.dispose();
    party.dispose();
    proof.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final raw = await _channel.invokeMethod<String>('readDiningObservation');
      Map<String, String>? item;
      if (raw != null) {
        if (raw.length > 1800) throw const FormatException();
        final value = jsonDecode(raw);
        if (value is! Map ||
            value['origin'] != 'user' ||
            !['summary', 'proof', 'source'].every(
              (key) =>
                  value[key] is String &&
                  (value[key] as String).trim().isNotEmpty &&
                  (value[key] as String).length <= 240,
            )) {
          throw const FormatException();
        }
        item = {
          if (value['observedAt'] is String &&
              DateTime.tryParse(value['observedAt']) != null)
            'observedAt': value['observedAt'],
          for (final key in ['summary', 'proof', 'source'])
            key: value[key] as String,
        };
      }
      if (mounted) {
        setState(() {
          last = item;
          storageReady = true;
        });
      }
    } on Exception {
      if (mounted) setState(() => storageError = '이 기기의 지난 기록을 읽지 못했어요.');
    }
  }

  void change([VoidCallback? action]) => setState(() {
    action?.call();
    edits++;
    opened = false;
    appHandoff = false;
    proof.clear();
    error = null;
    if (source == _Source.palsun && !supportsDirect) source = null;
  });

  Future<void> pickDate() async {
    final today = _today();
    final initial = day == null || day!.isBefore(today) ? today : day!;
    final value = await showDatePicker(
      context: context,
      firstDate: today,
      initialDate: initial,
      lastDate: DateTime(initial.year + 5, 12, 31),
    );
    if (mounted && value != null) change(() => day = value);
  }

  Future<void> pickTime() async {
    final value = await showTimePicker(
      context: context,
      initialTime: time ?? unqualified ?? const TimeOfDay(hour: 19, minute: 0),
    );
    if (mounted && value != null) {
      change(() {
        time = value;
        unqualified = null;
      });
    }
  }

  String get summary => [
    venue.text.trim(),
    if (isQueue) '현재 대기' else '${_dateLabel(day!)} ${_clock(time!)}',
    '${party.text.trim()}명',
  ].join(' · ');

  Future<void> openOfficial({bool app = false}) async {
    if (busy || mode == null || source == null) return;
    final people = int.tryParse(party.text.trim());
    final problem = venue.text.trim().isEmpty
        ? '방문할 식당과 지점을 입력해 주세요.'
        : people == null || people < 1 || people > 99
        ? '방문 인원을 1~99명으로 입력해 주세요.'
        : !isQueue && day == null
        ? '방문 날짜를 골라 주세요.'
        : !isQueue && time == null
        ? '방문 시각을 확인해 주세요.'
        : null;
    if (problem != null) {
      setState(() => error = problem);
      return;
    }
    final revision = edits;
    final destination = source!;
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      busy = true;
      opened = false;
      appHandoff = false;
      error = null;
    });
    try {
      if (app) {
        if (destination == _Source.catchtable) {
          await Clipboard.setData(ClipboardData(text: summary));
          await _channel.invokeMethod<void>('openCatchTableApp');
        } else {
          await _channel.invokeMethod<void>('openTablingApp');
        }
      } else {
        await _channel.invokeMethod<void>('openSource', destination.url);
      }
      if (mounted && edits == revision) {
        setState(() {
          appHandoff = app;
          opened = !app;
        });
      }
    } on Exception {
      if (mounted && edits == revision) {
        setState(
          () => error = app
              ? (destination == _Source.catchtable
                  ? '캐치테이블 앱 경로를 열 수 없어요. 웹을 이용하려면 캐치테이블 열기를 선택해 주세요.'
                  : '테이블링 앱 경로를 열 수 없어요. 웹을 이용하려면 테이블링 열기를 선택해 주세요.')
              : '${destination.label} 화면을 열 수 없어요. 연결을 확인한 뒤 다시 시도해 주세요.',
        );
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> save() async {
    if (!storageReady || busy || !opened || source == null) return;
    final value = proof.text.trim();
    if (value.isEmpty) {
      setState(() => error = '공식 화면에서 확인한 번호나 문구를 입력해 주세요.');
      return;
    }
    final item = {
      'origin': 'user',
      'source': source == _Source.palsun ? '서울신라호텔' : source!.label,
      'summary': summary,
      'proof': value,
      'observedAt': DateTime.now().toUtc().toIso8601String(),
    };
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await _channel.invokeMethod<void>(
        'writeDiningObservation',
        jsonEncode(item),
      );
      if (mounted) {
        setState(() {
          last = item;
          opened = false;
          proof.clear();
        });
        widget.onResult?.call(
          '${venue.text.trim()} · 직접 확인한 ${isQueue ? '줄서기' : '예약'} 기록: $value (사용자 입력)',
        );
      }
    } on Exception {
      if (mounted) {
        setState(() => error = '기록을 저장하지 못했어요. 입력한 내용을 확인하고 다시 시도해 주세요.');
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final selected = source;
    final platform = Theme.of(context).platform;
    final unresolved = unqualified;
    final heading = widget.initialRequest.trim();
    final controls = <Widget>[
      if (heading.isNotEmpty)
        Align(
          alignment: Alignment.centerRight,
          child: Container(
            padding: const EdgeInsets.symmetric(vertical: 11, horizontal: 15),
            decoration: const BoxDecoration(
              color: brandBlue,
              borderRadius: BorderRadius.only(
                topLeft: Radius.circular(16),
                topRight: Radius.circular(16),
                bottomLeft: Radius.circular(16),
              ),
            ),
            child: Text(heading, style: const TextStyle(color: Colors.white)),
          ),
        ),
      AssistantPrompt(
        mode == null
            ? '자리를 예약할까요, 지금 대기 명단에 올릴까요?'
            : isQueue
            ? '지금 대기할 식당과 인원을 알려 주세요. 대기 순번은 매장의 접수 화면에서 확인해요.'
            : '어느 식당에 가실까요? 방문할 날짜와 시간을 맞춰 볼게요.',
      ),
      Wrap(
        spacing: 8,
        children: [
          for (final m in _Mode.values)
            ChoiceChip(
              label: Text(m.label),
              selected: m == mode,
              onSelected: (_) => change(() => mode = m),
            ),
        ],
      ),
      const SizedBox(height: 16),
      SheetBox(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            TextField(
              key: const ValueKey('dining-venue'),
              controller: venue,
              maxLength: 80,
              decoration: const InputDecoration(
                labelText: '식당 · 지점',
                hintText: '예) 서울신라호텔 팔선',
                counterText: '',
              ),
              onChanged: (_) => change(),
            ),
            if (mode == _Mode.reservation &&
                (venue.text.trim().isEmpty || venue.text.trim() == '팔선'))
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: () => change(() => venue.text = '서울신라호텔 팔선'),
                  icon: const Icon(Icons.restaurant_outlined, size: 16),
                  label: const Text('서울신라호텔 팔선 선택'),
                ),
              ),
            const SizedBox(height: 12),
            TextField(
              controller: party,
              keyboardType: TextInputType.number,
              inputFormatters: [
                FilteringTextInputFormatter.digitsOnly,
                LengthLimitingTextInputFormatter(2),
              ],
              decoration: const InputDecoration(
                labelText: '방문 인원',
                suffixText: '명',
              ),
              onChanged: (_) => change(),
            ),
            if (mode == _Mode.reservation) ...[
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  OutlinedButton.icon(
                    onPressed: pickDate,
                    icon: const Icon(Icons.calendar_today_outlined, size: 16),
                    label: Text(day == null ? '날짜 선택' : _dateLabel(day!)),
                  ),
                  TextButton(
                    onPressed: () => change(() => day = _today()),
                    child: const Text('오늘'),
                  ),
                  TextButton(
                    onPressed: () => change(
                      () => day = _today().add(const Duration(days: 1)),
                    ),
                    child: const Text('내일'),
                  ),
                ],
              ),
              if (unresolved != null && time == null) ...[
                const Text('오전과 오후 중 언제인가요?'),
                Wrap(
                  spacing: 8,
                  children: [
                    for (final pm in [false, true])
                      OutlinedButton(
                        onPressed: () => change(
                          () => time = TimeOfDay(
                            hour: unresolved.hour % 12 + (pm ? 12 : 0),
                            minute: unresolved.minute,
                          ),
                        ),
                        child: Text(
                          '${pm ? '오후' : '오전'} ${unresolved.hour}시${unresolved.minute == 0 ? '' : ' ${unresolved.minute}분'}',
                        ),
                      ),
                  ],
                ),
              ],
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: pickTime,
                  icon: const Icon(Icons.schedule, size: 17),
                  label: Text(time == null ? '시각 선택' : _clock(time!)),
                ),
              ),
            ],
            if (isQueue && (day != null || time != null || unqualified != null))
              const Text('줄서기는 현재 대기 명단에 접수해요. 특정 시각에 방문하려면 시간 예약을 선택해 주세요.'),
          ],
        ),
      ),
      if (mode != null) ...[
        const Heading('어디에서 확인할까요?'),
        Wrap(
          spacing: 8,
          children: [
            for (final item in _Source.values)
              if (item != _Source.palsun || supportsDirect)
                ChoiceChip(
                  label: Text(item.label),
                  selected: selected == item,
                  onSelected: (_) => change(() => source = item),
                ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          selected == null && requestedVenueWebsite
              ? '이 식당의 공식 예약 페이지를 확인하지 못했어요. 이용할 다른 경로를 직접 선택해 주세요.'
              : selected == _Source.palsun
              ? '팔선 공식 페이지의 예약하기에서 날짜와 인원을 선택하세요. 보증금·취소 조건을 보고 결제 여부를 직접 결정해요.'
              : '공식 화면에서 식당을 찾아 ${isQueue ? '원격 줄서기' : '예약'} 가능 여부를 확인하세요. 비용이나 보증금이 있으면 금액을 확인한 뒤 직접 승인해요.',
          style: const TextStyle(color: dim, height: 1.45),
        ),
        const SizedBox(height: 10),
        FilledButton.icon(
          onPressed: selected == null || busy ? null : openOfficial,
          icon: const Icon(Icons.open_in_new, size: 18),
          label: Text(
            selected == _Source.palsun
                ? '팔선 예약 페이지 열기'
                : selected == null
                ? '이용할 곳을 선택하세요'
                : '${selected.label} 열기',
          ),
        ),
        if (selected == _Source.tabling &&
            (platform == TargetPlatform.android ||
                platform == TargetPlatform.iOS))
          OutlinedButton.icon(
            onPressed: busy ? null : () => openOfficial(app: true),
            icon: const Icon(Icons.phone_iphone_outlined, size: 18),
            label: Text(
              platform == TargetPlatform.iOS
                  ? 'App Store에서 테이블링 보기'
                  : '테이블링 앱에서 열기',
            ),
          ),
        if (selected == _Source.catchtable &&
            (platform == TargetPlatform.android ||
                platform == TargetPlatform.iOS))
          OutlinedButton.icon(
            onPressed: busy ? null : () => openOfficial(app: true),
            icon: const Icon(Icons.phone_iphone_outlined, size: 18),
            label: Text(
              platform == TargetPlatform.iOS
                  ? '조건 복사하고 App Store에서 캐치테이블 열기'
                  : '조건 복사하고 캐치테이블 앱 열기',
            ),
          ),
      ],
      if (appHandoff) ...[
        AssistantPrompt(
          selected == _Source.catchtable
              ? (platform == TargetPlatform.iOS
                    ? '요청 조건($summary)을 복사하고 App Store 캐치테이블 페이지를 열었어요. 매장을 선택해 접수를 마친 뒤 결과를 확인해 주세요.'
                    : '요청 조건($summary)을 복사하고 캐치테이블 앱을 열었어요. 매장을 선택해 접수를 마친 뒤 결과를 확인해 주세요.')
              : (platform == TargetPlatform.iOS
                    ? 'App Store에서 테이블링을 열고 해당 매장의 접수 결과를 확인해 주세요.'
                    : '테이블링 앱에서 매장을 찾아 접수를 마친 뒤 결과를 확인해 주세요.'),
        ),
        OutlinedButton(
          onPressed: () => setState(() {
            appHandoff = false;
            opened = true;
          }),
          child: const Text('앱에서 접수 결과를 확인했어요'),
        ),
      ],
      if (opened) ...[
        AssistantPrompt(
          '공식 화면으로 이동했어요. 접수를 마쳤다면 ${isQueue ? '대기 순번' : '예약 번호'}이나 확인 문구를 그대로 적어 주세요.',
        ),
        TextField(
          key: const ValueKey('dining-proof'),
          controller: proof,
          maxLength: 100,
          decoration: InputDecoration(
            labelText: isQueue ? '대기 순번 또는 확인 문구' : '예약 번호 또는 확인 문구',
          ),
        ),
        OutlinedButton(
          onPressed: busy || !storageReady ? null : save,
          child: const Text('내가 확인한 결과 기록'),
        ),
        const Text('이 기기에 최근 한 건을 보관해요.', style: TextStyle(color: dim)),
      ],
      if (error != null)
        Semantics(liveRegion: true, child: Note(error!, attention: true)),
      if (storageError != null) Note(storageError!, attention: true),
      if (last case final item?) ...[
        const Heading('최근 직접 확인한 기록'),
        SheetBox(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '요청 조건 · ${item['summary']}',
                style: const TextStyle(fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 6),
              Text('${item['source']} · ${item['proof']}'),
              const Text('사용자 입력 · 서비스 확인 전', style: TextStyle(color: dim)),
              if (item['observedAt'] != null)
                Text(
                  '기록 시각 ${moment(item['observedAt'])}',
                  style: const TextStyle(color: dim),
                ),
            ],
          ),
        ),
      ],
    ];
    return Scaffold(
      appBar: AppBar(title: const Text('식당 예약 · 줄서기')),
      body: SafeArea(
        child: AbsorbPointer(
          absorbing: busy,
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: controls,
            ),
          ),
        ),
      ),
    );
  }
}
