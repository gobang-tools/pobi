import 'desk.dart';

typedef _Match = ({String reason, _Package? comparable});
typedef _Offer = ({String title, String priceText, int won, _Match? match});
typedef _Observation = ({
  String text,
  List<_Offer> offers,
  String? condition,
  String? day,
});

String _fold(String s) => s.toLowerCase().replaceAll(RegExp(r'\s+'), '');

final _timestamp = RegExp(
  r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d{1,6})?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$',
);

// Dart normalizes out-of-range calendar fields. Check the original wall time
// before applying its offset or grouping offers by their Korean calendar day.
DateTime? _observedTime(Object? value, {bool utcOnly = false}) {
  if (value is! String) return null;
  final match = _timestamp.firstMatch(value);
  if (match == null) return null;
  final offset = match[3];
  if (utcOnly && offset != 'Z' && offset != '+00:00') return null;
  final wall = match[1]!;
  final localFields = DateTime.tryParse('${wall}Z');
  if (localFields == null || !localFields.toIso8601String().startsWith(wall)) {
    return null;
  }
  return DateTime.tryParse(value)?.toUtc();
}

String? _recordedKst(Object? time) {
  final utc = _observedTime(time);
  if (utc == null) return null;
  return utc
      .add(const Duration(hours: 9))
      .toIso8601String()
      .substring(0, 16)
      .replaceFirst('T', ' ');
}

const _searchStages = [
  'foreground',
  'query_verified',
  'submitted',
  'results_read',
];
// The worker commits a complete trail and result together. Interrupted tasks
// may retain a defensible prefix even when a later event cannot be verified.
List<String> verifiedSearchStages(
  Task task,
  String place,
  String query, {
  int? resultCount,
}) {
  final data = task.data, events = data['search_progress'];
  if (data['kind'] != 'android_shop' ||
      data['place'] != place ||
      data['product_query'] != query ||
      !shops.containsKey(place) ||
      events is! List ||
      !const {
        'running',
        'needs_user',
        'waiting_device',
        'uncertain',
        'failed',
        'cancelled',
        'succeeded',
      }.contains(data['state'])) {
    return [];
  }
  final succeeded = data['state'] == 'succeeded';
  if (succeeded &&
      (events.length != _searchStages.length ||
          data['detail'] !=
              '지정한 집 안드로이드에서 ‘$query’ 검색 결과의 상품명과 같은 카드에 표시된 가격을 읽었습니다.')) {
    return [];
  }
  final stages = <String>[];
  for (var i = 0; i < events.length && i < _searchStages.length; i++) {
    final event = events[i], stage = _searchStages[i];
    if (event is! Map || event['stage'] != stage) break;
    if (_observedTime(event['at'], utcOnly: true) == null) break;
    if (stage == 'results_read') {
      final count = event['count'];
      if (!succeeded ||
          count is! int ||
          count < 1 ||
          count > 3 ||
          count != resultCount ||
          event.length != 3) {
        break;
      }
    } else if (event.length != 2) {
      break;
    }
    stages.add(stage);
  }
  if (succeeded && stages.length != _searchStages.length) return [];
  return stages;
}

_Observation _status(String text) =>
    (text: text, offers: const [], condition: null, day: null);

