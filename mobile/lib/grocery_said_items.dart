import 'desk.dart';

// Words that end the item list of a shopping sentence.
final _afterItems = RegExp(
  r'새벽\s*배송|장보기|장바구니|장\s*볼|장\s*본|시키|시켜|주문|사야|사려|담아|넣어|'
  r'(?:다\s*|딱\s*)?떨어[졌져지]|없어|없는데|비교|어디가|최저가|얼마|얼만',
);
final _cueTail = RegExp(r'^(?:해서|하고서|해\s*보고|한\s*(?:뒤|다음)에?)\s+');
// Only these say by themselves that the words before them are things to buy.
final _buyCue = RegExp(r'^(?:시키|시켜|주문|사야|사려|담아|넣어|(?:다\s*|딱\s*)?떨어)');
final _subjectCue = RegExp(r'^(?:(?:다\s*|딱\s*)?떨어|없어|없는데)');
final _previousOrder = RegExp(r'지난\s*번|저번|지난\s*(?:장보기|장바구니|주문)|직전\s*(?:장보기|장바구니|주문)');
final _purpose = RegExp(
  r'^.*(?:먹을|드실|마실|쓸|끓일|구울|볶을|부칠|필요한|오는|부탁한|부탁하신|챙겨\s*줄|사\s*달라는|사다\s*달라는)\s+',
);
final _leadIn = RegExp(
  r'^(?:(?:당장|일단|우선|그리고|그럼|지금|요즘|내일|오늘|모레|이번\s*(?:주말|주|달)|주말|아침|점심|저녁|밤|'
  r'집|우리\s*집|냉장고|목록|리스트)(?:에는|에도|에|엔|은|는|까지)?|'
  r'(?:열어\s*보니까|열어\s*보니|확인해\s*보니까|확인해\s*보니|보니까|보니)|'
  r'(?:쿠팡|마켓\s*컬리|컬리|네이버)에서|으로|로|에)(?:\s+|$)',
);
final _mainJoin = RegExp(r'(?:이랑|하고|랑)\s+|\s*[,·]\s*');
// 사과 · 한과 · 약과 · 다과 · 견과 · 모과 · 유과 are names, not "…과 …".
final _formalJoin = RegExp(r'(?<=[가-힣])(?:와|(?<![사한약다견모유])과)\s+');
final _notAnItem = RegExp(
  r'쿠팡|컬리|네이버|마켓|마트|말고|다른|딴|어디|얼마|기록|금액|목록|주문서|쿠폰|배송비|총액|'
  r'아까|그거|이거|저거|^(?:거|것|건)$|놈|내역|가격|결제|어제|그제|그저께|뭐|뭘|무엇|어떤|무슨|아무',
);
const _unit =
    r'(?:kg|ml|g|l|리터|킬로|그램|인분|봉지|박스|상자|세트|묶음|포기|송이|마리|개|봉|팩|통|병|캔|모|단|줄|판|구|입|매|롤|근)';
const _word = r'(?:한|두|세|네|다섯|여섯|반)';
final _amountOnly = RegExp(
  '^(?:\\d+(?:\\.\\d+)?|$_word)\\s*$_unit\$',
  caseSensitive: false,
);
final _amount = RegExp(
  '^(.*?)(?:\\s+($_word\\s*$_unit)|\\s*(\\d+(?:\\.\\d+)?\\s*$_unit))'
  '(?:\\s*(\\d+|$_word)\\s*개)?\$',
  caseSensitive: false,
);
const _counts = {'한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6};

int? _count(String? said) =>
    said == null ? null : int.tryParse(said) ?? _counts[said];

Json? _item(String piece, {bool stripSubjectGa = false}) {
  var name = piece.trim().replaceFirst(RegExp(r'\s+(?:좀|딱)$'), '');
  var spec = '';
  var quantity = 1;
  final amount = _amount.firstMatch(name);
  if (amount != null) {
    name = amount[1]!;
    final said = (amount[2] ?? amount[3])!.trim();
    final each = RegExp('^(\\d+|$_word)\\s*개\$').firstMatch(said);
    // "2개" is how many; "1L" · "한 박스" is which one.
    if (each != null && _count(each[1]) != null) {
      quantity = _count(each[1])!;
    } else {
      spec = said;
      quantity = _count(amount[4]) ?? 1;
    }
  }
  name = name.trim().replaceFirst(RegExp(r'(?<=[가-힣])[을를]$'), '').trim();
  if (stripSubjectGa) {
    name = name.replaceFirst(RegExp(r'(?<=[가-힣]{2})가$'), '').trim();
  }
  if (name.isEmpty ||
      _amountOnly.hasMatch(name) ||
      name.length > 20 ||
      name.split(RegExp(r'\s+')).length > 4 ||
      quantity < 1 ||
      _notAnItem.hasMatch(name)) {
    return null;
  }
  return {'name': name, 'spec': spec, 'quantity': quantity};
}

List<Json> _read(String words, {required bool bought, bool subjectCue = false}) {
  var said = words.trim();
  final purposed = _purpose.hasMatch(said);
  said = said.replaceFirst(_purpose, '');
  while (_leadIn.hasMatch(said)) {
    said = said.replaceFirst(_leadIn, '');
  }
  final pieces = [
    for (final part in said.split(_mainJoin)) ...part.split(_formalJoin),
  ].map((s) => s.trim()).where((s) => s.isNotEmpty).toList();
  // One bare word before "장보기" is as often a shop or a day as a product.
  if (pieces.isEmpty || (pieces.length == 1 && !purposed && !bought)) {
    return const [];
  }
  final items = <Json>[];
  for (var idx = 0; idx < pieces.length; idx++) {
    final item = _item(
      pieces[idx],
      stripSubjectGa: subjectCue && idx == pieces.length - 1,
    );
    // A wrong line in the form costs more than an empty form.
    if (item == null) return const [];
    if (items.every((i) => i['name'] != item['name'])) items.add(item);
  }
  return items;
}

/// Items the owner named in a new shopping sentence. Reads nothing when unsure.
List<Json> groceryItemsSaid(String text) {
  if (_previousOrder.hasMatch(text)) return const [];
  for (final sentence
      in text.split(RegExp(r'(?<!\d)[.!?]+|\n')).reversed) {
    var from = 0;
    for (final cue in _afterItems.allMatches(sentence)) {
      final tail = sentence.substring(cue.start);
      var words = sentence.substring(from, cue.start);
      // The rest of the cue word itself is not a product ("비교해서 닭가슴살이랑 …").
      if (from > 0) words = words.trimLeft().replaceFirst(_cueTail, '');
      final items = _read(
        words,
        bought: _buyCue.hasMatch(tail),
        subjectCue: _subjectCue.hasMatch(tail),
      );
      if (items.isNotEmpty) return items;
      from = cue.end;
    }
  }
  return const [];
}

/// A short name for the basket and the chat line, in the owner's words.
String groceryItemsLabel(List<Json> items) {
  final names = [for (final item in items) item['name'] as String];
  final all = names.join(' · ');
  return all.length <= 40 ? all : '${names.first} 외 ${names.length - 1}';
}
