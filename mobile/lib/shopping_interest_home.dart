import 'package:flutter/material.dart';

import 'design.dart';
import 'shopping_interests.dart';
import 'shopping_rankings.dart';

class ProductBookmark extends StatelessWidget {
  const ProductBookmark({
    super.key,
    required this.product,
    required this.interests,
  });
  final SavedProduct product;
  final ShoppingInterests interests;

  @override
  Widget build(BuildContext context) {
    final saved = interests.products.contains(product);
    return IconButton(
      tooltip: '${product.name} ${saved ? '저장 해제' : '저장'}',
      icon: Icon(
        saved ? Icons.bookmark_rounded : Icons.bookmark_border_rounded,
      ),
      color: saved ? brandBlue : dim,
      onPressed: !interests.editable
          ? null
          : () async {
              if (!saved &&
                  interests.products.length == ShoppingInterests.maxProducts) {
                ScaffoldMessenger.of(context).showSnackBar(
                  const SnackBar(
                    content: Text(
                      '상품은 최대 ${ShoppingInterests.maxProducts}개까지 저장할 수 있어요.',
                    ),
                  ),
                );
                return;
              }
              final messenger = ScaffoldMessenger.of(context);
              if (!await interests.toggle(product) && messenger.mounted) {
                messenger.showSnackBar(
                  const SnackBar(content: Text('변경을 저장하지 못했어요. 다시 시도해 주세요.')),
                );
              }
            },
    );
  }
}

class ShoppingInterestHome extends StatefulWidget {
  const ShoppingInterestHome({
    super.key,
    required this.interests,
    required this.catalog,
    required this.openRankings,
  });
  final ShoppingInterests interests;
  final ShoppingCatalog catalog;
  final Future<void> Function() openRankings;

  @override
  State<ShoppingInterestHome> createState() => _ShoppingInterestHomeState();
}

class _ShoppingInterestHomeState extends State<ShoppingInterestHome> {
  Future<Map<ShoppingStore, ShoppingList?>>? matches;
  final expanded = <String>{};

  @override
  void initState() {
    super.initState();
    widget.interests.addListener(update);
    widget.interests.read();
    if (widget.interests.keywords.isNotEmpty) matches = loadMatches();
  }

  void update() {
    setState(() {
      if (widget.interests.keywords.isEmpty) {
        matches = null;
      } else {
        matches ??= loadMatches();
      }
    });
  }

  Future<Map<ShoppingStore, ShoppingList?>> loadMatches({
    bool refresh = false,
  }) async {
    final results = await Future.wait([
      for (final store in ShoppingStore.values)
        widget.catalog.load(store, refresh: refresh),
    ]);
    return Map.fromIterables(ShoppingStore.values, results);
  }

  @override
  void dispose() {
    widget.interests.removeListener(update);
    super.dispose();
  }

