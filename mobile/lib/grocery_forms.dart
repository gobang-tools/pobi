part of 'grocery_page.dart';

String? _toIso(String text) {
  final normalized = text.trim();
  final m = RegExp(
    r'^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})(?::(\d{2}))?$',
  ).firstMatch(normalized);
  if (m == null) return null;
  final v = [for (var i = 1; i <= 6; i++) int.parse(m[i] ?? '0')];
  final d = DateTime.utc(v[0], v[1], v[2], v[3], v[4], v[5]);
  if (_dateLabel(d, seconds: m[6] != null) != normalized) return null;
  return '${_dateLabel(d, seconds: true).replaceFirst(' ', 'T')}+09:00';
}

class _ItemFields {
  _ItemFields([Json? item])
    : name = TextEditingController(
        text: item?['product_name'] ?? item?['name'],
      ),
      spec = TextEditingController(text: item?['spec'] ?? item?['option']),
      quantity = TextEditingController(text: '${item?['quantity'] ?? 1}');
  final TextEditingController name, spec, quantity;
  void dispose() {
    name.dispose();
    spec.dispose();
    quantity.dispose();
  }
}

const _quoteLabels = {
  'items_total': '원래 살 상품 합계',
  'coupon': '적용 쿠폰 할인',
  'shipping': '배송비',
  'extra': '최소 주문·무료배송을 위해 더 담은 금액',
  'checkout_total': '주문서 합계 (포인트 사용 전)',
};
const _actualLabels = {'paid': '실제 결제액 (사용 포인트 제외)', 'points': '사용한 기존 포인트'};

class _BasketEditor extends StatefulWidget {
  const _BasketEditor({
    super.key,
    required this.type,
    required this.desk,
    required this.record,
    required this.initialStore,
    required this.enabled,
    required this.save,
  });
  final String type;
  final String? initialStore;
  final Desk desk;
  final Json? record;
  final bool enabled;
  final Future<void> Function(Json) save;
  @override
  State<_BasketEditor> createState() => _BasketEditorState();
}

class _BasketEditorState extends State<_BasketEditor> {
  final form = GlobalKey<FormState>();
  final title = TextEditingController();
  final times = <String, TextEditingController>{};
  final amounts = <String, TextEditingController>{};
  final items = <_ItemFields>[];
  final prior = <Json>[];
  final dateSources = <String, String>{};
  late String store, status;
  bool matched = false, fetching = false, imported = false, validationFailed = false;
  String? checkedAt;
  bool? dawn, minimum, unplanned;
  String? historyInfo;
  bool get create => widget.type == 'create';
  bool get quote => widget.type == 'quote';

  @override
  void initState() {
    super.initState();
    store = widget.initialStore ?? 'coupang';
    if (create) {
      final previous = widget.record;
      title.text = previous?['title'] ?? '';
      if (previous != null) {
        for (final item in previous['items']) {
          items.add(_ItemFields(item));
        }
      }
      if (items.isEmpty) items.add(_ItemFields());
      final tomorrow = DateTime.now().toUtc().add(const Duration(hours: 33));
      times['deadline'] = TextEditingController(
        text: _dateLabel(
          DateTime.utc(tomorrow.year, tomorrow.month, tomorrow.day, 7),
        ),
      );
    } else {
      final source =
          (quote ? widget.record?['quotes']?[store] : widget.record?['actual'])
              as Json? ??
          {};
      status = source['status'] ?? 'paid';
      matched = source['matched'] == true;
      dawn = source['dawn'];
      minimum = source['minimum_met'];
      unplanned = source['unplanned'];
      for (final key in (quote ? _quoteLabels : _actualLabels).keys) {
        // A new observation requires a fresh, independently confirmed total.
        amounts[key] = TextEditingController(
          text: key == 'checkout_total' ? null : source[key]?.toString(),
        );
      }
      for (final key
          in quote ? ['eta', 'expires_at'] : ['paid_at', 'arrived_at']) {
        if (source[key] is String) dateSources[key] = source[key];
        times[key] = TextEditingController(
          text: _kst(source[key], precise: true),
        );
      }
    }
  }

  @override
  void dispose() {
    title.dispose();
    for (final field in [...times.values, ...amounts.values]) {
      field.dispose();
    }
    for (final item in items) {
      item.dispose();
    }
    super.dispose();
  }

  Future<void> _readHistory() async {
    setState(() {
      fetching = true;
      historyInfo = null;
    });
    try {
      final data = await widget.desk.repurchaseOverview(sample: false);
      if (!mounted) return;
      final rows = (data['items'] as List).whereType<Json>().where(
        (i) => i['state'] != 'hidden',
      );
      setState(() {
        prior.clear();
        prior.addAll(rows);
        if (prior.isEmpty) historyInfo = '담을 수 있는 지난 구매가 없어요.';
      });
    } catch (e) {
      if (mounted) setState(() => historyInfo = _error(e));
    } finally {
      if (mounted) setState(() => fetching = false);
    }
  }

