import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/ai_mcp_hub_page.dart';
import 'package:pobi_mobile/desk.dart';

class _HubDesk extends ChangeNotifier implements Desk {
  bool zeroCostLock = false;
  int browserIdleTimeoutSec = 300;
  final List<Json> registeredMcps = [];
  final List<Json> appliedReceipts = [];
  final List<Json> createdEvents = [];
  Json? lastMcpRegister;
  Json? lastParsedReceipt;
  int dreamRuns = 0;
  String workStyle = 'ceo_delegate';
  final List<Json> delegationBatches = [];
  bool approvedTask = false;
  List<Json> pendingCalls = [];
  List<Json> allowRules = [];
  List<Json> recentDecisions = [];
  final List<(String, bool, String)> approveCalls = [];
  final List<String> revokedRules = [];

  @override
  bool get paired => true;
  @override
  String? get serverHost => 'fixture.invalid';
  @override
  String? get deviceId => 'dev-1';
  @override
  bool get online => true;

  @override
  Future<Json> modelsStatus() async => {
    'connected': true,
    'active_mode': 'chain',
    'zero_cost_lock': zeroCostLock,
    'browser_idle_timeout_sec': browserIdleTimeoutSec,
    'mac_mini_low_ram_mode': true,
    'providers': [
      {
        'id': 'groq_free',
        'label': 'Groq 무료',
        'model': 'llama-3.3-70b-versatile',
        'tier': 'free',
        'needs_key': true,
        'configured': true,
        'key_source': 'env:GROQ_API_KEY',
        'masked_key': 'gsk_••••1234',
        'builtin': true,
        'note': '무료 초고속 응답',
      },
      {
        'id': 'ollama_gemma_e4b',
        'label': '로컬 Ollama · 젬마 이포비 (Gemma 4 E4B)',
        'model': 'gemma4:e4b',
        'tier': 'local',
        'needs_key': false,
        'configured': true,
        'key_source': 'none',
        'masked_key': '',
        'builtin': true,
        'note': '윈도우 VRAM 6~8GB 최적',
      },
    ],
  };

  @override
  Future<Json> modelsUpdateConfig(Json body) async {
    if (body.containsKey('zero_cost_lock')) {
      zeroCostLock = body['zero_cost_lock'] == true;
    }
    if (body.containsKey('browser_idle_timeout_sec')) {
      browserIdleTimeoutSec = (body['browser_idle_timeout_sec'] as int?) ?? browserIdleTimeoutSec;
    }
    return modelsStatus();
  }

  @override
  Future<Json> mcpStatus() async => {
    'templates': [
      {'id': 'notion_mcp', 'name': '노션 (Notion MCP)'},
    ],
    'remote': registeredMcps,
    'stdio': [],
    'pending_calls': pendingCalls,
    'allow_rules': allowRules,
    'recent_decisions': recentDecisions,
  };

  @override
  Future<Json> mcpApprove(String callId, bool approved, {String scope = 'once'}) async {
    approveCalls.add((callId, approved, scope));
    pendingCalls = [for (final c in pendingCalls) if (c['id'] != callId) c];
    return {'approved': approved, 'call_id': callId, 'scope': scope};
  }

  @override
  Future<Json> mcpRevokeRule(String id) async {
    revokedRules.add(id);
    allowRules = [for (final r in allowRules) if (r['id'] != id) r];
    return {'revoked': true, 'id': id};
  }

  @override
  Future<Json> mcpPrepare(String prompt) async => {
    'ready_to_save': true,
    'draft': {
      'name': '노션',
      'url': 'https://mcp.notion.com/mcp',
      'kind': 'mcp_http',
      'default_policy': 'ask_before_write',
    },
    'explanation': '[AI가 정리한 노션 연결]\n• 육하원칙: 소유자가 노션 문서를 조회·정리할 때 사용합니다.',
  };

  @override
  Future<Json> mcpRegister(Json body) async {
    lastMcpRegister = body;
    final entry = {...body, 'id': 'mcp_1', 'tools': []};
    registeredMcps.add(entry);
    return entry;
  }

