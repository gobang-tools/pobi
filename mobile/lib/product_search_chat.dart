import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'creator_connection.dart';
import 'desk.dart';
import 'design.dart';
import 'shop_comparison.dart';
import 'shop_companion.dart';

const productSearchTitle = '맥 웹·휴대폰 앱 상품 검색';

/// Null leaves the message for the other chat routes. An empty suggestion
/// still opens the local review, where the owner can type the product name.
String? productSearchSuggestion(String text) {
  final compact = text.replaceAll(RegExp(r'\s+'), '');
  final compactNoEats = compact.replaceAll('쿠팡이츠', '');
  if (RegExp(
    r'쿠팡이츠|배민|배달의민족|요기요|땡겨요|야놀자|여기어때|아고다|트립닷컴|에어비앤비|스카이스캐너|아이허브|29cm|ssg|쓱닷컴|전자랜드|하이마트|당근|번개장터',
    caseSensitive: false,
  ).hasMatch(compact)) {
    return null;
  }
  final mentionsWeb = RegExp('웹|인터넷|텐바이텐').hasMatch(compact);
  final mentionsApp = RegExp('휴대폰|핸드폰|안드로이드|폰|앱|토스쇼핑').hasMatch(compactNoEats) ||
      compactNoEats.contains('쿠팡');
  final action = RegExp(r'(?:을|를)?\s*(?:좀\s*)?(?:찾아|검색해|조회해|비교해)');
  if (!(mentionsWeb && mentionsApp && RegExp('찾|검색|조회|비교').hasMatch(compact))) {
    if (RegExp(r'^상품검색(?:해줘|해주세요|하기)?[.!?]?$').hasMatch(compact)) return '';
    if (RegExp(
      '웹|휴대폰|아이폰|맥에서|토스쇼핑|네이버|인기|순위|오늘상품|공모전|대회|열차|기차|지도|일정|기록|주문|구매|결제|예약|보험|계좌',
    ).hasMatch(compactNoEats) || compactNoEats.contains('쿠팡')) {
      return null;
    }
    final explicit = RegExp(
      r'^(.+?)\s*(?:을|를)?\s*(?:좀\s*)?(?:찾아|검색해|조회해|비교해)(?:줘|주세요|줄래)?[.!?]?$',
    ).firstMatch(text.trim())?[1]?.trim();
    if (explicit == null) return null;
    final product =
        RegExp(r'^(.+?)\s+상품$').firstMatch(explicit)?[1] ??
        RegExp(r'^상품\s+(.+)$').firstMatch(explicit)?[1];
    if (product != null) return canonicalProductQuery(product);
    if (RegExp(
      r'\d+(?:\.\d+)?\s*(?:ml|kg|g|l|밀리리터|리터|킬로그램|그램|개입)(?=$|\s|[×x])',
      caseSensitive: false,
    ).hasMatch(explicit)) {
      return canonicalProductQuery(explicit);
    }
    return null;
  }
  final prefix = RegExp(
    r'^(.+?)(?:,\s*|[을를]\s+)(?=(?:맥|웹|휴대폰|핸드폰|내\s*앱|앱))',
  ).firstMatch(text)?[1]?.trim();
  if (prefix != null &&
      prefix.length <= 64 &&
      !RegExp('맥|웹|휴대폰|앱').hasMatch(prefix)) {
    return prefix;
  }
  final after = text.split(RegExp(r'에서(?:도)?\s*')).last;
  final candidate = action.firstMatch(after);
  if (candidate == null) return '';
  var term = after.substring(0, candidate.start).trim();
  if (term == '' || RegExp('웹|앱|휴대폰|쿠팡|토스쇼핑|텐바이텐').hasMatch(term)) {
    term =
        RegExp(
          r'^(.+?)(?:을|를)\s+(?=맥|웹|휴대폰|폰|앱)',
        ).firstMatch(text)?[1]?.trim() ??
        '';
  }
  return term == '상품' || term.length > 64 ? '' : term;
}

