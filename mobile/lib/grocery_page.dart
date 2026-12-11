import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'design.dart';
import 'desk.dart';
import 'grocery_import.dart';
import 'grocery_repeat.dart';
import 'grocery_said_items.dart';
import 'shop_comparison.dart' show formatWon;

part 'grocery_forms.dart';

const _stores = {'coupang': '쿠팡', 'kurly': '컬리', 'naver': '네이버'};
const _orderStates = {
  'paid': '결제 완료',
  'delivered': '배송 완료',
  'cancelled': '주문 취소',
  'returned': '반품',
};

String _won(Object? n) => n is int ? '${formatWon(n)}원' : '미확인';
String _delta(Object? n) {
  if (n is! int) return '미확인';
  if (n == 0) return '0원';
  return '${n > 0 ? '+' : '-'}${formatWon(n.abs())}원';
}

int? _measured(Json b) =>
    b['actual']?['status'] == 'delivered' ? b['actual_saving'] as int? : null;

String _historyStatus(Json basket) {
  final actual = basket['actual'];
  if (actual == null) return '견적 비교 중';
  final state = actual['status'];
  final label = _orderStates[state];
  return state == 'cancelled' || state == 'returned'
      ? '$label · 집계 제외'
      : '$label · 실제 차액 ${_delta(_measured(basket))}';
}

String _two(int n) => n.toString().padLeft(2, '0');
String _dateLabel(DateTime wall, {bool seconds = false}) =>
    '${wall.year}-${_two(wall.month)}-${_two(wall.day)} ${_two(wall.hour)}:${_two(wall.minute)}${seconds ? ':${_two(wall.second)}' : ''}';
String _kst(Object? iso, {bool precise = false}) {
  final value = iso is String ? DateTime.tryParse(iso) : null;
  return value == null
      ? ''
      : _dateLabel(
          value.toUtc().add(const Duration(hours: 9)),
          seconds:
              precise &&
              (value.second != 0 ||
                  value.millisecond != 0 ||
                  value.microsecond != 0),
        );
}

String _error(Object e) => e is Problem ? e.message : '맥에 연결한 뒤 다시 시도해 주세요.';

class GroceryPage extends StatelessWidget {
  const GroceryPage({
    super.key,
    required this.desk,
    this.repeat,
    this.saidItems = const [],
    this.initialBasketId,
    this.onBasketCreated,
  });
  final GroceryRepeatRequest? repeat;
  final List<Json> saidItems;
  final String? initialBasketId;
  final ValueChanged<String>? onBasketCreated;
  final Desk desk;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: desk,
    builder: (_, _) => desk.paired
        ? _BasketBook(
            key: ValueKey((desk, desk.serverHost, desk.deviceId)),
            desk: desk,
            repeat: repeat,
            saidItems: saidItems,
            initialBasketId: initialBasketId,
            onBasketCreated: onBasketCreated,
          )
        : Scaffold(
            appBar: AppBar(title: const Text('우리 집 장보기')),
            body: const Padding(
              padding: EdgeInsets.all(20),
              child: Note('홈에서 내 맥을 연결하면 우리 집 장바구니를 열 수 있어요.'),
            ),
          ),
  );
}

class _BasketBook extends StatefulWidget {
  const _BasketBook({
    super.key,
    required this.desk,
    this.repeat,
    this.saidItems = const [],
    this.initialBasketId,
    this.onBasketCreated,
  });
  final GroceryRepeatRequest? repeat;
  final List<Json> saidItems;
  final String? initialBasketId;
  final ValueChanged<String>? onBasketCreated;
  final Desk desk;
  @override
  State<_BasketBook> createState() => _BasketBookState();
}

