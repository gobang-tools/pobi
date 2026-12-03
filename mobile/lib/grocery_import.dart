import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

const _stores = {'coupang': '쿠팡', 'kurly': '컬리', 'naver': '네이버'};
// Only standalone merchant headings count. A payment method or product mention
// may refer to a different company than the checkout itself.
final _merchantHeadings = {
  for (final store in const {
    'coupang': ['쿠팡', 'coupang'],
    'kurly': ['컬리', '마켓컬리', 'kurly'],
    'naver': ['네이버', '네이버쇼핑', '네이버스마트스토어', '네이버플러스스토어'],
  }.entries)
    for (final name in store.value)
      for (final suffix in ['', '주문서', '주문결제', '주문/결제', '장바구니'])
        '$name$suffix': store.key,
};

const _bridge = MethodChannel('pobi/private');

const _labels = {
  'items_total': {'총상품금액', '주문상품금액', '상품합계', '상품금액합계', '원래살상품금액', '원래살상품합계'},
  'coupon': {'쿠폰할인', '쿠폰할인금액', '적용된쿠폰할인', '쿠폰할인합계'},
  'shipping': {'배송비', '총배송비', '최종배송비', '결제배송비'},
  'checkout_total': {
    '포인트사용전결제예정금액',
    '포인트사용전주문서합계',
    '포인트차감전결제금액',
    '포인트차감전주문서합계',
  },
  'extra': {'추가구매금액', '추가구매상품금액', '배송조건추가구매액'},
  'paid': {'카드결제금액', '신용카드결제금액', '체크카드결제금액', '현금결제금액', '카드승인금액', '포인트제외실결제금액'},
  'points': {
    '포인트사용',
    '사용한포인트',
    '포인트사용액',
    '사용한쿠팡캐시',
    '쿠팡캐시사용',
    '적립금사용',
    '사용한적립금',
    '네이버페이포인트사용',
    'npay포인트사용',
  },
  'paid_at': {'결제일시', '결제완료일시', '카드승인일시'},
  'eta': {'도착예정', '도착예정시각', '도착예정시간', '배송예정일시', '도착예정일시'},
  'expires_at': {
    '쿠폰만료',
    '쿠폰만료일시',
    '쿠폰사용마감',
    '주문마감',
    '주문마감시각',
    '주문마감일시',
    '새벽배송주문마감',
  },
  'arrived_at': {'배송완료', '배송완료일시', '도착완료', '실제도착', '실제도착시각'},
};

const _names = {
  'items_total': '원래 살 상품 합계',
  'coupon': '적용 쿠폰',
  'shipping': '배송비',
  'extra': '배송 조건 때문에 추가한 상품',
  'checkout_total': '주문서 합계 (포인트 사용 전)',
  'paid': '포인트 제외 실제 결제',
  'points': '사용한 보유 포인트',
  'paid_at': '결제 일시',
  'eta': '도착 예정',
  'expires_at': '쿠폰·주문 마감 중 이른 시각',
  'arrived_at': '실제 도착',
};

const _quoteKeys = {
  'items_total',
  'coupon',
  'shipping',
  'extra',
  'checkout_total',
  'eta',
  'expires_at',
};
const _actualKeys = {'paid', 'points', 'paid_at', 'arrived_at'};
const _timeKeys = {'eta', 'expires_at', 'paid_at', 'arrived_at'};
final _whitespace = RegExp(r'\s+');
final _labelAndValue = RegExp(
  r'^([가-힣A-Za-z ]+?)\s*[:：]?\s*([+−-]?\s*[0-9].*|무료)$',
);
final _money = RegExp(
  r'^([+−-]?)\s*(0|[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})\s*(원|P|포인트)$',
  caseSensitive: false,
);
final _dateTime = RegExp(
  r'^(20\d{2})(?:[-./]|년)\s*(\d{1,2})(?:[-./]|월)\s*(\d{1,2})(?:일|\.)?'
  r'(?:\s*\(([월화수목금토일])\))?(?:T|\s+)(오전|오후)?\s*(\d{1,2})(?::|시\s*)(\d{2})(?:분)?(?::(\d{2}))?'
  r'\s*(Z|[+-]\d{2}:\d{2}|KST|한국시간)?$',
);

