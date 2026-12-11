import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data' show BytesBuilder;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

part 'browser_turn.dart';

typedef Json = Map<String, dynamic>;

const places = ['서울역', '부산역', '광화문'];
const shops = {'coupang': '쿠팡', 'toss': '토스쇼핑'};
bool isShopTask(String? kind) => kind == 'android_shop' || kind == 'ios_shop';
const destinations = {
  'web_place': '맥 웹',
  'web_rail': '내일 오전 열차',
  'android_place': '집 안드로이드',
  'ios_place': '맥 근처 아이폰',
  'android_shop': '집 안드로이드',
  'ios_shop': '맥 근처 아이폰',
  'mock_order': '모의 주문',
};
const stateLabels = {
  'queued': '접수됨',
  'running': '실행 중',
  'waiting_device': '기기 연결 대기',
  'needs_user': '내 확인 필요',
  'needs_approval': '승인 대기',
  'uncertain': '결과 확인 필요',
  'succeeded': '완료',
  'failed': '실패',
  'cancelled': '취소됨',
};
const finalStates = {'succeeded', 'failed', 'cancelled'};

final _privateProductText = RegExp(
  r'//|www\.|[a-z0-9-]+\.[a-z]{2,}|(?:[0-9][ ()./-]*){9,}'
  r'|전화번호|주민등록|계좌번호|카드번호|비밀번호|배송지|집주소|받는\s*사람|수령인|우편번호'
  r'|주소\s+[가-힣0-9]+(?:로|길)\s*[0-9]+'
  r'|[가-힣]+(?:시|구|읍|면)\s+[가-힣0-9]+(?:번길|로|길|동|리)\s*[0-9]+'
  r'|(?:[가-힣]{3,}(?<!프)로|[가-힣0-9]+(?:대로|길))\s*[0-9]+'
  r'|[가-힣]+(?:동|리)\s*[0-9]+-[0-9]+|[0-9]+동\s*[0-9]+호',
  caseSensitive: false,
);
const productQueryHelp = '상품명과 규격을 한글·영문으로 2~64자 입력해 주세요. 개인정보와 링크는 보낼 수 없어요.';
String? canonicalProductQuery(String raw) {
  final term = raw
      .replaceAll(RegExp(' +'), ' ')
      .replaceFirst(RegExp(r'^ '), '')
      .replaceFirst(RegExp(r' $'), '');
  if (!RegExp(r'^[A-Za-z0-9가-힣 +./()×-]{2,64}$').hasMatch(term) ||
      !RegExp(r'[A-Za-z가-힣]').hasMatch(term) ||
      _privateProductText.hasMatch(term)) {
    return null;
  }
  return term;
}

bool isNetworkError(Object error) =>
    error is SocketException ||
    error is TimeoutException ||
    error is HttpException ||
    error is HandshakeException;

/// Maps low-level transport exceptions to actionable, secret-free Korean guidance.
String describeNetworkError(Object error, {String? host}) {
  if (error is HandshakeException) {
    final trimmed = (host ?? '').trim();
    final pureHost = trimmed.isEmpty
        ? ''
        : (Uri.tryParse(trimmed.contains('://') ? trimmed : 'https://$trimmed')
                  ?.host ??
              trimmed.split(':').first)
          .trim();
    if (pureHost.isNotEmpty &&
        RegExp(r'^(?:\d{1,3}\.){3}\d{1,3}$').hasMatch(pureHost)) {
      return 'IP 주소 대신 Tailscale 도메인(https://...ts.net:포트)을 입력해 주세요. (HTTPS 인증서 불일치)';
    }
    return 'HTTPS 보안 인증서를 확인하지 못했어요. 맥에서 Tailscale 인증서를 갱신했는지 확인해 주세요.';
  }
  if (error is TimeoutException) {
    return '맥 응답 시간이 초과됐어요. 휴대폰 Tailscale VPN이 켜져 있는지, 맥이 잠자기 상태가 아닌지 확인해 주세요.';
  }
  if (error is SocketException) {
    final detail = '${error.message} ${error.osError?.message ?? ''}'.toLowerCase();
    if (detail.contains('failed host lookup') ||
        detail.contains('nodename nor servname') ||
        detail.contains('no address associated')) {
      return '맥 주소를 찾지 못했어요. 휴대폰 Tailscale 앱 VPN이 켜져 있는지 확인해 주세요.';
    }
    if (detail.contains('connection refused')) {
      return '맥은 보이지만 포비 서버가 꺼져 있어요. 맥에서 서버를 실행해 주세요.';
    }
  }
  return '맥에 연결할 수 없어요. 사설망 연결과 서버 주소를 확인해 주세요.';
}

class Problem implements Exception {
  const Problem(this.message, [this.status]);
  final String message;
  final int? status;
}

abstract interface class Endpoint {
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  });
}

class PobiApi implements Endpoint {
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    SecurityContext? ctx;
    if (kDebugMode) {
      final b64 = (Desk.debugSimCaB64.isNotEmpty
              ? Desk.debugSimCaB64
              : (Platform.environment['POBI_SIM_CA_B64'] ?? ''))
          .trim();
      if (b64.isNotEmpty) {
        try {
          ctx = SecurityContext(withTrustedRoots: true)
            ..setTrustedCertificatesBytes(base64Decode(b64));
        } catch (_) {}
      }
    }
    final client = HttpClient(context: ctx)
      ..connectionTimeout = const Duration(seconds: 12);
    Future<Json> request() async {
      final url = origin.resolve(path);
      final req = await client.openUrl(method, url);
      req.followRedirects = false;
      req.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (token != null) {
        req.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
      }
      headers?.forEach(req.headers.set);
      if (body != null) {
        req.headers.contentType = ContentType.json;
        final bytes = utf8.encode(jsonEncode(body));
        req.contentLength = bytes.length;
        req.add(bytes);
      }
      final res = await req.close();
      final bytes = BytesBuilder();
      await for (final part in res) {
        if (bytes.length + part.length > 2000000) {
          throw const Problem('응답을 읽을 수 없어요.');
        }
        bytes.add(part);
      }
      Json payload = {};
      if (bytes.isNotEmpty) {
        try {
          final value = jsonDecode(utf8.decode(bytes.takeBytes()));
          if (value is Json) payload = value;
        } on FormatException {
          if (res.statusCode >= 200 && res.statusCode < 300) rethrow;
        }
      }
      if (res.statusCode < 200 || res.statusCode >= 300) {
        final message = payload['error'];
        throw Problem(
          message is String && message.length <= 250
              ? message
              : '맥에서 요청을 처리할 수 없어요.',
          res.statusCode,
        );
      }
      return payload;
    }