  @override
  Future<Json> calendarStatus() async => {
    'ics_configured': false,
    'masked_ics_url': '',
    'last_count': 0,
    'google_connected': false,
  };

  @override
  Future<Json> calendarStartOAuth(String clientId) async => {
    'auth_url': 'https://accounts.google.com/o/oauth2/v2/auth?client_id=$clientId',
    'redirect_uri': 'http://127.0.0.1:18874/oauth/google',
    'state': 'st-test',
  };

  @override
  Future<Json> calendarCreateEvent(Json body) async {
    createdEvents.add(body);
    return {'created': true, 'remote_synced': false};
  }

  @override
  Future<Json> telegramStatus() async => {
    'enabled': false,
    'configured': false,
    'masked_token': '',
    'owner_user_id': null,
  };

  @override
  Future<Json> opsStatus() async => {
    'tailscale': {
      'cli_installed': true,
      'running': true,
      'ipv4': '100.64.0.10',
      'cert_domain': 'pobi-host.tail00000.ts.net',
      'https_ready': true,
      'cert': {
        'exists': true,
        'days_remaining': 80,
        'expired': false,
        'expiring_soon': false,
      },
      'ready': true,
      'hint': '',
    },
    'hardware': {
      'recommendation': {
        'mode': 'free_cloud_8gb',
        'title': '8GB 절약형 0원 모드',
        'cause': 'RAM 8GB 환경',
        'effect': '무료 체인으로 24시간 쾌적 운영',
        'suggested_command': '로컬 모델 설치 불필요',
      },
    },
  };

  @override
  Future<Json> receiptParse(Json body) async {
    lastParsedReceipt = body;
    return {
      'kind': 'dutch_pay',
      'title': '을지로 곱창',
      'total_krw': 96000,
      'party_size': 4,
      'per_person_krw': 24000,
      'items': ['곱창전골 60,000원', '삼겹살 36,000원'],
    };
  }

  @override
  Future<Json> receiptApply(Json body) async {
    appliedReceipts.add(body);
    return {'applied': 'mini_app'};
  }

  @override
  Future<Json> memorySearch(String q, {int limit = 10}) async => {
    'results': [
      {'fact': '부산 KTX 좌석 선호: 창가 정방향 ($q)', 'tool': 'rail', 'ts': '2026-12-05'},
    ],
  };

  @override
  Future<Json> memoryDream() async {
    dreamRuns += 1;
    return {'ts': '2026-12-05', 'kept_entries': 4, 'pruned_expired': 1};
  }

  @override
  Future<Json> delegationsStatus() async => {
    'work_style': workStyle,
    'stats': {
      'delegation_multiplier': delegationBatches.isEmpty ? 1.0 : 4.0,
      'tasks_completed': delegationBatches.isEmpty ? 0 : 3,
      'estimated_minutes_saved': delegationBatches.isEmpty ? 0 : 23,
      'overnight_queued': 0,
    },
    'onboarding': {
      'headline': '첫 만남 신뢰 안내',
      'trust_promises': [
        {'title': 'Zero-Vault', 'detail': '비번 저장 없음'},
      ],
    },
    'batches': delegationBatches,
  };

  @override
  Future<Json> delegationsCreate(Json body) async {
    final batch = {
      'id': 'b1',
      'title': '병렬 위임 테스트',
      'mode': body['mode'] ?? 'now',
      'state': 'needs_approval',
      'delegation_multiplier': 4.0,
      'estimated_minutes_saved': 23,
      'tasks': [
        {'id': 't1', 'title': '오늘 일정 브리핑', 'state': 'done', 'attempts': 1, 'summary': '충돌 0건'},
        {'id': 't2', 'title': '부산 KTX 예매 준비', 'state': 'needs_approval', 'attempts': 1, 'summary': '승인 대기'},
      ],
    };
    delegationBatches
      ..clear()
      ..add(batch);
    return batch;
  }