_Observation _observe(
  List<String> words,
  Task? task,
  String place, {
  _SearchRequest? request,
}) {
  final productQuery = request?.query;
  final shop = shops[place]!;
  if (task == null) return _status('$shop · 조회 결과 미확인');
  final data = task.data;
  final kind = data['kind'];
  if (data['place'] != place || kind is! String || !isShopTask(kind)) {
    return _status('$shop · 조회 출처 확인 필요');
  }
  if (data['product_query'] != productQuery ||
      (productQuery != null && kind != 'android_shop')) {
    return _status('$shop · 검색 요청 일치 여부 확인 필요');
  }
  final time = _recordedKst(data['updated_at']);
  final when = time == null ? '기록 시각 미확인' : '$time KST 기록';
  if (data['state'] != 'succeeded') {
    final state = data['state'];
    if (request != null) {
      final status = switch (state) {
        'running' => '작업 접수됨',
        'needs_user' => '중단 · 확인 필요',
        'failed' => '검색 실패',
        _ => stateLabels[state] ?? '상태 확인 필요',
      };
      final detail = _searchGuidance(shop, state, data['detail']);
      return _status(
        '$shop · $status · $when${detail.isEmpty ? '' : '\n$detail'}',
      );
    }
    return _status('$shop · ${stateLabels[state] ?? '상태 확인 필요'} · $when');
  }
  final invalid = _status('$shop · 결과 형식 또는 출처 확인 필요 · $when');
  final progress = data['search_progress'];
  if (request != null && progress != null && progress is! List) return invalid;
  final result = data['result'];
  if (result is! String || result.length > 480) return invalid;
  final lines = result.split('\n');
  if (lines.length < 2 || lines.length > 4) return invalid;
  final header = lines.first.split(' · ');
  final category = productQuery == null ? '오늘 상품' : '상품 검색';
  if (header.length != 3 || header.first != '$shop $category') return invalid;
  final origin = header[1];
  final manual = origin == '사용자 확인';
  if (manual && productQuery != null) return invalid;
  if (!manual && (origin != '집 안드로이드' || kind != 'android_shop')) {
    return invalid;
  }
  final condition = header.last;
  if (condition != '화면 표시가' &&
      !(condition == '와우회원 표시가' && !manual && place == 'coupang')) {
    return invalid;
  }
  final matches = <_Offer>[];
  for (final line in lines.skip(1)) {
    final row = RegExp(
      r'^(.{2,80}) · ([1-9]\d{0,2}(?:,\d{3}){0,2})원$',
    ).firstMatch(line);
    if (row == null) return invalid;
    final title = row[1]!;
    final priceText = row[2]!;
    final won = int.parse(priceText.replaceAll(',', ''));
    if (won > 99999999) return invalid;
    final foldedTitle = _fold(title);
    if (productQuery != null ||
        (words.isNotEmpty && words.every(foldedTitle.contains))) {
      matches.add((
        title: title,
        priceText: priceText,
        won: won,
        match: request?.classify(title),
      ));
    }
  }
  if (request != null &&
      progress is List &&
      progress.isNotEmpty &&
      verifiedSearchStages(
        task,
        place,
        request.query,
        resultCount: matches.length,
      ).isEmpty) {
    return invalid;
  }
  final how = manual ? '$origin (${destinations[kind]})' : origin;
  final description = [
    '$shop · $how · $condition · $when',
    if (matches.isEmpty) '읽은 상품에서 검색어를 찾지 못했어요.',
    for (final m in matches) ...[
      '${m.title} · ${m.priceText}원',
      if (m.match != null) m.match!.reason,
    ],
  ].join('\n');
  return (
    text: description,
    offers: matches,
    condition: condition,
    day: time?.substring(0, 10),
  );
}

// Only show a handoff that the worker can produce for this shop and state.
String _searchGuidance(String shop, Object? state, Object? detail) {
  const device = '허용한 집 안드로이드 한 대만 USB로 연결하고 디버깅 권한을 확인해 주세요.';
  if (state == 'waiting_device') return detail == device ? device : '';
  if (state != 'needs_user') return '';
  for (final message in [
    '집 안드로이드 잠금을 풀고 작업함에서 이어 주세요.',
    '지정한 안드로이드에 포비가 열려 있습니다. 그 폰에서 홈으로 이동한 뒤 이어 주세요.',
  ]) {
    if (detail == message) return message;
  }
  for (final reason in [
    '현재 작업의 쇼핑 화면을 계속 확인할 수 없습니다.',
    '쇼핑 앱을 여는 데 필요한 화면을 확인하지 못했습니다.',
    '지정한 기기에서 쇼핑 앱을 열 수 없습니다.',
    '지정한 기기의 쇼핑 판독기를 확인할 수 없습니다.',
    '상품 검색칸이나 검색 실행을 확인하지 못했습니다.',
    '검색어와 일치하는 결과 구역에서 상품명과 표시 가격을 함께 확인하지 못했습니다.',
    '인증·주문 또는 금융 화면이 열려 상품 검색을 중단했습니다.',
    if (shop == '토스쇼핑') '집 안드로이드에서 토스 쇼핑 탭이 선택된 화면을 확인하지 못했습니다.',
  ]) {
    final message = '$reason 지정한 집 안드로이드에서 $shop 상품 검색 화면을 확인한 뒤 이어해 주세요.';
    if (detail == message) return message;
  }
  return '작업함에서 $shop 상품 검색 화면을 확인한 뒤 이어 주세요.';
}