    try {
      final timeout =
          path == '/v1/creative/compose' || path == '/v1/dacon/submit'
          ? const Duration(minutes: 4)
          : path == '/v1/chat/answer' ||
              path == '/v1/chat/gemini/answer' ||
              path == '/v1/chat/free' ||
              path == '/v1/chat/gemini/free' ||
              path == '/v1/chat/agent' ||
              path == '/v1/chat/gemini/agent' ||
              path == '/v1/chat/openclaw/answer' ||
              path == '/v1/chat/openclaw/free' ||
              path == '/v1/chat/openclaw/agent' ||
              path == '/v1/chat/hub/answer' ||
              path == '/v1/chat/hub/free' ||
              path == '/v1/chat/hub/agent' ||
              path == '/v1/ops/eval' ||
              path == '/v1/ops/eval_3000' ||
              path == '/v1/delegations/create' ||
              path == '/v1/delegations/run-now' ||
              path == '/v1/delegations/run-due' ||
              path == '/v1/web-session/act' ||
              path == '/v1/mini-apps/generate'
          ? const Duration(minutes: 3)
          : path == '/v1/receipts/parse'
          ? const Duration(seconds: 60)
          : path == '/v1/models/test' ||
              path == '/v1/mcp/discover' ||
              path == '/v1/mcp/approve' ||
              path == '/v1/mcp/prepare'
          ? const Duration(seconds: 45)
          : path == '/v1/dining/inquire' ||
              path == '/v1/calendar/sync' ||
              path == '/v1/calendar/ics' ||
              path == '/v1/web-session/open' ||
              path == '/v1/web-session/observe' ||
              path == '/v1/watches/check_now'
          ? const Duration(seconds: 35)
          : path == '/v1/web-session/gate_status' ||
              path == '/v1/web-session/progress'
          ? const Duration(seconds: 6)
          : const Duration(seconds: 18);
      return await request().timeout(timeout);
    } finally {
      client.close(force: true);
    }
  }
}

Uri serverAddress(String text) {
  final uri = Uri.tryParse(text.trim());
  if (uri == null ||
      uri.scheme != 'https' ||
      uri.host.isEmpty ||
      uri.userInfo.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment ||
      (uri.path.isNotEmpty && uri.path != '/')) {
    throw const Problem('https://로 시작하는 맥의 서버 주소를 입력해 주세요.');
  }
  return uri;
}

abstract interface class PrivateStore {
  Future<String?> read();
  Future<void> save(String text);
  Future<void> clear();
  Future<String?> publicKey();
  Future<String?> sign(String challenge);
}