String? _timeValue(String text) {
  final m = _dateTime.firstMatch(text);
  if (m == null) return null;
  int number(int group) => int.parse(m.group(group)!);
  final year = number(1), month = number(2), day = number(3);
  var hour = number(6);
  final minute = number(7);
  final second = m.group(8) == null ? 0 : number(8);
  final amPm = m.group(5);
  if (amPm != null) {
    if (hour < 1 || hour > 12) return null;
    hour = hour % 12 + (amPm == '오후' ? 12 : 0);
  }
  final dayCheck = DateTime.utc(year, month, day);
  if (dayCheck.month != month ||
      dayCheck.day != day ||
      hour > 23 ||
      minute > 59 ||
      second > 59) {
    return null;
  }
  if (m.group(4) != null && m.group(4) != '월화수목금토일'[dayCheck.weekday - 1]) {
    return null;
  }
  var zone = m.group(9) ?? 'KST';
  if (zone == 'KST' || zone == '한국시간') zone = '+09:00';
  if (zone != 'Z') {
    final zh = int.parse(zone.substring(1, 3)),
        zm = int.parse(zone.substring(4));
    if (zh > 14 || zm > 59 || (zh == 14 && zm != 0) || zone == '-00:00') {
      return null;
    }
  }
  String pad(int n) => n.toString().padLeft(2, '0');
  return '$year-${pad(month)}-${pad(day)}T${pad(hour)}:${pad(minute)}:${pad(second)}$zone';
}

String? _fieldValue(String key, String source) {
  if (_timeKeys.contains(key)) {
    return _timeValue(source);
  }
  if (key == 'shipping' && source == '무료') return '0';
  final match = _money.firstMatch(source);
  if (match == null || (key != 'points' && match.group(3) != '원')) return null;
  final sign = match.group(1);
  if ((sign == '-' || sign == '−') && key != 'coupon' && key != 'points') {
    return null;
  }
  if (sign == '+' && (key == 'coupon' || key == 'points')) return null;
  return match.group(2)!.replaceAll(',', '');
}

/// Pure local parsing. Only typed numbers and timestamps can leave the reader.
Map<String, String> readGroceryEvidence(
  String text, {
  required String kind,
  bool allowFollowingLine = true,
}) {
  final keys = kind == 'quote'
      ? _quoteKeys
      : kind == 'actual'
      ? _actualKeys
      : const <String>{};
  if (text.length > 32000 || keys.isEmpty) return {};
  final lines = text.split(RegExp(r'\r\n?|\n'));
  if (lines.length > 400) return {};
  final aliases = {
    for (final key in keys)
      for (final label in _labels[key]!) label: key,
  };
  final values = <String, String>{};
  var explicitlyPlanned = false;
  final ambiguous = <String>{};
  final compactText = text.replaceAll(_whitespace, '');
  if (kind == 'actual' &&
      RegExp('결제하기|결제예정금액|결제예정액|예상결제금액').hasMatch(compactText)) {
    ambiguous.addAll({'paid', 'points', 'paid_at'});
  }
  for (var i = 0; i < lines.length; i++) {
    final line = lines[i].trim().replaceAll(_whitespace, ' ');
    final colon = RegExp(r'^([가-힣A-Za-z ]+)[:：](.*)$').firstMatch(line);
    final match = colon ?? _labelAndValue.firstMatch(line);
    final label = (match?.group(1) ?? line).replaceAll(' ', '').toLowerCase();
    final key = aliases[label];
    if (key == null) continue;
    final sameLine = match?.group(2)?.trim() ?? '';
    final raw = sameLine.isNotEmpty
        ? sameLine
        : (allowFollowingLine && i + 1 < lines.length
              ? lines[i + 1].trim()
              : '');
    final value = _fieldValue(key, raw);
    if (key == 'items_total') explicitlyPlanned = label.startsWith('원래살');
    final previous = values[key];
    if (key == 'expires_at' && value != null && previous != null) {
      if (DateTime.parse(value).isBefore(DateTime.parse(previous))) {
        values[key] = value;
      }
    } else if (value == null || previous != null) {
      ambiguous.add(key);
    } else {
      values[key] = value;
    }
  }
  // A retailer's basket subtotal already includes the items added to meet delivery conditions.
  // An unclear extra row also requires a manual planned subtotal.
  if (!explicitlyPlanned &&
      (ambiguous.contains('extra') ||
          (values['extra'] != null && values['extra'] != '0'))) {
    values.remove('items_total');
  }
  values.removeWhere((key, _) => ambiguous.contains(key));
  return values;
}

