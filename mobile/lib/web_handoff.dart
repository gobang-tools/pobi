// Handing a stopped web task to the phone: which links the app may open in the
// phone's own browser or app, and how to read a Layer-3 run that stopped.
//
// The host list here is the one the iOS and Android `openWebHandoff` handlers
// check again natively; test/web_handoff_test.dart fails when they differ.
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Hosts a phone handoff may open. Logins (nid.naver.com), payment pages,
/// banks and anything on the owner's own network are never in it.
const pobiHandoffHosts = <String>[
  'msearch.shopping.naver.com',
  'm.place.naver.com',
  'm.search.naver.com',
  'booking.naver.com',
  'www.korail.com',
  'etk.srail.kr',
  'www.kobus.co.kr',
  'txbus.t-money.co.kr',
  'app.catchtable.co.kr',
  'www.tabling.co.kr',
  'www.oliveyoung.co.kr',
  'www.daisomall.co.kr',
  'www.musinsa.com',
  'ohou.se',
  'www.coupang.com',
  'www.kurly.com',
  'www.11st.co.kr',
  'm.gmarket.co.kr',
  'yeyak.seoul.go.kr',
  'www.gov.kr',
];

const _blockedHostSuffixes = <String>[
  '.local', '.localhost', '.internal', '.lan', '.home', '.ts.net', '.test', '.invalid',
  // Banks: never a phone handoff, even if a list above were widened by mistake.
  'kbstar.com', 'shinhan.com', 'wooribank.com', 'hanabank.com', 'ibk.co.kr', 'nonghyup.com',
  'kakaobank.com', 'tossbank.com', 'citibank.co.kr', 'standardchartered.co.kr', 'busanbank.co.kr',
  'kfcc.co.kr', 'epostbank.go.kr', 'kdb.co.kr', 'suhyup-bank.com', 'knbank.co.kr', 'dgb.co.kr',
];

/// The link as a [Uri] when the phone may open it, otherwise null.
Uri? safeHandoffUri(String raw) {
  final text = raw.trim();
  if (text.isEmpty || text.length > 2048) return null;
  final Uri uri;
  try {
    uri = Uri.parse(text);
  } on FormatException {
    return null;
  }
  if (uri.scheme != 'https' || uri.userInfo.isNotEmpty) return null;
  if (uri.hasPort && uri.port != 443) return null;
  final host = uri.host.toLowerCase();
  if (host.isEmpty || host.contains(':') || RegExp(r'^[0-9.]+$').hasMatch(host)) return null;
  if (host == 'localhost' || _blockedHostSuffixes.any((s) => host == s.replaceFirst('.', '') || host.endsWith(s))) {
    return null;
  }
  if (!pobiHandoffHosts.contains(host)) return null;
  return uri;
}

/// Site id → (home page, search page with `{q}`). Only allowed hosts appear;
/// a site whose search page lives elsewhere opens its home page.
const _siteLinks = <String, (String, String?)>{
  'naver_booking': ('https://m.place.naver.com/', 'https://m.place.naver.com/place/list?query={q}'),
  'naver_shopping': ('https://msearch.shopping.naver.com/', 'https://msearch.shopping.naver.com/search/all?query={q}'),
  'naver_search': ('https://m.search.naver.com/', 'https://m.search.naver.com/search.naver?query={q}'),
  'korail': ('https://www.korail.com/ticket/search/general', null),
  'srt': ('https://etk.srail.kr/', null),
  'kobus': ('https://www.kobus.co.kr/main.do', null),
  'tmoney_bus': ('https://txbus.t-money.co.kr/', null),
  'catchtable': ('https://app.catchtable.co.kr/', null),
  'tabling': ('https://www.tabling.co.kr/', null),
  'oliveyoung': ('https://www.oliveyoung.co.kr/', 'https://www.oliveyoung.co.kr/store/search/getSearchMain.do?query={q}'),
  'daisomall': ('https://www.daisomall.co.kr/', 'https://www.daisomall.co.kr/ds/dst/SCR_DST_0015?searchTerm={q}'),
  'musinsa': ('https://www.musinsa.com/', 'https://www.musinsa.com/search/goods?keyword={q}'),
  'ohouse': ('https://ohou.se/', 'https://ohou.se/productions/feed?query={q}'),
  'coupang': ('https://www.coupang.com/', 'https://www.coupang.com/np/search?q={q}'),
  'kurly': ('https://www.kurly.com/', 'https://www.kurly.com/search?sword={q}'),
  '11st': ('https://www.11st.co.kr/', null),
  'gmarket': ('https://m.gmarket.co.kr/', null),
  'yeyak_seoul': ('https://yeyak.seoul.go.kr/', null),
  'gov24': ('https://www.gov.kr/', null),
};

/// Site ids that have a phone link.
Iterable<String> get handoffSiteIds => _siteLinks.keys;

/// The phone link for [site] showing [query], or null when the site has none.
String? handoffUrlFor(String site, String query) {
  final links = _siteLinks[site];
  if (links == null) return null;
  final q = query.trim();
  final url = links.$2 != null && q.isNotEmpty
      ? links.$2!.replaceFirst('{q}', Uri.encodeQueryComponent(q).replaceAll('+', '%20'))
      : links.$1;
  return safeHandoffUri(url)?.toString();
}

