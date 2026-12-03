import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:html/dom.dart';
import 'package:html/parser.dart' as html;

const contestDirectory = 'https://www.drivendata.org/competitions/';
const daconDirectory = 'https://dacon.io/competitions/';
final _detail = RegExp(
  r'^https://(?:www\.drivendata\.org|platform\.k12-ai-infrastructure\.org)/competitions/[0-9]+/[a-z0-9-]+/$',
);

bool isContestSource(String url) =>
    url == contestDirectory || url == daconDirectory || _detail.hasMatch(url);

String _clean(String? value) =>
    (value ?? '').trim().replaceAll(RegExp(r'\s+'), ' ');
String _two(int n) => n.toString().padLeft(2, '0');

const _months = [
  'jan',
  'feb',
  'mar',
  'apr',
  'may',
  'jun',
  'jul',
  'aug',
  'sep',
  'oct',
  'nov',
  'dec',
];
int _month(String text) =>
    _months.indexOf(text.toLowerCase().substring(0, 3)) + 1;

DateTime? _parseUtc(String text) {
  final match = RegExp(
    r'^([A-Za-z]{3,9})\.? (\d{1,2}), (\d{4})(?:,| at) (\d{1,2})(?::(\d{2}))?(?::(\d{2}))?(?: ([ap])\.?m\.?)? UTC$',
    caseSensitive: false,
  ).firstMatch(_clean(text));
  if (match == null) return null;
  final month = _month(match[1]!);
  final day = int.parse(match[2]!);
  final year = int.parse(match[3]!);
  var hour = int.parse(match[4]!);
  final minute = int.parse(match[5] ?? '0');
  final second = int.parse(match[6] ?? '0');
  final period = match[7]?.toLowerCase();
  if (month == 0 || minute > 59 || second > 59) return null;
  if (period != null) {
    if (hour < 1 || hour > 12) return null;
    hour = hour % 12 + (period == 'p' ? 12 : 0);
  } else if (hour > 23) {
    return null;
  }
  final value = DateTime.utc(year, month, day, hour, minute, second);
  return value.month == month && value.day == day ? value : null;
}

String _listedDate(String text) {
  final match = RegExp(
    r'^(?:Until )?([A-Za-z]{3,9})\.? (?:(\d{1,2}), )?(\d{4})$',
    caseSensitive: false,
  ).firstMatch(_clean(text));
  if (match == null) return '';
  final month = _month(match[1]!);
  if (month == 0) return '';
  final year = int.parse(match[3]!);
  final prefix = '$year.${_two(month)}';
  if (match[2] == null) return '$prefix (원문 기준)';
  final day = int.parse(match[2]!);
  if (DateTime.utc(year, month, day).day != day || day == 0) return '';
  return '$prefix.${_two(day)} (원문 날짜 · 시간대 미표기)';
}

String _kst(DateTime utc) {
  final d = utc.toUtc().add(const Duration(hours: 9));
  final seconds = d.second == 0 ? '' : ':${_two(d.second)}';
  return '${d.year}.${_two(d.month)}.${_two(d.day)} '
      '${_two(d.hour)}:${_two(d.minute)}$seconds KST';
}

class AiContest {
  const AiContest({
    required this.url,
    required this.title,
    required this.summary,
    required this.listedClosed,
    this.endUtc,
    this.registrationUtc,
    this.submissionUtc,
    this.registrationDate = '',
    this.submissionDate = '',
    this.modelSubmission = false,
    this.listedDate = '',
  });

  final String url,
      title,
      summary,
      listedDate,
      registrationDate,
      submissionDate;
  final bool listedClosed, modelSubmission;
  final DateTime? endUtc, registrationUtc, submissionUtc;

  String get submissionName => modelSubmission ? '모델 제출' : '제출';

  bool isClosed(DateTime now) =>
      listedClosed || (endUtc != null && !now.isBefore(endUtc!));

