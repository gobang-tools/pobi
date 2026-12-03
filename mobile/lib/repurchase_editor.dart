import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'desk.dart';

typedef RepurchaseFields = ({
  String name,
  int quantity,
  int? budget,
  String? preferredStore,
});

Future<RepurchaseFields?> editRepurchase(
  BuildContext context,
  Json item, {
  required bool sample,
}) => showDialog<RepurchaseFields>(
  context: context,
  builder: (_) => _Editor(item: item, sample: sample),
);

class _Editor extends StatefulWidget {
  const _Editor({required this.item, required this.sample});
  final Json item;
  final bool sample;
  @override
  State<_Editor> createState() => _EditorState();
}

class _EditorState extends State<_Editor> {
  final form = GlobalKey<FormState>();
  late String name = widget.item['name'];
  late String quantity = widget.item['quantity'].toString();
  late String budget = widget.item['budget']?.toString() ?? '';
  late String store = widget.item['preferred_store'] ?? '';
  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text('${widget.sample ? '예시 · ' : ''}바로가기 수정'),
    content: SingleChildScrollView(
      child: Form(
        key: form,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextFormField(
              initialValue: name,
              maxLength: 120,
              decoration: const InputDecoration(labelText: '바로가기 이름'),
              onChanged: (v) => name = v.trim(),
              validator: (v) =>
                  v == null || v.trim().isEmpty ? '이름을 입력해 주세요.' : null,
            ),
            TextFormField(
              initialValue: quantity,
              keyboardType: TextInputType.number,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
              decoration: const InputDecoration(labelText: '구매 수량'),
              onChanged: (v) => quantity = v,
              validator: (v) => (int.tryParse(v ?? '') ?? 0) <= 0
                  ? '1 이상의 수량을 입력해 주세요.'
                  : null,
            ),
            const SizedBox(height: 12),
            TextFormField(
              initialValue: budget,
              keyboardType: TextInputType.number,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
              decoration: const InputDecoration(
                labelText: '배송비 포함 예산 (선택)',
                suffixText: '원',
              ),
              onChanged: (v) => budget = v,
              validator: (v) =>
                  v != null && v.isNotEmpty && int.tryParse(v) == null
                  ? '예산을 확인해 주세요.'
                  : null,
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String>(
              initialValue: store,
              decoration: const InputDecoration(labelText: '선호 판매처'),
              items: const [
                DropdownMenuItem(value: '', child: Text('선호 없음')),
                DropdownMenuItem(value: 'coupang', child: Text('쿠팡')),
                DropdownMenuItem(value: 'naver', child: Text('네이버 스마트스토어')),
              ],
              onChanged: (v) => store = v ?? '',
            ),
          ],
        ),
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('취소'),
      ),
      FilledButton(
        onPressed: () {
          if (form.currentState!.validate()) {
            Navigator.pop(context, (
              name: name,
              quantity: int.parse(quantity),
              budget: int.tryParse(budget),
              preferredStore: store.isEmpty ? null : store,
            ));
          }
        },
        child: const Text('저장'),
      ),
    ],
  );
}