class NativeStore implements PrivateStore {
  static const _bridge = MethodChannel('pobi/private');
  @override
  Future<String?> read() => _bridge.invokeMethod<String>('read');
  @override
  Future<void> save(String text) => _bridge.invokeMethod<void>('write', text);
  @override
  Future<void> clear() => _bridge.invokeMethod<void>('clear');
  @override
  Future<String?> publicKey() async {
    try {
      return await _bridge.invokeMethod<String>('publicKey');
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<String?> sign(String challenge) =>
      _bridge.invokeMethod<String>('sign', challenge);
}

class Task {
  Task(this.data);
  final Json data;
  String get id => '${data['id'] ?? ''}';
  String get kind => '${data['kind'] ?? ''}';
  String get target =>
      data['target'] is String
          ? data['target'] as String
          : destinations[kind] ?? '대상 확인 필요';
  String get state => '${data['state'] ?? ''}';
  String get label => stateLabels[state] ?? '상태 확인 필요';
  String get summary => '${data['summary'] ?? ''}';
  String get updated => '${data['updated_at'] ?? ''}';
  int get version => data['version'] is int ? data['version'] as int : 0;
  Json? get approval => data['approval'] is Json ? data['approval'] as Json : null;
  bool get needsAttention =>
      {'needs_approval', 'needs_user', 'uncertain'}.contains(state);
  bool get closed => finalStates.contains(state);
  bool get canResume => {'waiting_device', 'needs_user'}.contains(state);
  String? get publicSource {
    if (state != 'succeeded' ||
        data['result'] is! String ||
        data['confidential'] == true ||
        (data.containsKey('sensitivity') && data['sensitivity'] != 'public')) {
      return null;
    }
    final result = data['result'] as String;
    final place = data['place'];
    if (kind == 'web_place') {
      const articles = {
        '서울역': ('서울', 'https://en.wikipedia.org/wiki/Seoul_Station'),
        '부산역': ('부산', 'https://en.wikipedia.org/wiki/Busan_station'),
        '광화문': ('서울', 'https://en.wikipedia.org/wiki/Gwanghwamun'),
      };
      final article = articles[place];
      if (article != null &&
          result == '$place · ${article.$1} · ${article.$2}') {
        return article.$2;
      }
    }
    if (kind == 'web_rail' &&
        place is String &&
        RegExp(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$').hasMatch(place)) {
      const source = 'https://www.data.go.kr/data/15098552/openapi.do';
      final rows = result.split('\n');
      if (rows.length < 4 ||
          rows.length > 8 ||
          rows.first != '$place 서울 → 부산 · 오전 6–12시 시간표' ||
          rows[rows.length - 2] != '국토교통부 TAGO · 좌석 잔여 여부 별도 확인' ||
          rows.last != source) {
        return null;
      }
      final departures = rows.sublist(1, rows.length - 2);
      final time = RegExp(
        r'^(?:0[6-9]|1[01]):[0-5][0-9] 출발 · (?:[01][0-9]|2[0-3]):[0-5][0-9] 도착$',
      );
      if ((departures.length == 1 && departures.first == '해당 시간대 운행 0건') ||
          departures.every(time.hasMatch)) {
        return source;
      }
    }
    return null;
  }

  bool get matchesMock {
    final a = approval;
    return kind == 'mock_order' &&
        state == 'needs_approval' &&
        a != null &&
        a['amount'] == 1000 &&
        a['currency'] == 'KRW' &&
        a['quantity'] == 1 &&
        a['version'] == version &&
        a['item'] == '시험 상품' &&
        a['merchant'] == '포비 모의 상점' &&
        (DateTime.tryParse(
              a['expires_at']?.toString() ?? '',
            )?.isAfter(DateTime.now()) ??
            false);
  }
}

class Desk extends ChangeNotifier {
  Desk(this.api, this.store);
  static String debugSimCaB64 = '';
  static String debugSimScene = '';

  static Future<Map<String, String>> loadSimConfig() async {
    if (!kDebugMode) return const {};
    try {
      final raw = await NativeStore._bridge.invokeMapMethod<String, dynamic>('simConfig');
      final pair = '${raw?['pair'] ?? ''}'.trim();
      final scene = '${raw?['scene'] ?? ''}'.trim();
      final caB64 = '${raw?['ca_b64'] ?? ''}'.trim();
      if (caB64.isNotEmpty) debugSimCaB64 = caB64;
      if (scene.isNotEmpty) debugSimScene = scene;
      return {'pair': pair, 'scene': scene, 'ca_b64': caB64};
    } catch (_) {
      return const {};
    }
  }

  static Future<String> loadUsbBootstrap() async {
    try {
      final raw = await NativeStore._bridge.invokeMapMethod<String, dynamic>('usbBootstrap');
      return '${raw?['pair'] ?? ''}'.trim();
    } catch (_) {
      return '';
    }
  }

  static Future<void> clearUsbBootstrap() async {
    try {
      await NativeStore._bridge.invokeMethod<dynamic>('clearUsbBootstrap');
    } catch (_) {}
  }
  final Endpoint api;
  final PrivateStore store;
  Json? _session;
  List<Task> tasks = [];
  bool hasTaskSnapshot = false;
  List<Json> devices = [];
  List<Json> readiness = [];
  String? error;
  bool busy = false, ready = false, online = false, storageBlocked = false;
  bool get paired => _session != null;
  String? get deviceId => _session?['device_id'] as String?;
  String? get deviceLabel => _session?['label'] as String?;
  String? get lastSync => _session?['last_sync'] as String?;
  String? get serverHost {
    final raw = _session?['origin'];
    if (raw is! String || raw.isEmpty) return null;
    final parsed = Uri.tryParse(raw);
    return parsed?.authority;
  }

  String? get serverPureHost {
    final raw = _session?['origin'];
    if (raw is! String || raw.isEmpty) return null;
    final parsed = Uri.tryParse(raw);
    return parsed?.host;
  }
  bool _proofAvailable = false;
  bool get registeredProof => _proofAvailable && _session?['proof_key'] != null;
  Future<void> _checkProof() async {
    final expected = _session?['proof_key'];
    _proofAvailable = expected != null && expected == await store.publicKey();
  }

  Json? get pending => _session?['pending'] as Json?;
  Task? byId(String id) => tasks.where((t) => t.id == id).firstOrNull;
  static String key() => List.generate(
    24,
    (_) => Random.secure().nextInt(256).toRadixString(16).padLeft(2, '0'),
  ).join();

  Future<void> _persist(Json session) async {
    await store.save(jsonEncode(session));
    _session = session;
  }

  Future<Json> _call(
    String method,
    String path, [
    Json? body,
    Map<String, String>? headers,
  ]) {
    final session = _session!;
    return api.call(
      serverAddress(session['origin']),
      method,
      '/v1/$path',
      token: session['token'],
      body: body,
      headers: headers,
    );
  }

  Future<Json> _authCall(
    String method,
    String path, [
    Json? body,
    Map<String, String>? headers,
  ]) async {
    _requireChatPair();
    final token = _session!['token'];
    try {
      return await _call(method, path, body, headers);
    } on Problem catch (e) {
      if (e.status == 401) {
        // _run owns session writes. Retire only the credential that failed,
        // after any in-flight receipt is durably saved.
        while (busy) {
          await (_idle ??= Completer<void>()).future;
        }
        if (_session?['token'] == token) await _run(() async => throw e);
      }
      rethrow;
    }
  }

  void _requireChatPair() {
    if (!paired) throw const Problem('홈에서 내 맥을 먼저 연결해 주세요.');
  }

  bool chatWelcomePending = false;
  String? geminiPlanLabel;
  int _geminiStatusRevision = 0;

  Future<bool> chatPlanStatus() async {
    _requireChatPair();
    final data = await _authCall('GET', 'chat/plan');
    if (data['connected'] is! bool) throw const Problem('구독 연결 상태를 확인하지 못했어요.');
    chatWelcomePending =
        data['connected'] == true && data['welcomePending'] == true;
    return data['connected'] as bool;
  }

  Future<void> acknowledgeChatWelcome() async {
    _requireChatPair();
    await _authCall('POST', 'chat/welcome', {});
    chatWelcomePending = false;
  }

  Future<void> connectChatPlan() async {
    _requireChatPair();
    await _authCall('POST', 'chat/connect', {});
  }

  Future<void> disconnectChatPlan() async {
    _requireChatPair();
    final data = await _authCall('POST', 'chat/disconnect', {});
    if (data['revocationConfirmed'] != true) {
      throw const Problem('기기의 연결을 해제했어요. ChatGPT 설정에서도 포비의 접근 권한을 확인해 주세요.');
    }
  }

  Future<bool> geminiPlanStatus() async {
    _requireChatPair();
    final session = _session;
    final revision = ++_geminiStatusRevision;
    final data = await _authCall('GET', 'chat/gemini/plan');
    if (!identical(session, _session)) throw const Problem('맥 연결이 바뀌었어요.');
    if (data['connected'] is! bool) {
      throw const Problem('Gemini 연결 상태를 확인하지 못했어요.');
    }
    final plan = data['plan'];
    if (revision == _geminiStatusRevision) {
      geminiPlanLabel =
          data['connected'] == true &&
              (plan == 'Google AI Pro' || plan == 'Google AI Ultra')
          ? plan as String
          : null;
    }
    return data['connected'] as bool;
  }

  Future<void> connectGeminiPlan() async {
    _requireChatPair();
    await _authCall('POST', 'chat/gemini/connect', {});
  }

  Future<void> disconnectGeminiPlan() async {
    _requireChatPair();
    await _authCall('POST', 'chat/gemini/disconnect', {});
    _geminiStatusRevision++;
    geminiPlanLabel = null;
  }

  Future<bool> openclawPlanStatus() async {
    _requireChatPair();
    final data = await _authCall('GET', 'chat/openclaw/plan');
    if (data['connected'] is! bool) {
      throw const Problem('OpenClaw 연결 상태를 확인하지 못했어요.');
    }
    return data['connected'] as bool;
  }

  Future<void> connectOpenclawPlan() async {
    _requireChatPair();
    await _authCall('POST', 'chat/openclaw/connect', {});
  }

  Future<void> disconnectOpenclawPlan() async {
    _requireChatPair();
    await _authCall('POST', 'chat/openclaw/disconnect', {});
  }

  Future<bool> hubPlanStatus() async {
    _requireChatPair();
    final data = await _authCall('GET', 'chat/hub/plan');
    if (data['connected'] is! bool) {
      throw const Problem('AI 허브 연결 상태를 확인하지 못했어요.');
    }
    return data['connected'] as bool;
  }

  Future<Json> modelsStatus() {
    _requireChatPair();
    return _authCall('GET', 'models');
  }

  Future<Json> modelsUpdateConfig(Json body) {
    _requireChatPair();
    return _authCall('POST', 'models/config', body);
  }

  Future<Json> modelsUpsertCustom(Json body) {
    _requireChatPair();
    return _authCall('POST', 'models/custom', body);
  }

  Future<Json> modelsDeleteCustom(String id) {
    _requireChatPair();
    return _authCall('POST', 'models/delete', {'id': id});
  }

  Future<Json> modelsTest(String id) {
    _requireChatPair();
    return _authCall('POST', 'models/test', {'id': id});
  }

  Future<Json> mcpStatus() {
    _requireChatPair();
    return _authCall('GET', 'mcp');
  }

  Future<Json> mcpPrepare(String prompt) {
    _requireChatPair();
    return _authCall('POST', 'mcp/prepare', {'prompt': prompt});
  }

  Future<Json> mcpRegister(Json body) {
    _requireChatPair();
    return _authCall('POST', 'mcp/register', body);
  }

  Future<Json> mcpDelete(String id) {
    _requireChatPair();
    return _authCall('POST', 'mcp/delete', {'id': id});
  }

  Future<Json> mcpDiscover(String id) {
    _requireChatPair();
    return _authCall('POST', 'mcp/discover', {'id': id});
  }

  Future<Json> mcpToggleStdio(String id, bool enabled) {
    _requireChatPair();
    return _authCall('POST', 'mcp/stdio-toggle', {'id': id, 'enabled': enabled});
  }

  /// [scope] is 'once', 'hour' or 'always'. The server refuses a standing scope for send/delete-shaped tools.
  Future<Json> mcpApprove(String callId, bool approved, {String scope = 'once'}) {
    _requireChatPair();
    return _authCall('POST', 'mcp/approve', {
      'call_id': callId,
      'approved': approved,
      if (approved && scope != 'once') 'scope': scope,
    });
  }

  Future<Json> mcpRevokeRule(String id) {
    _requireChatPair();
    return _authCall('POST', 'mcp/rule-revoke', {'id': id});
  }

  Future<Json> calendarStatus() {
    _requireChatPair();
    return _authCall('GET', 'calendar');
  }

  Future<Json> calendarSaveIcs(Json body) {
    _requireChatPair();
    return _authCall('POST', 'calendar/ics', body);
  }

  Future<Json> calendarSyncNow() {
    _requireChatPair();
    return _authCall('POST', 'calendar/sync', const <String, dynamic>{});
  }

  Future<Json> calendarStartOAuth(String clientId) {
    _requireChatPair();
    return _authCall('POST', 'calendar/oauth-start', {'client_id': clientId});
  }

  Future<Json> calendarCreateEvent(Json body) {
    _requireChatPair();
    return _authCall('POST', 'calendar/create-event', body);
  }

  Future<Json> receiptParse(Json body) {
    _requireChatPair();
    return _authCall('POST', 'receipts/parse', body);
  }

  Future<Json> receiptApply(Json body) {
    _requireChatPair();
    return _authCall('POST', 'receipts/apply', body);
  }

  Future<Json> telegramStatus() {
    _requireChatPair();
    return _authCall('GET', 'telegram');
  }

  Future<Json> telegramConfigure(Json body) {
    _requireChatPair();
    return _authCall('POST', 'telegram/config', body);
  }

  Future<Json> opsStatus() {
    _requireChatPair();
    return _authCall('GET', 'ops/status');
  }

  Future<Json> opsAdvisor(String prompt) {
    _requireChatPair();
    return _authCall('POST', 'ops/advisor', {'prompt': prompt});
  }

  Future<Json> opsRunEval() {
    _requireChatPair();
    return _authCall('POST', 'ops/eval', const <String, dynamic>{});
  }

  Future<Json> opsRunEval3000({
    bool run = true,
    int offset = 0,
    int limit = 50,
    String query = '',
    String category = '',
    String provider = '',
  }) {
    _requireChatPair();
    return _authCall('POST', 'ops/eval_3000', {
      'run': run,
      'offset': offset,
      'limit': limit,
      'query': query,
      'category': category,
      'provider': provider,
    });
  }

  Future<Json> memorySearch(String q, {int limit = 10}) {
    _requireChatPair();
    return _authCall('POST', 'memory/search', {'q': q, 'limit': limit});
  }

  Future<Json> memoryDream() {
    _requireChatPair();
    return _authCall('POST', 'memory/dream', const <String, dynamic>{});
  }

  Future<Json> delegationsStatus() {
    _requireChatPair();
    return _authCall('GET', 'delegations');
  }

  Future<Json> delegationsCreate(Json body) {
    _requireChatPair();
    return _authCall('POST', 'delegations/create', body);
  }

  Future<Json> delegationsRunNow(String batchId) {
    _requireChatPair();
    return _authCall('POST', 'delegations/run-now', {'batch_id': batchId});
  }

  Future<Json> delegationsApprove(String batchId, String taskId, bool approved) {
    _requireChatPair();
    return _authCall('POST', 'delegations/approve', {
      'batch_id': batchId,
      'task_id': taskId,
      'approved': approved,
    });
  }

  Future<Json> delegationsCancel(String batchId) {
    _requireChatPair();
    return _authCall('POST', 'delegations/cancel', {'batch_id': batchId});
  }

  Future<Json> delegationsSetStyle(String workStyle) {
    _requireChatPair();
    return _authCall('POST', 'delegations/style', {'work_style': workStyle});
  }

  Future<String> hubAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) => _modelAnswer('hub', topic, intent, journey, selection);

  Future<String> hubFree({
    required String prompt,
    List<Json> history = const [],
  }) => _freeAnswer('hub', prompt, history);

  Future<String> chatAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) => _modelAnswer('chatgpt', topic, intent, journey, selection);

  Future<String> geminiAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) => _modelAnswer('gemini', topic, intent, journey, selection);