  List<String> get deadlineLines {
    final lines = <String>[];
    void add(String label, DateTime? utc, String date) {
      if (utc != null || date.isNotEmpty) {
        lines.add('$label  ${utc == null ? date : _kst(utc)}');
      }
    }

    add('참가 접수 마감', registrationUtc, registrationDate);
    add('$submissionName 마감', submissionUtc, submissionDate);
    add('대회 종료', endUtc, listedDate);
    return lines.isEmpty ? ['마감 일정은 원문에서 확인해 주세요.'] : lines;
  }

  DateTime? nextDeadline(DateTime now) {
    if (isClosed(now) ||
        (submissionUtc != null && !now.isBefore(submissionUtc!))) {
      return null;
    }
    final signup = registrationUtc;
    final submit = submissionUtc;
    if (signup != null &&
        now.isBefore(signup) &&
        (submit == null || !submit.isBefore(signup))) {
      return signup;
    }
    if (submit != null) return submit;
    if (signup != null ||
        registrationDate.isNotEmpty ||
        submissionDate.isNotEmpty) {
      return null;
    }
    return endUtc;
  }

  String status(DateTime now) {
    if (isClosed(now)) return '종료';
    if (submissionUtc != null && !now.isBefore(submissionUtc!)) {
      return '$submissionName 마감';
    }
    final registeredOnly =
        registrationUtc != null && !now.isBefore(registrationUtc!);
    final due = nextDeadline(now);
    if (due == null) {
      if (submissionDate.isNotEmpty) return '$submissionName 시각 확인';
      if (registeredOnly) return '접수 마감';
      return '일정 확인';
    }
    final label = due == registrationUtc
        ? '접수'
        : due == submissionUtc
        ? submissionName
        : '종료';
    DateTime calendarDay(DateTime instant) {
      final local = instant.toUtc().add(const Duration(hours: 9));
      return DateTime.utc(local.year, local.month, local.day);
    }

    final days = calendarDay(due).difference(calendarDay(now)).inDays;
    final countdown = days > 0
        ? '$label D-$days'
        : label == '종료'
        ? '오늘 종료'
        : '오늘 $label 마감';
    return registeredOnly ? '접수 마감 · $countdown' : countdown;
  }
}

List<AiContest> parseContestFeed(String source) {
  final document = html.parse(source);
  if (document.querySelector('#prize') == null &&
      document.querySelector('#completed_competitions') == null) {
    throw const FormatException('Unknown competition list');
  }
  final seen = <String>{};
  final result = <AiContest>[];
  final archived = document
      .querySelectorAll('#completed_competitions .panel-container')
      .toSet();
  for (final row in [
    ...document.querySelectorAll('#prize .panel-container'),
    ...archived,
  ]) {
    final isConcept = row
        .querySelectorAll('.badge')
        .any(
          (badge) => _clean(badge.text).toUpperCase() == 'CONCEPT COMPETITION',
        );
    if (isConcept) continue;
    final link = row.querySelector('.panel-competition-title a');
    final raw = link?.attributes['href'] ?? '';
    final title = _clean(link?.text);
    if (raw.isEmpty || title.isEmpty) {
      throw const FormatException('Unrecognized competition card');
    }
    final url = raw.startsWith('/') ? 'https://www.drivendata.org$raw' : raw;
    if (!_detail.hasMatch(url) || !seen.add(url)) continue;
    final description = row.querySelector('.row-description p');
    description?.querySelectorAll('.d-none').forEach((e) => e.remove());
    final end = row.querySelector('.end-date');
    result.add(
      AiContest(
        url: url,
        title: title,
        summary: _clean(description?.text),
        listedClosed: archived.contains(row),
        endUtc: _parseUtc(end?.attributes['title'] ?? ''),
        listedDate: _listedDate(end?.text ?? ''),
      ),
    );
  }
  return result;
}

// Only explicitly labelled schedule fields can set a registration or submission time.
typedef _DetailDate = ({DateTime? utc, String day});
_DetailDate _date(String value) =>
    (utc: _parseUtc(value), day: _listedDate(value));