class ProductSearchCard extends StatefulWidget {
  const ProductSearchCard({
    super.key,
    required this.desk,
    required this.suggestion,
  });
  final Desk desk;
  final String suggestion;
  @override
  State<ProductSearchCard> createState() => _ProductSearchCardState();
}

class _ProductSearchCardState extends State<ProductSearchCard>
    with AutomaticKeepAliveClientMixin {
  late final input = TextEditingController(text: widget.suggestion);
  late final owner = (widget.desk.serverHost, widget.desk.deviceId);
  bool get active =>
      mounted &&
      widget.desk.paired &&
      owner == (widget.desk.serverHost, widget.desk.deviceId);
  String? query, requestKey, webError, phoneError;
  Json? web;
  ({String coupang, String toss})? pair;
  Task? coupang, toss;
  // Allow three automatic reads after the initial transient failure.
  static const _readFailureLimit = 4;
  final _readFailures = <String, int>{};
  bool _unreadable(String place) => (_readFailures[place] ?? 0) > 0;
  bool fetchingWeb = false, fetchingPhone = false, closed = false;
  int generation = 0;
  Timer? timer;
  String? _selectedRecord;
  final _recordKeys = {'coupang': GlobalKey(), 'toss': GlobalKey()};

  void _showRecord(String place) {
    final target = _recordKeys[place]?.currentContext;
    if (target == null) return;
    setState(() => _selectedRecord = place);
    Scrollable.ensureVisible(
      target,
      alignment: 0.12,
      duration: MediaQuery.disableAnimationsOf(context)
          ? Duration.zero
          : const Duration(milliseconds: 240),
      curve: Curves.easeOut,
    );
  }

  @override
  bool get wantKeepAlive => true;
  @override
  void dispose() {
    timer?.cancel();
    input.dispose();
    super.dispose();
  }

  void _submit() {
    final term = canonicalProductQuery(input.text);
    if (query != null || !active || term == null) return;
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      query = term;
      requestKey = Desk.key();
    });
    unawaited(_web());
    unawaited(_phone());
  }

  Future<void> _web() async {
    if (!active || fetchingWeb) return;
    final id = generation;
    setState(() {
      fetchingWeb = true;
      webError = null;
    });
    try {
      final reply = await widget.desk.searchProductWeb(query!);
      if (active && generation == id) setState(() => web = reply);
    } on Exception {
      if (active && generation == id) {
        setState(() => webError = '웹 검색 결과를 받지 못했어요.');
      }
    } finally {
      if (active && generation == id) setState(() => fetchingWeb = false);
    }
  }

  Future<({Task? task, int failures})> _read(
    String id,
    Task? previous,
    int failures,
  ) async {
    if (failures >= _readFailureLimit) {
      return (task: previous, failures: failures);
    }
    try {
      return (task: await widget.desk.readProductSearchTask(id), failures: 0);
    } on Exception catch (error) {
      final transient =
          error is SocketException ||
          error is TimeoutException ||
          error is HttpException ||
          (error is Problem &&
              (error.status == 408 ||
                  error.status == 429 ||
                  (error.status ?? 0) >= 500));
      return transient
          ? (task: previous, failures: failures + 1)
          : (task: null, failures: _readFailureLimit);
    }
  }

  Future<void> _phone({bool automatic = false}) async {
    if (!active || fetchingPhone) return;
    final id = generation;
    timer?.cancel();
    setState(() {
      fetchingPhone = true;
      phoneError = null;
    });
    try {
      final ids =
          pair ?? await widget.desk.createProductSearch(requestKey!, query!);
      if (!active || generation != id) return;
      pair = ids;
      final tasks = await Future.wait([
        _read(
          ids.coupang,
          coupang,
          automatic ? _readFailures['coupang'] ?? 0 : 0,
        ),
        _read(ids.toss, toss, automatic ? _readFailures['toss'] ?? 0 : 0),
      ]);
      if (!active || generation != id) return;
      setState(() {
        _readFailures['coupang'] = tasks[0].failures;
        _readFailures['toss'] = tasks[1].failures;
        // Keep the last observations available if this read lost contact.
        // Current state, prices and comparisons still require a fresh task.
        coupang = tasks[0].task;
        toss = tasks[1].task;
      });
      if (tasks.any(
        (read) => read.failures == 0
            ? ['queued', 'running'].contains(read.task?.data['state'])
            : read.failures < _readFailureLimit,
      )) {
        timer = Timer(
          const Duration(seconds: 5),
          () => _phone(automatic: true),
        );
      }
    } on Exception catch (e) {
      if (active && generation == id) {
        setState(() {
          phoneError = '앱 검색 접수를 확인하지 못했어요.';
          if (e is Problem && [400, 409, 410].contains(e.status)) {
            requestKey = Desk.key();
          }
        });
      }
    } finally {
      if (active && generation == id) setState(() => fetchingPhone = false);
    }
  }

  void _newSearch() {
    timer?.cancel();
    setState(() {
      generation++;
      fetchingWeb = fetchingPhone = false;
      query = null;
      requestKey = null;
      web = null;
      pair = null;
      coupang = null;
      toss = null;
      _readFailures.clear();
      _selectedRecord = null;
      webError = null;
      phoneError = null;
    });
  }

  Future<void> _open(String url) async {
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>('openProductSource', url);
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('상품 원문을 열 수 없어요.')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    if (closed) return const Text('상품 검색을 닫았어요.');
    final term = query;
    final heading = Theme.of(
      context,
    ).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold, color: ink);
    if (term == null) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(productSearchTitle, style: heading),
          const SizedBox(height: 8),
          const Text('입력한 검색어를 맥에서 텐바이텐 웹으로 보내고, 집 안드로이드의 쿠팡·토스쇼핑 앱에도 입력해요.'),
          const SizedBox(height: 12),
          TextField(
            key: const ValueKey('product-search-query'),
            controller: input,
            maxLength: 64,
            enableIMEPersonalizedLearning: false,
            autocorrect: false,
            enableSuggestions: false,
            decoration: InputDecoration(
              errorText:
                  input.text.isNotEmpty &&
                      canonicalProductQuery(input.text) == null
                  ? productQueryHelp
                  : null,
              errorMaxLines: 3,
              labelText: '보낼 상품 검색어',
              hintText: '예: 샘물 생수',
              counterText: '',
            ),
            onChanged: (_) => setState(() {}),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            children: [
              FilledButton(
                onPressed: canonicalProductQuery(input.text) == null
                    ? null
                    : _submit,
                child: const Text('검색어 보내기'),
              ),
              TextButton(
                onPressed: () => setState(() => closed = true),
                child: const Text('취소'),
              ),
            ],
          ),
        ],
      );
    }
    final report = productSearchReport(
      term,
      web,
      _unreadable('coupang') ? null : coupang,
      _unreadable('toss') ? null : toss,
    );
    // A disconnected app can still show its last verified receipt. Current
    // prices and comparisons above continue to use fresh observations only.
    final counts = {...report.appResultCounts};
    if ((_unreadable('coupang') && coupang?.state == 'succeeded') ||
        (_unreadable('toss') && toss?.state == 'succeeded')) {
      counts.addAll(
        productSearchReport(
          term,
          null,
          _unreadable('coupang') ? coupang : null,
          _unreadable('toss') ? toss : null,
        ).appResultCounts,
      );
    }
    final records = [
      for (final (index, place, task) in [
        (0, 'coupang', coupang),
        (1, 'toss', toss),
      ])
        (
          index: index,
          place: place,
          task: task,
          stages: task == null
              ? <String>[]
              : verifiedSearchStages(
                  task,
                  place,
                  term,
                  resultCount: counts[place],
                ),
        ),
    ];
    final companions = <Widget>[];
    for (final row in records) {
      final place = row.place, task = row.task, n = row.stages.length;
      final matches =
          task != null &&
          task.data['kind'] == 'android_shop' &&
          task.data['place'] == place &&
          task.data['product_query'] == term;
      final state = matches ? task.state : null;
      final status = switch (state) {
        _ when _unreadable(place) => '응답 미확인',
        _ when pair == null => phoneError == null ? '접수 중' : '접수 미확인',
        'needs_user' => '확인 필요',
        'failed' => '검색 실패',
        'cancelled' => '취소됨',
        'uncertain' => '결과 미확인',
        'waiting_device' => '연결 대기',
        _ when n == 4 => '상품 ${counts[place]}건 읽음',
        _ when n == 3 => '검색 제출됨',
        _ when n == 2 => '검색어 입력됨',
        _ when n == 1 => '앱 화면 확인',
        'queued' || 'running' => '접수됨',
        _ => '근거 미확인',
      };
      companions.add(
        ShopCompanion(
          key: ValueKey('companion-$place'),
          shop: shops[place]!,
          isRabbit: place == 'toss',
          stages: n,
          status: status,
          paused: _unreadable(place) || state != 'succeeded',
          lastObservation: n == 0
              ? '확인된 단계 없음'
              : (_unreadable(place) ||
                    state != 'running' && state != 'succeeded')
              ? '마지막 · ${['앱 화면', '검색어 입력', '검색 제출', '상품 판독'][n - 1]}'
              : '${_stepTime(task!, n - 1)} 확인',
          onTap: () => _showRecord(place),
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('“$term” 검색 결과', style: heading),
        const SizedBox(height: 12),
        Row(
          children: [
            const Icon(
              Icons.phonelink_ring_rounded,
              size: 18,
              color: brandBlue,
            ),
            const SizedBox(width: 6),
            Expanded(child: Text('내 폰의 실행 기록', style: heading)),
          ],
        ),
        const SizedBox(height: 8),
        LayoutBuilder(
          builder: (context, box) {
            final stacked =
                box.maxWidth < 240 ||
                MediaQuery.textScalerOf(context).scale(14) > 21;
            return stacked
                ? Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      companions.first,
                      const SizedBox(height: 8),
                      companions.last,
                    ],
                  )
                : Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(child: companions.first),
                      const SizedBox(width: 8),
                      Expanded(child: companions.last),
                    ],
                  );
          },
        ),
        const Padding(
          padding: EdgeInsets.only(top: 7, bottom: 16),
          child: Text(
            '카드를 누르면 확인한 시각과 작업 내용을 볼 수 있어요.',
            style: TextStyle(color: dim, fontSize: 12),
          ),
        ),
        Text('맥 웹 · $webShop', style: heading),
        Text(webError ?? report.webStatus, style: const TextStyle(color: dim)),
        for (final row in report.items)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SelectableText('${row.name} · ${formatWon(row.won)}원'),
                Text(row.matchReason, style: const TextStyle(color: brandBlue)),
                Text(row.condition, style: const TextStyle(color: dim)),
                TextButton.icon(
                  onPressed: () => _open(row.url),
                  icon: const Icon(Icons.open_in_new, size: 16),
                  label: const Text('상품 원문 열기'),
                ),
              ],
            ),
          ),
        if (webError != null || (web != null && web!['status'] != 'ok'))
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton(
              onPressed: fetchingWeb ? null : _web,
              child: const Text('웹 다시 조회'),
            ),
          ),
        const Divider(),
        Text('집 안드로이드 · 쇼핑 앱', style: heading),
        if (pair == null && phoneError == null) const Text('쿠팡·토스쇼핑에 검색 요청 중…'),
        for (final row in records)
          KeyedSubtree(
            key: _recordKeys[row.place],
            child: _AppSearchProgress(
              key: ValueKey('search-progress-${row.place}'),
              place: row.place,
              query: term,
              selected: row.place == _selectedRecord,
              task: row.task,
              stages: row.stages,
              report: report.apps[row.index],
              resultCount: counts[row.place],
              stale: _unreadable(row.place) && row.task != null,
            ),
          ),
        if (phoneError != null) Text(phoneError!),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: fetchingPhone ? null : _phone,
            icon: const Icon(Icons.refresh, size: 16),
            label: Text(pair == null ? '앱 접수 다시 확인' : '앱 상태 새로고침'),
          ),
        ),
        const Divider(),
        Text('상품 화면에 나온 가격', style: heading),
        if (report.comparison.isEmpty)
          Text(report.comparisonHold ?? '두 출처의 가격을 확인하고 있어요.')
        else
          for (final (index, line) in report.comparison.indexed) ...[
            Text(line),
            TextButton.icon(
              onPressed: () => openCreatorDraft(
                context,
                widget.desk,
                comparison: report.creatorComparisons[index],
              ),
              icon: const Icon(Icons.edit_note),
              label: const Text('이 가격으로 글 만들기'),
            ),
          ],
        const SizedBox(height: 4),
        const Text(
          '배송비와 추가 할인에 따라 결제 금액은 달라질 수 있어요.',
          style: TextStyle(color: dim),
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton(onPressed: _newSearch, child: const Text('새 검색')),
        ),
      ],
    );
  }
}