  void _import(Map<String, String> fields) {
    if (!mounted || !widget.enabled) return;
    setState(() {
      for (final input in [...amounts.values, ...times.values]) {
        input.clear();
      }
      dateSources.clear();
      matched = false;
      checkedAt = null;
      imported = true;
      dawn = minimum = unplanned = null;
    });
    for (final entry in fields.entries) {
      if (amounts.containsKey(entry.key) &&
          RegExp(r'^\d+$').hasMatch(entry.value)) {
        amounts[entry.key]!.text = entry.value;
      } else if (times.containsKey(entry.key)) {
        final text = entry.value.trim();
        final iso =
            _toIso(text) ??
            (RegExp(r'(?:Z|[+-][0-9]{2}:[0-9]{2})$').hasMatch(text)
                ? text
                : null);
        final wall = _kst(iso, precise: true);
        if (iso != null && wall.isNotEmpty) {
          times[entry.key]!.text = wall;
          dateSources[entry.key] = iso;
        }
      }
    }
  }

  Future<void> _pick(String key) async {
    final current =
        DateTime.tryParse(times[key]!.text) ??
        DateTime.now().toUtc().add(const Duration(hours: 9));
    final day = await showDatePicker(
      context: context,
      initialDate: current,
      firstDate: DateTime(1),
      lastDate: DateTime(9999, 12, 31),
    );
    if (!mounted || day == null) return;
    final clock = await showTimePicker(
      context: context,
      initialTime: TimeOfDay(hour: current.hour, minute: current.minute),
    );
    if (!mounted || clock == null) return;
    times[key]!.text = _dateLabel(
      DateTime.utc(day.year, day.month, day.day, clock.hour, clock.minute),
    );
  }

  String? _dateValue(String key) {
    final field = times[key]!.text.trim();
    final original = dateSources[key];
    if (original != null && field == _kst(original, precise: true)) {
      return original;
    }
    return _toIso(field);
  }

  Future<void> _submit() async {
    if (!widget.enabled) return;
    if (!form.currentState!.validate()) {
      setState(() => validationFailed = true);
      return;
    }
    if (validationFailed) setState(() => validationFailed = false);
    if (create) {
      await widget.save({
        'title': title.text.trim(),
        'usual': store,
        'deadline': _dateValue('deadline'),
        'items': [
          for (final item in items)
            {
              'name': item.name.text.trim(),
              'spec': item.spec.text.trim(),
              'quantity': int.parse(item.quantity.text),
            },
        ],
      });
      return;
    }
    await widget.save({
      'store': store,
      for (final entry in amounts.entries)
        if (entry.key != 'checkout_total' || entry.value.text.isNotEmpty)
          entry.key: int.tryParse(entry.value.text.trim()),
      'matched': matched,
      if (quote) ...{
        'checked_at': checkedAt,
        'dawn': dawn,
        'minimum_met': minimum,
        'eta': _dateValue('eta'),
        if (_dateValue('expires_at') != null)
          'expires_at': _dateValue('expires_at'),
      } else ...{
        'status': status,
        'unplanned': unplanned,
        'arrived_at': status == 'cancelled' ? null : _dateValue('arrived_at'),
        if (_dateValue('paid_at') != null) 'paid_at': _dateValue('paid_at'),
      },
    });
  }

  Widget _date(String key, String label, {bool required = false}) =>
      TextFormField(
        controller: times[key],
        keyboardType: TextInputType.datetime,
        decoration: InputDecoration(
          labelText: label,
          hintText: 'YYYY-MM-DD HH:MM',
          suffixIcon: IconButton(
            tooltip: '$label 선택',
            icon: const Icon(Icons.calendar_today_outlined),
            onPressed: () => _pick(key),
          ),
        ),
        validator: (value) {
          if ((value ?? '').trim().isEmpty) {
            return required ? '시각을 입력해 주세요.' : null;
          }
          return _toIso(value!) == null ? '예: 2026-11-28 07:00 (한국시간)' : null;
        },
      );

  Widget _storeField(String label) => DropdownButtonFormField<String>(
    initialValue: store,
    decoration: InputDecoration(labelText: label),
    items: [
      for (final row in _stores.entries)
        DropdownMenuItem(value: row.key, child: Text(row.value)),
    ],
    onChanged: (s) {
      if (s == null || s == store) return;
      setState(() {
        store = s;
        if (!create) {
          for (final field in amounts.values) {
            field.clear();
          }
          for (final field in times.values) {
            field.clear();
          }
          dateSources.clear();
          matched = false;
          status = 'paid';
          unplanned = null;
        }
      });
    },
  );