  Future<void> addKeyword() async {
    final interests = widget.interests;
    final messenger = ScaffoldMessenger.of(context);
    if (interests.keywords.length >= ShoppingInterests.maxKeywords) {
      messenger.showSnackBar(
        const SnackBar(
          content: Text(
            '관심어는 최대 ${ShoppingInterests.maxKeywords}개까지 등록할 수 있어요.',
          ),
        ),
      );
      return;
    }
    var input = '';
    final keyword = await showDialog<String>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (_, redraw) {
          final word = input.trim();
          void submit() {
            if (word.isNotEmpty) Navigator.of(dialogContext).pop(word);
          }

          return AlertDialog(
            title: const Text('관심어 추가'),
            content: TextField(
              autofocus: true,
              maxLength: ShoppingInterests.maxKeywordLength,
              enableSuggestions: false,
              autocorrect: false,
              textInputAction: TextInputAction.done,
              decoration: const InputDecoration(
                labelText: '관심 있는 상품명이나 단어',
                hintText: '예: 캠핑',
              ),
              onChanged: (value) => redraw(() => input = value),
              onSubmitted: (_) => submit(),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.of(dialogContext).pop(),
                child: const Text('취소'),
              ),
              TextButton(
                onPressed: word.isEmpty ? null : submit,
                child: const Text('추가'),
              ),
            ],
          );
        },
      ),
    );
    if (keyword != null &&
        !await interests.addKeyword(keyword) &&
        messenger.mounted) {
      messenger.showSnackBar(
        const SnackBar(content: Text('관심어를 저장하지 못했어요. 다시 시도해 주세요.')),
      );
    }
  }

  Future<void> removeKeyword(String word) async {
    final messenger = ScaffoldMessenger.of(context);
    if (!await widget.interests.removeKeyword(word) && messenger.mounted) {
      messenger.showSnackBar(
        const SnackBar(content: Text('관심어를 지우지 못했어요. 다시 시도해 주세요.')),
      );
    }
  }

  Widget group(
    ShoppingStore store,
    List<String> names, {
    required bool saved,
    String? date,
  }) {
    final id = '${store.name}/$saved';
    final showAll = expanded.contains(id);
    final source = store == ShoppingStore.naver ? '네이버 스마트스토어' : '쿠팡 베스트 어워즈';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(
            [
              source,
              if (saved) '저장한 상품',
              if (date != null) '$date 기준',
            ].join(' · '),
            style: const TextStyle(color: dim, fontSize: 13),
          ),
        ),
        for (final name in showAll ? names : names.take(2))
          Row(
            children: [
              Expanded(
                child: Text(name, maxLines: 3, overflow: TextOverflow.ellipsis),
              ),
              ProductBookmark(
                product: (store: store, name: name),
                interests: widget.interests,
              ),
            ],
          ),
        if (names.length > 2)
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton(
              onPressed: () => setState(() {
                if (showAll) {
                  expanded.remove(id);
                } else {
                  expanded.add(id);
                }
              }),
              child: Text(showAll ? '접기' : '${names.length - 2}개 더 보기'),
            ),
          ),
      ],
    );
  }

  Widget keywordResults() => FutureBuilder<Map<ShoppingStore, ShoppingList?>>(
    future: matches,
    builder: (context, snapshot) {
      final done = snapshot.connectionState == ConnectionState.done;
      final results = snapshot.data ?? const {};
      final words = widget.interests.keywords
          .map((w) => w.toLowerCase())
          .toList();
      final groups = <Widget>[];
      var matched = false;
      for (final store in ShoppingStore.values) {
        final list = results[store];
        if (list == null) {
          if (done) {
            groups.add(
              Text(
                '${store.tab} 목록을 불러오지 못했어요.',
                style: const TextStyle(color: dim),
              ),
            );
          }
          continue;
        }
        final names = <String>{};
        for (final item in list.items) {
          if (!words.any(item.name.toLowerCase().contains)) continue;
          matched = true;
          if (!widget.interests.products.contains((
            store: store,
            name: item.name,
          ))) {
            names.add(item.name);
          }
        }
        if (names.isNotEmpty) {
          groups.add(
            group(store, names.toList(), saved: false, date: list.basisDate),
          );
        }
      }
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Expanded(
                child: Text(
                  '관심어와 맞는 상품',
                  style: TextStyle(fontWeight: FontWeight.bold),
                ),
              ),
              IconButton(
                tooltip: '관심어 결과 새로고침',
                onPressed: done
                    ? () => setState(() {
                        matches = loadMatches(refresh: true);
                      })
                    : null,
                icon: const Icon(Icons.refresh_rounded),
              ),
            ],
          ),
          const Text(
            '네이버 구매 순위와 쿠팡 수상 목록에서 각각 최대 10개를 대조해요.',
            style: TextStyle(color: dim, fontSize: 13),
          ),
          if (!done)
            const LinearProgressIndicator(semanticsLabel: '관심어 상품 조회 중')
          else ...[
            ...groups,
            if (!matched && results.values.any((s) => s != null))
              const Text('확인한 목록에 관심어와 맞는 상품이 없어요.'),
            if (matched && groups.isEmpty) const Text('일치한 상품을 모두 저장했어요.'),
          ],
        ],
      );
    },
  );

  @override
  Widget build(BuildContext context) {
    final interests = widget.interests;
    final add = Tooltip(
      message: '관심어 추가',
      excludeFromSemantics: true,
      child: TextButton.icon(
        onPressed: interests.editable ? addKeyword : null,
        icon: const Icon(Icons.add_rounded, size: 18),
        label: const Text('관심어', semanticsLabel: '관심어 추가'),
      ),
    );
    final hasItems =
        interests.products.isNotEmpty || interests.keywords.isNotEmpty;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!hasItems)
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text(
              '내 관심 상품',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            subtitle: Text(
              interests.readFailed
                  ? '이 기기의 관심 목록을 읽지 못했어요.'
                  : interests.ready
                  ? '인기 상품에서 북마크를 누르거나 관심어를 추가하세요.'
                  : '저장한 상품을 확인하고 있어요.',
            ),
            trailing: interests.readFailed
                ? IconButton(
                    onPressed: interests.read,
                    tooltip: '관심 목록 다시 읽기',
                    icon: const Icon(Icons.refresh_rounded),
                  )
                : add,
          )
        else ...[
          Heading('내 관심 상품', trailing: add),
          SheetBox(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final store in ShoppingStore.values)
                  if (interests.products.any((p) => p.store == store))
                    group(
                      store,
                      interests.products
                          .where((p) => p.store == store)
                          .map((p) => p.name)
                          .toList(),
                      saved: true,
                    ),
                if (interests.keywords.isNotEmpty) ...[
                  Wrap(
                    spacing: 6,
                    children: [
                      for (final word in interests.keywords)
                        InputChip(
                          label: Text(word),
                          deleteButtonTooltipMessage: '$word 관심어 삭제',
                          onDeleted: interests.editable
                              ? () => removeKeyword(word)
                              : null,
                        ),
                    ],
                  ),
                  keywordResults(),
                ],
              ],
            ),
          ),
        ],
        Semantics(
          container: true,
          button: true,
          child: ListTile(
            leading: const Icon(Icons.trending_up_rounded),
            title: const Text('인기 상품'),
            subtitle: const Text('네이버 스마트스토어 · 쿠팡 베스트 어워즈'),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: () async {
              await widget.openRankings();
              if (mounted && widget.interests.keywords.isNotEmpty) {
                setState(() {
                  matches = loadMatches();
                });
              }
            },
          ),
        ),
      ],
    );
  }
}
