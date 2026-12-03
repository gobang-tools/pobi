import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'creator_connection.dart';
import 'design.dart';
import 'desk.dart';
import 'repurchase_editor.dart';
import 'shop_comparison.dart' show formatWon;

const repurchaseTitle = '지난번 산 물건 다시 사기';
const _stores = {'coupang': '쿠팡', 'naver': '네이버 스마트스토어'};
String _amount(dynamic value) =>
    value is int ? '${formatWon(value)}원' : '확인 필요';
String _message(Object? error) =>
    error is Problem ? error.message : '맥에 연결해 다시 시도해 주세요.';
List<Json> _rows(dynamic value) =>
    value is List ? value.whereType<Json>().toList() : [];

Future<void> openRepurchase(
  BuildContext context,
  Desk desk, {
  String? itemKey,
  String? query,
}) => Navigator.push<void>(
  context,
  MaterialPageRoute(
    builder: (_) => RepurchasePage(desk: desk, itemKey: itemKey, query: query),
  ),
);

class CreatorAccountEntry extends StatelessWidget {
  const CreatorAccountEntry({super.key});
  @override
  Widget build(BuildContext context) => ListTile(
    leading: const Icon(Icons.video_library_outlined),
    title: const Text('콘텐츠 보관함'),
    trailing: const Icon(Icons.chevron_right),
    onTap: () => CreatorConnectionPage.open(context),
  );
}

class RepurchaseEntry extends StatefulWidget {
  const RepurchaseEntry({super.key, required this.desk});
  final Desk desk;
  @override
  State<RepurchaseEntry> createState() => _RepurchaseEntryState();
}

class _RepurchaseEntryState extends State<RepurchaseEntry> {
  Future<Json>? overview;
  (Desk, String?, String?)? owner;