  Future<String> openclawAnswer({
    required String topic,
    required String intent,
    Json? journey,
    List<String>? selection,
  }) => _modelAnswer('openclaw', topic, intent, journey, selection);

  Future<String> chatFree({
    required String prompt,
    List<Json> history = const [],
  }) => _freeAnswer('chatgpt', prompt, history);

  Future<String> geminiFree({
    required String prompt,
    List<Json> history = const [],
  }) => _freeAnswer('gemini', prompt, history);

  Future<String> openclawFree({
    required String prompt,
    List<Json> history = const [],
  }) => _freeAnswer('openclaw', prompt, history);

  Future<String> _freeAnswer(
    String providerName,
    String prompt,
    List<Json> history,
  ) async {
    _requireChatPair();
    final path = switch (providerName) {
      'gemini' => 'chat/gemini/free',
      'openclaw' => 'chat/openclaw/free',
      'hub' => 'chat/hub/free',
      _ => 'chat/free',
    };
    final label = switch (providerName) {
      'gemini' => 'Gemini',
      'openclaw' => 'OpenClaw',
      'hub' => 'AI 허브',
      _ => 'ChatGPT',
    };
    final data = await _authCall('POST', path, {
      'prompt': prompt,
      if (history.isNotEmpty) 'history': history,
      'confirm_external': true,
    });
    final reply = data['answer'];
    if (reply is! String || reply.trim().isEmpty) {
      throw Problem('$label에서 완성된 답변을 받지 못했어요.');
    }
    return reply;
  }

