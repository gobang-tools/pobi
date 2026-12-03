import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'design.dart';
import 'shopping_interest_home.dart';
import 'shopping_interests.dart';
import 'shopping_rankings.dart';

Future<void> openShoppingInterests(
  BuildContext context, {
  ShoppingCatalog? catalog,
}) => Navigator.of(context).push<void>(
  MaterialPageRoute(
    builder: (_) => Scaffold(
      appBar: AppBar(title: const Text('쇼핑 관심 목록')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            const AssistantPrompt('어떤 상품을 살펴볼까요? 인기 순위를 보거나 관심 있는 상품을 모아 두세요.'),
            PopularProductsEntry(catalog: catalog),
          ],
        ),
      ),
    ),
  ),
);

class PopularProductsEntry extends StatelessWidget {
  const PopularProductsEntry({super.key, this.interests, this.catalog});
  final ShoppingInterests? interests;
  final ShoppingCatalog? catalog;

  @override
  Widget build(BuildContext context) {
    final preferences = interests ?? ShoppingInterests.shared;
    final lists = catalog ?? ShoppingCatalog.shared;
    return ShoppingInterestHome(
      interests: preferences,
      catalog: lists,
      openRankings: () => Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) =>
              _PopularProducts(interests: preferences, catalog: lists),
        ),
      ),
    );
  }
}

class _PopularProducts extends StatefulWidget {
  const _PopularProducts({required this.interests, required this.catalog});
  final ShoppingInterests interests;
  final ShoppingCatalog catalog;
  @override
  State<_PopularProducts> createState() => _PopularProductsState();
}

class _PopularProductsState extends State<_PopularProducts> {
  ShoppingStore store = ShoppingStore.naver;
  late Future<ShoppingList?> list;

  @override
  void initState() {
    super.initState();
    list = widget.catalog.load(store);
  }

  void select(ShoppingStore selected, {bool refresh = false}) => setState(() {
    store = selected;
    list = widget.catalog.load(store, refresh: refresh);
  });

  Future<void> openSource() async {
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>('openSource', store.address);
    } on PlatformException {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('원문을 열 수 없어요. 연결을 확인해 주세요.')),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('인기 상품'),
        actions: [
          IconButton(
            tooltip: '목록 새로고침',
            icon: const Icon(Icons.refresh_rounded),
            onPressed: () => select(store, refresh: true),
          ),
        ],
      ),
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 6),
              child: SegmentedButton<ShoppingStore>(
                segments: [
                  for (final s in ShoppingStore.values)
                    ButtonSegment(value: s, label: Text(s.tab)),
                ],
                selected: {store},
                showSelectedIcon: false,
                onSelectionChanged: (selected) => select(selected.single),
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      store.heading,
                      style: const TextStyle(color: dim),
                    ),
                  ),
                  TextButton(onPressed: openSource, child: const Text('원문 열기')),
                ],
              ),
            ),
            const Divider(),
            Expanded(
              child: FutureBuilder<ShoppingList?>(
                future: list,
                builder: (context, snapshot) {
                  if (snapshot.connectionState != ConnectionState.done) {
                    return const Center(
                      child: CircularProgressIndicator(
                        semanticsLabel: '인기 상품 조회 중',
                      ),
                    );
                  }
                  final result = snapshot.data;
                  if (snapshot.hasError || result == null) {
                    return Center(
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Text('공식 상품 목록을 확인할 수 없어요.'),
                          TextButton(
                            onPressed: () => select(store, refresh: true),
                            child: const Text('다시 시도'),
                          ),
                        ],
                      ),
                    );
                  }
                  return ListView.separated(
                    padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
                    itemCount: result.items.length + 1,
                    separatorBuilder: (_, index) => index == 0
                        ? const SizedBox(height: 8)
                        : const Divider(),
                    itemBuilder: (context, index) {
                      if (index == 0) {
                        final date = result.basisDate;
                        return Text(
                          [
                            if (date != null) '$date 기준',
                            store.description,
                          ].join(' · '),
                          style: const TextStyle(color: dim),
                        );
                      }
                      final item = result.items[index - 1];
                      return ListTile(
                        contentPadding: const EdgeInsets.symmetric(
                          horizontal: 6,
                          vertical: 3,
                        ),
                        leading: item.rank == null
                            ? null
                            : Text(
                                '${item.rank}위',
                                style: const TextStyle(
                                  fontWeight: FontWeight.bold,
                                  color: brandBlue,
                                ),
                              ),
                        title: Text(item.name),
                        trailing: ListenableBuilder(
                          listenable: widget.interests,
                          builder: (_, _) => ProductBookmark(
                            product: (store: store, name: item.name),
                            interests: widget.interests,
                          ),
                        ),
                      );
                    },
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }
}