class GroceryImportButton extends StatefulWidget {
  const GroceryImportButton({
    super.key,
    required this.store,
    required this.kind,
    required this.onRead,
  });
  final String store;
  final String kind;
  final ValueChanged<Map<String, String>> onRead;

  @override
  State<GroceryImportButton> createState() => _GroceryImportButtonState();
}

class _GroceryImportButtonState extends State<GroceryImportButton> {
  bool _busy = false;

  void _message(String message) {
    if (mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(message)));
    }
  }

  Future<void> _openCart() async {
    try {
      await _bridge.invokeMethod<void>('openGroceryCart', widget.store);
    } on PlatformException {
      _message('장바구니를 열 수 없어요. 판매처 앱에서 직접 확인해 주세요.');
    } on MissingPluginException {
      _message('이 기기에서는 판매처 앱에서 직접 확인해 주세요.');
    }
  }

  Future<void> _read({required bool photo}) async {
    if (_busy) return;
    final store = widget.store, kind = widget.kind;
    bool current() => mounted && widget.store == store && widget.kind == kind;
    setState(() => _busy = true);
    try {
      final text = photo
          ? await _bridge.invokeMethod<String>('pickGroceryScreen', [
              for (final key in kind == 'quote' ? _quoteKeys : _actualKeys)
                ..._labels[key]!,
              if (kind == 'quote')
                for (final heading in _merchantHeadings.keys) 'store:$heading',
            ])
          : (await Clipboard.getData(Clipboard.kTextPlain))?.text;
      if (!mounted || !current() || (photo && text == null)) return;
      final values = readGroceryEvidence(
        text ?? '',
        kind: kind,
        allowFollowingLine: !photo,
      );
      if (values.isEmpty) {
        _message('읽을 수 있는 금액이나 도착 시각이 없어요. 입력칸에 직접 적어 주세요.');
        return;
      }
      final sources = kind == 'quote'
          ? (text ?? '')
                .split(RegExp(r'[\r\n]+'))
                .map(
                  (line) =>
                      _merchantHeadings[line.toLowerCase().replaceAll(
                        _whitespace,
                        '',
                      )],
                )
                .whereType<String>()
                .toSet()
          : <String>{};
      if (sources.any((source) => source != store)) {
        final names = sources.map((key) => _stores[key]!).join(' · ');
        await showDialog<void>(
          context: context,
          builder: (dialog) => AlertDialog(
            title: const Text('주문서 판매처를 확인해 주세요'),
            content: Text(
              '지금 연 칸은 ${_stores[store]}이고, 자료에서 읽은 판매처는 $names예요. 판매처 한 곳의 주문서를 해당 칸에서 다시 선택해 주세요.',
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(dialog),
                child: const Text('닫기'),
              ),
            ],
          ),
        );
        return;
      }
      final confirmed = await showDialog<Map<String, String>>(
        context: context,
        builder: (_) => _Review(
          store: _stores[store]!,
          fields: values,
          needsStoreCheck: kind == 'quote' && sources.isEmpty,
        ),
      );
      if (current() && confirmed != null && confirmed.isNotEmpty) {
        widget.onRead(confirmed);
      }
    } on PlatformException {
      _message('읽지 못했어요. 주문서 글을 복사하거나 직접 입력해 주세요.');
    } on MissingPluginException {
      _message('이 기기에서는 주문서 글을 복사하거나 직접 입력해 주세요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final name = _stores[widget.store];
    if (name == null || (widget.kind != 'quote' && widget.kind != 'actual')) {
      return const SizedBox.shrink();
    }
    return Wrap(
      spacing: 8,
      children: [
        TextButton.icon(
          onPressed: _busy ? null : _openCart,
          icon: const Icon(Icons.open_in_new),
          label: Text('$name 장바구니'),
        ),
        if (!kIsWeb && defaultTargetPlatform == TargetPlatform.iOS)
          TextButton.icon(
            onPressed: _busy ? null : () => _read(photo: true),
            icon: const Icon(Icons.photo_outlined),
            label: const Text('주문 화면 선택'),
          ),
        TextButton.icon(
          onPressed: _busy ? null : () => _read(photo: false),
          icon: const Icon(Icons.content_paste),
          label: const Text('주문서 글 붙여넣기'),
        ),
      ],
    );
  }
}