  Future<({String answer, Json? action})> agentChat({
    required bool gemini,
    String? providerName,
    required String prompt,
    List<Json> history = const [],
  }) async {
    _requireChatPair();
    final active = providerName ?? (gemini ? 'gemini' : 'chatgpt');
    final path = switch (active) {
      'gemini' => 'chat/gemini/agent',
      'openclaw' => 'chat/openclaw/agent',
      'hub' => 'chat/hub/agent',
      _ => 'chat/agent',
    };
    final label = switch (active) {
      'gemini' => 'Gemini',
      'openclaw' => 'OpenClaw',
      'hub' => 'AI 허브',
      _ => 'ChatGPT',
    };
    final data = await _authCall('POST', path, {
      'prompt': prompt,
      if (history.isNotEmpty) 'history': history,
      'confirm_external': true,
    });
    final reply = data['answer'];
    if (reply is! String || reply.trim().isEmpty) {
      throw Problem('$label에서 완성된 답변을 받지 못했어요.');
    }
    final rawAction = data['action'];
    return (
      answer: reply.trim(),
      action: rawAction is Json ? rawAction : null,
    );
  }

  Future<Json> webSession(String operation, [Json? body]) {
    _requireChatPair();
    final isGet =
        operation == 'status' ||
        operation == 'gate_status' ||
        operation == 'progress' ||
        operation == 'sites';
    return isGet
        ? _authCall('GET', 'web-session/$operation')
        : _authCall('POST', 'web-session/$operation', body ?? const <String, dynamic>{});
  }

  Future<Json> briefingToday() {
    _requireChatPair();
    return _authCall('GET', 'briefing/today');
  }

  Future<Json> dismissBriefing() {
    _requireChatPair();
    return _authCall('POST', 'briefing/dismiss', const <String, dynamic>{});
  }

  Future<Json> updateBriefingConfig(Json body) {
    _requireChatPair();
    return _authCall('POST', 'briefing/config', body);
  }