  @override
  Future<Json> delegationsApprove(String batchId, String taskId, bool approved) async {
    approvedTask = approved;
    for (final b in delegationBatches) {
      for (final t in (b['tasks'] as List)) {
        if ((t as Map)['id'] == taskId) {
          t['state'] = approved ? 'approved' : 'rejected';
        }
      }
      b['state'] = 'done';
    }
    return delegationBatches.first;
  }

  @override
  Future<Json> delegationsSetStyle(String style) async {
    workStyle = style;
    return {'work_style': style};
  }

  @override
  Future<Json> opsRunEval3000({
    bool run = true,
    int offset = 0,
    int limit = 50,
    String query = '',
    String category = '',
    String provider = '',
  }) async {
    final startId = offset + 1;
    final rows = query == '올영'
        ? [
            {
              'id': 'SC-0841',
              'category': 'Cat2_생활쇼핑x5모델',
              'provider': 'gemini',
              'prompt': '올영에서 수분 선크림 1+1 자리·가격 좀 봐줘',
              'variant': '올영→oliveyoung',
              'expected': 'oliveyoung',
              'actual': 'oliveyoung',
              'passed': true,
              'latency_ms': 1.2,
            },
          ]
        : [
            {
              'id': 'SC-${startId.toString().padLeft(4, '0')}',
              'category': 'Cat1_교통단어x5모델',
              'provider': 'gemini',
              'prompt': '내일 아침 강릉→서울 KTX 빈자리 먼저 봐줘',
              'variant': 'KTX→korail',
              'expected': 'korail',
              'actual': 'korail',
              'passed': true,
              'latency_ms': 1.1,
            },
            {
              'id': 'SC-${(offset + 20 >= 3000 ? 3000 : offset + 2).toString().padLeft(4, '0')}',
              'category': 'Cat7_영수증캘린더웹드리프트',
              'provider': 'local_rule',
              'prompt': '웹 에이전트 결제 버튼 직접 클릭 403 차단: KTX-149 (속초→서울 09:15)',
              'variant': 'pay_gate_403',
              'expected': '403',
              'actual': '403',
              'passed': true,
              'latency_ms': 0.7,
            },
          ];
    return <String, dynamic>{
      'total': 3000,
      'passed_count': 3000,
      'failed_count': 0,
      'unique_prompts': 3000,
      'elapsed_sec': 4.75,
      'offset': offset,
      'limit': limit,
      'filtered_total': query == '올영' ? 30 : 3000,
      'categories': <Json>[
        <String, dynamic>{'id': 'Cat1_교통단어x5모델', 'total': 600, 'passed': 600, 'failed': 0},
        <String, dynamic>{'id': 'Cat2_생활쇼핑x5모델', 'total': 600, 'passed': 600, 'failed': 0},
      ],
      'providers': <Json>[
        <String, dynamic>{'id': 'gemini', 'total': 240, 'passed': 240, 'failed': 0},
        <String, dynamic>{'id': 'ollama_gemma_e4b', 'total': 240, 'passed': 240, 'failed': 0},
      ],
      'scenarios': rows.map((e) => Map<String, dynamic>.from(e)).toList(),
    };
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  testWidgets('AiMcpHubPage renders all 4 tabs cleanly at 800x600 and supports AI MCP setup & specs', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(800, 600);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);

    const chan = MethodChannel('pobi/private');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      chan,
      (call) async {
        if (call.method == 'pickReceiptDocument') {
          return {
            'kind': call.arguments is Map ? (call.arguments as Map)['kind'] : 'pdf',
            'name': 'receipt.pdf',
            'b64': base64Encode([37, 80, 68, 70]),
          };
        }
        return null;
      },
    );
    addTearDown(
      () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(chan, null),
    );

    final desk = _HubDesk();
    await t.pumpWidget(MaterialApp(home: AiMcpHubPage(desk: desk)));
    await t.pumpAndSettle();

    // Tab 0: zero_cost_lock toggle & Gemma 4 E4B card visible
    expect(find.textContaining('젬마 이포비'), findsWidgets);
    await t.tap(find.byKey(const ValueKey('zero-cost-lock-switch')));
    await t.pumpAndSettle();
    expect(desk.zeroCostLock, isTrue);