/// Layer 3's `mobile_handoff`: top level of an `act` reply, inside `observation` otherwise.
Map? _mobileHandoff(Map<String, dynamic>? res) {
  final top = res?['mobile_handoff'];
  if (top is Map) return top;
  final obs = res?['observation'];
  final inner = obs is Map ? obs['mobile_handoff'] : null;
  return inner is Map ? inner : null;
}

/// Layer 3's own `mobile_handoff.url` when it is safe, else the site link.
String? handoffUrlFromResult(Map<String, dynamic>? res, {required String site, required String query}) {
  final handoff = _mobileHandoff(res);
  if (handoff != null && handoff['url'] is String) {
    final given = safeHandoffUri(handoff['url'] as String);
    if (given != null) return given.toString();
  }
  return handoffUrlFor(site, query);
}

/// A Layer-3 run that did not finish on its own.
typedef Layer3Stop = ({String site, String query, String kind, String reason, String? handoffUrl});

String _gateReason(String gate) => switch (gate) {
  'login' => '로그인이 필요한 화면이라 자동 실행을 멈췄어요.',
  'captcha' => '보안 문자(사람 확인) 화면이라 자동 실행을 멈췄어요.',
  'payment' => '결제·보증금 화면이라 자동 실행을 멈췄어요.',
  _ => '금융·인증 등 보호된 화면이라 자동 실행을 멈췄어요.',
};

/// `mobile_handoff.reason_code` values for a run Layer 3 stopped after clicking earlier steps
/// (server/web_session.py `handoff_reason_code`), so `acted` is set even though it stopped.
const _stoppedAfterActing = {'sold_out', 'next_month', 'policy_inquiry', 'generic_list'};

String? _text(Object? v) => v is String && v.trim().isNotEmpty ? v.trim() : null;

/// Reads a web-session `open` or `act` reply. Null when the run went through.
Layer3Stop? layer3StopFrom(Map<String, dynamic> res, {required String site, required String query}) {
  final obs = res['observation'] is Map ? Map<String, dynamic>.from(res['observation'] as Map) : res;
  final said = _text(res['reason']);
  final railRaw = obs['rail_analysis'] ?? obs['rail'];
  final rail = railRaw is Map ? railRaw : null;
  final railStatus = '${rail?['status'] ?? ''}';
  final gate = obs['gate'] is String ? obs['gate'] as String : null;
  final pending = res['pending_approval'] is Map ? res['pending_approval'] as Map : null;
  final handoff = _mobileHandoff(res);
  final code = '${handoff?['reason_code'] ?? ''}';

  final (String, String)? stop;
  if (gate != null && gate.isNotEmpty) {
    stop = ('gate', (gate == 'captcha' ? said : null) ?? _gateReason(gate));
  } else if (res['drift_detected'] == true) {
    stop = ('drift', said ?? '사이트 화면이 예상과 달라 자동 실행을 멈췄어요.');
  } else if (pending != null) {
    stop = ('approval', '"${pending['label'] ?? '확정'}" 버튼은 직접 확인한 뒤 눌러야 해서 그 앞에서 멈췄어요.');
  } else if (_stoppedAfterActing.contains(code)) {
    stop = (
      code == 'sold_out' ? 'sold_out' : 'stopped',
      _text(handoff?['reason']) ?? said ?? '사이트에서 더 진행할 수 없어 자동 실행을 멈췄어요.',
    );
  } else if (railStatus == 'sold_out' || railStatus == 'waitlist_only') {
    final why = rail?['sold_out_reason'];
    stop = ('sold_out', why is String && why.trim().isNotEmpty ? why.trim() : '조회한 열차가 매진이라 예매를 진행하지 못했어요.');
  } else if (res.containsKey('acted') && res['acted'] == null && said != null) {
    stop = ('stopped', said);
  } else {
    stop = null;
  }
  if (stop == null) return null;
  return (
    site: site,
    query: query,
    kind: stop.$1,
    reason: stop.$2,
    handoffUrl: handoffUrlFromResult(res, site: site, query: query),
  );
}

/// Same stop on the same site is told to the chat once; another site is a new stop.
String layer3StopKey(Layer3Stop stop) => '${stop.site}|${stop.kind}|${stop.reason}';

/// '아이폰에서 바로 열기' on iPhone, '휴대폰에서 바로 열기' elsewhere.
String get phoneHandoffLabel =>
    defaultTargetPlatform == TargetPlatform.iOS ? '아이폰에서 바로 열기' : '휴대폰에서 바로 열기';

/// Opens [url] in the phone's browser or the site's app. False when the link
/// is not allowed or the phone could not open it.
Future<bool> openWebHandoff(String url) async {
  final safe = safeHandoffUri(url);
  if (safe == null) return false;
  try {
    await const MethodChannel('pobi/private').invokeMethod<void>('openWebHandoff', safe.toString());
    return true;
  } on PlatformException {
    return false;
  } on MissingPluginException {
    return false;
  }
}


/// [openWebHandoff], and a short note when the phone could not open it.
Future<bool> openWebHandoffOrTell(BuildContext context, String url) async {
  final messenger = ScaffoldMessenger.maybeOf(context);
  final opened = await openWebHandoff(url);
  if (!opened) {
    messenger?.showSnackBar(
      const SnackBar(content: Text('휴대폰에서 링크를 열지 못했어요. 맥 Chrome에서 이어서 확인해 주세요.')),
    );
  }
  return opened;
}