String _stepTime(Task task, int index) {
  // Each timestamp in this prefix already passed verifiedSearchStages.
  final event = (task.data['search_progress'] as List)[index] as Map;
  final time = DateTime.parse(
    event['at'] as String,
  ).toUtc().add(const Duration(hours: 9));
  return time.toIso8601String().substring(11, 19);
}

class _AppSearchProgress extends StatelessWidget {
  const _AppSearchProgress({
    super.key,
    required this.place,
    required this.query,
    required this.task,
    required this.stages,
    required this.selected,
    required this.report,
    required this.resultCount,
    required this.stale,
  });
  final String place, query, report;
  final Task? task;
  final List<String> stages;
  final int? resultCount;
  final bool stale, selected;

  String _stepLabel(String stage) => switch (stage) {
    'foreground' => '앱 화면 확인됨',
    'query_verified' => '검색어 입력 확인 · $query',
    'submitted' => '검색 제출 확인',
    'results_read' => '상품·표시가 ${resultCount!}건 확인',
    _ => throw StateError('Unknown verified search stage'),
  };

  @override
  Widget build(BuildContext context) {
    final lines = report.split('\n');
    final shop = shops[place]!;
    final status = lines.first.replaceFirst('$shop · ', '');
    final body = lines.skip(1).join('\n');
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border.all(
          color: selected ? brandBlue : line,
          width: selected ? 2 : 1,
        ),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            shop,
            style: const TextStyle(fontWeight: FontWeight.bold, color: ink),
          ),
          Text(
            status,
            style: Theme.of(context).textTheme.bodySmall?.copyWith(color: dim),
          ),
          if (stale) const Text('마지막으로 받은 진행 기록'),
          if (stages.isNotEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 5),
              child: Text(
                '폰에서 확인한 시각 · 한국시간',
                style: TextStyle(color: dim, fontSize: 12),
              ),
            ),
          for (var i = 0; i < stages.length; i++)
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Icon(Icons.check, size: 16, color: brandBlue),
                  const SizedBox(width: 6),
                  Expanded(child: Text(_stepLabel(stages[i]))),
                  const SizedBox(width: 5),
                  Text(
                    _stepTime(task!, i),
                    style: const TextStyle(color: dim, fontSize: 12),
                  ),
                ],
              ),
            ),
          if (body.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: SelectableText(body),
            ),
        ],
      ),
    );
  }
}
