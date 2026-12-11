// What the owner named in a new shopping sentence must reach the new-basket form.
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/grocery_said_items.dart';

List<String> _names(String text) => [
  for (final item in groceryItemsSaid(text)) item['name'] as String,
];

void main() {
  test('items joined by 랑 before a delivery word are read', () {
    expect(
      _names('내일 아침에 먹을 샤브샤브 밀키트랑 애호박 새벽배송으로 시키려는데 장바구니 총액 어디가 제일 낫지?'),
      ['샤브샤브 밀키트', '애호박'],
    );
  });

  test('only the shopping sentence of a longer message is read', () {
    expect(
      _names('그건 주말에 매장 가서 발색 보고 살게. 당장 내일 아침 먹을 우유랑 식빵 새벽배송 장보기 비교부터 해줘'),
      ['우유', '식빵'],
    );
  });

  test('items that ran out are read without keeping fridge observation verbs', () {
    expect(_names('집에 두부랑 대파 다 떨어졌는데 장볼 목록에 넣어줘'), ['두부', '대파']);
    expect(
      _names('냉장고 보니까 우유랑 계란 다 떨어졌네, 컬리랑 쿠팡 새벽배송 장보기 비교 좀 해줘'),
      ['우유', '계란'],
    );
    expect(_names('냉장고 열어보니 계란이랑 대파가 딱 떨어졌네'), ['계란', '대파']);
  });

  test('a single item keeps the amount words as its spec', () {
    final items = groceryItemsSaid('우리 영감님 드실 두유 한 박스 시켜야 쓰겠는데');
    expect(items.length, 1);
    expect(items.single['name'], '두유');
    expect(items.single['spec'], '한 박스');
    expect(items.single['quantity'], 1);
  });

  test('a count in 개 becomes the quantity and a size stays as the spec', () {
    final items = groceryItemsSaid('계란 30구랑 우유 1L 2개 새벽배송으로 시켜줘');
    expect(items.length, 2);
    expect(items[0]['name'], '계란');
    expect(items[0]['spec'], '30구');
    expect(items[0]['quantity'], 1);
    expect(items[1]['name'], '우유');
    expect(items[1]['spec'], '1L');
    expect(items[1]['quantity'], 2);
  });

  test('와 · 과 · 하고 · comma also separate items, and 사과 stays whole', () {
    expect(_names('우유와 식빵 새벽배송 장보기 해줘'), ['우유', '식빵']);
    expect(_names('사과랑 배 장보기 비교해줘'), ['사과', '배']);
    expect(_names('사과 한 봉지하고 우유 장바구니에 담아줘'), ['사과', '우유']);
    expect(_names('양파, 감자, 당근 장보기 비교해줘'), ['양파', '감자', '당근']);
  });

  test('an item without a spec leaves the spec empty for the owner to fill', () {
    final items = groceryItemsSaid('우유랑 식빵 장보기 비교해줘');
    expect(items[0]['spec'], '');
    expect(items[0]['quantity'], 1);
  });

  test('sentences that name no item read nothing', () {
    for (final text in [
      '우리 집 장보기',
      '장보기 기록 보여줘',
      '이번 달 장본 금액 얼마야',
      '쿠팡 말고 딴 데 얼만지 봐줘',
      '새벽배송 장보기 비교해줘',
      '검은콩 든 비싼 거 말고 아까 그 싼 놈으로 비교해바',
      '장바구니 총액 어디가 제일 낫지?',
      '내일 아침까지 오는 새벽배송 장보기 열어줘',
    ]) {
      expect(groceryItemsSaid(text), isEmpty, reason: text);
    }
  });

  test('question words, time words and a missing thing that is not food read nothing', () {
    for (final text in [
      '오늘 뭐 사야 하지',
      '시간 없는데 장보기 대신 해줘',
      '어제 주문한 거 장보기 기록에 넣어줘',
      '엄마가 부탁한 장보기 해줘',
      '엄마가 부탁한 거 사야 해',
      '이마트 장보기 열어줘',
      '주말 장보기 준비하자',
      '컬리 장바구니 열어줘',
    ]) {
      expect(groceryItemsSaid(text), isEmpty, reason: text);
    }
  });

  test('a person-requested clause like 엄마가 부탁한 is stripped from the first item', () {
    expect(_names('엄마가 부탁한 우유랑 계란 장보기 해줘'), ['우유', '계란']);
    expect(_names('엄마가 부탁한 우유 시켜줘'), ['우유']);
  });

  test('a piece that is only an amount cancels the read instead of guessing', () {
    expect(groceryItemsSaid('파프리카 노랑 한 개 시켜줘'), isEmpty);
  });

  test('the shop before 에서 is not an item', () {
    expect(_names('쿠팡에서 우유랑 계란 시켜줘'), ['우유', '계란']);
  });

  test('everyday buy sentences keep amount and count apart', () {
    final items = groceryItemsSaid('검은콩 두유 한 박스랑 생수 2L 6개 장보기');
    expect(items[0]['name'], '검은콩 두유');
    expect(items[0]['spec'], '한 박스');
    expect(items[1]['name'], '생수');
    expect(items[1]['spec'], '2L');
    expect(items[1]['quantity'], 6);
    expect(_names('우유 다 떨어졌어'), ['우유']);
    expect(_names('장보기 목록에 두부랑 대파 넣어줘'), ['두부', '대파']);
  });

  test('the verb ending left over from a word like 비교해서 is not kept in the first item', () {
    // T12-13 첫 차례 (2층 측정 2026-12-07): 새 장바구니의 첫 품목 이름이 '해서 닭가슴살'로 들어갔다.
    final items = groceryItemsSaid('이번 주 마켓컬리랑 쿠팡 새벽배송 장보기 비교해서 닭가슴살이랑 양상추 담아둘래');
    expect([for (final i in items) i['name']], ['닭가슴살', '양상추']);
  });

  test('a repeat of a past order is left to the repeat flow', () {
    for (final text in ['지난번에 산 우유랑 세제 다시 비교해줘', '저번 장보기 우유랑 계란 이어서 비교해줘']) {
      expect(groceryItemsSaid(text), isEmpty, reason: text);
    }
  });

  test('the label lists the names the owner said', () {
    expect(
      groceryItemsLabel(groceryItemsSaid('우유랑 식빵 장보기 비교해줘')),
      '우유 · 식빵',
    );
  });
}