class _Review extends StatefulWidget {
  const _Review({
    required this.store,
    required this.fields,
    required this.needsStoreCheck,
  });
  final bool needsStoreCheck;
  final String store;
  final Map<String, String> fields;
  @override
  State<_Review> createState() => _ReviewState();
}

class _ReviewState extends State<_Review> {
  bool storeConfirmed = false;
  late final selected = widget.fields.keys
      .where(
        (key) =>
            !{'items_total', 'extra', 'paid', 'checkout_total'}.contains(key),
      )
      .toSet();

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text('${widget.store} 주문서 확인'),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Text('옮길 값을 확인해 주세요. 선택한 값은 입력칸에만 채워지며, 저장은 별도예요.'),
          if (widget.needsStoreCheck)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              title: Text('${widget.store} 주문서가 맞아요'),
              subtitle: const Text('자료에서 판매처 이름을 읽지 못했어요. 원본을 보고 확인해 주세요.'),
              value: storeConfirmed,
              onChanged: (v) => setState(() => storeConfirmed = v == true),
            ),
          for (final entry in widget.fields.entries)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(_names[entry.key]!),
              subtitle: Text(switch (entry.key) {
                'items_total' =>
                  '${entry.value}원 · 쿠폰 적용 전, 원래 살 상품만의 합계인지 확인해 주세요. 추가로 담은 물건이 포함되면 직접 입력하세요.',
                'extra' => '${entry.value}원 · 배송 조건을 맞추려고 더 담은 금액일 때 선택하세요.',
                'checkout_total' =>
                  '${entry.value}원 · 이번 쿠폰과 배송비를 반영하고 보유 포인트를 쓰기 전의 금액인지 확인해 주세요.',
                'paid' => '${entry.value}원 · 사용한 포인트를 빼고 실제로 낸 전체 금액일 때 선택하세요.',
                _ when _timeKeys.contains(entry.key) =>
                  entry.value.replaceFirst('T', ' '),
                'points' => '${entry.value}P',
                _ => '${entry.value}원',
              }),
              value: selected.contains(entry.key),
              onChanged: (v) => setState(() {
                if (v == true) {
                  selected.add(entry.key);
                } else {
                  selected.remove(entry.key);
                }
              }),
            ),
          if (widget.fields.keys.any(_timeKeys.contains))
            const Text('시간대 표기가 없는 국내 주문 시각은 한국시간(+09:00)으로 읽어요.'),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('취소'),
      ),
      FilledButton(
        onPressed:
            selected.isEmpty || (widget.needsStoreCheck && !storeConfirmed)
            ? null
            : () => Navigator.pop(context, {
                for (final key in selected) key: widget.fields[key]!,
              }),
        child: const Text('입력칸에 옮기기'),
      ),
    ],
  );
}