// A single size followed by a single, explicit count. Keep the whole
// remaining name, including variety and options, as the item identity.
const _nameToken = r'[가-힣a-z0-9]+(?:[.-][가-힣a-z0-9]+)*';
const _productName = '^(?<name>$_nameToken(?: +$_nameToken)*?)[ ,]+';
const _sizeText =
    r'(?<amount>\d{1,6}(?:\.\d{1,3})?)\s*'
    r'(?<unit>ml|밀리리터|l|리터|kg|킬로그램|g|그램)';
const _countText =
    r'(?:(?<times>[x×])\s*|,\s*)?(?<count>[1-9]\d{0,3})\s*'
    r'(?<pack>개입|개|입|병|팩|캔|봉)?(?:\s*(?:묶음|세트|들이))?';
final _sized = RegExp(
  _productName + _sizeText + r'(?:\s*' + _countText + r')?$',
  caseSensitive: false,
);
final _countOnly = RegExp(
  _productName + _countText + r'$',
  caseSensitive: false,
);
final _ambiguous = RegExp(
  r'합계|합산|총|증정|랜덤|혼합|택일|택.*종|선택|배송|할인|특가|쿠폰|회원|카드가|적립|조건부|부터',
);

// Do not absorb a second pack specification into a numeric brand or model.
final _embeddedPack = RegExp(
  r'(?:^|[ .-])\d+\s*(?:ml|밀리리터|l|리터|kg|킬로그램|g|그램|개입|개|입|병|팩|캔|봉)(?=[ .-]|$)',
);

typedef _Size = ({int amount, bool volume});
typedef _Count = ({int amount, String unit});
typedef _Specification = ({String name, _Size? size, _Count? count});
typedef _Package = ({String name, _Size size, _Count count});

const _spokenCounts = {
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
  '열한': 11,
  '열두': 12,
  '열세': 13,
  '열네': 14,
  '스무': 20,
};
final _spokenCount = RegExp(
  '(${_spokenCounts.keys.join('|')})\\s*(?=(?:개입|개|입|병|팩|캔|봉)(?:\\s*(?:묶음|세트|들이))?\$)',
);
String _numericCount(String text) => text.trim().replaceFirstMapped(
  _spokenCount,
  (m) => '${_spokenCounts[m[1]]}',
);

_Size? _parseSize(String amount, String unit) {
  final parts = amount.split('.');
  final fraction = parts.length == 2 ? parts.last.padRight(3, '0') : '000';
  final milli = int.parse(parts.first) * 1000 + int.parse(fraction);
  if (milli == 0) return null;
  final large = const {'l', '리터', 'kg', '킬로그램'}.contains(unit);
  final volume = const {'l', '리터', 'ml', '밀리리터'}.contains(unit);
  return (amount: large ? milli * 1000 : milli, volume: volume);
}

_Specification? _specification(String text) {
  final numeric = _numericCount(text).toLowerCase();
  final sized = _sized.firstMatch(numeric);
  final match = sized ?? _countOnly.firstMatch(numeric);
  if (match == null) return null;
  final name = match.namedGroup('name')!;
  if (_ambiguous.hasMatch(name) || _embeddedPack.hasMatch(name)) return null;
  final size = sized == null
      ? null
      : _parseSize(sized.namedGroup('amount')!, sized.namedGroup('unit')!);
  if (sized != null && size == null) return null;
  _Count? count;
  final amount = match.namedGroup('count');
  if (amount != null) {
    final unit = match.namedGroup('pack');
    if (unit == null && match.namedGroup('times') == null) return null;
    count = (
      amount: int.parse(amount),
      unit: unit == null || const {'개', '개입', '입'}.contains(unit) ? '개' : unit,
    );
  }
  return (name: name, size: size, count: count);
}