  Future<Json>? _read() =>
      widget.desk.paired ? widget.desk.repurchaseOverview() : null;
  Future<void> _open([String? key]) async {
    await openRepurchase(context, widget.desk, itemKey: key);
    if (mounted) {
      final updated = _read();
      setState(() {
        overview = updated;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final desk = widget.desk;
    final currentOwner = desk.paired
        ? (desk, desk.serverHost, desk.deviceId)
        : null;
    if (currentOwner != owner) {
      owner = currentOwner;
      overview = _read();
    }
    return Column(
      children: [
        ListTile(
          leading: const Icon(Icons.replay_rounded, color: brandBlue),
          title: const Text(repurchaseTitle),
          subtitle: const Text('지난 주문과 같은 옵션으로 가격 비교'),
          trailing: const Icon(Icons.chevron_right),
          onTap: _open,
        ),
        if (widget.desk.paired)
          FutureBuilder<Json>(
            future: overview,
            builder: (_, result) => Column(
              children: [
                for (final item in _rows(
                  result.connectionState == ConnectionState.done
                      ? (result.data?['items'])
                      : null,
                ).where((i) => ['pinned', 'suggested'].contains(i['state'])))
                  ListTile(
                    leading: Icon(
                      item['state'] == 'pinned'
                          ? Icons.push_pin_outlined
                          : Icons.history,
                    ),
                    title: Text('${item['name']} 다시 사기'),
                    subtitle: Text('${item['option']} · 구매 ${item['count']}회'),
                    onTap: () => _open(item['key']),
                  ),
              ],
            ),
          ),
      ],
    );
  }
}

class RepurchasePage extends StatefulWidget {
  const RepurchasePage({
    super.key,
    required this.desk,
    this.itemKey,
    this.query,
  });
  final Desk desk;
  final String? itemKey, query;
  @override
  State<RepurchasePage> createState() => _RepurchasePageState();
}

class _RepurchasePageState extends State<RepurchasePage> {
  bool sample = false, busy = false;
  Json? overview, selected, report;
  String? error;
  int generation = 0;
  (bool, String, int)? pendingTarget;
  String? requestId;
  String? get session => widget.desk.paired
      ? '${widget.desk.serverHost}/${widget.desk.deviceId}'
      : null;
  late String? boundSession = session;

  @override
  void initState() {
    super.initState();
    widget.desk.addListener(_sessionChanged);
    if (session != null) _load(initial: true);
  }

  @override
  void dispose() {
    widget.desk.removeListener(_sessionChanged);
    super.dispose();
  }

  void _sessionChanged() {
    if (session == boundSession) return;
    setState(() {
      generation++;
      boundSession = session;
      pendingTarget = null;
      requestId = null;
      overview = selected = report = null;
      busy = sample = false;
      error = null;
    });
    if (session != null) _load();
  }

  Future<void> _load({bool initial = false}) async {
    final turn = ++generation;
    setState(() {
      busy = true;
      error = null;
      overview = selected = report = null;
    });
    try {
      final data = await widget.desk.repurchaseOverview(sample: sample);
      if (!mounted || generation != turn) return;
      setState(() {
        overview = data;
        busy = false;
      });
      if (!initial) return;
      final candidates = _rows(
        data['items'],
      ).where((item) => item['state'] != 'hidden');
      if (widget.itemKey != null) {
        final item = candidates
            .where((i) => i['key'] == widget.itemKey)
            .firstOrNull;
        if (item != null) await _compare(item);
      } else if (widget.query != null) {
        // A full shortcut name takes precedence over a shorter shared product name.
        int longest = 0;
        final matches = <Json>[];
        for (final item in candidates) {
          for (final name in {
            item['name'],
            item['product_name'],
          }.whereType<String>()) {
            final term = name.replaceAll(' ', '');
            if (term.isEmpty ||
                term.length < longest ||
                !widget.query!.contains(term)) {
              continue;
            }
            if (term.length > longest) matches.clear();
            longest = term.length;
            if (!matches.contains(item)) matches.add(item);
          }
        }
        if (matches.length == 1) await _compare(matches.first);
      }
    } on Exception catch (failure) {
      if (mounted && generation == turn) {
        setState(() {
          error = _message(failure);
          busy = false;
        });
      }
    }
  }

  Future<void> _compare(Json item) async {
    final target = (sample, item['key'] as String, item['quantity'] as int);
    if (pendingTarget != target || requestId == null) {
      pendingTarget = target;
      requestId = Desk.key();
    }
    final turn = ++generation;
    setState(() {
      selected = item;
      report = null;
      error = null;
      busy = true;
    });
    try {
      final data = await widget.desk.repurchaseCompare(
        item['key'],
        sample: sample,
        requestId: requestId,
      );
      if (mounted && turn == generation) {
        setState(() {
          requestId = null;
          report = data;
          selected = data['item'] as Json? ?? item;
          busy = false;
        });
      }
    } on Exception catch (failure) {
      if (mounted && turn == generation) {
        setState(() {
          error = _message(failure);
          busy = false;
        });
      }
    }
  }

  Future<void> _mutate(Future<void> Function() update) async {
    final turn = ++generation;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await update();
      if (mounted && turn == generation) await _load();
    } on Exception catch (failure) {
      if (mounted && turn == generation) {
        setState(() {
          error = _message(failure);
          busy = false;
        });
      }
    }
  }

  Future<void> _configure(Json item, String action) async {
    final turn = generation;
    if (action == 'edit') {
      final fields = await editRepurchase(context, item, sample: sample);
      if (fields == null || !mounted || turn != generation) return;
      await _mutate(
        () => widget.desk.repurchaseConfigure(
          item['key'],
          action,
          name: fields.name,
          quantity: fields.quantity,
          budget: fields.budget,
          preferredStore: fields.preferredStore,
          sample: sample,
        ),
      );
    } else {
      if (action == 'delete' &&
          !await _confirm('바로가기를 삭제할까요?', '구매 기록은 판매처별로 따로 삭제할 수 있어요.')) {
        return;
      }
      if (!mounted || turn != generation) return;
      await _mutate(
        () => widget.desk.repurchaseConfigure(
          item['key'],
          action,
          sample: sample,
        ),
      );
    }
  }

  Future<bool> _confirm(String title, String message) async =>
      await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text('${sample ? '예시 · ' : ''}$title'),
          content: Text(message),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('취소'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('삭제'),
            ),
          ],
        ),
      ) ??
      false;

  Future<void> _clear(String store) async {
    final turn = generation;
    if (!await _confirm(
      '${_stores[store]} 구매 기록을 삭제할까요?',
      '맥에서 이 판매처의 구매 내역을 지워요. 구매 기록이 모두 지워진 상품은 바로가기도 삭제돼요.',
    )) {
      return;
    }
    if (!mounted || turn != generation) return;
    await _mutate(() => widget.desk.repurchaseClear(store, sample: sample));
  }

  void _back() => setState(() {
    generation++;
    selected = report = null;
    busy = false;
    error = null;
  });

  Widget _card(Json item) {
    final state = item['state'];
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: SheetBox(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(item['name'], style: Theme.of(context).textTheme.titleMedium),
            Text('${item['option']} · 수량 ${item['quantity']}'),
            Text(
              '구매 ${item['count']}회 · 지난번 결제 금액 ${_amount(item['last_paid'])}',
              style: const TextStyle(color: dim),
            ),
            if (item['budget'] != null)
              Text('배송비 포함 ${_amount(item['budget'])} 이하'),
            if (_stores.containsKey(item['preferred_store']))
              Text('선호 판매처 ${_stores[item['preferred_store']]}'),
            Wrap(
              spacing: 4,
              children: [
                if (state != 'hidden')
                  TextButton(
                    onPressed: busy ? null : () => _compare(item),
                    child: const Text('가격 비교'),
                  ),
                if (state != 'pinned')
                  TextButton(
                    onPressed: busy ? null : () => _configure(item, 'pin'),
                    child: const Text('고정'),
                  ),
                if (state == 'pinned')
                  TextButton(
                    onPressed: busy ? null : () => _configure(item, 'edit'),
                    child: const Text('수정'),
                  ),
                if (state != 'hidden')
                  TextButton(
                    onPressed: busy
                        ? null
                        : () => _configure(
                            item,
                            state == 'pinned' ? 'delete' : 'hide',
                          ),
                    child: Text(state == 'pinned' ? '삭제' : '숨기기'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  List<Widget> _overview() {
    final items = _rows(overview?['items']),
        history = _rows(overview?['history']);
    return [
      if (!sample)
        const Note(
          '쿠팡·네이버 구매 계정 연결 전이에요. 지금은 판매처 앱에서 주문 내역과 내 쿠폰을 직접 확인해 주세요.',
        ),
      if (!busy && overview != null && items.isEmpty)
        const SheetBox(child: Text('저장된 구매 기록이 없어요.')),
      for (final group in const {
        'pinned': '고정한 바로가기',
        'suggested': '두 번 이상 산 상품',
        'purchased': '한 번 산 상품',
        'hidden': '숨긴 제안',
      }.entries)
        if (items.any((i) => i['state'] == group.key))
          if (group.key == 'hidden')
            ExpansionTile(
              title: Text(group.value),
              children: items
                  .where((i) => i['state'] == group.key)
                  .map(_card)
                  .toList(),
            )
          else ...[
            Heading(group.value),
            ...items.where((i) => i['state'] == group.key).map(_card),
          ],
      if (history.isNotEmpty) ...[
        const Heading('판매처별 구매 기록'),
        for (final store in _stores.entries)
          if (history.any((r) => r['store'] == store.key))
            ExpansionTile(
              title: Text(store.value),
              children: [
                for (final row in history.where((r) => r['store'] == store.key))
                  ListTile(
                    title: Text('${row['name']} · ${row['option']}'),
                    subtitle: Text(
                      '${row['date']} · 수량 ${row['quantity']} · ${_amount(row['paid'])}',
                    ),
                  ),
                TextButton(
                  onPressed: busy ? null : () => _clear(store.key),
                  child: Text('${store.value} 구매 기록 삭제'),
                ),
              ],
            ),
      ],
      const SizedBox(height: 14),
      OutlinedButton(
        onPressed: busy
            ? null
            : () {
                sample = !sample;
                _load();
              },
        child: Text(sample ? '내 구매 기록으로 돌아가기' : '예시 구매 기록 보기'),
      ),
    ];
  }

  List<Widget> _prices() {
    final item = selected!, data = report;
    final offers = _rows(data?['offers']);
    return [
      Text(item['name'], style: Theme.of(context).textTheme.headlineSmall),
      Text('${item['option']} · 비교 수량 ${item['quantity']}'),
      const Heading('지난 구매'),
      SheetBox(
        child: Text(
          '${_stores[item['last_store']] ?? '판매처 미확인'} · ${item['last_date'] ?? '날짜 미확인'}\n수량 ${item['last_quantity'] ?? '미확인'} · 결제액 ${_amount(item['last_paid'])}',
        ),
      ),
      if (data != null) ...[
        const Heading('쿠폰·배송비를 반영한 예상 금액'),
        Note(data['summary'] as String),
        for (final offer in offers)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: SheetBox(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    [_stores[offer['store']], offer['seller']]
                        .whereType<String>()
                        .where((s) => s.isNotEmpty)
                        .toSet()
                        .join(' · '),
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  Text(
                    _amount(offer['total']),
                    style: Theme.of(context).textTheme.titleLarge,
                  ),
                  Text(offer['detail'] as String),
                  if (item['last_quantity'] == item['quantity'] &&
                      item['last_paid'] is int &&
                      offer['total'] is int)
                    Text(_changeFromLast(item['last_paid'], offer['total'])),
                  if (offer['checked_at'] is String)
                    Text(
                      '가격 확인 · ${moment(offer['checked_at'])}',
                      style: const TextStyle(color: dim),
                    ),
                  if (item['budget'] is int && offer['total'] is int)
                    Text(
                      offer['total'] <= item['budget']
                          ? '설정한 예산 안이에요.'
                          : '설정한 예산을 넘어요.',
                    ),
                  if (!sample && _verifiedUrl(offer))
                    TextButton.icon(
                      onPressed: () => _openOffer(offer['product_url']),
                      icon: const Icon(Icons.open_in_new),
                      label: Text('${_stores[offer['store']]}에서 상품 열기'),
                    ),
                ],
              ),
            ),
          ),
        if (data['creator_preview'] case final Json draft)
          OutlinedButton.icon(
            onPressed: () =>
                openCreatorDraft(context, widget.desk, draft: draft),
            icon: const Icon(Icons.edit_note),
            label: const Text('이 가격으로 글 만들기'),
          ),
      ],
    ];
  }

  Future<void> _openOffer(String url) async {
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>('openRepurchaseProduct', url);
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('판매처 상품을 열 수 없어요.')));
      }
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: selected == null,
    onPopInvokedWithResult: (didPop, _) {
      if (!didPop) _back();
    },
    child: Scaffold(
      appBar: AppBar(
        leading: selected == null ? null : BackButton(onPressed: _back),
        title: Text(
          '${sample ? '예시 · ' : ''}${selected == null ? repurchaseTitle : '다시 살 때 가격'}',
        ),
        actions: [
          if (session != null)
            IconButton(
              tooltip: '다시 조회',
              onPressed: busy
                  ? null
                  : selected == null
                  ? _load
                  : () => _compare(selected!),
              icon: const Icon(Icons.refresh),
            ),
        ],
      ),
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 620),
            child: ListView(
              key: ValueKey((sample, selected?['key'])),
              padding: const EdgeInsets.all(18),
              children: [
                if (session == null)
                  const Note('홈에서 이 기기를 맥에 연결하면 내 구매 기록과 예시 주문을 볼 수 있어요.')
                else ...[
                  if (selected == null)
                    const AssistantPrompt(
                      '지난번에 산 물건 중 어떤 걸 다시 살까요? 같은 옵션의 가격을 비교해 볼게요.',
                    ),
                  if (sample) const Note('연습용 주문으로 계산한 가격이에요.'),
                  if (busy) const LinearProgressIndicator(),
                  if (error != null) Note(error!, attention: true),
                  if (selected == null) ..._overview() else ..._prices(),
                ],
              ],
            ),
          ),
        ),
      ),
    ),
  );
}

String _changeFromLast(int lastPaid, int total) {
  final diff = total - lastPaid;
  if (diff == 0) return '지난번 결제 금액과 같아요.';
  return '지난 구매보다 ${_amount(diff.abs())} ${diff < 0 ? '저렴해요' : '비싸요'}.';
}

// Accept only canonical product detail pages. Samples never provide a handoff.
bool _verifiedUrl(Json offer) {
  final url = offer['product_url'];
  if (url is! String) return false;
  final pattern = switch (offer['store']) {
    'coupang' =>
      r'https://www\.coupang\.com/vp/products/[1-9][0-9]{0,19}\?itemId=[1-9][0-9]{0,19}&vendorItemId=[1-9][0-9]{0,19}',
    'naver' =>
      r'https://smartstore\.naver\.com/[a-z0-9][a-z0-9_-]{0,49}/products/[1-9][0-9]{0,19}',
    _ => null,
  };
  return pattern != null &&
      RegExp(pattern).matchAsPrefix(url)?.end == url.length;
}
