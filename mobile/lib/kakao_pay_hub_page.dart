import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'design.dart';
import 'desk.dart';
import 'web_session_page.dart';

class KakaoPayHubPage extends StatefulWidget {
  const KakaoPayHubPage({
    super.key,
    required this.desk,
    this.onOpenWebSite,
  });

  final Desk desk;
  final FutureOr<void> Function(String site)? onOpenWebSite;

  @override
  State<KakaoPayHubPage> createState() => _KakaoPayHubPageState();
}

class _KakaoPayHubPageState extends State<KakaoPayHubPage> {
  final _keyCtrl = TextEditingController();
  bool _loading = true;
  bool _busy = false;
  bool _showManualKey = false;
  String? _error;
  String? _notice;
  Json _status = const <String, dynamic>{};
  String _preferredPay = 'naver_pay';
  String _notifyChannel = 'kakao';
  bool _naverLogged = false;
  bool _kakaoWebLogged = false;

  @override
  void initState() {
    super.initState();
    widget.desk.addListener(_deskChanged);
    _refresh();
  }

  void _deskChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    widget.desk.removeListener(_deskChanged);
    _keyCtrl.dispose();
    super.dispose();
  }

  Future<void> _refresh() async {
    if (!widget.desk.paired) {
      if (mounted) setState(() => _loading = false);
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait<Json>([
        widget.desk.notificationsStatus(),
        widget.desk.memoryPrefs(),
        widget.desk.webSession('sites'),
      ]);
      if (!mounted) return;
      final st = results[0];
      final rawPrefs = results[1]['prefs'];
      final prefs = rawPrefs is Map ? rawPrefs : const <String, dynamic>{};
      final rawReadiness = results[2]['pay_readiness'];
      final readiness = rawReadiness is Map ? rawReadiness : const <String, dynamic>{};
      setState(() {
        _status = st;
        _preferredPay = '${prefs['preferred_pay'] ?? 'naver_pay'}';
        _notifyChannel = '${prefs['notify_channel'] ?? (st['kakao_connected'] == true ? 'kakao' : 'local')}';
        _naverLogged = readiness['naver_logged_in'] == true;
        _kakaoWebLogged = readiness['kakao_logged_in'] == true;
      });
    } on Problem catch (e) {
      if (mounted) {
        setState(() => _error = e.message);
      }
    } catch (_) {
      if (mounted) {
        setState(() => _error = '상태를 불러오는 중 문제가 생겼어요. 잠시 후 다시 시도해 주세요.');
      }
    } finally {
      if (mounted) {
        setState(() => _loading = false);
      }
    }
  }

  Future<void> _runBusy(Future<void> Function() task) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      await task();
    } on Problem catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on Exception {
      if (mounted) setState(() => _error = '요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openKakaoConsole() => _runBusy(() async {
    final res = await widget.desk.notificationsAction('open-console', {'target': 'apps'});
    if (!mounted) return;
    setState(() {
      _notice = res['opened'] == true
          ? '맥 화면에 카카오 개발자 콘솔 창을 열었어요. 이름에 ‘포비’, 회사명에 ‘개인’을 적고 저장해 주세요.'
          : '맥 브라우저에서 developers.kakao.com/console/app 을 열어 주세요.';
    });
  });

  Future<void> _copyRedirectUri() async {
    final uri = '${_status['redirect_uri'] ?? 'http://127.0.0.1:18874/oauth/kakao'}';
    await Clipboard.setData(ClipboardData(text: uri));
    if (!mounted) return;
    setState(() => _notice = '연결 주소($uri)를 복사했어요! 2단계 [Redirect URI] 칸에 붙여넣어 주세요.');
  }

  Future<void> _startAuth({bool useMacClipboard = false}) => _runBusy(() async {
    final typed = _keyCtrl.text.trim();
    final res = await widget.desk.notificationsAction('start-auth', {
      if (!useMacClipboard && typed.isNotEmpty) 'rest_api_key': typed,
      if (useMacClipboard) 'use_mac_clipboard': true,
    });
    if (!mounted) return;
    setState(() {
      _notice = res['opened'] == true
          ? '맥에서 카카오 로그인 동의 창을 열었어요 (${res['rest_key_masked'] ?? ''}). 카톡에서 동의한 뒤 [연결 상태 확인]을 눌러 주세요!'
          : '맥 브라우저가 자동으로 열리지 않았어요. 맥 화면을 확인하거나 다시 시도해 주세요.';
    });
  });

  Future<void> _sendTestAlert() => _runBusy(() async {
    final res = await widget.desk.notificationsAction('test', const {});
    if (!mounted) return;
    final kakaoOk = res['kakao_sent'] == true;
    final localOk = res['local_sent'] == true;
    final updated = res['status'];
    setState(() {
      if (updated is Map<String, dynamic>) _status = updated;
      _notice = kakaoOk
          ? '딩동! 카카오톡 ‘나와의 채팅’으로 테스트 알림을 보냈어요.'
          : localOk
              ? '맥 알림 센터로 테스트 알림을 보냈어요.'
              : '테스트 알림을 기록했어요. (카톡 연결 후 실제 카톡으로 발송됩니다)';
    });
  });

  Future<void> _disconnectKakao() => _runBusy(() async {
    final res = await widget.desk.notificationsAction('disconnect', const {});
    if (!mounted) return;
    setState(() {
      _status = res;
      _notice = '카카오톡 알림 연결을 해제했어요.';
    });
  });

  Future<void> _setNotifyChannel(String channel) => _runBusy(() async {
    await widget.desk.saveMemoryPrefs({'notify_channel': channel});
    if (!mounted) return;
    setState(() {
      _notifyChannel = channel;
      _notice = channel == 'kakao'
          ? '취소표·결제 임박 알림을 카카오톡으로 받도록 설정했어요.'
          : '취소표·결제 임박 알림을 맥·앱 기본 알림(0초 설정)으로 받도록 설정했어요.';
    });
  });

  Future<void> _setPreferredPay(String pay) => _runBusy(() async {
    await widget.desk.saveMemoryPrefs({'preferred_pay': pay});
    if (!mounted) return;
    final label = switch (pay) {
      'naver_pay' => '네이버페이',
      'kakao_pay' => '카카오페이',
      'toss_pay' => '토스페이',
      _ => '일반 카드·직접 결제',
    };
    setState(() {
      _preferredPay = pay;
      _notice = '기본 결제 안내를 ‘$label’로 맞췄어요. 결제창 직전에 멈춘 뒤 바로 열어드릴게요.';
    });
  });

  Future<void> _openSiteLogin(String site) async {
    if (widget.onOpenWebSite != null) {
      await widget.onOpenWebSite!(site);
    } else {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => WebSessionPage(
            desk: widget.desk,
            initialSite: site,
            initialGoal: site == 'naver_shopping' ? '네이버 계정 및 네이버페이 로그인 상태 확인' : '카카오 계정 로그인 상태 확인',
          ),
        ),
      );
    }
    if (mounted) await _refresh();
  }

  Widget _buildErrorDiagnosisCard(Json err) {
    final code = '${err['code'] ?? ''}';
    final title = '${err['title'] ?? '연결 확인이 필요해요'}';
    final guide = '${err['guide'] ?? ''}';
    final actionLabel = '${err['action_label'] ?? '설정 열기'}';
    return Container(
      key: const ValueKey('kakao-error-guide-card'),
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFFFFF8E6),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFFF0B429)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.tips_and_updates_rounded, color: Color(0xFF9A5B00), size: 20),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  '자동 오답 노트 ($code) · $title',
                  style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w800, color: Color(0xFF6B3E00)),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(guide, style: const TextStyle(fontSize: 12.5, height: 1.45, color: Color(0xFF5C3A00))),
          const SizedBox(height: 10),
          FilledButton.tonalIcon(
            onPressed: _busy
                ? null
                : () {
                    if (code == 'KOE006' || code == 'KOE303') {
                      _copyRedirectUri();
                    } else if (code == 'access_denied') {
                      _startAuth(useMacClipboard: false);
                    } else {
                      _openKakaoConsole();
                    }
                  },
            icon: Icon(
              code == 'KOE006' || code == 'KOE303'
                  ? Icons.copy_rounded
                  : code == 'access_denied'
                      ? Icons.refresh_rounded
                      : Icons.open_in_new_rounded,
              size: 17,
            ),
            label: Text(actionLabel),
          ),
        ],
      ),
    );
  }

  Widget _buildKakaoWizardSection() {
    final connected = _status['kakao_connected'] == true;
    final masked = '${_status['rest_key_masked'] ?? ''}';
    final redirectUri = '${_status['redirect_uri'] ?? 'http://127.0.0.1:18874/oauth/kakao'}';
    final lastError = _status['last_error'];

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: connected ? const Color(0xFFFFFBE6) : paper,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: connected ? const Color(0xFFE5C100) : line),
        boxShadow: const [BoxShadow(color: Color(0x0A000000), blurRadius: 10, offset: Offset(0, 3))],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 44,
                height: 44,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: const Color(0xFFFEE500),
                  borderRadius: BorderRadius.circular(14),
                ),
                child: const Text('💬', style: TextStyle(fontSize: 22)),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            '카카오톡 알림 (1분 연결)',
                            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w800, color: ink),
                          ),
                        ),
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                          decoration: BoxDecoration(
                            color: connected ? const Color(0xFFDCFCE7) : blueTint,
                            borderRadius: BorderRadius.circular(999),
                          ),
                          child: Text(
                            connected ? '연결됨 ($masked)' : '준비 중',
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w800,
                              color: connected ? const Color(0xFF166534) : brandBlue,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 2),
                    const Text(
                      '어려운 Discord 대신 내 카톡 ‘나와의 채팅’으로 취소표와 결제 임박 알림을 받아요.',
                      style: TextStyle(fontSize: 12.5, color: dim),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              ChoiceChip(
                key: const ValueKey('kakao-channel-chip'),
                label: const Text('💬 카카오톡 알림 (추천)'),
                selected: _notifyChannel == 'kakao',
                onSelected: _busy ? null : (_) => _setNotifyChannel('kakao'),
              ),
              ChoiceChip(
                key: const ValueKey('local-channel-chip'),
                label: const Text('💻 맥·앱 기본 알림 (0초 설정)'),
                selected: _notifyChannel == 'local',
                onSelected: _busy ? null : (_) => _setNotifyChannel('local'),
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (lastError is Map) _buildErrorDiagnosisCard(Map<String, dynamic>.from(lastError)),
          if (connected) ...[
            Row(
              children: [
                Expanded(
                  child: FilledButton.icon(
                    key: const ValueKey('kakao-test-alert-btn'),
                    onPressed: _busy ? null : _sendTestAlert,
                    icon: const Icon(Icons.send_rounded, size: 18),
                    label: const Text('딩동! 테스트 카톡 보내기'),
                  ),
                ),
                const SizedBox(width: 8),
                OutlinedButton(
                  key: const ValueKey('kakao-disconnect-btn'),
                  onPressed: _busy ? null : _disconnectKakao,
                  child: const Text('연결 해제'),
                ),
              ],
            ),
          ] else ...[
            _StepCard(
              step: '1단계 · 15초',
              title: '내 카카오 앱 하나 만들기',
              desc: '이름에 ‘포비’, 회사명에 ‘개인’만 적고 저장하면 끝이에요.',
              child: FilledButton.tonalIcon(
                key: const ValueKey('kakao-open-console-btn'),
                onPressed: _busy ? null : _openKakaoConsole,
                icon: const Icon(Icons.open_in_new_rounded, size: 17),
                label: const Text('맥에서 카카오 앱 만들기 창 열기'),
              ),
            ),
            const SizedBox(height: 8),
            _StepCard(
              step: '2단계 · 20초',
              title: '알림 문 열어주기 (타이핑 X)',
              desc: '[카카오 로그인] 활성화 ON → 아래 주소를 [Redirect URI]에 붙여넣고, [동의항목]에서 ‘카카오톡 메시지 전송’을 켜주세요.',
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      redirectUri,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11.5, color: dim, fontWeight: FontWeight.w600),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton.tonalIcon(
                    key: const ValueKey('kakao-copy-redirect-btn'),
                    onPressed: _copyRedirectUri,
                    icon: const Icon(Icons.copy_rounded, size: 16),
                    label: const Text('주소 복사'),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 8),
            _StepCard(
              step: '3단계 · 10초',
              title: '복사한 REST API 키로 연결',
              desc: '[앱 키]에서 REST API 키를 [복사]한 뒤 아래 버튼을 누르면 맥에서 바로 로그인 창이 열려요.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  FilledButton.icon(
                    key: const ValueKey('kakao-clipboard-connect-btn'),
                    onPressed: _busy ? null : () => _startAuth(useMacClipboard: true),
                    icon: const Icon(Icons.auto_fix_high_rounded, size: 18),
                    label: const Text('맥 클립보드 키로 원터치 연결'),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 8,
                    runSpacing: 4,
                    alignment: WrapAlignment.spaceBetween,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      TextButton(
                        onPressed: () => setState(() => _showManualKey = !_showManualKey),
                        child: Text(_showManualKey ? '직접 입력 접기' : '폰에서 키 직접 붙여넣기'),
                      ),
                      TextButton.icon(
                        key: const ValueKey('kakao-refresh-status-btn'),
                        onPressed: _busy ? null : _refresh,
                        icon: const Icon(Icons.refresh_rounded, size: 16),
                        label: const Text('연결 확인'),
                      ),
                    ],
                  ),
                  if (_showManualKey) ...[
                    TextField(
                      key: const ValueKey('kakao-rest-key-input'),
                      controller: _keyCtrl,
                      decoration: const InputDecoration(
                        labelText: 'REST API 키 붙여넣기',
                        hintText: '카카오 앱 요약 정보의 REST API 키',
                      ),
                    ),
                    const SizedBox(height: 8),
                    OutlinedButton(
                      key: const ValueKey('kakao-direct-connect-btn'),
                      onPressed: _busy ? null : () => _startAuth(useMacClipboard: false),
                      child: const Text('입력한 키로 연결 시작'),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 8),
            OutlinedButton.icon(
              key: const ValueKey('kakao-test-alert-btn'),
              onPressed: _busy ? null : _sendTestAlert,
              icon: const Icon(Icons.notifications_active_outlined, size: 17),
              label: const Text('0초 맥 기본 알림 먼저 테스트하기'),
            ),
          ],
          const SizedBox(height: 8),
          Theme(
            data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
            child: const ExpansionTile(
              tilePadding: EdgeInsets.zero,
              title: Text(
                '고급 설정 · 개발자용 Discord DM 알림 안내',
                style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: dim),
              ),
              children: [
                Padding(
                  padding: EdgeInsets.only(bottom: 8),
                  child: Text(
                    '일반 사용자는 카카오톡·맥 기본 알림만으로 충분합니다. Discord 봇 연동은 맥 서버 실행 시 --dm-channel 옵션으로만 유지됩니다.',
                    style: TextStyle(fontSize: 12, color: dim, height: 1.4),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPayHandoffSection() {
    const payOptions = <(String id, String emoji, String title, String desc)>[
      ('naver_pay', '🟢', '네이버페이', '맥 Chrome에 네이버 1회 로그인 시 주문서 자동 연동'),
      ('kakao_pay', '🟡', '카카오페이', '맥 로그인 불필요 · 결제창에서 카톡 앱 즉시 실행'),
      ('toss_pay', '🔵', '토스페이', '맥 로그인 불필요 · 결제창에서 토스 앱 즉시 실행'),
      ('card_direct', '💳', '일반 카드·직접 결제', '맥 창에서 직접 카드·앱카드 선택'),
    ];

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: paper,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: line),
        boxShadow: const [BoxShadow(color: Color(0x0A000000), blurRadius: 10, offset: Offset(0, 3))],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('💳 3대 간편결제 안전 연결 방식', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w800, color: ink)),
          const SizedBox(height: 4),
          const Text(
            '결제 비밀번호·카드번호·단독 결제 웹페이지는 절대 저장하거나 AI에게 넘기지 않아요. 주문서 결제 버튼 직전에 멈춘 뒤, 고른 페이 앱을 1초 만에 띄워 드립니다.',
            style: TextStyle(fontSize: 12.5, color: dim, height: 1.45),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final opt in payOptions)
                ChoiceChip(
                  key: ValueKey('pay-choice-${opt.$1}'),
                  label: Text('${opt.$2} ${opt.$3}'),
                  selected: _preferredPay == opt.$1,
                  onSelected: _busy ? null : (_) => _setPreferredPay(opt.$1),
                ),
            ],
          ),
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFFF1FAF4),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFFB7E4C7)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Expanded(
                      child: Text(
                        '🟢 네이버페이 준비 상태',
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5, color: ink),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                      decoration: BoxDecoration(
                        color: _naverLogged ? const Color(0xFF03C75A) : Colors.white,
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(color: const Color(0xFF03C75A)),
                      ),
                      child: Text(
                        _naverLogged ? '로그인 확인됨' : '미로그인',
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w800,
                          color: _naverLogged ? Colors.white : const Color(0xFF028A3E),
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                const Text(
                  '네이버페이 단독 웹페이지를 따로 등록할 필요 없어요! 맥 전용 Chrome에 네이버(nid.naver.com)만 1회 로그인해 두면 스마트스토어·예약 주문서에서 바로 연결됩니다.',
                  style: TextStyle(fontSize: 12, color: dim, height: 1.4),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  key: const ValueKey('pay-naver-login-btn'),
                  onPressed: _busy ? null : () => _openSiteLogin('naver_shopping'),
                  icon: const Icon(Icons.login_rounded, size: 17),
                  label: Text(_naverLogged ? '맥 Chrome 네이버 상태 보기' : '맥에서 네이버 1회 로그인 열기'),
                ),
              ],
            ),
          ),
          const SizedBox(height: 10),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: blueTint,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: blueHighlight),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Expanded(
                      child: Text(
                        '🟡 카카오페이 · 🔵 토스페이 준비',
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5, color: ink),
                      ),
                    ),
                    if (_kakaoWebLogged) ...[
                      const SizedBox(width: 8),
                      const Text('카카오 웹 로그인됨', style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: brandBlue)),
                    ],
                  ],
                ),
                const SizedBox(height: 6),
                const Text(
                  '컴퓨터에 페이 로그인을 미리 해둘 필요 없이, 결제창이 뜰 때 휴대폰의 카카오톡·토스 앱을 바로 열어 Face ID로 안전하게 결제해요.',
                  style: TextStyle(fontSize: 12, color: dim, height: 1.4),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton.icon(
                      key: const ValueKey('pay-open-companion-btn'),
                      onPressed: () => launchOrNotify(
                        context,
                        () => Desk.openPayCompanion(_preferredPay == 'card_direct' ? 'naver_pay' : _preferredPay),
                        '해당 페이 앱을 열 수 없어요. 기기에 앱이 설치되어 있는지 확인해 주세요.',
                      ),
                      icon: const Icon(Icons.open_in_new_rounded, size: 16),
                      label: const Text('내 폰 페이 앱 열기 테스트'),
                    ),
                    OutlinedButton.icon(
                      onPressed: () => _openSiteLogin('kakao_booking'),
                      icon: const Icon(Icons.event_available_outlined, size: 16),
                      label: const Text('카카오 예약하기 열기'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('카톡 알림 · 간편결제 설정')),
      body: SafeArea(
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: !widget.desk.paired
                ? const Padding(
                    padding: EdgeInsets.all(16),
                    child: AssistantPrompt('카톡 알림과 간편결제 준비 상태를 보려면 홈에서 내 맥을 먼저 연결해 주세요.'),
                  )
                : _loading
                    ? const Center(child: CircularProgressIndicator())
                    : ListView(
                        padding: const EdgeInsets.fromLTRB(16, 10, 16, 32),
                        children: [
                          if (_notice != null) ...[
                            Note(_notice!),
                            const SizedBox(height: 10),
                          ],
                          if (_error != null) ...[
                            Note(_error!, attention: true),
                            const SizedBox(height: 10),
                          ],
                          _buildKakaoWizardSection(),
                          const SizedBox(height: 14),
                          _buildPayHandoffSection(),
                        ],
                      ),
          ),
        ),
      ),
    );
  }
}

class _StepCard extends StatelessWidget {
  const _StepCard({
    required this.step,
    required this.title,
    required this.desc,
    required this.child,
  });

  final String step;
  final String title;
  final String desc;
  final Widget child;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(12),
    decoration: BoxDecoration(
      color: const Color(0xFFF8FAFD),
      borderRadius: BorderRadius.circular(14),
      border: Border.all(color: line),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
              decoration: BoxDecoration(color: blueTint, borderRadius: BorderRadius.circular(999)),
              child: Text(step, style: const TextStyle(fontSize: 10.5, fontWeight: FontWeight.w800, color: brandBlue)),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(title, style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w800, color: ink)),
            ),
          ],
        ),
        const SizedBox(height: 5),
        Text(desc, style: const TextStyle(fontSize: 12, color: dim, height: 1.4)),
        const SizedBox(height: 8),
        child,
      ],
    ),
  );
}
