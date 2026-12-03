import 'package:flutter/material.dart';

import 'desk.dart';
import 'design.dart';

/// A repeat shopping request stays on the paired device and its Mac.
class GroceryRepeatRequest {
  const GroceryRepeatRequest(this.terms);
  final List<String> terms;

  // Product-specific and whole-basket requests use the same price wording.
  static const _priceQuestion = r'어디가\s*(?:얼마(?:나)?\s*)?(?:더\s*)?[싸싼]';
  static final _repeatIntent = RegExp('다시|이어\\s*서|비교|최저가|$_priceQuestion');
  static final _priceOrPurchase = RegExp(
    '$_priceQuestion|최저가|쿠폰.*비교|'
    r'(?:샀던|구매한|산\s|이랑\s|랑\s).*(?:다시|비교)',
  );
  static final _afterItems = RegExp(
    r'장보기|장바구니|내일|오늘|새벽\s*배송|다시|이어\s*서|어디가|최저가|비교|'
    r'(?:이번(?:에|의)?\s*)?(?:내\s*)?(?:쿠폰|배송비)',
  );

  static GroceryRepeatRequest? parse(String text) {
    final previous = RegExp(
      r'지난\s*번(?:에)?|저번(?:에)?|지난\s*(?=장보기|장바구니|주문)|직전\s*(?=장보기|장바구니|주문)',
    ).firstMatch(text);
    if (!_repeatIntent.hasMatch(text)) return null;
    if (previous == null) {
      final reuseItems = RegExp(
        r'^(?:상품명|품목)\s*(?:과|이랑|·|,)\s*(?:규격\s*[·,]\s*)?수량[을은]?\s*'
        r'다시\s*(?:입력하지\s*않고|입력\s*없이|안\s*(?:쓰고|넣고))',
      ).hasMatch(text.trimLeft());
      return reuseItems && text.contains('쿠폰') && text.contains('배송비')
          ? const GroceryRepeatRequest([])
          : null;
    }
    final tail = text.substring(previous.end).trim();
    final grocery = RegExp(
      r'장보기|장바구니|장\s*본|새벽\s*배송|지난\s*주문(?:으로|에서)',
    ).hasMatch(text);
    if (!grocery &&
        (!_priceOrPurchase.hasMatch(text) ||
            RegExp(r'기차|열차|숙소|항공|식당|보험|카드|공모전|티켓').hasMatch(text))) {
      return null;
    }
    final prefix = tail
        .replaceFirst(RegExp(r'^(?:장보기|장바구니|주문)(?:에서|으로|로|를|을)?\s*'), '')
        .replaceFirst(RegExp(r'^(?:샀던|산|구매한|장\s*본)\s*'), '')
        .split(_afterItems)
        .first
        .replaceFirst(RegExp(r'[\s,·.!?]+$'), '')
        .trim()
        .replaceFirst(RegExp(r'(?:^|\s+)그대로$'), '')
        .trim();
    final terms = prefix
        .split(RegExp(r'(?:이랑|하고|랑)\s+|\s+및\s+|[,·]'))
        .map((s) => s.trim().replaceFirst(RegExp(r'(?:으로|만|을|를)$'), ''))
        .where((s) => s.isNotEmpty)
        .toSet()
        .toList();
    return GroceryRepeatRequest(terms);
  }

  bool canRepeat(Json row) {
    final actual = row['actual'];
    return actual is Json &&
        (actual['status'] == 'paid' || actual['status'] == 'delivered') &&
        actual['matched'] == true &&
        itemsFor(row).isNotEmpty;
  }

  List<Json> itemsFor(Json row) {
    final all = (row['items'] as List).cast<Json>();
    if (terms.isEmpty) return all;
    String key(String value) =>
        value.toLowerCase().replaceAll(RegExp(r'\s+'), '');
    bool matches(Json item, String term) =>
        key('${item['name']} ${item['spec']}').contains(key(term));
    if (!terms.every((term) => all.any((item) => matches(item, term)))) {
      return [];
    }
    return all
        .where((item) => terms.any((term) => matches(item, term)))
        .toList();
  }
}

class GroceryRepeatChoices extends StatelessWidget {
  const GroceryRepeatChoices({
    super.key,
    required this.request,
    required this.rows,
    required this.onRepeat,
    required this.onResume,
    required this.onBrowse,
  });
  final GroceryRepeatRequest request;
  final List<Json> rows;
  final ValueChanged<Json> onRepeat, onResume;
  final VoidCallback onBrowse;

  @override
  Widget build(BuildContext context) {
    DateTime? paidAt(Json row) =>
        DateTime.tryParse(row['actual']?['paid_at'] as String? ?? '');
    final purchased = rows.where(request.canRepeat).toList()
      ..sort((a, b) {
        final first = paidAt(a), second = paidAt(b);
        if (first == null) return second == null ? 0 : 1;
        return second == null ? -1 : second.compareTo(first);
      });
    // Resuming keeps the complete basket; don't silently include unrequested products.
    final drafts = rows
        .where(
          (row) =>
              row['actual'] == null &&
              request.itemsFor(row).length == (row['items'] as List).length,
        )
        .toList();
    Widget choice(Json row, {bool resume = false}) {
      final paid = paidAt(row)?.toUtc().add(const Duration(hours: 9));
      final items = request.itemsFor(row);
      return ListTile(
        title: Text(row['title'] as String),
        subtitle: Text(
          [
            if (!resume)
              paid == null
                  ? '결제 시각 미확인'
                  : '결제 ${paid.toIso8601String().substring(0, 16).replaceFirst('T', ' ')} · 한국시간',
            items
                .map((i) => "${i['name']} ${i['spec']} × ${i['quantity']}")
                .join(' · '),
          ].join('\n'),
        ),
        trailing: const Icon(Icons.chevron_right),
        onTap: () => resume ? onResume(row) : onRepeat(row),
      );
    }

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
      children: [
        AssistantPrompt(
          request.terms.isEmpty
              ? '지난 주문의 품목으로 이번 가격을 비교할까요?'
              : '찾는 품목 · ${request.terms.join(' · ')}\n이번에 가져올 규격과 수량을 확인해 주세요.',
        ),
        const Heading('지난 결제에서 가져오기'),
        if (purchased.isNotEmpty) ...[
          choice(purchased.first),
          if (purchased.length > 1)
            ExpansionTile(
              title: const Text('다른 지난 주문'),
              children: [for (final row in purchased.skip(1)) choice(row)],
            ),
        ] else
          const Note('조건에 맞는 지난 결제 기록이 없어요. 장보기 기록에서 직접 고르거나 새로 담을 수 있어요.'),
        if (drafts.isNotEmpty)
          ExpansionTile(
            title: const Text('작성 중인 장바구니 이어서 비교'),
            children: [for (final row in drafts) choice(row, resume: true)],
          ),
        TextButton(onPressed: onBrowse, child: const Text('전체 장보기 기록 보기')),
      ],
    );
  }
}