_DetailDate _field(Document document, Set<String> names) {
  for (final element in document.querySelectorAll(
    'h2,h3,h4,h5,h6,dt,th,td,strong,b,p,li',
  )) {
    final line = _clean(element.text);
    final colon = line.indexOf(':');
    final name = (colon < 0 ? line : line.substring(0, colon))
        .trim()
        .toLowerCase();
    if (!names.contains(name)) continue;
    final parent = _clean(element.parent?.text);
    final candidates = [
      if (colon >= 0) line.substring(colon + 1).trim(),
      _clean(element.nextElementSibling?.text),
      if (parent.startsWith(line)) parent.substring(line.length).trim(),
    ];
    for (final value in candidates) {
      final date = _date(value);
      if (date.utc != null || date.day.isNotEmpty) return date;
    }
  }
  return (utc: null, day: '');
}

AiContest withContestDetail(AiContest listing, String source) {
  final document = html.parse(source);
  final signups = _clean(document.querySelector('.signup-deadline')?.text);
  var signup = _date(signups.replaceFirst(RegExp(r'^Signups close\s+'), ''));
  if (signup.utc == null && signup.day.isEmpty) {
    signup = _field(document, {
      'registration deadline',
      'signup deadline',
      'deadline for registration',
    });
  }
  var registration = signup.utc;
  DateTime? phaseOneEnd;
  final preciseDate = RegExp(
    r'on ([A-Za-z]+ \d{1,2}, \d{4} at \d{2}:\d{2}:\d{2} UTC)',
  );
  bool sameMinute(DateTime first, DateTime second) =>
      first.millisecondsSinceEpoch ~/ 60000 ==
      second.millisecondsSinceEpoch ~/ 60000;
  for (final p in document.querySelectorAll('p')) {
    final text = _clean(p.text);
    if (!text.contains('Registration') || !text.contains('close')) continue;
    final precise = _parseUtc(preciseDate.firstMatch(text)?[1] ?? '');
    if (precise == null) continue;
    final phaseRule = text.contains('when Phase 1 closes');
    if (registration == null ? phaseRule : sameMinute(precise, registration)) {
      registration = precise;
      if (phaseRule) phaseOneEnd = precise;
      break;
    }
  }
  var submission = _field(document, {
    'submission deadline',
    'deadline for submissions',
    'final submission deadline',
  });
  var modelSubmission = false;
  if (submission.utc == null && submission.day.isEmpty) {
    submission = _field(document, {
      'model submission deadline',
      'deadline for model submissions',
    });
    modelSubmission = submission.utc != null || submission.day.isNotEmpty;
  }
  if (submission.utc == null && submission.day.isEmpty) {
    for (final banner in document.querySelectorAll('.end-date[title]')) {
      final label = _clean(banner.text).toLowerCase();
      if (!label.endsWith('left model submissions') &&
          !label.endsWith('left submissions')) {
        continue;
      }
      final utc = _parseUtc(banner.attributes['title']!);
      if (utc == null) continue;
      modelSubmission = label.endsWith('left model submissions');
      submission = (utc: utc, day: '');
      break;
    }
  }
  // An ended phase may lose its countdown banner. The timeline and rules together
  // identify the model-submission phase and its precise end.
  final phaseIsModel =
      phaseOneEnd != null &&
      document
          .querySelectorAll('pre.mermaid')
          .any(
            (e) => _clean(
              e.text,
            ).contains('section Phase 1 Model submission window'),
          );
  if (phaseIsModel &&
      submission.day.isEmpty &&
      (submission.utc == null ||
          (modelSubmission && sameMinute(submission.utc!, phaseOneEnd)))) {
    modelSubmission = true;
    submission = (utc: phaseOneEnd, day: '');
  }
  final end = _field(document, {'competition end date'});
  return AiContest(
    url: listing.url,
    title: listing.title,
    summary: listing.summary,
    listedClosed: listing.listedClosed,
    listedDate: end.day.isEmpty ? listing.listedDate : end.day,
    endUtc: end.utc ?? listing.endUtc,
    registrationUtc: registration,
    registrationDate: signup.day,
    submissionUtc: submission.utc,
    submissionDate: submission.day,
    modelSubmission: modelSubmission,
  );
}

