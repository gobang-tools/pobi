import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/contest_feed.dart';

const gemsPath = '/competitions/306/competition-doe-gems/';
const wildUrl =
    'https://platform.k12-ai-infrastructure.org/competitions/4/literacy-speech-modeling/';

String row(String name, String href, String end, {bool closed = false}) =>
    '''
<div class="panel-container ${closed ? 'completed-comp' : 'active-comp'} prize-comp">
<h3 class="panel-competition-title"><a href="$href">$name</a></h3>
<div class="row-description"><p>Predict a value. <span class="d-none">#Science</span></p></div>
<span class="end-date" $end</span></div>''';

String feed(String active, [String closed = '']) =>
    '<section id="prize"><div id="active_competitions">$active</div></section>'
    '<section id="completed"><div id="completed_competitions">$closed</div></section>';

void main() {
  test(
    'a phased event keeps its published model deadline after its countdown banner has disappeared',
    () {
      final listing = parseContestFeed(
        feed(
          row(
            'Wild',
            wildUrl,
            'title="Feb. 8, 2027, 11:59 p.m. UTC">weeks left',
          ),
        ),
      ).single;
      final event = withContestDetail(
        listing,
        """
      <pre class="mermaid">section Phase 1
        Model submission window :phase1, 2026-11-19, 2027-01-19
        section Phase 2
        Write-up window :phase2, 2027-01-20, 2027-02-08</pre>
      <p>Registration, team formation, and team mergers close when Phase 1 closes, on January 19, 2027 at 23:59:59 UTC.</p>""",
      );
      expect(
        event.deadlineLines,
        contains('모델 제출 마감  2027.01.20 08:59:59 KST'),
      );
      expect(event.status(DateTime.utc(2027, 1, 20)), '모델 제출 마감');
    },
  );

  test(
    'both official hosts get detail lookups with at most two concurrent requests, skipping archives',
    () async {
      final directory = feed(
        row('GEMS', gemsPath, '>') +
            List.generate(
              4,
              (i) => row(
                'External $i',
                'https://platform.k12-ai-infrastructure.org/competitions/${i + 1}/sample/',
                '>',
              ),
            ).join(),
        row('Archived', '/competitions/111/past/', '>', closed: true),
      );
      var concurrent = 0, maxConcurrent = 0;
      final calls = <String>[];
      final events = await loadContestFeed(
        readPage: (url) async {
          if (url == contestDirectory) return directory;
          calls.add(url);
          concurrent++;
          if (concurrent > maxConcurrent) maxConcurrent = concurrent;
          await Future<void>.delayed(const Duration(milliseconds: 5));
          concurrent--;
          if (url.contains('/2/sample')) {
            throw const FormatException('bad detail');
          }
          return '<h5>Submission Deadline:</h5><h3>Dec. 6, 2026, 10 p.m. UTC</h3>';
        },
      );
      expect(calls, contains('https://www.drivendata.org$gemsPath'));
      expect(calls.length, 5);
      expect(maxConcurrent, lessThanOrEqualTo(2));
      expect(
        events.first.deadlineLines,
        contains('제출 마감  2026.12.07 07:00 KST'),
      );
      expect(events[2].deadlineLines.single, '마감 일정은 원문에서 확인해 주세요.');
      expect(events.last.listedClosed, isTrue);
    },
  );

  test(
    'explicit submission and registration dates remain distinct from the final end',
    () {
      final listing = parseContestFeed(
        feed(
          row(
            'Staged',
            gemsPath,
            'title="Dec. 20, 2026, 10 p.m. UTC">weeks left',
          ),
        ),
      ).single;
      for (final label in ['Submission Deadline', 'Deadline for submissions']) {
        final event = withContestDetail(
          listing,
          '''
        <dl><dt>Registration deadline</dt><dd>Dec. 2, 2026, 10 p.m. UTC</dd></dl>
        <table><tr><th>$label:</th><td>Dec. 6, 2026, 10 p.m. UTC</td></tr></table>''',
        );
        expect(
          event.deadlineLines,
          containsAllInOrder([
            '참가 접수 마감  2026.12.03 07:00 KST',
            '제출 마감  2026.12.07 07:00 KST',
            '대회 종료  2026.12.21 07:00 KST',
          ]),
        );
        expect(event.status(DateTime.utc(2026, 12, 1)), '접수 D-2');
        expect(event.status(DateTime.utc(2026, 12, 2, 22)), '접수 마감 · 제출 D-4');
        expect(
          event.status(DateTime.utc(2026, 12, 6, 21, 59, 59)),
          '접수 마감 · 오늘 제출 마감',
        );
        expect(event.status(DateTime.utc(2026, 12, 6, 22)), '제출 마감');
        expect(event.isClosed(DateTime.utc(2026, 12, 6, 22)), isFalse);
        expect(event.status(DateTime.utc(2026, 12, 20, 22)), '종료');
        expect(
          decodeContestBookmarks(
            encodeContestBookmarks([event]),
          ).single.deadlineLines,
          event.deadlineLines,
        );
      }
    },
  );

  test(
    'K12 model submission has its own banner and a date-only cutoff cannot imply a future submission',
    () {
      final listing = parseContestFeed(
        feed(
          row(
            'Wild',
            wildUrl,
            'title="Feb. 8, 2027, 11:59 p.m. UTC">weeks left',
          ),
        ),
      ).single;
      final model = withContestDetail(
        listing,
        '''
      <span class="end-date" title="Jan. 19, 2027, 11:59 p.m. UTC">7 weeks left model submissions</span>''',
      );
      expect(model.deadlineLines, contains('모델 제출 마감  2027.01.20 08:59 KST'));
      expect(model.status(DateTime.utc(2027, 1, 21)), '모델 제출 마감');
      final uncertain = withContestDetail(
        listing,
        '<p><strong>Submission deadline:</strong> Feb 1, 2027</p>',
      );
      expect(
        uncertain.deadlineLines,
        contains('제출 마감  2027.02.01 (원문 날짜 · 시간대 미표기)'),
      );
      expect(uncertain.status(DateTime.utc(2027, 2, 2)), '제출 시각 확인');
      final legacy = decodeContestBookmarks(
        '[{"title":"Old","summary":"","url":"$wildUrl","listedClosed":false,"listedDate":"","endUtc":"2027-02-08T23:59:00.000Z","registrationUtc":null}]',
      ).single;
      expect(legacy.deadlineLines, ['대회 종료  2027.02.09 08:59 KST']);
    },
  );
  test(
    'the completed archive is authoritative even without a status styling class',
    () {
      final archived = row(
        'Archived model',
        gemsPath,
        '>sep 2026',
        closed: true,
      ).replaceFirst('completed-comp', '');
      final entry = parseContestFeed(feed('', archived)).single;
      expect(entry.isClosed(DateTime.utc(2026, 11)), isTrue);
    },
  );

  test(
    'model competition list excludes concept contests and practice listings',
    () {
      final concept =
          row(
            'Visualization idea',
            '/competitions/7/visualization/',
            '>',
          ).replaceFirst(
            '<h3',
            '<span class="badge">CONCEPT COMPETITION</span><h3',
          );
      final practice =
          '<section id="practice">${row('Training', '/competitions/8/practice/', '>')}</section>';
      final result = parseContestFeed(
        feed(row('GEMS', gemsPath, '>') + concept) + practice,
      );
      expect(result.map((e) => e.title), ['GEMS']);
    },
  );

  test(
    'official UTC end uses the KST calendar and flips at the exact instant',
    () {
      final contest = parseContestFeed(
        feed(
          row(
            'GEMS',
            gemsPath,
            'title="Dec. 3, 2026, 10 p.m. UTC">1 week left',
          ),
        ),
      ).single;
      expect(contest.url, 'https://www.drivendata.org$gemsPath');
      expect(contest.summary, 'Predict a value.');
      expect(contest.endUtc, DateTime.utc(2026, 12, 3, 22));
      expect(contest.deadlineLines, contains('대회 종료  2026.12.04 07:00 KST'));
      expect(contest.status(DateTime.utc(2026, 12, 3, 14, 59)), '종료 D-1');
      expect(contest.status(DateTime.utc(2026, 12, 3, 21, 59, 59)), '오늘 종료');
      expect(contest.isClosed(DateTime.utc(2026, 12, 3, 22)), isTrue);
    },
  );

  test('date-only, unknown, closed dates preserve source precision', () {
    final entries = parseContestFeed(
      feed(
        row('Wild Features', wildUrl, '>Until Feb 8, 2027') +
            row(
              'Unknown',
              gemsPath,
              'title="Feb. 31, 2027, 8 p.m. UTC">1 week left',
            ),
        row(
          'Past',
          '/competitions/311/dat-parkinsons-challenge/',
          '>sep 2026',
          closed: true,
        ),
      ),
    );
    expect(entries[0].endUtc, isNull);
    expect(
      entries[0].deadlineLines.single,
      '대회 종료  2027.02.08 (원문 날짜 · 시간대 미표기)',
    );
    expect(entries[1].deadlineLines.single, '마감 일정은 원문에서 확인해 주세요.');
    expect(entries[2].isClosed(DateTime.utc(2020)), isTrue);
    expect(entries[2].deadlineLines.single, '대회 종료  2026.09 (원문 기준)');
  });

  test(
    'registration cutoff and final event end are distinct, preserving verified seconds',
    () {
      final listing = parseContestFeed(
        feed(row('Wild Features', wildUrl, '>Until Feb 8, 2027')),
      ).single;
      final contest = withContestDetail(
        listing,
        '''
<div class="signup-deadline">Signups close <span>Jan 19, 2027, 23:59 UTC</span></div>
<table><tr><td><h5>Competition End Date:</h5><h3>Feb. 8, 2027, 11:59 p.m. UTC</h3></td></tr></table>
<h4>Teams and registration</h4><p>Registration, team formation, and team mergers close when Phase 1 closes, on January 19, 2027 at 23:59:59 UTC.</p>''',
      );
      expect(contest.registrationUtc, DateTime.utc(2027, 1, 19, 23, 59, 59));
      expect(contest.status(DateTime.utc(2027, 1, 19, 23, 59, 58)), '오늘 접수 마감');
      expect(contest.status(DateTime.utc(2027, 1, 19, 23, 59, 59)), '접수 마감');
      expect(contest.isClosed(DateTime.utc(2027, 1, 20)), isFalse);
      expect(contest.deadlineLines, contains('대회 종료  2027.02.09 08:59 KST'));
      expect(contest.isClosed(DateTime.utc(2027, 2, 9)), isTrue);
    },
  );

  test(
    'rejects untrusted destinations, duplicate rows, and unexpected page layouts',
    () {
      final entries = parseContestFeed(
        feed(
          [
            gemsPath,
            gemsPath,
            'https://evil.example$gemsPath',
            'https://user@www.drivendata.org$gemsPath',
            'https://www.drivendata.org:444$gemsPath',
            '$gemsPath?next=x',
            '$gemsPath#part',
            '/login/',
            'https://www.drivendata.org/competitions/1/name%2F/',
          ].map((url) => row('GEMS', url, '>')).join(),
        ),
      );
      expect(entries.length, 1);
      expect(
        () => parseContestFeed('<h1>Access denied</h1>'),
        throwsFormatException,
      );
      expect(
        () => parseContestFeed(
          feed('<div class="panel-container active-comp">broken</div>'),
        ),
        throwsFormatException,
      );
      expect(parseContestFeed(feed('')), isEmpty);
    },
  );

  test(
    'bookmarked public records round trip; malformed saved data is identified',
    () {
      final entry = parseContestFeed(feed(row('GEMS', gemsPath, '>'))).single;
      final saved = decodeContestBookmarks(
        encodeContestBookmarks([entry]),
      ).single;
      expect(saved.title, entry.title);
      expect(saved.url, entry.url);
      expect(decodeContestBookmarks(null), isEmpty);
      expect(
        () => decodeContestBookmarks('{"bad":true}'),
        throwsFormatException,
      );
      expect(() => decodeContestBookmarks('[{}]'), throwsFormatException);
    },
  );
}