class _BasketBookState extends State<_BasketBook> with WidgetsBindingObserver {
  String asOf = '';
  Timer? expiryTimer;
  bool foreground = true;
  List<Json> baskets = [];
  Json? selected;
  String? editor, store, createId, error;
  bool busy = false, conflict = false;
  late bool choosingPrevious =
      widget.repeat != null && widget.initialBasketId == null;
  Json? repeatSource;
  // Items from the chat sentence wait for the first successful read, then open once.
  late List<Json> saidPending = widget.initialBasketId == null ? widget.saidItems : const [];
  late String? pendingBasketId = widget.initialBasketId;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
  }

  @override
  void dispose() {
    expiryTimer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    foreground = state == AppLifecycleState.resumed;
    expiryTimer?.cancel();
    if (foreground && editor == null && !busy) _load();
  }

  void _scheduleRefresh() {
    expiryTimer?.cancel();
    final row = selected;
    if (!foreground || row == null || row['actual'] != null || editor != null) {
      return;
    }
    final now = DateTime.now().toUtc();
    DateTime? next;
    void consider(Object? iso, [Duration after = Duration.zero]) {
      if (iso is! String) return;
      final instant = DateTime.tryParse(iso)?.add(after);
      if (instant != null &&
          instant.isAfter(now) &&
          (next == null || instant.isBefore(next!))) {
        next = instant;
      }
    }

    for (final q in (row['quotes'] as Json).values.whereType<Json>()) {
      if (q['eligible'] != true) continue;
      consider(q['checked_at'], const Duration(minutes: 15));
      consider(q['expires_at']);
      consider(q['eta']);
      consider(row['deadline']);
    }
    if (next != null) {
      expiryTimer = Timer(
        next!.difference(now) + const Duration(milliseconds: 10),
        _load,
      );
    }
  }

  void _open(Json row) {
    setState(() => selected = row);
    _load();
  }

  Future<void> _load({Json? repeatFrom}) async {
    if (busy) return;
    expiryTimer?.cancel();
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final response = await widget.desk.groceryList();
      if (!mounted) return;
      final rows = (response['baskets'] as List).cast<Json>();
      setState(() {
        asOf = _kst(DateTime.now().toUtc().toIso8601String());
        baskets = rows;
        final targetId = selected?['id'] ?? pendingBasketId;
        pendingBasketId = null;
        selected = rows
            .where((row) => row['id'] == targetId)
            .firstOrNull;
        editor = null;
        conflict = false;
        if (repeatFrom != null) {
          final fresh = rows
              .where((r) => r['id'] == repeatFrom['id'])
              .firstOrNull;
          if (fresh == null ||
              fresh['version'] != repeatFrom['version'] ||
              !widget.repeat!.canRepeat(fresh)) {
            error = '지난 주문이 바뀌었어요. 최신 기록에서 다시 골라 주세요.';
          } else {
            repeatSource = {...fresh, 'items': widget.repeat!.itemsFor(fresh)};
            store = fresh['usual'] as String;
            createId = widget.desk.groceryId();
            editor = 'create';
          }
        } else if (saidPending.isNotEmpty && !choosingPrevious) {
          repeatSource = {
            'said': true,
            'title': groceryItemsLabel(saidPending),
            'items': saidPending,
          };
          saidPending = const [];
          store = null;
          createId = widget.desk.groceryId();
          editor = 'create';
        }
      });
      _scheduleRefresh();
    } catch (e) {
      if (mounted) setState(() => error = _error(e));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  void _edit(String type, [String? shop]) {
    expiryTimer?.cancel();
    setState(() {
      editor = type;
      store = shop;
      if (type == 'create') createId = widget.desk.groceryId();
      error = null;
      conflict = false;
    });
  }

  Future<void> _save(Json fields) async {
    if (busy || conflict || editor == null) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final wasCreate = editor == 'create';
      final row = await widget.desk.grocerySave(editor!, {
        'id': wasCreate ? createId : selected!['id'],
        if (!wasCreate) 'version': selected!['version'],
        ...fields,
      });
      if (wasCreate && row['id'] is String) {
        widget.onBasketCreated?.call(row['id'] as String);
      }
      if (!mounted) return;
      setState(() {
        asOf = _kst(DateTime.now().toUtc().toIso8601String());
        choosingPrevious = false;
        repeatSource = null;
        baskets = [row, ...baskets.where((r) => r['id'] != row['id'])];
        selected = row;
        editor = null;
      });
      _scheduleRefresh();
    } catch (e) {
      if (mounted) {
        setState(() {
          error =
              fields['checkout_total'] != null &&
                  e is Problem &&
                  e.status == 400 &&
                  e.message == '입력 항목을 확인해 주세요.'
              ? '연결한 맥의 포비 서버를 업데이트한 뒤 다시 저장해 주세요. 입력한 금액은 여기에 남아 있어요.'
              : _error(e);
          conflict = e is Problem && e.status == 409;
        });
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  void _back() {
    if (busy) return;
    final reopen = editor != null && selected != null;
    expiryTimer?.cancel();
    setState(() {
      if (editor != null) {
        editor = null;
        repeatSource = null;
      } else {
        selected = null;
      }
      error = null;
      conflict = false;
    });
    if (reopen) _load();
  }

  @override
  Widget build(BuildContext context) {
    final nested = selected != null || editor != null;
    final title = switch (editor) {
      'create' => '새 장바구니',
      'quote' => '${_stores[store]} 견적',
      'actual' => '실제 주문 기록',
      _ =>
        choosingPrevious
            ? '지난 주문으로 다시 비교'
            : selected == null
            ? '우리 집 장보기'
            : '장바구니 비교',
    };
    return PopScope(
      canPop: !nested,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && nested) _back();
      },
      child: Scaffold(
        appBar: AppBar(
          leading: nested ? BackButton(onPressed: busy ? null : _back) : null,
          title: Text(title),
          actions: [
            if (editor == null)
              IconButton(
                tooltip: '다시 조회',
                onPressed: busy ? null : _load,
                icon: const Icon(Icons.refresh),
              ),
          ],
        ),
        body: SafeArea(
          child: Column(
            children: [
              if (busy) const LinearProgressIndicator(),
              if (error != null)
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Column(
                    children: [
                      Note(error!, attention: true),
                      if (conflict || editor == null)
                        TextButton(
                          onPressed: busy ? null : _load,
                          child: const Text('최신 기록 다시 읽기'),
                        ),
                    ],
                  ),
                ),
              Expanded(
                child: choosingPrevious && editor == null
                    ? busy || error != null
                          ? const SizedBox.shrink()
                          : GroceryRepeatChoices(
                              request: widget.repeat!,
                              rows: baskets,
                              onRepeat: (row) => _load(repeatFrom: row),
                              onResume: (row) {
                                choosingPrevious = false;
                                _open(row);
                              },
                              onBrowse: () =>
                                  setState(() => choosingPrevious = false),
                            )
                    : editor == null
                    ? ListView(
                        key: ValueKey(selected?['id'] ?? 'basket-list'),
                        padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
                        children: selected == null
                            ? [
                                const AssistantPrompt(
                                  '무엇을 장볼까요? 살 품목을 담으면 평소 주문과 금액을 비교할 수 있어요.',
                                ),
                                FilledButton.icon(
                                  onPressed: busy
                                      ? null
                                      : () => _edit('create'),
                                  icon: const Icon(Icons.add_shopping_cart),
                                  label: const Text('새 장바구니'),
                                ),
                                const Heading('장보기 기록'),
                                if (baskets.isNotEmpty) _NetSavings(baskets),
                                if (baskets.isEmpty && !busy && error == null)
                                  const SheetBox(
                                    child: Text(
                                      '아직 장바구니가 없어요. 평소에 살 품목부터 담아 보세요.',
                                    ),
                                  ),
                                for (final b in baskets)
                                  Card(
                                    child: ListTile(
                                      title: Text(b['title']),
                                      subtitle: Text(
                                        '${_kst(b['deadline'])}까지 · 기준 ${_stores[b['usual']]}\n'
                                        '${_historyStatus(b)}',
                                      ),
                                      trailing: const Icon(Icons.chevron_right),
                                      onTap: busy ? null : () => _open(b),
                                    ),
                                  ),
                              ]
                            : [
                                if (!busy && error == null)
                                  _BasketDetail(
                                    record: selected!,
                                    asOf: asOf,
                                    busy: busy,
                                    edit: _edit,
                                  ),
                              ],
                      )
                    : _BasketEditor(
                        key: ValueKey((editor, selected?['id'], store)),
                        type: editor!,
                        desk: widget.desk,
                        initialStore: store,
                        record: repeatSource ?? selected,
                        enabled: !busy && !conflict,
                        save: _save,
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _BasketDetail extends StatelessWidget {
  const _BasketDetail({
    required this.record,
    required this.asOf,
    required this.busy,
    required this.edit,
  });
  final Json record;
  final String asOf;
  final bool busy;
  final void Function(String, [String?]) edit;

  @override
  Widget build(BuildContext context) {
    final quotes = record['quotes'] as Json;
    final winners = (record['winners'] as List).cast<String>();
    final eligible =
        quotes.entries.where((q) => q.value['eligible'] == true).toList()..sort(
          (a, b) =>
              (a.value['total'] as int).compareTo(b.value['total'] as int),
        );
    String? priceSummary;
    if (winners.length == 1 && eligible.length >= 2) {
      final first = eligible.first, next = eligible[1];
      final name = _stores[first.key];
      final gap = (next.value['total'] as int) - (first.value['total'] as int);
      priceSummary =
          '$name${first.key == 'coupang' ? '이' : '가'} ${_stores[next.key]}보다 ${_won(gap)} 저렴해요.';
    } else if (winners.length > 1) {
      priceSummary =
          '${winners.map((key) => _stores[key]).join(' · ')}의 주문 금액이 같아요.';
    }
    final actual = record['actual'] as Json?;
    final usual = record['usual'] as String;
    final baseline = quotes[usual]?['total'];
    final reason = record['reason'] as String?;
    final arrival = switch (record['on_time']) {
      true => '기한 내 도착',
      false => '기한 지나 도착',
      _ => '실제 도착 미확인',
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          record['title'],
          style: Theme.of(
            context,
          ).textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
        ),
        Text(
          '${_kst(record['deadline'], precise: true)}까지 도착 · 한국시간',
          style: const TextStyle(color: dim),
        ),
        const SizedBox(height: 8),
        for (final item in record['items'])
          Text('${item['name']} · ${item['spec']} × ${item['quantity']}'),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: busy ? null : () => edit('create', usual),
            icon: const Icon(Icons.replay),
            label: const Text('이 품목으로 다시 장보기'),
          ),
        ),
        const Heading('이번 주문서 비교'),
        Text(
          '3곳 중 ${eligible.length}곳 비교 가능',
          style: Theme.of(context).textTheme.titleMedium,
        ),
        if (priceSummary != null) Text(priceSummary),
        if (actual == null)
          Text(
            '최근 조회 $asOf · 주문서 확인 후 15분간 비교 가능',
            style: const TextStyle(color: dim),
          ),
        if (actual != null)
          const Text('첫 결제 기록 시점의 견적이에요.', style: TextStyle(color: dim)),
        for (final entry in _stores.entries)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: SheetBox(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              child: _QuoteRow(
                store: entry.value,
                quote: quotes[entry.key],
                onEdit: actual != null || busy
                    ? null
                    : () => edit('quote', entry.key),
              ),
            ),
          ),
        const Heading('평소 주문과 비교'),
        SheetBox(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('평소 ${_stores[usual]}  ${_won(baseline)}'),
              if (winners.isNotEmpty)
                Text(
                  '${winners.length > 1
                      ? '공동 최저가'
                      : quotes.values.where((q) => q['eligible'] == true).length > 1
                      ? '확인된 최저가'
                      : '확인된 구매처'}  ${winners.map((key) => _stores[key]).join(' · ')}  ${_won(quotes[winners.first]?['total'])}',
                ),
              const Divider(height: 18),
              _Metric('예상 차액', _delta(record['expected_saving'])),
              if (actual != null)
                _Metric('결제 기준 차액', _delta(record['cash_difference'])),
              _Metric('확인된 절약·초과 지출', _delta(_measured(record))),
              if (actual != null)
                Text(
                  '${_orderStates[actual['status']]} · 실제 지출 ${_won(actual['paid'] + actual['points'])}${record['on_time'] == null ? '' : ' · $arrival'}',
                ),
              if (reason != null && reason.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(reason, style: const TextStyle(color: dim)),
                ),
            ],
          ),
        ),
        const Heading('실제 결제와 도착'),
        if (actual != null) ...[
          SheetBox(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${_stores[actual['store']]} · ${_orderStates[actual['status']]}',
                ),
                Text(
                  '결제 ${_won(actual['paid'])} + 사용 포인트 ${_won(actual['points'])}',
                ),
                Text(
                  '계획 밖 구매 ${switch (actual['unplanned']) {
                    true => '있음',
                    false => '없음',
                    _ => '미확인',
                  }}',
                ),
                if (actual['paid_at'] != null)
                  Text('결제 시각 ${_kst(actual['paid_at'], precise: true)}'),
                Text(
                  '$arrival${actual['arrived_at'] == null ? '' : ' · ${_kst(actual['arrived_at'], precise: true)}'}',
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),
        ],
        FilledButton.icon(
          icon: const Icon(Icons.receipt_long_outlined),
          onPressed: busy
              ? null
              : () => edit(
                  'actual',
                  actual?['store'] ?? winners.firstOrNull ?? usual,
                ),
          label: Text(actual == null ? '실제 주문 기록하기' : '결제·도착 기록 수정'),
        ),
      ],
    );
  }
}