// Keep separate numeric identifiers distinct while tolerating spacing in words.
String _identity(String name) =>
    name.split(RegExp(r'(?<=\d)\s+(?=\d)')).map(_fold).join(' ');

_Package? _complete(_Specification? spec) =>
    spec?.size != null && spec?.count != null
    ? (name: _identity(spec!.name), size: spec.size!, count: spec.count!)
    : null;

String _comparison(_Observation a, _Observation b) {
  final first = a.offers.singleOrNull, second = b.offers.singleOrNull;
  if (first == null || second == null) {
    return '비교 보류 · 두 쇼핑몰에서 검색어에 맞는 상품을 하나씩 확인해야 해요.';
  }
  if (a.condition != b.condition) {
    return '비교 보류 · 한쪽에만 와우회원 가격 조건이 표시돼 있어요.';
  }
  if (a.day == null || a.day != b.day) {
    return '비교 보류 · 같은 날짜에 기록한 가격인지 확인해야 해요.';
  }
  final package = _complete(_specification(first.title));
  if (package == null || package != _complete(_specification(second.title))) {
    return '비교 보류 · 상품명과 옵션, 낱개 용량·중량, 묶음 수량이 모두 일치하는지 확인해야 해요.';
  }
  final difference = (first.won - second.won).abs();
  if (difference == 0) return '기록된 두 화면의 표시가가 같아요.';
  final price = difference.toString().replaceAllMapped(
    RegExp(r'\B(?=(\d{3})+(?!\d))'),
    (_) => ',',
  );
  return '기록된 화면 표시가는 ${first.won < second.won ? '쿠팡' : '토스쇼핑'}이 $price원 낮아요.';
}

String compareShopTasks(String keyword, Task? coupang, Task? toss) {
  final query = keyword
      .toLowerCase()
      .split(RegExp(r'\s+'))
      .where((word) => word.isNotEmpty)
      .toList();
  final a = _observe(query, coupang, 'coupang'),
      b = _observe(query, toss, 'toss');
  return [
    _comparison(a, b),
    a.text,
    b.text,
    '배송비와 추가 회원·쿠폰 할인은 미확인이라 최종 결제 금액은 알 수 없어요.',
  ].join('\n\n');
}

typedef WebProduct = ({
  String name,
  int won,
  String condition,
  String url,
  String matchReason,
});
String formatWon(int won) => won.toString().replaceAllMapped(
  RegExp(r'\B(?=(\d{3})+(?!\d))'),
  (_) => ',',
);
const webShop = '텐바이텐';
final _webProductUrl = RegExp(
  r'^https://www\.10x10\.co\.kr/shopping/category_prd\.asp\?itemid=[1-9][0-9]{0,9}$',
);

const _webComparablePrice = '상품 상세 표시가 · 옵션별 가격, 쿠폰 적용 조건과 배송비는 판매 페이지에서 확인';

String _displaySize(_Size p) {
  final large = p.amount >= 1000000 && p.amount % 1000 == 0;
  final divisor = large ? 1000000 : 1000;
  final number = p.amount % divisor == 0
      ? '${p.amount ~/ divisor}'
      : '${p.amount / divisor}';
  return '$number${p.volume ? (large ? 'L' : 'ml') : (large ? 'kg' : 'g')}';
}

class _SearchRequest {
  final String query;
  late final spec = _specification(query);
  late final words = (spec?.name ?? query)
      .toLowerCase()
      .split(RegExp(r'\s+'))
      .where((w) => w.isNotEmpty)
      .toList();

  _SearchRequest(this.query);

