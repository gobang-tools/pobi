// Express-bus stops, one per line as the KOBUS departure picker names them
// (read from the public route lookup page on 2026-12-06; names only).
// One city can have several stops, so the reader keeps the city the owner said
// apart from the stop the site lists.
const kobusStops = <String>[
  '가톨릭관동대강릉', '강릉', '강진', '경북도청', '경주', '경포해변', '고대조치원', '고양백석', '고창', '고흥', '공주', '광양',
  '광주(유·스퀘어)', '광주비아', '교통대', '구례', '구리', '구미', '군산', '군산대야', '금산', '김제', '김해', '김해장유', '나주',
  '나주혁신', '낙동강(휴)상행', '낙동강(휴)하행', '남원', '내포', '녹동', '논산', '능주', '담양', '당진', '당진기지시', '대구용계',
  '대전도룡', '대전복합', '대전청사(샘머리)', '덕산스파', '동광양(중마)', '동대구', '동산해변', '동서울', '동아방송대', '동천(호남)', '동해',
  '두원공대입구', '마산(NC파크)', '마산내서', '목포', '무안', '배방정류소', '벌교', '병점', '병점역', '보령', '보성', '부산', '부안',
  '부여', '삼척', '삼척해변', '상주', '서대구', '서부산(사상)', '서산', '서울경부', '서천', '서충주', '선문대', '선산(휴)상행',
  '선산(휴)하행', '섬진강(휴)상행', '섬진강(휴)하행', '성남(분당)', '세종2청사', '세종국무조정실', '세종시청', '세종아름동', '세종연구단지',
  '세종청사', '세종터미널', '센트럴시티(서울)', '속초', '송광사', '수원', '순창', '순천', '순천신대지구', '시흥(시화)', '신갈시외(두진A)',
  '신갈영덕(고속도로)', '신대CGV', '신탄진역', '아산둔포', '아산서부(호서대)', '아산온양', '아산탕정사무소', '아산테크노밸리', '안동', '안면도',
  '안산', '안성', '안성공도', '안성대림', '안성중대', '안성중대앞', '안성풍림', '안성한경', '안성회관', '안양역', '양양', '여수', '여주',
  '여주대', '여주프리미엄아울렛', '여천', '연무대', '영광', '영덕', '영암', '영월', '영주', '영천', '영천망정동', '영통', '영해', '예산',
  '예천', '오산', '옥과', '완도', '완도항', '용인', '용인기흥역', '용인신갈(고가밑)', '용인유림', '울산', '울산신복', '원동', '원주',
  '원주기업도시', '원주문막', '원주심사평가원', '원주의료진흥원', '원주혁신', '유구', '유성복합', '의정부', '의정부역', '이천', '이천부발(신하리)',
  '익산', '익산어양', '익산팔봉', '인삼랜드(휴)상행', '인삼랜드(휴)하행', '인천', '인천공항T1', '인천공항T2', '일죽', '임자(대광)',
  '임자(진리)', '장성', '장흥', '전북강진', '전북혁신', '전주고속터미널', '전주역', '전주호남제일문', '점촌(문경시청)', '정산', '정선',
  '정선남면환승센터', '정안(휴)상행', '정안(휴)하행', '정읍', '제천', '제천하소', '조치원', '주문진', '죽산', '죽전', '지도', '진도', '진주',
  '진주개양', '진주혁신', '진해', '창기리', '창원', '창원역', '천안', '천안3공단', '천안아산역', '천안종합운동장', '청양', '청주(센트럴)',
  '청주고속터미널', '청주공항', '청주대정류소', '청주북부', '춘천', '충주', '태안', '통도사신평', '통영', '평택', '평택굿모닝병원', '평택대',
  '평택용이동', '포항', '포항시청', '풍기', '한국전통대', '함평', '해남', '해미', '해제', '호계동', '홍대조치원', '홍성', '홍천', '화순',
  '황간', '횡성(휴)상행', '횡성(휴)하행', '흥덕',
];

/// Cities with stops whose names do not start with the city name, main stop first.
const busCityStops = <String, List<String>>{
  '서울': ['서울경부', '센트럴시티(서울)', '동서울'],
  '부산': ['부산', '서부산(사상)'],
  '대구': ['동대구', '서대구', '대구용계'],
  '대전': ['대전복합', '대전청사(샘머리)', '대전도룡', '유성복합', '신탄진역'],
  '광주': ['광주(유·스퀘어)', '광주비아'],
};

/// Words people say for one stop.
const busStopAliases = <String, String>{
  '유스퀘어': '광주(유·스퀘어)',
  '센트럴시티': '센트럴시티(서울)',
  '경부터미널': '서울경부',
  '개양': '진주개양',
  '분당': '성남(분당)',
  // The site's own shortcut list says 부산사상 · 유성 · 전주 for these three.
  '부산사상': '서부산(사상)',
  '사상': '서부산(사상)',
  '유성': '유성복합',
};

/// City words read even without a strong cue around them ("부산 서울 버스").
/// Other two-letter stop names double as everyday words (지도, 예산, 해제), so
/// those need "에서", "까지" or "가는" next to them.
const busSpokenCities = <String>{
  '서울', '부산', '대구', '대전', '광주', '인천', '울산', '세종', '수원', '성남', '용인', '고양',
  '안산', '안양', '천안', '아산', '청주', '충주', '제천', '전주', '군산', '익산', '남원', '목포',
  '여수', '순천', '광양', '나주', '포항', '경주', '구미', '안동', '영주', '김해', '창원', '마산',
  '진주', '통영', '진해', '강릉', '속초', '동해', '삼척', '원주', '춘천', '양양', '평택', '여주',
  '안성', '당진', '서산', '태안', '보령', '홍성', '공주', '논산', '김제', '완도', '해남', '진도',
  '정선', '영월', '홍천', '의정부', '영천', '영덕', '담양', '영광',
};

/// A stop name or spoken word with spaces, brackets and dots removed.
String busPlaceKey(String text) => text.replaceAll(RegExp(r'[\s()（）·.]'), '');

/// Stops a spoken place can mean, main stop first. Empty when it names none.
List<String> busStopsFor(String said) {
  final key = busPlaceKey(said);
  if (key.isEmpty) return const [];
  final alias = busStopAliases[key];
  if (alias != null) return [alias];
  final city = busCityStops[key];
  if (city != null) return city;
  final exact = <String>[];
  final longer = <String>[];
  for (final stop in kobusStops) {
    final stopKey = busPlaceKey(stop);
    if (stopKey == key) {
      exact.add(stop);
    } else if (stopKey.startsWith(key)) {
      longer.add(stop);
    }
  }
  return [...exact, ...longer];
}

/// Every word the sentence reader looks for, longest first.
final List<String> busPlaceWords = {
  ...kobusStops.map(busPlaceKey),
  ...busStopAliases.keys,
  ...busCityStops.keys,
  ...busSpokenCities,
}.toList()..sort((a, b) => b.length.compareTo(a.length));

/// Two-letter stop names that are not well-known cities double as everyday
/// words, so the reader wants "에서", "까지" or "가는" next to them.
bool busPlaceNeedsStrongCue(String word) =>
    word.length <= 2 && !busSpokenCities.contains(word) && !busCityStops.containsKey(word);