  Widget _condition(String label, bool? value, ValueChanged<bool?> update) =>
      InputDecorator(
        decoration: InputDecoration(labelText: label),
        child: DropdownButtonHideUnderline(
          child: DropdownButton<String>(
            isExpanded: true,
            isDense: true,
            value: value?.toString() ?? 'unknown',
            items: const [
              DropdownMenuItem(value: 'unknown', child: Text('미확인')),
              DropdownMenuItem(value: 'true', child: Text('예')),
              DropdownMenuItem(value: 'false', child: Text('아니요')),
            ],
            onChanged: (v) =>
                setState(() => update(v == 'unknown' ? null : v == 'true')),
          ),
        ),
      );

  Widget _text(
    TextEditingController c,
    String label, {
    String? hintText,
    ValueChanged<String>? onChanged,
  }) =>
      TextFormField(
        controller: c,
        decoration: InputDecoration(labelText: label, hintText: hintText),
        onChanged: onChanged,
        validator: (v) => (v ?? '').trim().isEmpty ? '$label 입력이 필요해요.' : null,
      );

  List<Widget> _createFields() {
    final missingSpecs = [
      for (final item in items)
        if (item.name.text.trim().isNotEmpty && item.spec.text.trim().isEmpty)
          item.name.text.trim(),
    ];
    return [
      if (widget.record?['said'] == true)
        Note(
          missingSpecs.isEmpty
              ? '말씀하신 품목을 적어 두었어요. 규격과 수량을 확인하고 저장해 주세요. 가격은 저장한 뒤 쿠팡·컬리·네이버 주문서 금액을 넣으면 비교해요.'
              : '말씀하신 품목을 적어 두었어요. 비어 있는 규격·옵션(${missingSpecs.join(' · ')})과 수량을 채운 뒤 저장해 주세요. 가격은 저장한 뒤 쿠팡·컬리·네이버 주문서 금액을 넣으면 비교해요.',
        )
      else if (widget.record != null)
        const Note(
          '지난 주문의 품목·규격·수량을 담았어요. 그대로 저장하거나 달라진 것만 바꾸세요. 쿠폰과 배송비는 이번 주문서로 비교해요.',
        ),
    _text(title, '장바구니 이름'),
    _storeField('평소 주문할 곳'),
    _date('deadline', '필요한 도착 시각 (한국시간)', required: true),
    const Heading('원래 살 품목'),
    for (final item in items)
      SheetBox(
        key: ObjectKey(item),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    '품목 ${items.indexOf(item) + 1}',
                    style: const TextStyle(fontWeight: FontWeight.bold),
                  ),
                ),
                if (items.length > 1)
                  IconButton(
                    tooltip: '품목 삭제',
                    onPressed: () {
                      setState(() => items.remove(item));
                      item.dispose();
                    },
                    icon: const Icon(Icons.remove_circle_outline),
                  ),
              ],
            ),
            _text(item.name, '상품명'),
            const SizedBox(height: 10),
            _text(
              item.spec,
              '규격·옵션',
              hintText: '예: 1L, 30구, 한 봉지',
              onChanged: (_) => setState(() {
                if (validationFailed &&
                    items.every(
                      (i) =>
                          i.name.text.trim().isNotEmpty &&
                          i.spec.text.trim().isNotEmpty,
                    )) {
                  validationFailed = false;
                }
              }),
            ),
            const SizedBox(height: 10),
            TextFormField(
              controller: item.quantity,
              decoration: const InputDecoration(labelText: '수량'),
              keyboardType: TextInputType.number,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
              validator: (v) =>
                  (int.tryParse(v ?? '') ?? 0) > 0 ? null : '1개 이상 입력해 주세요.',
            ),
          ],
        ),
      ),
    Wrap(
      spacing: 8,
      children: [
        OutlinedButton.icon(
          icon: const Icon(Icons.add),
          label: const Text('품목 추가'),
          onPressed: () => setState(() => items.add(_ItemFields())),
        ),
        TextButton.icon(
          icon: const Icon(Icons.history),
          label: const Text('지난 구매에서 담기'),
          onPressed: fetching ? null : _readHistory,
        ),
      ],
    ),
    if (fetching) const LinearProgressIndicator(),
    if (historyInfo != null) Text(historyInfo!),
    for (final row in prior)
      ListTile(
        title: Text(row['product_name'] ?? row['name']),
        subtitle: Text(row['option'] ?? ''),
        trailing: const Icon(Icons.add),
        onTap: () {
          setState(() {
            if (items.length == 1 &&
                items.first.name.text.isEmpty &&
                items.first.spec.text.isEmpty) {
              items.removeAt(0).dispose();
            }
            items.add(_ItemFields(row));
            prior.clear();
          });
        },
      ),
    ];
  }

  List<Widget> _checkoutFields() => [
    if (quote)
      const Note('지금 확인한 주문서 금액과 도착 조건을 입력하세요. 확인한 금액이 0원이면 0, 모르면 빈칸으로 두세요.')
    else
      _storeField('실제 구매처'),
    GroceryImportButton(
      key: ValueKey((widget.type, store)),
      store: store,
      kind: widget.type,
      onRead: _import,
    ),
    if (quote) const Text('상품 합계에는 원래 살 품목만 넣으세요. 추가로 담은 물건은 아래에 따로 입력해요.'),
    for (final e in (quote ? _quoteLabels : _actualLabels).entries)
      TextFormField(
        controller: amounts[e.key],
        keyboardType: TextInputType.number,
        inputFormatters: [FilteringTextInputFormatter.digitsOnly],
        decoration: InputDecoration(labelText: e.value, suffixText: '원'),
        validator: (v) {
          final text = (v ?? '').trim();
          if (quote && text.isEmpty) return null;
          if (e.key == 'checkout_total' &&
              (int.tryParse(text) ?? 1000000000) > 999999999) {
            return '주문서에 표시된 원화 금액을 다시 확인해 주세요.';
          }
          return int.tryParse(text) == null
              ? '확인한 금액을 입력해 주세요. 없으면 0원이에요.'
              : null;
        },
      ),
    SwitchListTile(
      contentPadding: EdgeInsets.zero,
      title: const Text('원래 품목·규격·수량이 모두 일치'),
      value: matched,
      onChanged: (v) => setState(() => matched = v),
    ),
    if (quote) ...[
      _condition('우리 주소에 새벽배송 가능', dawn, (v) => dawn = v),
      _condition('최소 주문 조건 충족', minimum, (v) => minimum = v),
      _date('eta', '주문서의 도착 예정 시각 (한국시간)'),
      _date('expires_at', '쿠폰·주문 마감 중 이른 시각 (선택)'),
      if (imported)
        const Text('주문서에 표시된 쿠폰 만료와 주문 마감 중 더 이른 시각이 입력됐는지 확인해 주세요.'),
      CheckboxListTile(
        contentPadding: EdgeInsets.zero,
        value: checkedAt != null,
        title: const Text('방금 이 주문서의 금액과 배송 조건을 확인했어요'),
        onChanged: (v) => setState(
          () => checkedAt = v == true
              ? DateTime.now().toUtc().toIso8601String()
              : null,
        ),
      ),
    ] else ...[
      _condition('계획에 없던 상품도 구매했나요?', unplanned, (v) => unplanned = v),
      _date(
        'paid_at',
        status == 'paid' && widget.record?['actual'] == null
            ? '결제 시각 (비우면 현재 한국시간)'
            : '실제 결제 시각 (한국시간)',
        required:
            widget.record?['actual'] != null &&
            (widget.record!['actual']['store'] != store ||
                (imported && widget.record!['actual']['paid_at'] != null)),
      ),
      DropdownButtonFormField<String>(
        key: ValueKey((store, 'status')),
        initialValue: status,
        decoration: const InputDecoration(labelText: '주문 상태'),
        items: [
          for (final s in _orderStates.entries)
            DropdownMenuItem(value: s.key, child: Text(s.value)),
        ],
        onChanged: (v) => setState(() => status = v!),
      ),
      _date('arrived_at', '실제 도착 시각 (한국시간)', required: status == 'delivered'),
      if (widget.record?['actual'] == null)
        const Text('첫 결제 기록을 저장하면 비교에 쓴 세 곳의 견적이 고정돼요.'),
    ],
  ];

  @override
  Widget build(BuildContext context) => AbsorbPointer(
    absorbing: !widget.enabled,
    child: Form(
      key: form,
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final field in create ? _createFields() : _checkoutFields())
              Padding(padding: const EdgeInsets.only(bottom: 12), child: field),
            if (validationFailed)
              const Padding(
                padding: EdgeInsets.only(bottom: 10),
                child: Note(
                  '비어 있는 필수 칸(규격·옵션 등)을 채운 뒤 다시 저장해 주세요.',
                  attention: true,
                ),
              ),
            FilledButton(
              onPressed: widget.enabled && (!quote || checkedAt != null)
                  ? _submit
                  : null,
              child: Text(
                create
                    ? '장바구니 저장'
                    : quote
                    ? '견적 저장'
                    : '주문 기록 저장',
              ),
            ),
          ],
        ),
      ),
    ),
  );
}
