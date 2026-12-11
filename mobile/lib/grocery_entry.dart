import 'package:flutter/material.dart';

import 'desk.dart';
import 'grocery_page.dart';
import 'grocery_repeat.dart';
export 'grocery_repeat.dart' show GroceryRepeatRequest;
export 'grocery_said_items.dart' show groceryItemsLabel, groceryItemsSaid;

const groceryTitle = '우리 집 장보기';

Future<void> openGrocery(
  BuildContext context,
  Desk desk, {
  GroceryRepeatRequest? repeat,
  List<Json> saidItems = const [],
  String? initialBasketId,
  ValueChanged<String>? onBasketCreated,
}) async {
  if (!desk.paired) {
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('우리 집 장보기 기록을 보려면 홈에서 내 맥을 연결해 주세요.')),
    );
    return;
  }
  await Navigator.of(context).push<void>(
    MaterialPageRoute(
      builder: (_) => GroceryPage(
        desk: desk,
        repeat: repeat,
        saidItems: saidItems,
        initialBasketId: initialBasketId,
        onBasketCreated: onBasketCreated,
      ),
    ),
  );
}

class GroceryEntry extends StatelessWidget {
  const GroceryEntry({super.key, required this.desk});
  final Desk desk;

  @override
  Widget build(BuildContext context) => TextButton.icon(
    icon: const Icon(Icons.shopping_basket_outlined),
    label: const Text(groceryTitle),
    onPressed: () => openGrocery(context, desk),
  );
}