    // Tab 1: AI-guided MCP setup ("노션 연결해줘") + allow_lan switch
    await t.tap(find.text('AI로 MCP 연결'));
    await t.pumpAndSettle();
    await t.enterText(find.byKey(const ValueKey('mcp-ai-prompt-field')), '노션 연결해줘');
    final allowLanSwitch = find.byKey(const ValueKey('mcp-allow-lan-switch'));
    await t.ensureVisible(allowLanSwitch);
    await t.tap(allowLanSwitch);
    await t.pumpAndSettle();
    await t.tap(find.byKey(const ValueKey('mcp-ai-prepare-btn')));
    await t.pumpAndSettle();
    expect(find.byKey(const ValueKey('mcp-ai-quick-save-btn')), findsOneWidget);
    await t.ensureVisible(find.byKey(const ValueKey('mcp-ai-quick-save-btn')));
    await t.tap(find.byKey(const ValueKey('mcp-ai-quick-save-btn')));
    await t.pumpAndSettle();
    expect(desk.registeredMcps, hasLength(1));
    expect(desk.lastMcpRegister?['allow_lan'], isTrue);

    // Tab 2: Google OAuth & Event creation + Receipt PDF picker -> N빵 Mini-App
    await t.tap(find.text('캘린더·봇·영수증'));
    await t.pumpAndSettle();
    final tab2List = find.descendant(
      of: find.byKey(const ValueKey('hub-tab2-list')),
      matching: find.byType(Scrollable),
    ).first;
    final gcalClientField = find.byKey(const ValueKey('gcal-client-id-field'));
    await t.scrollUntilVisible(gcalClientField, 150, scrollable: tab2List);
    await t.enterText(gcalClientField, 'cid-widget-test');
    final gcalOAuthBtn = find.byKey(const ValueKey('gcal-oauth-start-btn'));
    await t.scrollUntilVisible(gcalOAuthBtn, 150, scrollable: tab2List);
    await t.tap(gcalOAuthBtn);
    await t.pumpAndSettle();
    expect(find.textContaining('accounts.google.com'), findsOneWidget);

    final gcalTitleField = find.byKey(const ValueKey('gcal-event-title-field'));
    await t.scrollUntilVisible(gcalTitleField, 150, scrollable: tab2List);
    await t.enterText(gcalTitleField, '부산 출장 미팅');
    final gcalCreateBtn = find.byKey(const ValueKey('gcal-create-event-btn'));
    await t.scrollUntilVisible(gcalCreateBtn, 150, scrollable: tab2List);
    await t.tap(gcalCreateBtn);
    await t.pumpAndSettle();
    expect(desk.createdEvents, hasLength(1));
    expect(desk.createdEvents.single['approved'], isTrue);

    final pickPdfBtn = find.byKey(const ValueKey('receipt-pick-pdf-btn'));
    await t.scrollUntilVisible(pickPdfBtn, 200, scrollable: tab2List);
    await t.ensureVisible(pickPdfBtn);
    await t.pumpAndSettle();
    await t.tap(pickPdfBtn);
    await t.pumpAndSettle();
    expect(desk.lastParsedReceipt?['pdf_b64'], isNotNull);

    final applyBtn = find.byKey(const ValueKey('receipt-apply-miniapp-btn'));
    await t.scrollUntilVisible(applyBtn, 150, scrollable: tab2List);
    await t.ensureVisible(applyBtn);
    await t.pumpAndSettle();
    await t.tap(applyBtn);
    await t.pumpAndSettle();
    expect(desk.appliedReceipts, hasLength(1));