  static Future<bool> canOpenRemoteScreen() async {
    try {
      return await NativeStore._bridge.invokeMethod<bool>('canOpenRemoteScreen') == true;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> openRemoteScreen(String host) async {
    try {
      await NativeStore._bridge.invokeMethod<void>('openRemoteScreen', host);
      return true;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> openFinanceDocuments() async {
    try {
      await NativeStore._bridge.invokeMethod<void>('openFinanceDocuments');
      return true;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<Json?> pickReceiptDocument(String kind) async {
    try {
      final raw = await NativeStore._bridge.invokeMethod<dynamic>('pickReceiptDocument', kind);
      if (raw is Map) {
        return raw.map((k, v) => MapEntry('$k', v));
      }
      return null;
    } on PlatformException catch (e) {
      throw Problem(e.message ?? '영수증 파일을 불러오지 못했어요.');
    } on MissingPluginException {
      return null;
    }
  }

  static Future<bool> openNaverMap({
    required String query,
    String mode = 'search',
  }) async {
    final clean = query.trim();
    if (clean.isEmpty) return false;
    final clipped = clean.length <= 80 ? clean : clean.substring(0, 80);
    try {
      return await NativeStore._bridge.invokeMethod<bool>('openNaverMap', {
            'query': clipped,
            'mode': mode,
          }) ==
          true;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> openKakaoMap({required String query}) async {
    final clean = query.trim();
    if (clean.isEmpty) return false;
    final clipped = clean.length <= 80 ? clean : clean.substring(0, 80);
    try {
      return await NativeStore._bridge.invokeMethod<bool>('openKakaoMap', {
            'query': clipped,
          }) ==
          true;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> openPayCompanion(String method) async {
    const allowed = {'naver_pay', 'kakao_pay', 'toss_pay'};
    if (!allowed.contains(method)) return false;
    try {
      return await NativeStore._bridge.invokeMethod<bool>('openPayCompanion', {
            'method': method,
          }) ==
          true;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> shareText(String text, {String? subject}) async {
    final clean = text.trim();
    if (clean.isEmpty) return false;
    final clipped = clean.length <= 4000 ? clean : clean.substring(0, 4000);
    try {
      final ok = await NativeStore._bridge.invokeMethod<bool>('shareText', {
        'text': clipped,
        if (subject != null && subject.trim().isNotEmpty)
          'subject': subject.trim(),
      });
      if (ok == true) return true;
    } on PlatformException {
      // Fallback to clipboard below.
    } on MissingPluginException {
      // Fallback to clipboard below in headless/unit test hosts.
    }
    await Clipboard.setData(ClipboardData(text: clipped));
    return false;
  }

  Future<Json> memoryPrefs() {
    _requireChatPair();
    return _authCall('GET', 'memory/prefs');
  }

  Future<Json> saveMemoryPrefs(Json body) {
    _requireChatPair();
    return _authCall('POST', 'memory/prefs', body);
  }

  Future<Json> watchesList() {
    _requireChatPair();
    return _authCall('GET', 'watches/list');
  }

  Future<Json> watchAction(String operation, Json body) {
    _requireChatPair();
    return _authCall('POST', 'watches/$operation', body);
  }

  Future<Json> miniAppsList() {
    _requireChatPair();
    return _authCall('GET', 'mini-apps');
  }

  Future<Json> miniAppGenerate({
    String? prompt,
    String? templateId,
    String? provider,
    bool pinned = false,
  }) {
    _requireChatPair();
    return _authCall('POST', 'mini-apps/generate', {
      if (templateId != null && templateId.isNotEmpty) 'template_id': templateId,
      if (prompt != null && prompt.isNotEmpty) 'prompt': prompt,
      if (provider != null && provider.isNotEmpty) 'provider': provider,
      if (pinned) 'pinned': true,
    });
  }

  Future<Json> miniAppUpdateState(String id, {Json? state, bool? pinned}) {
    _requireChatPair();
    return _authCall('POST', 'mini-apps/state', {
      'id': id,
      if (state != null) 'state': state,
      if (pinned != null) 'pinned': pinned,
    });
  }

  Future<Json> miniAppDelete(String id) {
    _requireChatPair();
    return _authCall('POST', 'mini-apps/delete', {'id': id});
  }

  Future<Json> miniAppExportTemplate(String id) {
    _requireChatPair();
    return _authCall('POST', 'mini-apps/export-template', {'id': id});
  }

  Future<Json> miniAppImportTemplate(Json template, {bool pinned = false}) {
    _requireChatPair();
    return _authCall('POST', 'mini-apps/import-template', {
      'template': template,
      if (pinned) 'pinned': true,
    });
  }

  Future<Json> notificationsStatus() {
    _requireChatPair();
    return _authCall('GET', 'notifications');
  }

  Future<Json> notificationsAction(String operation, [Json body = const {}]) {
    _requireChatPair();
    return _authCall('POST', 'notifications/$operation', body);
  }

  Future<String> _modelAnswer(
    String providerName,
    String topic,
    String intent,
    Json? journey,
    List<String>? selection,
  ) async {
    _requireChatPair();
    final path = switch (providerName) {
      'gemini' => 'chat/gemini/answer',
      'openclaw' => 'chat/openclaw/answer',
      'hub' => 'chat/hub/answer',
      _ => 'chat/answer',
    };
    final label = switch (providerName) {
      'gemini' => 'Gemini',
      'openclaw' => 'OpenClaw',
      'hub' => 'AI 허브',
      _ => 'ChatGPT',
    };
    final data = await _authCall('POST', path, {
      'topic': topic,
      'intent': intent,
      if (selection != null) 'selection': selection,
      if (journey != null) 'journey': journey,
    });
    final reply = data['answer'];
    if (reply is! String || reply.trim().isEmpty) {
      throw Problem('$label에서 완성된 답변을 받지 못했어요.');
    }
    return reply;
  }

  String groceryId() {
    final random = Random.secure();
    final bytes = List<int>.generate(16, (_) => random.nextInt(256));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
    return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
        '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
  }

  Future<Json> groceryList() async {
    final owner = _session?['token'];
    final baskets = <dynamic>[];
    int? before;
    do {
      final page = await _productRead(
        'GET',
        before == null ? 'grocery/list' : 'grocery/list/$before',
      );
      if (owner != _session?['token']) {
        throw const Problem('연결된 맥을 다시 확인해 주세요.');
      }
      final rows = page['baskets'];
      final next = page['next_before'];
      if (rows is! List ||
          (next != null &&
              (next is! int ||
                  next <= 0 ||
                  (before != null && next >= before)))) {
        throw const Problem('장보기 목록을 다시 읽어 주세요.');
      }
      baskets.addAll(rows);
      before = next as int?;
    } while (before != null);
    return {'baskets': baskets};
  }

  Future<Json> grocerySave(String action, Json body) {
    if (!const {'create', 'quote', 'actual'}.contains(action)) {
      throw const Problem('장보기 작업을 다시 선택해 주세요.');
    }
    return _productRead('POST', 'grocery/$action', body);
  }

  String _repurchasePath(bool sample, String action) =>
      'repurchase/${sample ? 'sample' : 'owner'}/$action';

  Future<Json> repurchaseOverview({bool sample = false}) =>
      _productRead('GET', _repurchasePath(sample, 'overview'));

  Future<Json> repurchaseCompare(
    String key, {
    bool sample = false,
    String? requestId,
  }) => _productRead('POST', _repurchasePath(sample, 'compare'), {
    'key': key,
    'request_id': requestId ?? Desk.key(),
  });

  Future<Json> creatorDrafts({required bool sample}) =>
      _productRead('GET', _repurchasePath(sample, 'drafts'));

  Future<Json> createReaderLink(String id) =>
      _productRead('POST', _repurchasePath(false, 'reader-link'), {'id': id});

  Future<Json> closeReaderLink(String id) =>
      _productRead('POST', _repurchasePath(false, 'reader-close'), {'id': id});

  Future<Json> previewDisplayDraft(Json comparison) => _productRead(
    'POST',
    _repurchasePath(false, 'display-preview'),
    comparison,
  );

  Future<Json> saveCreatorDraft(String id, {required bool sample}) =>
      _productRead('POST', _repurchasePath(sample, 'save-draft'), {'id': id});

  Future<void> repurchaseConfigure(
    String key,
    String action, {
    String? name,
    int? budget,
    String? preferredStore,
    int? quantity,
    bool sample = false,
  }) async {
    await _productRead('POST', _repurchasePath(sample, 'configure'), {
      'key': key,
      'action': action,
      if (name != null) 'name': name,
      if (quantity != null) 'quantity': quantity,
      if (action == 'edit') 'budget': budget,
      if (action == 'edit') 'preferred_store': preferredStore,
    });
  }

  Future<void> repurchaseClear(String store, {bool sample = false}) async {
    await _productRead('POST', _repurchasePath(sample, 'clear'), {
      'store': store,
    });
  }

  Future<Json> _eventCall(String method, String action, [Json? body]) async {
    final owner = _session?['token'];
    final data = await _productRead(method, 'events/$action', body);
    if (owner != _session?['token']) throw const Problem('맥 연결이 바뀌었어요.');
    return data;
  }

  Future<Json> _privateEntry(String path, [Json? body]) async {
    final owner = _session?['token'];
    final data = await _productRead(body == null ? 'GET' : 'POST', path, body);
    if (owner != _session?['token']) throw const Problem('맥 연결이 바뀌었어요.');
    return data;
  }

  Future<Json> diningEntry(String action, Json body) =>
      _privateEntry('dining/$action', body);

  Future<Json> creativeEntry(String action, [Json? body]) =>
      _privateEntry('creative/$action', body);

  Future<Json> daconEntry(String action, [Json? body]) =>
      _privateEntry('dacon/$action', body);

  Future<Json> eventList() => _eventCall('GET', 'list');

  Future<Json> discoverEvents() => _eventCall('POST', 'discover', {});

  Future<Json> prepareEvent(String id) =>
      _eventCall('POST', 'prepare', {'id': id});

  Future<Json> authorizeEvent(String id, String fingerprint, DateTime dueAt) =>
      _eventCall('POST', 'authorize', {
        'id': id,
        'fingerprint': fingerprint,
        'due_at': dueAt.toUtc().toIso8601String(),
        'approved': true,
      });

  Future<Json> cancelEvent(String id) =>
      _eventCall('POST', 'cancel', {'id': id});

  Future<Json> railTrains(
    String day,
    int start,
    int end,
    String origin,
    String destination,
  ) async {
    if (!paired) throw const Problem('시간표를 보려면 홈에서 맥을 먼저 연결해 주세요.');
    return _authCall('POST', 'rail/trains', {
      'day': day,
      'start': start,
      'end': end,
      'origin': origin,
      'destination': destination,
    });
  }

  Future<void> _forget() async {
    _session = null;
    geminiPlanLabel = null;
    tasks = [];
    hasTaskSnapshot = false;
    devices = [];
    readiness = [];
    online = false;
    try {
      await store.clear();
      storageBlocked = false;
    } catch (_) {
      storageBlocked = true;
      rethrow;
    }
  }

  Completer<void>? _idle;
  String? _pairingHost;
  Future<bool> _run(Future<void> Function() work) async {
    if (busy) return false;
    busy = true;
    error = null;
    notifyListeners();
    try {
      await work();
      return true;
    } catch (e) {
      if (e is Problem && e.status == 401) {
        if (paired) {
          try {
            await _forget();
          } catch (_) {
            storageBlocked = true;
          }
        }
        error = '이 기기의 등록이 해제됐어요. 맥에서 새 등록 코드를 받아 주세요.';
      } else if (isNetworkError(e)) {
        online = false;
        error = describeNetworkError(e, host: _pairingHost ?? serverPureHost);
      } else if (e is PlatformException) {
        error = e.message ?? '기기 보안 기능을 사용할 수 없어요.';
      } else if (e is Problem) {
        error = e.message;
      } else {
        error = '정보를 읽을 수 없어요. 연결 상태를 확인하고 다시 시도해 주세요.';
      }
      return false;
    } finally {
      busy = false;
      _pairingHost = null;
      _idle?.complete();
      _idle = null;
      notifyListeners();
    }
  }

  Future<bool> start() => _run(() async {
    try {
      final data = await store.read();
      if (data == null || data.trim().isEmpty) {
        _session = null;
      } else {
        try {
          final decoded = jsonDecode(data);
          if (decoded is Json &&
              decoded['origin'] is String &&
              decoded['token'] is String) {
            _session = decoded;
          } else {
            await store.clear();
            _session = null;
          }
        } on FormatException {
          await store.clear();
          _session = null;
        } on TypeError {
          await store.clear();
          _session = null;
        }
      }
      storageBlocked = false;
    } catch (_) {
      storageBlocked = true;
      rethrow;
    } finally {
      ready = true;
    }
    if (paired) {
      await _checkProof();
      await _refresh();
    }
  });

  Future<bool> pair(
    String address,
    String code,
    String label,
  ) => _run(() async {
    final origin = serverAddress(address);
    _pairingHost = origin.host;
    if (storageBlocked) throw const Problem('보안 저장소를 먼저 열어 주세요.');
    if (code.trim().isEmpty || label.trim().isEmpty) {
      throw const Problem('등록 코드와 이 기기의 이름을 입력해 주세요.');
    }
    final public = await store.publicKey();
    final result = await api.call(
      origin,
      'POST',
      '/v1/pair',
      body: {
        'code': code.trim(),
        'label': label.trim(),
        if (public != null) 'approval_public_key': public,
      },
    );
    final token = result['token'] as String;
    final device = result['device_id'] as String;
    try {
      await _persist({
        'origin': origin.toString(),
        'device_id': device,
        'token': token,
        'label': label.trim(),
        'proof_key': public,
      });
    } catch (_) {
      // Pairing consumed the code. Retire the credential if the phone cannot store it.
      try {
        await api.call(
          origin,
          'POST',
          '/v1/devices/$device/revoke',
          token: token,
          body: {},
        );
      } catch (_) {}
      rethrow;
    }
    await _checkProof();
    await _refresh();
  });

  Future<void> _refresh() async {
    final payload = await _call('GET', 'tasks');
    final latest = [
      for (final data in payload['tasks'] as List) Task(data as Json),
    ];
    await _persist({
      ..._session!,
      'last_sync': DateTime.now().toUtc().toIso8601String(),
    });
    tasks = latest;
    hasTaskSnapshot = true;
    online = true;
  }

  Future<bool> refresh() => _run(_refresh);

  void _merge(Task task) {
    tasks = [task, ...tasks.where((other) => other.id != task.id)]
      ..sort((a, b) => b.updated.compareTo(a.updated));
    online = true;
  }

  Future<bool> loadTask(String id) => _run(() async {
    try {
      await _checkProof();
      _merge(Task(await _call('GET', 'tasks/$id')));
    } on Problem catch (e) {
      if (e.status == 404) {
        tasks = tasks.where((task) => task.id != id).toList();
      }
      rethrow;
    }
  });

  Future<Task> _send() async {
    final payload = pending!;
    late final Task task;
    try {
      task = Task(await _call('POST', 'tasks', payload));
    } on Problem catch (e) {
      if (e.status == 410) {
        await _persist({..._session!, 'pending': null});
        throw const Problem('다른 기기에서 이미 삭제한 부탁이에요. 새 부탁을 보낼 수 있어요.', 410);
      }
      rethrow;
    }
    await _persist({..._session!, 'pending': null});
    _merge(task);
    return task;
  }

  Task? recentMatch(String kind, String place, {DateTime? now}) {
    final instant = (now ?? DateTime.now()).toUtc();
    final nextKoreanDate = instant
        .add(const Duration(days: 1, hours: 9))
        .toIso8601String()
        .split('T')
        .first;
    final matches = tasks.where((task) {
      if (task.kind != kind || task.data['product_query'] != null) return false;
      if (kind == 'web_rail' && task.data['place'] != nextKoreanDate) {
        return false;
      }
      if (kind != 'web_rail' &&
          kind != 'mock_order' &&
          task.data['place'] != place) {
        return false;
      }
      if (!task.closed) return true;
      final updated = DateTime.tryParse(task.updated);
      if (updated == null) return false;
      if (isShopTask(kind)) {
        final today = instant.add(const Duration(hours: 9));
        final seen = updated.toUtc().add(const Duration(hours: 9));
        return seen.year == today.year &&
            seen.month == today.month &&
            seen.day == today.day;
      }
      return !updated.isBefore(instant.subtract(const Duration(days: 1)));
    }).toList()..sort((a, b) => b.updated.compareTo(a.updated));
    return matches.firstOrNull;
  }

  String? get pendingShopComparisonKey =>
      _session?['pending_shop_key'] as String?;

  ({String coupang, String toss})? get lastShopComparison {
    final pair = _session?['last_shop_pair'];
    if (pair is! Map || pair['coupang'] is! String || pair['toss'] is! String) {
      return null;
    }
    return (coupang: pair['coupang'] as String, toss: pair['toss'] as String);
  }

  Future<({String coupang, String toss})> createShopComparison(
    String requestKey,
  ) async {
    _requireChatPair();
    if (busy) throw const Problem('진행 중인 요청이 끝나면 다시 시도해 주세요.');
    late ({String coupang, String toss}) ids;
    int? status;
    final ok = await _run(() async {
      final key = pendingShopComparisonKey ?? requestKey;
      await _persist({..._session!, 'pending_shop_key': key});
      late Json reply;
      try {
        reply = await _call('POST', 'shop-comparisons', {'request_key': key});
      } on Problem catch (problem) {
        status = problem.status;
        if (problem.status == 410) {
          await _persist({..._session!, 'pending_shop_key': null});
        }
        rethrow;
      }
      ids = _shopPair(reply);
      await _persist({
        ..._session!,
        'pending_shop_key': null,
        'last_shop_pair': {'coupang': ids.coupang, 'toss': ids.toss},
      });
    });
    if (!ok) throw Problem(error ?? '쇼핑 비교를 접수할 수 없어요.', status);
    return ids;
  }

  static ({String coupang, String toss}) _shopPair(Json reply) {
    final coupang = reply['coupang'], toss = reply['toss'];
    final uuid = RegExp(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$');
    if (coupang is! String ||
        toss is! String ||
        coupang == toss ||
        !uuid.hasMatch(coupang) ||
        !uuid.hasMatch(toss)) {
      throw const Problem('두 쇼핑몰의 작업 번호를 확인할 수 없어요. 다시 시도해 주세요.');
    }
    return (coupang: coupang, toss: toss);
  }

  Map<String, String> get _pendingSearches {
    final raw = _session?['pending_product_searches'];
    if (raw is! Map) return <String, String>{};
    return {
      for (final entry in raw.entries)
        if (entry.key is String && entry.value is String)
          entry.key as String: entry.value as String,
    };
  }

  ({String key, String query})? get pendingProductSearch {
    final entry = _pendingSearches.entries.lastOrNull;
    return entry == null ? null : (key: entry.value, query: entry.key);
  }

  Future<({String coupang, String toss})> createProductSearch(
    String requestKey,
    String query,
  ) async {
    _requireChatPair();
    final term = canonicalProductQuery(query);
    if (term == null) throw const Problem(productQueryHelp);
    final token = _session!['token'];
    while (busy) {
      await (_idle ??= Completer<void>()).future;
    }
    if (token != _session?['token']) throw const Problem('맥 연결이 바뀌었어요.');
    late ({String coupang, String toss}) pair;
    int? status;
    final ok = await _run(() async {
      final pending = _pendingSearches;
      final key = pending[term] ?? requestKey;
      if (pending.entries.any(
        (entry) => entry.key != term && entry.value == key,
      )) {
        throw const Problem('검색어를 바꿨다면 새 검색으로 보내 주세요.');
      }
      pending[term] = key;
      await _persist({..._session!, 'pending_product_searches': pending});
      try {
        pair = _shopPair(
          await _call('POST', 'product-searches', {
            'request_key': key,
            'query': term,
          }),
        );
      } on Problem catch (e) {
        status = e.status;
        if (![400, 409, 410].contains(status)) rethrow;
        pending.remove(term);
        await _persist({..._session!, 'pending_product_searches': pending});
        rethrow;
      }
      pending.remove(term);
      await _persist({..._session!, 'pending_product_searches': pending});
    });
    if (!ok) throw Problem(error ?? '앱 검색을 접수하지 못했어요.', status);
    return pair;
  }

  Future<Json> _productRead(String method, String path, [Json? body]) =>
      _authCall(method, path, body);

  Future<Json> searchProductWeb(String query) {
    _requireChatPair();
    final term = canonicalProductQuery(query);
    if (term == null) throw const Problem(productQueryHelp);
    return _productRead('POST', 'product-searches/web', {'query': term});
  }

  // Read only this accepted task. Web lookup and unrelated Desk refreshes can
  // proceed independently without competing for the session's write lock.
  Future<Task> readProductSearchTask(String id) async {
    _requireChatPair();
    final task = Task(await _productRead('GET', 'tasks/$id'));
    if (task.data['id'] != id) throw const Problem('앱 검색 작업 번호가 달라요.');
    return task;
  }

  Future<bool> create(String kind, String place) async =>
      await createTask(kind, place) != null;

  Future<Task?> createTask(String kind, String place) async {
    Task? accepted;
    await _run(() async {
      if (pending != null) throw const Problem('먼저 이전 부탁의 접수를 확인해 주세요.');
      final valid = switch (kind) {
        'android_shop' || 'ios_shop' => shops.containsKey(place),
        'web_place' || 'android_place' || 'ios_place' => places.contains(place),
        'web_rail' || 'mock_order' => true,
        _ => false,
      };
      if (!valid) {
        throw const Problem('선택할 수 있는 실행 위치와 장소를 확인해 주세요.');
      }
      final payload = {
        'kind': kind,
        'place': {'web_rail', 'mock_order'}.contains(kind) ? '' : place,
        'request_key': key(),
      };
      await _persist({..._session!, 'pending': payload});
      accepted = await _send();
    });
    return accepted;
  }

  Future<bool> retry() => _run(() async {
    if (pending != null) await _send();
  });

  Future<bool> reportShop(Task task, List<Json> items) => _run(() async {
    if (task.data['product_query'] != null ||
        !isShopTask(task.kind) ||
        !shops.containsKey(task.data['place']) ||
        task.state != 'needs_user') {
      throw const Problem('작업을 새로고침해 주세요.');
    }
    _merge(
      Task(
        await _call('POST', 'tasks/${task.id}/report-shop', {
          'version': task.version,
          'items': items,
        }),
      ),
    );
  });

  Future<bool> resumeFromAndroidHome(
    Task task,
    Future<void> Function(String) goHome,
  ) => _run(() async {
    final version = {'version': task.version};
    final result = await _call('POST', 'tasks/${task.id}/home-check', version);
    final proof = result['proof'];
    if (proof is! String || !RegExp(r'^[0-9a-f]{32}$').hasMatch(proof)) {
      throw const Problem('지정한 안드로이드를 다시 확인하세요.');
    }
    await goHome(proof);
    _merge(Task(await _call('POST', 'tasks/${task.id}/resume', version)));
  });

  Future<bool> action(Task task, String action) => _run(() async {
    final body = <String, dynamic>{'version': task.version};
    if (action == 'approve') {
      await _checkProof();
      if (!registeredProof || !task.matchesMock) {
        throw const Problem('이 기기에서 이 조건을 승인할 수 없어요. 작업을 새로고침해 주세요.');
      }
      final response = await _call('POST', 'tasks/${task.id}/challenge', body);
      final challenge = response['challenge'] as String;
      final sig = await store.sign(challenge);
      if (sig == null || sig.isEmpty) throw const Problem('본인 확인이 필요해요.');
      body.addAll({'challenge': challenge, 'signature': sig});
    }
    _merge(Task(await _call('POST', 'tasks/${task.id}/$action', body)));
  });
  Future<bool> deleteTask(String id) => _run(() async {
    await _call('DELETE', 'tasks/$id');
    tasks = tasks.where((t) => t.id != id).toList();
  });

  Future<bool> openAdvisor(Future<void> Function(String) open) =>
      _run(() async {
        final payload = await _call('GET', 'assistant');
        final url = payload['url'];
        if (url is! String ||
            !RegExp(
              r'^https://discord\.com/channels/@me/[0-9]+$',
            ).hasMatch(url)) {
          throw const Problem('아직 개인 DM이 연결되지 않았어요.');
        }
        await open(url);
      });

  Future<void> _devices() async {
    final payload = await _call('GET', 'devices');
    devices = (payload['devices'] as List).cast<Json>().toList();
    try {
      final readyPayload = await _call('GET', 'readiness');
      final rows = readyPayload['items'];
      readiness = rows is List ? rows.whereType<Json>().toList() : [];
    } on Exception {
      readiness = [];
    }
    online = true;
  }

  Future<bool> loadDevices() => _run(_devices);

  /// Drops this phone's stored Mac session without calling the Mac.
  /// For a Mac that no longer answers, where server-side revoke is impossible.
  Future<bool> forgetThisPhone() => _run(_forget);
  Future<bool> revoke(String id) => _run(() async {
    await _call('POST', 'devices/$id/revoke', {});
    if (id == deviceId) {
      await _forget();
    } else {
      await _devices();
    }
  });
}