class _Metric extends StatelessWidget {
  const _Metric(this.label, this.value);
  final String label, value;
  @override
  Widget build(BuildContext context) => Row(
    children: [
      Expanded(child: Text(label)),
      Text(
        value,
        style: const TextStyle(
          color: brandBlue,
          fontSize: 19,
          fontWeight: FontWeight.bold,
        ),
      ),
    ],
  );
}

class _QuoteRow extends StatelessWidget {
  const _QuoteRow({
    required this.store,
    required this.quote,
    required this.onEdit,
  });
  final String store;
  final Json? quote;
  final VoidCallback? onEdit;

  @override
  Widget build(BuildContext context) {
    final q = quote;
    final eta = _kst(q?['eta']);
    final etaLabel = eta.isEmpty
        ? '도착 예정 미확인'
        : '도착 예정 ${eta.substring(5).replaceFirst('-', '/')}';
    final missing = q == null
        ? <String>[]
        : [
            for (final entry in const {
              'items_total': '상품 합계',
              'coupon': '쿠폰',
              'shipping': '배송비',
              'extra': '추가 구매액',
            }.entries)
              if (q[entry.key] == null) entry.value,
          ];
    final condition = q?['eligible'] == true ? null : q?['reason'] ?? '조건 미확인';
    return Row(
      children: [
        Expanded(
          child: q == null
              ? ListTile(
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                  title: Text(store),
                  subtitle: const Text('견적 미입력'),
                )
              : ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  dense: true,
                  shape: const Border(),
                  title: Text(
                    '$store    ${_won(q['total'])}',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                  subtitle: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '쿠폰 할인 ${_won(q['coupon'])} · 배송비 ${_won(q['shipping'])}',
                      ),
                      if (q['checkout_total'] != null) ...[
                        Text(
                          '계산 ${_won(q['total'])} · 주문서 ${_won(q['checkout_total'])}',
                        ),
                        if (q['checkout_match'] == 'mismatch')
                          Text(
                            '${_won((q['checkout_delta'] as int).abs())} 차이',
                          ),
                        if (q['checkout_match'] == 'matched')
                          const Text('두 금액이 일치해요'),
                      ],
                      Text(
                        q['checkout_total'] == null
                            ? '$etaLabel · 주문서 합계 미확인'
                            : etaLabel,
                      ),
                      if (missing.isNotEmpty)
                        Text('${missing.join(' · ')} 미확인'),
                      if (condition != null) Text(condition),
                    ],
                  ),
                  expandedCrossAxisAlignment: CrossAxisAlignment.start,
                  expandedAlignment: Alignment.centerLeft,
                  childrenPadding: const EdgeInsets.only(bottom: 10),
                  children: [
                    Text(
                      '원래 상품 ${_won(q['items_total'])} · 추가 구매 ${_won(q['extra'])}',
                    ),
                    Text(
                      '도착 예정 ${q['eta'] == null ? '미확인' : _kst(q['eta'], precise: true)}',
                    ),
                    if (q['checked_at'] != null)
                      Text('확인 시각 ${_kst(q['checked_at'], precise: true)}'),
                    if (q['expires_at'] != null)
                      Text('쿠폰·주문 마감 ${_kst(q['expires_at'], precise: true)}'),
                  ],
                ),
        ),
        if (onEdit != null)
          IconButton(
            tooltip: '$store 견적 입력',
            icon: const Icon(Icons.edit_outlined),
            onPressed: onEdit,
          ),
      ],
    );
  }
}

class _NetSavings extends StatelessWidget {
  const _NetSavings(this.baskets);
  final List<Json> baskets;
  @override
  Widget build(BuildContext context) {
    final values = baskets.map(_measured).whereType<int>().toList();
    return SheetBox(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _Metric(
            '누적 실제 차액',
            values.isEmpty
                ? '미측정'
                : _delta(values.fold<int>(0, (sum, v) => sum + v)),
          ),
          Text(
            '차액이 확인된 장보기 ${values.length}건',
            style: const TextStyle(color: dim),
          ),
        ],
      ),
    );
  }
}