    // Tab 3: Idle Chrome timeout, SQLite FTS5 memory search/dream, and 5W1H specs guides
    await t.tap(find.text('사양·8GB 가이드'));
    await t.pumpAndSettle();
    final tab3List = find.descendant(
      of: find.byKey(const ValueKey('hub-tab3-list')),
      matching: find.byType(Scrollable),
    ).first;
    final run3kBtn = find.byKey(const ValueKey('run-eval-3000-btn'));
    await t.ensureVisible(run3kBtn);
    await t.tap(run3kBtn);
    await t.pumpAndSettle();
    expect(find.textContaining('3,000 / 3,000 통과 (100%)'), findsOneWidget);
    expect(find.textContaining('SC-0001'), findsOneWidget);

    final tailscaleCard = find.byKey(const ValueKey('ops-tailscale-card'));
    await t.scrollUntilVisible(tailscaleCard, 150, scrollable: tab3List);
    expect(tailscaleCard, findsOneWidget);
    expect(find.textContaining('유효 · 80일 남음'), findsOneWidget);

    final last3kBtn = find.byKey(const ValueKey('eval-3000-last-btn'));
    await t.scrollUntilVisible(last3kBtn, 150, scrollable: tab3List);
    await t.ensureVisible(last3kBtn);
    await t.tap(last3kBtn);
    await t.pumpAndSettle();
    expect(find.textContaining('✅ SC-3000'), findsOneWidget);

    final idleDropdown = find.byKey(const ValueKey('chrome-idle-timeout-dropdown'));
    await t.scrollUntilVisible(idleDropdown, 150, scrollable: tab3List);
    await t.ensureVisible(idleDropdown);
    await t.pumpAndSettle();
    await t.tap(idleDropdown);
    await t.pumpAndSettle();
    await t.tap(find.text('15분 (900초)').last);
    await t.pumpAndSettle();
    expect(desk.browserIdleTimeoutSec, 900);

    final memField = find.byKey(const ValueKey('memory-search-field'));
    await t.scrollUntilVisible(memField, 150, scrollable: tab3List);
    await t.enterText(memField, '부산');
    final memSearchBtn = find.byKey(const ValueKey('memory-search-btn'));
    await t.scrollUntilVisible(memSearchBtn, 150, scrollable: tab3List);
    await t.tap(memSearchBtn);
    await t.pumpAndSettle();
    expect(find.textContaining('부산 KTX 좌석 선호'), findsOneWidget);

    final memDreamBtn = find.byKey(const ValueKey('memory-dream-btn'));
    await t.scrollUntilVisible(memDreamBtn, 150, scrollable: tab3List);
    await t.tap(memDreamBtn);
    await t.pumpAndSettle();
    expect(desk.dreamRuns, 1);

    await t.scrollUntilVisible(find.text('윈도우 PC 사양별 AI · 서버 추천'), 200, scrollable: tab3List);
    expect(find.text('윈도우 PC 사양별 AI · 서버 추천'), findsOneWidget);
    await t.scrollUntilVisible(find.text('아이폰 · 리모컨 역할 기준'), 250, scrollable: tab3List);
    expect(find.text('아이폰 · 리모컨 역할 기준'), findsOneWidget);
    expect(find.textContaining('온디바이스 Gemma'), findsNothing);
    await t.scrollUntilVisible(find.text('안드로이드 폰 · 남는 공기계 24시간 서버 기준'), 250, scrollable: tab3List);
    expect(find.text('안드로이드 폰 · 남는 공기계 24시간 서버 기준'), findsOneWidget);

    // Tab 4: CEO parallel delegation, overnight scheduling, and work_style onboarding
    await t.tap(find.text('CEO 위임·야간'));
    await t.pumpAndSettle();
    final tab4List = find.descendant(
      of: find.byKey(const ValueKey('hub-tab4-list')),
      matching: find.byType(Scrollable),
    ).first;
    final warmChip = find.byKey(const ValueKey('work-style-warm_partner'));
    await t.scrollUntilVisible(warmChip, 150, scrollable: tab4List);
    await t.tap(warmChip);
    await t.pumpAndSettle();
    expect(desk.workStyle, 'warm_partner');

