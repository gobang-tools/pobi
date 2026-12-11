import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'desk.dart';
import 'design.dart';

typedef DiningAgentRequest =
    Future<Json> Function(String operation, Json payload);

String _text(Json row, String key) =>
    row[key] is String ? (row[key] as String).trim() : '';

String _day(DateTime kst) => kst.toIso8601String().substring(0, 10);
String _clock(DateTime kst) => kst.toIso8601String().substring(11, 16);
DateTime _kst(DateTime instant) =>
    instant.toUtc().add(const Duration(hours: 9));
String _kstStamp(DateTime instant) =>
    _kst(instant).toIso8601String().substring(0, 19).replaceFirst('T', ' ');

const _statuses = {
  'inquiring': '매장에 자리 문의 중',
  'inquiry_pending': '자리 문의 답변 대기',
  'available': '좌석 답변 · 지금 자리 있음',
  'prepared': '예약 승인 대기',
  'closed': '영업시간 밖 · 문의 미전달',
  'unavailable': '좌석 답변 · 지금 자리 없음',
  'unverified': '자리 확인 보류',
  'expired': '자리 답변 유효 시간 종료',
  'booking_sending': '예약 요청 전송 확인 중',
  'booking_pending': '예약 요청 접수 · 확정 대기',
  'confirmed': '예약 확정',
  'rejected': '요청 거절',
  'uncertain': '예약 처리 결과 확인 필요',
  'inquiry_uncertain': '자리 문의 전달 여부 확인 필요',
  'superseded': '새 문의로 대체됨',
  'cancelled': '예약 취소',
  'booking_expired': '예약 만료',
  'no_show': '미방문 처리',
};

class DiningAgentPage extends StatefulWidget {
  const DiningAgentPage({
    super.key,
    required this.request,
    this.initialQuery = '',
    this.initialDate,
    this.initialTime,
    this.initialVisitHint,
    this.clock = DateTime.now,
    this.initialParty,
    this.onResult,
    this.showHistory = false,
  });

  final DiningAgentRequest request;
  final String initialQuery;
  final DateTime? initialDate;
  final TimeOfDay? initialTime;
  final String? initialVisitHint;
  final DateTime Function() clock;
  final int? initialParty;
  final ValueChanged<String>? onResult;
  final bool showHistory;

  @override
  State<DiningAgentPage> createState() => _DiningAgentPageState();
}