Future<String> _readHtml(HttpClient client, String url) async {
  final request = await client.getUrl(Uri.parse(url));
  request.followRedirects = false;
  final response = await request.close();
  if (response.statusCode != HttpStatus.ok) {
    throw const HttpException('Competition page unavailable');
  }
  final bytes = <int>[];
  await for (final part in response) {
    if (bytes.length + part.length > 2 * 1024 * 1024) {
      throw const FormatException('Competition page too large');
    }
    bytes.addAll(part);
  }
  return utf8.decode(bytes);
}

Future<String> _readPage(String url) async {
  final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
  try {
    return await _readHtml(client, url).timeout(const Duration(seconds: 9));
  } finally {
    client.close(force: true);
  }
}

Future<List<AiContest>> loadContestFeed({
  Future<String> Function(String) readPage = _readPage,
}) async {
  final entries = parseContestFeed(await readPage(contestDirectory));
  final pending = Iterable<int>.generate(
    entries.length,
  ).where((i) => !entries[i].listedClosed).iterator;
  final timer = Stopwatch()..start();
  const budget = Duration(seconds: 10);
  Future<void> readDetails() async {
    while (timer.elapsed < budget && pending.moveNext()) {
      final index = pending.current;
      final entry = entries[index];
      try {
        final source = await readPage(
          entry.url,
        ).timeout(budget - timer.elapsed);
        entries[index] = withContestDetail(entry, source);
      } on IOException {
        continue;
      } on TimeoutException {
        continue;
      } on FormatException {
        continue;
      }
    }
  }

  await Future.wait([readDetails(), readDetails()]);
  return entries;
}

String encodeContestBookmarks(Iterable<AiContest> items) => jsonEncode([
  for (final entry in items)
    {
      'title': entry.title,
      'url': entry.url,
      'summary': entry.summary,
      'listedDate': entry.listedDate,
      'listedClosed': entry.listedClosed,
      'endUtc': entry.endUtc?.toIso8601String(),
      'registrationUtc': entry.registrationUtc?.toIso8601String(),
      'registrationDate': entry.registrationDate,
      'submissionUtc': entry.submissionUtc?.toIso8601String(),
      'submissionDate': entry.submissionDate,
      'modelSubmission': entry.modelSubmission,
    },
]);

List<AiContest> decodeContestBookmarks(String? source) {
  if (source == null) return [];
  final rows = jsonDecode(source);
  if (rows is! List) throw const FormatException('Invalid bookmarks');
  DateTime? utc(Object? value) {
    if (value == null) return null;
    if (value is! String || !value.endsWith('Z')) {
      throw const FormatException('Invalid date');
    }
    return DateTime.parse(value);
  }

  final entries = <AiContest>[];
  for (final row in rows) {
    if (row is! Map ||
        row['title'] is! String ||
        row['summary'] is! String ||
        row['url'] is! String ||
        !_detail.hasMatch(row['url']) ||
        row['listedDate'] is! String ||
        row['listedClosed'] is! bool ||
        (row['registrationDate'] != null &&
            row['registrationDate'] is! String) ||
        (row['submissionDate'] != null && row['submissionDate'] is! String) ||
        (row['modelSubmission'] != null && row['modelSubmission'] is! bool)) {
      throw const FormatException('Invalid bookmark');
    }
    entries.add(
      AiContest(
        url: row['url'],
        title: row['title'],
        summary: row['summary'],
        listedDate: row['listedDate'],
        listedClosed: row['listedClosed'],
        endUtc: utc(row['endUtc']),
        registrationUtc: utc(row['registrationUtc']),
        registrationDate: row['registrationDate'] ?? '',
        submissionUtc: utc(row['submissionUtc']),
        submissionDate: row['submissionDate'] ?? '',
        modelSubmission: row['modelSubmission'] ?? false,
      ),
    );
  }
  return entries;
}