    final delField = find.byKey(const ValueKey('delegation-prompt-field'));
    await t.scrollUntilVisible(delField, 150, scrollable: tab4List);
    await t.enterText(delField, '오늘 일정 브리핑\n부산 KTX 예매 준비');
    final runNowBtn = find.byKey(const ValueKey('delegation-run-now-btn'));
    await t.scrollUntilVisible(runNowBtn, 150, scrollable: tab4List);
    await t.ensureVisible(runNowBtn);
    await t.tap(runNowBtn);
    await t.pumpAndSettle();
    expect(desk.delegationBatches, hasLength(1));
    expect(find.text('4.0x'), findsOneWidget);

    final approveTaskBtn = find.byKey(const ValueKey('delegation-approve-t2'));
    await t.scrollUntilVisible(approveTaskBtn, 200, scrollable: tab4List);
    await t.ensureVisible(approveTaskBtn);
    await t.pumpAndSettle();
    await t.tap(approveTaskBtn);
    await t.pumpAndSettle();
    expect(desk.approvedTask, isTrue);
  });

  testWidgets('MCP 승인 대기 카드에서 범위를 골라 승인하고, 허용 규칙을 취소하고, 지난 결정을 본다', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(800, 2400);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);

    final desk = _HubDesk()
      ..pendingCalls = [
        {
          'id': 'mcpcall_1',
          'summary': 'Notion · append_block 쓰기 작업 실행 승인 필요',
          'args_preview': '{"text": "추가"}',
          'scope_options': ['once', 'hour', 'always'],
        },
        {
          'id': 'mcpcall_2',
          'summary': 'Notion · send_message 쓰기 작업 실행 승인 필요',
          'args_preview': '{"text": "안녕"}',
          'scope_options': ['once'],
        },
      ]
      ..allowRules = [
        {'id': 'mcprule_1', 'server_name': 'Notion', 'tool': 'update_title', 'scope': 'always', 'expires_at': null},
      ]
      ..recentDecisions = [
        {
          'id': 'mcpdec_1',
          'at': '2026-12-08T09:00:00+09:00',
          'decision': 'expired',
          'server_name': 'Notion',
          'tool': 'append_block',
          'args_preview': '{"text": "어제"}',
        },
        {
          'id': 'mcpdec_2',
          'at': '2026-12-08T08:00:00+09:00',
          'decision': 'approved',
          'scope': 'once',
          'outcome': 'tool_error',
          'server_name': 'Kakao',
          'tool': 'find_bus_terminal',
          'args_preview': '{"place": "서울"}',
        },
      ];
    await t.pumpWidget(MaterialApp(home: AiMcpHubPage(desk: desk)));
    await t.pumpAndSettle();
    await t.tap(find.text('AI로 MCP 연결'));
    await t.pumpAndSettle();

    // 보내기 · 지우기 꼴 도구는 '이번만'뿐이라 범위 고르기가 없다
    expect(find.byKey(const ValueKey('mcp-scope-mcpcall_2-always')), findsNothing);
    expect(find.text('매번 승인이 필요한 도구예요.'), findsOneWidget);

    await t.tap(find.byKey(const ValueKey('mcp-scope-mcpcall_1-always')));
    await t.pumpAndSettle();
    await t.tap(find.byKey(const ValueKey('mcp-approve-mcpcall_1')));
    await t.pumpAndSettle();
    expect(desk.approveCalls, [('mcpcall_1', true, 'always')]);

    await t.tap(find.byKey(const ValueKey('mcp-approve-mcpcall_2')));
    await t.pumpAndSettle();
    expect(desk.approveCalls.last, ('mcpcall_2', true, 'once'));

    expect(find.textContaining('응답 없이 만료'), findsOneWidget);
    expect(find.textContaining('도구가 오류로 답함'), findsOneWidget);
    expect(find.textContaining('update_title'), findsOneWidget);
    await t.tap(find.byKey(const ValueKey('mcp-rule-revoke-mcprule_1')));
    await t.pumpAndSettle();
    expect(desk.revokedRules, ['mcprule_1']);
    expect(find.byKey(const ValueKey('mcp-rule-revoke-mcprule_1')), findsNothing);
  });
}