class _DiningAgentPageState extends State<DiningAgentPage>
    with WidgetsBindingObserver {
  late final _query = TextEditingController(text: widget.initialQuery);
  late final _party = TextEditingController(
    text: widget.initialParty?.toString(),
  );
  final _phone = TextEditingController(), _email = TextEditingController();
  final _contactForm = GlobalKey<FormState>();
  List<Json>? _places, _history;
  Json? _place, _row;
  String? _busy, _error, _inquiryKey;
  bool _historyOpen = false, _submitUnknown = false, _changedToNow = false;
  DateTime? _arrival;
  Timer? _tick, _poll;
  int _pollsLeft = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    if (widget.showHistory) {
      _historyOpen = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _loadHistory();
      });
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _stopPolling();
    _tick?.cancel();
    for (final c in [_query, _party, _phone, _email]) {
      c.dispose();
    }
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed && _pollsLeft > 0) {
      setState(_stopPolling);
    }
  }

  bool _pending(Json row) =>
      const {'inquiry_pending', 'booking_pending'}.contains(row['state']);

  void _stopPolling() {
    _poll?.cancel();
    _poll = null;
    _pollsLeft = 0;
  }

  void _schedulePoll(Json row) {
    _poll = Timer(const Duration(seconds: 30), () async {
      if (!mounted ||
          _historyOpen ||
          _row?['id'] != row['id'] ||
          ModalRoute.of(context)?.isCurrent != true) {
        if (mounted) setState(_stopPolling);
        return;
      }
      if (_busy == null && _pollsLeft > 0) {
        setState(() => _pollsLeft--);
        await _status(row);
      }
      if (mounted && _pollsLeft > 0 && _pending(_row!)) {
        _schedulePoll(_row!);
      }
    });
  }

  void _togglePolling(Json row) {
    if (_pollsLeft > 0) {
      setState(_stopPolling);
      return;
    }
    setState(() => _pollsLeft = 5);
    _schedulePoll(row);
  }

  Future<void> _call(
    String operation,
    Json payload,
    void Function(Json result) apply,
  ) async {
    if (_busy != null) return;
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      _busy = operation;
      _error = null;
    });
    try {
      final result = await widget.request(operation, payload);
      if (mounted) setState(() => apply(result));
    } on Exception catch (e) {
      if (!mounted) return;
      setState(() {
        final knownRejection =
            e is Problem &&
            const {400, 401, 403, 404, 409, 410, 422, 429}.contains(e.status);
        final uncertain =
            !knownRejection &&
            (operation == 'inquire' || operation == 'submit');
        _error = [
          if (e is Problem) e.message else '맥에서 응답을 확인하지 못했어요.',
          if (uncertain) '문의·예약 기록에서 처리 상태를 확인해 주세요.',
        ].join(' ');
        if (operation == 'submit') _submitUnknown = uncertain;
        if (operation == 'status') _stopPolling();
      });
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  List<Json> _items(Json result, String field) {
    final items = result[field];
    if (items is! List || items.any((item) => item is! Json)) {
      throw const FormatException();
    }
    return items.cast<Json>();
  }

  void _setRow(Json value) {
    if (_text(value, 'id').isEmpty || _text(value, 'state').isEmpty) {
      throw const FormatException();
    }
    if (_row?['id'] != value['id'] || !_pending(value)) {
      _stopPolling();
    }
    _row = value;
    _historyOpen = false;
    _submitUnknown = false;
    _arrival = null;
    _phone.clear();
    _email.clear();
    _tick?.cancel();
    if (['available', 'prepared'].contains(value['state']) &&
        _validUntil(value)?.isAfter(widget.clock()) == true) {
      _tick = Timer.periodic(const Duration(seconds: 1), (timer) {
        if (!mounted || !_validUntil(value)!.isAfter(widget.clock())) {
          timer.cancel();
        }
        if (mounted) setState(() {});
      });
    }
  }

  DateTime? _validUntil(Json row) =>
      DateTime.tryParse(_text(row, 'valid_until'));
  DateTime? _preparedTime(Json row) =>
      DateTime.tryParse("${_text(row, 'date')}T${_text(row, 'time')}:00+09:00");

  bool _fresh(Json row) {
    final checked = DateTime.tryParse(_text(row, 'verified_at'));
    final end = _validUntil(row);
    final now = widget.clock();
    return checked != null &&
        !checked.isAfter(now) &&
        end != null &&
        end.isAfter(now);
  }

  List<DateTime> _minutes(Json row) {
    final end = _validUntil(row);
    if (!_fresh(row) || end == null) return [];
    final now = widget.clock().toUtc();
    var minute = DateTime.utc(
      now.year,
      now.month,
      now.day,
      now.hour,
      now.minute + 1,
    );
    return [
      // A merchant's live seat signal is short-lived. Cap the rendered choices
      // even if an upstream response contains an unexpected expiry.
      for (
        var n = 0;
        n < 15 && !minute.isAfter(end);
        n++, minute = minute.add(const Duration(minutes: 1))
      )
        minute,
    ];
  }

  void _newSearch() {
    _stopPolling();
    _tick?.cancel();
    setState(() {
      _place = _row = null;
      _places = null;
      _error = _inquiryKey = null;
      _arrival = null;
      _submitUnknown = _historyOpen = _changedToNow = false;
      _phone.clear();
      _email.clear();
    });
  }

  Future<void> _search() async {
    final term = _query.text.trim();
    if (term.isEmpty) return;
    await _call('search', {'query': term}, (value) {
      _places = _items(value, 'places')
          .where(
            (item) =>
                _text(item, 'place_id').isNotEmpty &&
                _text(item, 'name').isNotEmpty,
          )
          .toList();
    });
  }

  Future<void> _loadHistory() async {
    setState(() {
      _stopPolling();
      _historyOpen = true;
    });
    await _call('history', {}, (value) {
      _history = _items(value, 'reservations');
    });
  }

  Future<void> _status(Json item) =>
      _call('status', {'id': item['id']}, _setRow);

  Future<void> _inquire() async {
    final count = int.tryParse(_party.text.trim());
    if (_place == null || count == null || count < 1) return;
    _inquiryKey ??= Desk.key();
    await _call('inquire', {
      'place_id': _place!['place_id'],
      'party': count,
      'approved': true,
      'request_id': _inquiryKey,
    }, _setRow);
  }

  Future<void> _prepare(Json row) async {
    final chosen = _arrival;
    if (chosen == null || !_minutes(row).contains(chosen)) return;
    final kst = _kst(chosen);
    await _call('prepare', {
      'id': row['id'],
      'date': _day(kst),
      'time': _clock(kst),
    }, _setRow);
  }

  bool _canApprove(Json row) {
    final time = _preparedTime(row);
    final end = _validUntil(row);
    return row['state'] == 'prepared' &&
        !_submitUnknown &&
        _text(row, 'offer_token').isNotEmpty &&
        _fresh(row) &&
        time != null &&
        time.isAfter(widget.clock()) &&
        end != null &&
        !time.isAfter(end);
  }

  String _conditions(Json row) =>
      "${row['name']} · ${row['party']}명\n${_text(row, 'date')} ${_text(row, 'time')} (한국시간)";

  Future<void> _approve(Json row) async {
    if (!_canApprove(row) || _contactForm.currentState?.validate() != true) {
      return;
    }
    final phone = _normalizedPhone(_phone.text), email = _email.text.trim();
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('이 조건으로 예약을 요청할까요?'),
        scrollable: true,
        content: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(_conditions(row)),
            Text(_text(row, 'address')),
            const SizedBox(height: 12),
            Text('전달할 연락처 · 끝자리 ${phone.substring(phone.length - 4)}'),
            if (email.isNotEmpty) Text('안내 이메일 · $email'),
            const SizedBox(height: 12),
            const Text('헤이유미 토큰 1개를 사용해 연락처와 예약 요청을 전달해요. 매장이 수락하면 예약이 확정돼요.'),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('돌아가기'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('승인하고 예약 요청'),
          ),
        ],
      ),
    );
    if (!mounted || yes != true) return;
    if (!_canApprove(row)) {
      setState(() => _error = '승인하는 동안 자리 답변이나 도착 시각이 지났어요.');
      return;
    }
    await _call(
      'submit',
      {
        'id': row['id'],
        'offer_token': row['offer_token'],
        'approved': true,
        'guest_phone': phone,
        if (email.isNotEmpty) 'guest_email': email,
      },
      (value) {
        _setRow(value);
        widget.onResult?.call('${_conditions(value)} · ${_statusLabel(value)}');
      },
    );
    if (mounted && _submitUnknown) {
      _phone.clear();
      _email.clear();
    }
  }

  String _statusLabel(Json row) {
    if (row['state'] == 'confirmed' && !_hasReceipt(row)) {
      return '예약 확정 근거 확인 필요';
    }
    return _statuses[_text(row, 'state')] ?? '처리 상태 확인 필요';
  }

  bool _hasReceipt(Json row) {
    final receipt = _text(row, 'receipt_id');
    return receipt.isNotEmpty && !receipt.startsWith('sbx_');
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: Text(_historyOpen ? '문의·예약 기록' : '헤이유미 식당 예약'),
      actions: [
        IconButton(
          tooltip: _historyOpen ? '예약 화면으로 돌아가기' : '문의·예약 기록',
          icon: Icon(_historyOpen ? Icons.restaurant_outlined : Icons.history),
          onPressed: _busy != null
              ? null
              : _historyOpen
              ? () => setState(() {
                  _historyOpen = false;
                  _error = null;
                })
              : _loadHistory,
        ),
      ],
    ),
    body: SafeArea(
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 600),
          child: ListView(
            key: ValueKey((_historyOpen, _place?['place_id'], _row?['state'])),
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
            children: [
              if (_busy != null)
                const LinearProgressIndicator(semanticsLabel: '처리 중'),
              if (_error != null)
                Semantics(
                  liveRegion: true,
                  child: Note(_error!, attention: true),
                ),
              if (_historyOpen)
                ..._historyWidgets()
              else if (_row case final row?)
                ..._rowWidgets(row)
              else if (_place case final place?)
                ..._inquiryWidgets(place)
              else
                ..._searchWidgets(),
            ],
          ),
        ),
      ),
    ),
  );

  List<Widget> _searchWidgets() {
    final hint = widget.initialVisitHint?.trim() ?? '';
    final prefilledParts = <String>[
      if (hint.isNotEmpty) hint,
      if (widget.initialDate != null) _day(widget.initialDate!),
      if (widget.initialTime != null)
        '${widget.initialTime!.hour.toString().padLeft(2, '0')}:${widget.initialTime!.minute.toString().padLeft(2, '0')}',
      if (widget.initialParty != null) '${widget.initialParty}명',
    ];
    return [
      const AssistantPrompt(
        '어느 식당에 가실까요? 식당 이름이나 동네를 알려 주세요. 매장에 지금 자리가 있는지 물어볼 수 있어요.',
      ),
      const SizedBox(height: 8),
    TextField(
      controller: _query,
      enabled: _busy == null,
      maxLength: 80,
      textInputAction: TextInputAction.search,
      decoration: const InputDecoration(
        labelText: '식당 이름 또는 동네',
        hintText: '예) 서대문구',
        counterText: '',
      ),
      onChanged: (_) => setState(() {
        _places = null;
        _error = null;
      }),
      onSubmitted: (_) => _search(),
    ),
    const SizedBox(height: 8),
    FilledButton.icon(
      icon: const Icon(Icons.search),
      label: const Text('식당 찾기'),
      onPressed: _busy == null && _query.text.trim().isNotEmpty
          ? _search
          : null,
    ),
      if (prefilledParts.isNotEmpty) ...[
        const SizedBox(height: 8),
        Note('문장에서 읽은 조건 · ${prefilledParts.join(' · ')}'),
      ],
    if (_places case final places?) ...[
      AssistantPrompt(
        places.isEmpty
            ? '이 이름으로 찾은 매장이 없어요. 지점명이나 다른 이름으로 찾아보세요.'
            : '어느 지점에 문의할까요? 주소를 확인해 주세요.',
      ),
      for (final item in places)
        Card(
          child: ListTile(
            title: Text(_text(item, 'name')),
            subtitle: Text(_text(item, 'address')),
            trailing: const Icon(Icons.chevron_right),
            onTap: _busy == null
                ? () => setState(() {
                    _place = item;
                    _error = _inquiryKey = null;
                  })
                : null,
          ),
        ),
    ],
    const SizedBox(height: 16),
    const Text(
      '식당 검색에는 헤이유미 토큰 2개를 사용해요. 원격 줄서기와 지정 날짜의 빈자리 조회는 지원하지 않아요.',
      style: TextStyle(color: dim, height: 1.5),
    ),
      TextButton.icon(
        onPressed: _busy == null ? _loadHistory : null,
        icon: const Icon(Icons.history),
        label: const Text('내 문의·예약 기록'),
      ),
    ];
  }

  List<Widget> _inquiryWidgets(Json place) {
    final count = int.tryParse(_party.text);
    final requested = widget.initialDate;
    final time = widget.initialTime;
    final hint = widget.initialVisitHint?.trim() ?? '';
    final kst = _kst(widget.clock());
    final requestedSlot =
        hint.isNotEmpty ||
        time != null ||
        requested != null && _day(requested) != _day(kst);
    return [
      _venue(place),
      AssistantPrompt(
        '몇 분이 함께 가시나요? ${_text(place, 'name')}에 지금 앉을 자리가 있는지 문의할게요.',
      ),
      if (requested != null || time != null || hint.isNotEmpty)
        Note(
          '처음 요청한 방문 조건 · ${[if (hint.isNotEmpty) hint, if (requested != null) _day(requested), if (time != null) "${time.hour.toString().padLeft(2, '0')}:${time.minute.toString().padLeft(2, '0')}"].join(" ")}\n이 문의는 지금의 자리만 확인해요.',
        ),
      if (requestedSlot)
        CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          value: _changedToNow,
          title: const Text('방문 계획을 바꿔 지금 자리를 문의할게요'),
          onChanged: _busy == null
              ? (value) => setState(() => _changedToNow = value == true)
              : null,
        ),
      TextField(
        controller: _party,
        enabled: _busy == null,
        keyboardType: TextInputType.number,
        inputFormatters: [
          FilteringTextInputFormatter.digitsOnly,
          LengthLimitingTextInputFormatter(2),
        ],
        decoration: const InputDecoration(labelText: '방문 인원', suffixText: '명'),
        onChanged: (_) => setState(() {
          _inquiryKey = _error = null;
        }),
      ),
      const SizedBox(height: 16),
      const Text(
        '헤이유미가 매장을 확인하고 좌석 문의 알림을 보내요. 최대 2토큰을 사용해요. 지금 자리가 있다는 답을 받으면 도착 시각을 고를 수 있어요.',
        style: TextStyle(height: 1.5),
      ),
      const SizedBox(height: 12),
      FilledButton(
        onPressed:
            _busy == null &&
                count != null &&
                count > 0 &&
                (!requestedSlot || _changedToNow)
            ? _inquire
            : null,
        child: Text(
          count != null && count > 0 ? '지금 $count명 자리 문의하기' : '지금 자리 문의하기',
        ),
      ),
      TextButton(
        onPressed: _busy == null ? _newSearch : null,
        child: const Text('다른 식당 찾기'),
      ),
    ];
  }

  Widget _venue(Json row) => SheetBox(
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(_text(row, 'name'), style: Theme.of(context).textTheme.titleLarge),
        if (_text(row, 'address').isNotEmpty)
          Text(_text(row, 'address'), style: const TextStyle(color: dim)),
      ],
    ),
  );

  List<Widget> _rowWidgets(Json row) {
    final state = _text(row, 'state');
    final checked = DateTime.tryParse(_text(row, 'verified_at'));
    final end = _validUntil(row);
    final minutes = _minutes(row);
    final timedOut = ['prepared', 'available'].contains(state) && !_fresh(row);
    final label = _submitUnknown
        ? '예약 요청 결과 확인 필요'
        : timedOut
        ? _statuses['expired']!
        : _statusLabel(row);
    return [
      _venue(row),
      Semantics(liveRegion: true, child: AssistantPrompt(label)),
      Text('방문 인원 · ${row['party']}명'),
      if (_text(row, 'time').isNotEmpty)
        Text("도착 예정 · ${_text(row, 'date')} ${_text(row, 'time')} (한국시간)"),
      if (_text(row, 'detail').isNotEmpty &&
          (state != 'confirmed' || _hasReceipt(row)))
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: Text(_text(row, 'detail')),
        ),
      if (checked != null)
        Text(
          '${switch (row['verified_by']) {
            'screen' => '매장 화면 확인',
            'merchant' => '매장 직접 답변',
            _ => '좌석 확인',
          }} · ${_kstStamp(checked)} (한국시간)',
        ),
      if (end != null) Text('답변 유효 시각 · ${_kstStamp(end)} (한국시간)'),
      if (_hasReceipt(row))
        SelectableText("헤이유미 접수 번호 · ${_text(row, 'receipt_id')}"),
      if (state == 'available' && !timedOut) ...[
        const AssistantPrompt(
          '지금 자리가 있다는 답변을 받았어요. 답변 유효 시각 안에 도착할 수 있는 시간을 골라 주세요.',
        ),
        if (minutes.isEmpty)
          const Note('지금 선택할 수 있는 도착 시각이 없어요.')
        else ...[
          Text('도착 날짜 · ${_day(_kst(minutes.first))} (한국시간)'),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              for (final slot in minutes)
                ChoiceChip(
                  label: Text(
                    _day(_kst(slot)) != _day(_kst(minutes.first))
                        ? '${_day(_kst(slot))} ${_clock(_kst(slot))}'
                        : _clock(_kst(slot)),
                  ),
                  selected: _arrival == slot,
                  onSelected: _busy == null
                      ? (_) => setState(() => _arrival = slot)
                      : null,
                ),
            ],
          ),
          FilledButton(
            onPressed: _busy == null && minutes.contains(_arrival)
                ? () => _prepare(row)
                : null,
            child: const Text('이 시각으로 예약 조건 확인'),
          ),
        ],
      ],
      if (_pending(row)) ...[
        const SizedBox(height: 16),
        OutlinedButton.icon(
          onPressed: _busy == null ? () => _togglePolling(row) : null,
          icon: Icon(
            _pollsLeft > 0
                ? Icons.pause_circle_outline
                : Icons.notifications_active_outlined,
          ),
          label: Text(
            _pollsLeft > 0 ? '자동 확인 중지 · 남은 $_pollsLeft회' : '답 오면 여기서 보여줘',
          ),
        ),
        const Text(
          '이 화면을 보는 동안 30초마다 최대 5회 확인해요. 헤이유미 토큰을 최대 5개 사용해요.',
          style: TextStyle(color: dim),
        ),
      ],
      if (_canApprove(row)) ..._contactWidgets(row),
      if (state == 'prepared' &&
          !timedOut &&
          !_submitUnknown &&
          (_preparedTime(row)?.isAfter(widget.clock()) != true))
        const Note('선택한 도착 시각이 지났어요. 다시 자리 문의를 시작해 주세요.'),
      const SizedBox(height: 12),
      OutlinedButton.icon(
        onPressed: _busy == null ? () => _status(row) : null,
        icon: const Icon(Icons.refresh),
        label: Text(_meteredStatus(row) ? '최신 상태 확인 · 1토큰' : '최신 상태 확인'),
      ),
      TextButton(
        onPressed: _busy == null ? _loadHistory : null,
        child: const Text('문의·예약 기록 보기'),
      ),
      TextButton(
        onPressed: _busy == null ? _newSearch : null,
        child: const Text('새 자리 문의'),
      ),
    ];
  }

  List<Widget> _contactWidgets(Json row) => [
    const AssistantPrompt(
      '예약 안내를 받을 연락처를 알려 주세요. 다음 화면에서 매장과 도착 시각을 보고 최종 승인해요.',
    ),
    Form(
      key: _contactForm,
      child: Column(
        children: [
          TextFormField(
            controller: _phone,
            enabled: _busy == null,
            keyboardType: TextInputType.phone,
            maxLength: 32,
            decoration: const InputDecoration(
              labelText: '전화번호',
              hintText: '01012345678 또는 +국가번호',
              counterText: '',
            ),
            validator: (value) => _validPhone(value?.trim() ?? '')
                ? null
                : '국내 번호 또는 국가번호를 포함한 전화번호를 입력해 주세요.',
          ),
          const SizedBox(height: 8),
          TextFormField(
            controller: _email,
            enabled: _busy == null,
            keyboardType: TextInputType.emailAddress,
            maxLength: 254,
            decoration: const InputDecoration(
              labelText: '이메일 (해외 번호는 필수)',
              counterText: '',
            ),
            validator: (value) {
              final email = value?.trim() ?? '';
              final phone = _normalizedPhone(_phone.text);
              if (email.isEmpty &&
                  (!phone.startsWith('+') || phone.startsWith('+82'))) {
                return null;
              }
              return RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(email)
                  ? null
                  : '예약 안내를 받을 이메일을 입력해 주세요.';
            },
          ),
        ],
      ),
    ),
    const SizedBox(height: 12),
    FilledButton(
      onPressed: _busy == null ? () => _approve(row) : null,
      child: const Text('예약 요청 내용 확인'),
    ),
  ];

  bool _validPhone(String s) =>
      RegExp(r'^(?:0\d{8,10}|\+[1-9]\d{7,14})$').hasMatch(_normalizedPhone(s));

  String _normalizedPhone(String text) =>
      text.trim().replaceAll(RegExp(r'[- ()]'), '');

  bool _meteredStatus(Json row) =>
      _submitUnknown ||
      row['state'] == 'inquiry_pending' ||
      _text(row, 'receipt_id').isNotEmpty &&
          [
            'confirmed',
            'booking_pending',
            'cancelled',
            'uncertain',
          ].contains(row['state']);

  List<Widget> _historyWidgets() => [
    if (_history case final items?) ...[
      AssistantPrompt(
        items.isEmpty
            ? '이 기기에서 시작한 문의·예약 기록이 없어요.'
            : '어떤 문의를 이어서 볼까요? 접수 중인 문의나 예약의 최신 상태를 조회하면 헤이유미 토큰 1개를 사용해요.',
      ),
      for (final row in items)
        Card(
          child: ListTile(
            title: Text(_text(row, 'name')),
            subtitle: Text(
              [
                _statusLabel(row),
                '${row['party']}명',
                if (_text(row, 'date').isNotEmpty)
                  "${_text(row, 'date')} ${_text(row, 'time')} (한국시간)",
              ].join(' · '),
            ),
            trailing: const Icon(Icons.chevron_right),
            onTap: _busy == null ? () => _status(row) : null,
          ),
        ),
    ],
    TextButton.icon(
      onPressed: _busy == null ? _loadHistory : null,
      icon: const Icon(Icons.refresh),
      label: const Text('기록 새로고침'),
    ),
  ];
}