  _Match classify(String title, {bool comparablePrice = true}) {
    final description = _specification(title);
    final candidate = _complete(description);
    final folded = _fold(title);
    final missing = words.where((word) {
      if (RegExp(r'\d').hasMatch(word)) {
        return !RegExp(
          '(?<![a-z0-9.])${RegExp.escape(word)}(?![a-z0-9.])',
          caseSensitive: false,
        ).hasMatch(title);
      }
      return !folded.contains(word);
    }).toList();
    if (words.isEmpty || missing.isNotEmpty) {
      final related = missing.length < words.length;
      return (
        reason: related ? '연관 상품 · 상품명에 “${missing.first}” 없음' : '검색어 불일치',
        comparable: null,
      );
    }
    if (_ambiguous.hasMatch(title) || title.contains('옵션')) {
      return (reason: '옵션 확인 필요 · 상품 구성이나 표시가 조건을 확인해 주세요', comparable: null);
    }
    // A requested noun inside an accessory name (e.g. 세제용 공병) cannot
    // establish the product type, even if the listed sizes and counts match.
    final noun = words.last;
    if (RegExp(
          '${RegExp.escape(noun)}(?:용|\\s*전용)',
        ).hasMatch(title.toLowerCase()) ||
        (candidate != null &&
            RegExp(r'^[가-힣a-z]+$').hasMatch(noun) &&
            !candidate.name.endsWith(noun))) {
      return (reason: '연관 상품 · 요청한 품목과 상품명이 달라요', comparable: null);
    }
    final requestedSize = spec?.size, requestedCount = spec?.count;
    final size = description?.size, count = description?.count;
    if (spec != null &&
        description != null &&
        !_identity(description.name).endsWith(_identity(spec!.name))) {
      return (reason: '검색어 일치 · 상품명과 옵션 확인 필요', comparable: null);
    }
    if (requestedSize != null && size != null && size != requestedSize) {
      return (
        reason:
            '용량·중량 다름 · 요청 ${_displaySize(requestedSize)} / 상품 ${_displaySize(size)}',
        comparable: null,
      );
    }
    if (requestedCount != null && count != null && count != requestedCount) {
      final label = requestedCount.amount != count.amount
          ? '수량 다름'
          : '포장 단위 다름';
      return (
        reason:
            '$label · 요청 ${requestedCount.amount}${requestedCount.unit} / 상품 ${count.amount}${count.unit}',
        comparable: null,
      );
    }
    if (candidate == null) {
      return (reason: '규격 미확인 · 낱개 용량·중량과 묶음 수량을 확인해 주세요', comparable: null);
    }
    if (!comparablePrice) {
      return (reason: '가격 조건 확인 필요 · 옵션별 표시가를 확인해 주세요', comparable: null);
    }
    final reason = switch ((requestedSize, requestedCount)) {
      (null, null) => '검색어 일치 · 요청 규격 미지정',
      (null, _) => '요청 수량 일치 · 용량·중량 미지정',
      (_, null) => '요청 용량·중량 일치 · 묶음 수량 미지정',
      _ => '요청 규격 일치',
    };
    return (reason: reason, comparable: candidate);
  }
}

typedef _TaggedOffer = ({
  String? url,
  String source,
  String title,
  _Package pack,
  int won,
  String day,
  String condition,
});

