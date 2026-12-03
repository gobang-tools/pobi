import 'desk.dart' show places;

typedef RequestChoice = (String kind, String place);

final _portfolio = RegExp(
  r'^(?:토스(?:앱)?(?:에서|로))?(?:내(?:가가입한)?)?(?:카드(?:랑|와|하고|및|·)(?:내가가입한|내)?보험|보험(?:이랑|과|및|·)(?:내)?카드)(?:을|를)?(?:찾아서|확인해서)?(?:한번에|모아서|다)?(?:비교해|찾아|조회해|확인해|보여)(?:줘|주세요)$',
);
final _rail = RegExp(
  r'^내일오전서울(?:역)?에서부산(?:역)?(?:(?:으로|로)?가는|행)(?:열차|기차)(?:시간표)?(?:를|을)?(?:찾아|알려|조회해|검색해)(?:줘|주세요)$',
);
final _location = RegExp(
  r'^(?:(맥(?:의)?웹에서|맥에서|웹에서)|((?:집(?:에(?:둔|있는))?)?안드로이드(?:폰)?(?:의)?지도(?:앱)?에서)|((?:맥근처(?:에(?:둔|있는))?|지정한)?아이폰(?:의)?지도(?:앱)?에서))?'
  r'(서울역|부산역|광화문)(?:을|를)?(?:찾아|검색해|조회해|알려)(?:줘|주세요)$',
);
const _shopEntry = r'(?:에서|의|[을를]?열(?:어서?|고))';
final _shopping = RegExp(
  r'^(?:(?:(?:집(?:에(?:둔|있는))?)?(안드로이드)(?:폰)?|(?:맥근처(?:에(?:둔|있는))?|지정한)?(아이폰))(?:에서|으로|의)?)?'
  '(?:(쿠팡)|토스앱$_shopEntry(?:토스쇼핑|쇼핑탭)|토스(?:쇼핑)?)'
  '(?:앱)?$_shopEntry?'
  r'오늘(?:의)?상품들?(?:목록)?(?:(?:을|를)?(?:좀)?(?:봐|보여|확인해|조회해|알려)(?:줘|주세요)|조회)?$',
);

/// A complete request selects the same lookup and target as the chips.
RequestChoice? readRequest(String input) {
  if (input.length > 120) return null;
  final compact = input
      .trim()
      .replaceAll(' ', '')
      .replaceFirst(RegExp(r'[.!?]$'), '');
  if (_portfolio.hasMatch(compact)) {
    return ('finance_portfolio', '');
  }
  if (_rail.hasMatch(compact)) return ('web_rail', '');
  final shop = _shopping.firstMatch(compact);
  if (shop != null) {
    return (
      shop.group(2) == null ? 'android_shop' : 'ios_shop',
      shop.group(3) == null ? 'toss' : 'coupang',
    );
  }
  final m = _location.firstMatch(compact);
  if (m == null) return null;
  final place = m.group(4)!;
  if (!places.contains(place)) return null;
  return (
    m.group(2) != null
        ? 'android_place'
        : m.group(3) != null
        ? 'ios_place'
        : 'web_place',
    place,
  );
}
