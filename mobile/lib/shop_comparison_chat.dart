import 'dart:async';

import 'package:flutter/material.dart';

import 'desk.dart';
import 'design.dart';
import 'shop_comparison.dart';

typedef _ShopIds = ({String coupang, String toss});

// Extract a suggestion only when the wording identifies a product phrase.
// Unrecognized requests open the same review with an empty local field.
String readComparisonKeyword(String text) {
  final stores = RegExp(
    r'(?:쿠팡\s*(?:이랑|랑|하고|과|와|및|·|,|/)\s*토스\s*쇼핑|토스\s*쇼핑\s*(?:이랑|랑|하고|과|와|및|·|,|/)\s*쿠팡)\s*(?:에서|의|에)?',
  );
  final match = stores.firstMatch(text);
  if (match == null) return '';
  final after = text.substring(match.end).trim();
  final action = RegExp(r'^(.*?)\s*(?:을|를)?\s*(?:좀\s*)?(?:찾아|검색해|조회해|비교해|보여)');
  final following = action.firstMatch(after)?[1]?.trim();
  final product = following != null && following.isNotEmpty
      ? following
      : RegExp(
          r'^(.+?)(?:을|를)\s*$',
        ).firstMatch(text.substring(0, match.start).trim())?[1];
  if (product == null ||
      product.trim().length > 80 ||
      RegExp(r'[.!?\n]|같은\s*용량|오늘\s*상품').hasMatch(product)) {
    return '';
  }
  return product.trim();
}

class ShopComparisonCard extends StatefulWidget {
  const ShopComparisonCard({
    super.key,
    required this.desk,
    required this.initialKeyword,
    this.previous,
  });
  final Desk desk;
  final String initialKeyword;
  final ({String coupang, String toss})? previous;

  @override
  State<ShopComparisonCard> createState() => _ShopComparisonCardState();
}

class _ShopComparisonCardState extends State<ShopComparisonCard>
    with AutomaticKeepAliveClientMixin {
  late final keyword = TextEditingController(text: widget.initialKeyword);
  String? requestKey, error, result;
  _ShopIds? ids;
  bool cancelled = false, working = false, confirming = false;
  Timer? timer;

  late final (String?, String?) owner;
  (String?, String?) get currentOwner =>
      (widget.desk.serverHost, widget.desk.deviceId);
  bool get active => mounted && widget.desk.paired && owner == currentOwner;

  @override
  void initState() {
    super.initState();
    owner = currentOwner;
  }

  @override
  bool get wantKeepAlive => true;

  @override
  void dispose() {
    timer?.cancel();
    keyword.dispose();
    super.dispose();
  }

  Future<void> _confirm() async {
    if (working || ids != null || keyword.text.trim().isEmpty) return;
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      confirming = true;
      working = true;
      error = null;
    });
    final desk = widget.desk;
    try {
      requestKey ??= desk.pendingShopComparisonKey ?? Desk.key();
      final pair =
          widget.previous ?? await desk.createShopComparison(requestKey!);
      if (!active) return;
      setState(() {
        ids = pair;
        working = false;
      });
      await _refresh();
    } on Exception catch (failure) {
      if (!active) return;
      setState(() {
        working = false;
        if (failure is Problem && failure.status == 410) {
          requestKey = null;
          confirming = false;
        }
        error = failure is Problem
            ? failure.message
            : '접수 응답을 확인하지 못했어요. 같은 요청으로 다시 확인해 주세요.';
      });
    }
  }

  Future<void> _refresh() async {
    final pair = ids;
    if (!active || working || pair == null) return;
    timer?.cancel();
    setState(() {
      working = true;
      error = null;
    });
    final desk = widget.desk;
    try {
      final readCoupang = await desk.loadTask(pair.coupang);
      if (!active) return;
      final readToss = await desk.loadTask(pair.toss);
      if (!active) return;
      final coupang = readCoupang ? desk.byId(pair.coupang) : null;
      final toss = readToss ? desk.byId(pair.toss) : null;
      final missing = [if (coupang == null) '쿠팡', if (toss == null) '토스쇼핑'];
      setState(() {
        result = compareShopTasks(keyword.text.trim(), coupang, toss);
        if (missing.isNotEmpty) {
          error = '${missing.join('·')} 상태를 확인하지 못했어요. 연결을 확인하고 새로고침해 주세요.';
        }
      });
      if ([
        coupang,
        toss,
      ].any((t) => t?.state == 'queued' || t?.state == 'running')) {
        timer = Timer(const Duration(seconds: 5), _refresh);
      }
    } on Exception {
      if (active) {
        setState(() {
          result = null;
          error = '두 작업의 상태를 확인하지 못했어요. 연결을 확인하고 새로고침해 주세요.';
        });
      }
    } finally {
      if (active) setState(() => working = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    if (cancelled) return const Text('상품 비교 검토를 닫았어요.');
    final previous = widget.previous != null;
    final retry =
        !previous &&
        (confirming || widget.desk.pendingShopComparisonKey != null);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          ids != null ? '“${keyword.text.trim()}” 비교 결과' : '쿠팡 · 토스쇼핑',
          style: const TextStyle(
            color: ink,
            fontSize: 19,
            fontWeight: FontWeight.w700,
          ),
        ),
        const SizedBox(height: 8),
        if (ids == null) ...[
          Text(
            previous
                ? '지난 두 작업에서 비교할 상품명을 입력해 주세요.'
                : '등록된 안드로이드에서 오늘 상품을 각각 최대 3개 읽어요. 이 휴대폰에서 검색어로 추리고 같은 용량의 표시 가격을 비교해요.',
          ),
          const SizedBox(height: 12),
          TextField(
            key: const ValueKey('comparison-keyword'),
            controller: keyword,
            readOnly: confirming,
            maxLength: 80,
            enableIMEPersonalizedLearning: false,
            autocorrect: false,
            enableSuggestions: false,
            decoration: const InputDecoration(
              labelText: '이 휴대폰에서 찾을 상품',
              hintText: '예: 무향 세제',
              counterText: '',
            ),
            onChanged: (_) => setState(() {}),
          ),
        ],
        if (result != null)
          SelectableText(result!, style: const TextStyle(height: 1.5)),
        if (error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ),
        const SizedBox(height: 12),
        if (ids == null)
          Wrap(
            spacing: 8,
            children: [
              FilledButton(
                onPressed: working || keyword.text.trim().isEmpty
                    ? null
                    : _confirm,
                child: Text(
                  working
                      ? '확인 중…'
                      : previous
                      ? '기존 결과 보기'
                      : retry
                      ? '접수 다시 확인'
                      : '두 쇼핑몰 조회',
                ),
              ),
              if (!confirming)
                TextButton(
                  onPressed: () => setState(() => cancelled = true),
                  child: const Text('취소'),
                ),
            ],
          )
        else
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton.icon(
              onPressed: working ? null : _refresh,
              icon: const Icon(Icons.refresh, size: 18),
              label: Text(working ? '상태 확인 중…' : '결과 새로고침'),
            ),
          ),
      ],
    );
  }
}