({
  String webStatus,
  List<WebProduct> items,
  List<String> apps,
  Map<String, int> appResultCounts,
  List<String> comparison,
  List<Json> creatorComparisons,
  String? comparisonHold,
})
productSearchReport(String query, Json? web, Task? coupang, Task? toss) {
  final request = _SearchRequest(query);
  final items = <WebProduct>[], offers = <_TaggedOffer>[];
  final exclusions = <String>{};
  final webTime = _recordedKst(web?['searched_at']);
  String webStatus = '응답 대기 중';
  if (web != null) {
    webStatus = '검색 결과 확인 불가';
    final rows = web['items'];
    if (web['source'] == webShop &&
        webTime != null &&
        rows is List &&
        rows.length <= 5) {
      if (web['status'] == 'empty' && rows.isEmpty) {
        webStatus = '검색 결과 없음 · $webTime KST';
      }
      if (web['status'] == 'unavailable') webStatus = '조회할 수 없음 · $webTime KST';
      if (web['status'] == 'ok' && rows.isNotEmpty) {
        for (final row in rows.whereType<Map>()) {
          final name = row['name'],
              price = row['price'],
              condition = row['condition'],
              url = row['url'];
          if (name is! String ||
              name.trim().isEmpty ||
              name.length > 200 ||
              price is! int ||
              price < 1 ||
              price > 999999999 ||
              condition is! String ||
              condition.trim().isEmpty ||
              condition.length > 150 ||
              url is! String ||
              !_webProductUrl.hasMatch(url)) {
            continue;
          }
          final match = request.classify(
            name,
            comparablePrice: condition == _webComparablePrice,
          );
          items.add((
            name: name,
            won: price,
            condition: condition,
            url: url,
            matchReason: match.reason,
          ));
          final pack = match.comparable;
          if (pack == null) {
            exclusions.add(match.reason);
          } else {
            offers.add((
              source: webShop,
              url: url,
              title: name,
              pack: pack,
              won: price,
              day: webTime.substring(0, 10),
              condition: '화면 표시가',
            ));
          }
        }
        if (items.isNotEmpty) webStatus = '$webTime KST';
      }
    }
  }
  final apps = <String>[];
  final appResultCounts = <String, int>{};
  for (final (place, task) in [('coupang', coupang), ('toss', toss)]) {
    final seen = _observe(request.words, task, place, request: request);
    apps.add(seen.text);
    if (seen.offers.isNotEmpty) appResultCounts[place] = seen.offers.length;
    for (final row in seen.offers) {
      final match = row.match!;
      final pack = match.comparable;
      if (pack == null) {
        exclusions.add(match.reason);
      } else if (seen.day == null || seen.condition == null) {
        exclusions.add('표시가 조건 또는 기록 날짜(KST) 미확인');
      } else {
        offers.add((
          source: shops[place]!,
          url: null,
          title: row.title,
          pack: pack,
          won: row.won,
          day: seen.day!,
          condition: seen.condition!,
        ));
      }
    }
  }
  final comparison = <String>[];
  final creatorComparisons = <Json>[];
  final blockers = <String>{};
  for (final pack in offers.map((o) => o.pack).toSet()) {
    final matches = offers.where((o) => o.pack == pack).toList();
    final unique = matches
        .where((o) => matches.where((v) => v.source == o.source).length == 1)
        .toList();
    if (matches.length > unique.length) {
      blockers.add('같은 판매처에 동일 규격 상품이 여러 건 있어 표시가 하나를 고를 수 없어요.');
    }
    for (var i = 0; i < unique.length; i++) {
      for (var j = i + 1; j < unique.length; j++) {
        final a = unique[i], b = unique[j];
        if (a.day != b.day) blockers.add('같은 상품의 표시가 기록 날짜(KST)가 달라요.');
        if (a.condition != b.condition) {
          blockers.add('같은 상품에 회원가와 일반 표시가가 섞여 있어요.');
        }
        if (a.day != b.day || a.condition != b.condition) continue;
        final diff = (a.won - b.won).abs();
        final sourceA = a.won <= b.won ? a.source : b.source,
            sourceB = a.won <= b.won ? b.source : a.source;
        final difference = diff == 0
            ? '$sourceA · $sourceB 표시가가 같아요.'
            : '$sourceA 표시가가 $sourceB보다 ${formatWon(diff)}원 낮아요.';
        comparison.add('${a.title}\n$difference');
        creatorComparisons.add({
          'title': a.title,
          'day': a.day,
          'first': {
            'source': a.source,
            'price': a.won,
            if (a.url != null) 'url': a.url,
          },
          'second': {
            'source': b.source,
            'price': b.won,
            if (b.url != null) 'url': b.url,
          },
        });
      }
    }
  }
  final String? comparisonHold;
  if (comparison.isNotEmpty) {
    comparisonHold = null;
  } else {
    if (blockers.isEmpty) {
      blockers.add(switch (offers.map((o) => o.source).toSet().length) {
        0 => '요청에 맞는 상품의 규격과 표시가를 확인한 판매처가 없어요.',
        1 => '요청에 맞는 규격과 표시가를 확인한 판매처가 한 곳뿐이에요.',
        _ => '판매처 간 상품명·옵션·규격이 같은 상품을 확인하지 못했어요.',
      });
    }
    final observed = exclusions.isEmpty ? '' : '\n${exclusions.first}';
    comparisonHold = '비교 보류 · ${blockers.join(' ')}$observed';
  }
  return (
    webStatus: webStatus,
    items: items,
    apps: apps,
    appResultCounts: appResultCounts,
    comparison: comparison,
    creatorComparisons: creatorComparisons,
    comparisonHold: comparisonHold,
  );
}
