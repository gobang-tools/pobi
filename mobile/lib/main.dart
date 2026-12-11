import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';

import 'creator_connection.dart';
import 'desk.dart';
import 'design.dart';
import 'pobi_chat.dart';
import 'task_views.dart';
import 'web_session_page.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(PobiApp(desk: Desk(PobiApi(), NativeStore())));
}

class PobiApp extends StatefulWidget {
  const PobiApp({
    super.key,
    required this.desk,
    this.font,
    this.creatorAccountBuilder,
  });
  final Desk desk;
  final String? font;
  final WidgetBuilder? creatorAccountBuilder;
  @override
  State<PobiApp> createState() => _PobiAppState();
}

class _ToolRoutes extends NavigatorObserver {
  final current = ValueNotifier<Route<dynamic>?>(null);
  Route<dynamic>? top;

  @override
  void didChangeTop(Route<dynamic> topRoute, Route<dynamic>? previousTopRoute) {
    top = topRoute;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (top == topRoute) current.value = topRoute;
    });
  }
}

class _PobiAppState extends State<PobiApp> {
  final workspace = GlobalKey<_WorkspaceState>();
  final tools = _ToolRoutes();

  @override
  void dispose() {
    tools.current.dispose();
    super.dispose();
  }

  void _resumeConversation() {
    final navigator = tools.navigator;
    if (navigator == null || tools.top is! PageRoute) return;
    // This explicit destination exits the tool. The system back button still
    // traverses the tool's own detail and edit steps.
    navigator.popUntil((route) => route.isFirst);
    workspace.currentState?._resumeWriting();
  }

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: '포비',
    debugShowCheckedModeBanner: false,
    theme: pobiTheme(font: widget.font),
    locale: const Locale('ko'),
    supportedLocales: const [Locale('ko')],
    localizationsDelegates: GlobalMaterialLocalizations.delegates,
    routes: {
      CreatorConnectionPage.routeName:
          widget.creatorAccountBuilder ??
          (_) => CreatorConnectionPage(desk: widget.desk),
    },
    navigatorObservers: [tools],
    builder: (context, navigator) => ValueListenableBuilder<Route<dynamic>?>(
      valueListenable: tools.current,
      builder: (context, route, _) => Column(
        children: [
          Expanded(child: navigator!),
          if (route is PageRoute &&
              !route.isFirst &&
              MediaQuery.viewInsetsOf(context).bottom == 0)
            Material(
              color: Colors.white,
              child: SafeArea(
                top: false,
                child: Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 660),
                    child: ListTile(
                      leading: const Mark(size: 28),
                      title: const Text('대화로 돌아가기'),
                      trailing: const Icon(
                        Icons.chat_bubble_outline_rounded,
                        color: brandBlue,
                      ),
                      onTap: _resumeConversation,
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    ),
    home: Workspace(key: workspace, desk: widget.desk),
  );
}

class Workspace extends StatefulWidget {
  const Workspace({super.key, required this.desk});
  final Desk desk;
  @override
  State<Workspace> createState() => _WorkspaceState();
}

class _WorkspaceState extends State<Workspace> with WidgetsBindingObserver {
  final composerFocus = FocusNode();
  bool viewingDesk = false;

  void _resumeWriting() {
    _openChat();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) composerFocus.requestFocus();
    });
  }

  late bool wasPaired;
  int tab = 0;
  int repurchaseRevision = 0;
  String? focus;
  Desk get desk => widget.desk;
  bool _simSceneLaunched = false;

  @override
  void initState() {
    super.initState();
    wasPaired = desk.paired;
    WidgetsBinding.instance.addObserver(this);
    desk.addListener(_changed);
    _bootWorkspace();
  }

  Future<void> _tryAutoPairBundle(String raw, {bool clearUsbOnSuccess = false}) async {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return;
    final parts = trimmed.split('|');
    if (parts.length != 3) return;
    final origin = parts[0].trim();
    final pairCode = parts[1].trim();
    final pairLabel = parts[2].trim();
    final targetAuth = Uri.tryParse(origin)?.authority;
    if (!desk.paired || (targetAuth != null && desk.serverHost != targetAuth)) {
      final ok = await desk.pair(origin, pairCode, pairLabel);
      debugPrint('POBI_AUTO_PAIR ok=$ok error=${desk.error} storageBlocked=${desk.storageBlocked}');
      if (ok && clearUsbOnSuccess) {
        await Desk.clearUsbBootstrap();
      }
    }
  }

  Future<void> _bootWorkspace() async {
    await desk.start();
    if (Platform.environment.containsKey('FLUTTER_TEST') || !mounted) {
      return;
    }
    final usbPair = await Desk.loadUsbBootstrap();
    if (!mounted) return;
    if (usbPair.isNotEmpty) {
      await _tryAutoPairBundle(usbPair, clearUsbOnSuccess: true);
      if (!mounted) return;
    }
    if (!kDebugMode) {
      return;
    }
    final sim = await Desk.loadSimConfig();
    if (!mounted) return;
    final simPair = (sim['pair'] ?? '').isNotEmpty
        ? sim['pair']!
        : (Platform.environment['POBI_SIM_PAIR']?.trim() ?? '');
    if (simPair.isNotEmpty) {
      await _tryAutoPairBundle(simPair);
      if (!mounted) return;
    }
    if (!mounted || _simSceneLaunched || !desk.paired) {
      debugPrint('POBI_SIM_BOOT paired=${desk.paired} storageBlocked=${desk.storageBlocked} err=${desk.error}');
      return;
    }
    final scene = (sim['scene'] ?? '').isNotEmpty
        ? sim['scene']!
        : (Platform.environment['POBI_SIM_SCENE']?.trim() ?? '');
    if (scene == 'web_sites' || scene == 'web_gate') {
      _simSceneLaunched = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => WebSessionPage(
              desk: desk,
              initialSite: 'catchtable',
              initialQuery: scene == 'web_gate' ? '성수동 파스타' : '',
            ),
          ),
        );
      });
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    desk.removeListener(_changed);
    composerFocus.dispose();
    super.dispose();
  }

  void _changed() {
    if (!mounted) return;
    setState(() {
      if (wasPaired != desk.paired) {
        wasPaired = desk.paired;
        viewingDesk = false;
        tab = 0;
        focus = null;
      }
      if (focus != null && desk.byId(focus!) == null) focus = null;
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && desk.paired && !desk.busy) {
      _reload();
    }
  }

  Future<void> _reload() async {
    if (focus != null) {
      await desk.loadTask(focus!);
    } else if (tab == 1) {
      await desk.loadDevices();
    } else {
      await desk.refresh();
      if (mounted) setState(() => repurchaseRevision++);
    }
  }

  void _show(Task task) {
    setState(() {
      viewingDesk = true;
      tab = 0;
      focus = task.id;
    });
    desk.loadTask(task.id);
  }

  Future<void> _openFinancePortfolio() async {
    try {
      await const MethodChannel(
        'pobi/private',
      ).invokeMethod<void>('openFinancePortfolio');
      if (mounted && viewingDesk) _openChat();
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('카드·보험 조회를 열 수 없어요. 다시 시도해 주세요.')),
        );
      }
    }
  }

  void _openChat() => setState(() {
    viewingDesk = false;
    focus = null;
    tab = 0;
    repurchaseRevision++;
  });

  Future<void> _openDesk({bool devices = false}) async {
    setState(() {
      viewingDesk = true;
      focus = null;
      tab = devices ? 1 : 0;
    });
    if (desk.paired && !desk.busy) await _reload();
  }

  Future<void> _review(String kind, String place) async {
    if (!desk.paired) return _openDesk(devices: true);
    final valid = isShopTask(kind)
        ? shops.containsKey(place)
        : {'ios_place', 'android_place', 'web_place'}.contains(kind) &&
              places.contains(place);
    if (valid) await _compose(initial: (kind, place));
  }

  Future<void> _compose({(String, String)? initial}) async {
    final selection = await showModalBottomSheet<(String, String)>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => Compose(initial: initial),
    );
    if (selection == null || !mounted || !desk.paired) return;
    final (kind, place) = selection;
    if (kind == 'finance_portfolio') {
      await _openFinancePortfolio();
      return;
    }
    final synced = await desk.refresh();
    if (!mounted || !desk.paired) return;
    final previous = desk.recentMatch(kind, place);
    if (previous != null || !synced) {
      final choice = await showDialog<String>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(previous == null ? '기존 작업을 확인할 수 없어요' : '같은 부탁이 있어요'),
          content: Text(
            previous == null
                ? '맥에 다시 연결해 확인하거나 새 작업으로 접수를 요청할 수 있어요.'
                : '${previous.summary}\n${previous.target} · ${previous.label}\n${moment(previous.updated)}',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('돌아가기'),
            ),
            if (previous != null)
              FilledButton(
                onPressed: () => Navigator.pop(ctx, 'existing'),
                child: const Text('기존 작업 보기'),
              ),
            TextButton(
              onPressed: () => Navigator.pop(ctx, 'new'),
              child: const Text('새 작업으로 접수'),
            ),
          ],
        ),
      );
      if (!mounted || !desk.paired || choice == null) return;
      if (choice == 'existing' && previous != null) {
        _show(previous);
        return;
      }
      if (choice != 'new') return;
    }
    final received = await desk.createTask(kind, place);
    if (!mounted || viewingDesk) return;
    if (received != null) {
      _show(received);
    } else if (desk.error != null) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(desk.error!)));
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!desk.ready) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    return PopScope(
      canPop: !viewingDesk,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) return;
        if (focus != null) {
          setState(() => focus = null);
        } else {
          _openChat();
        }
      },
      child: IndexedStack(
        index: viewingDesk ? 1 : 0,
        children: [
          PobiChatPage(
            desk: desk,
            composerFocus: composerFocus,
            onPortfolio: _openFinancePortfolio,
            onReview: _review,
            onTasks: _openDesk,
            onDevices: () => _openDesk(devices: true),
            onCompose: () =>
                desk.paired ? _compose() : _openDesk(devices: true),
          ),
          if (viewingDesk)
            desk.paired
                ? _workspacePanel()
                : PairPage(desk: desk, chat: _openChat),
        ],
      ),
    );
  }

  Widget _workspacePanel() {
    final task = focus == null ? null : desk.byId(focus!);
    final gutter = ((MediaQuery.sizeOf(context).width - 600) / 2)
        .clamp(20.0, double.infinity)
        .toDouble();
    return Scaffold(
      appBar: AppBar(
        toolbarHeight: 64,
        backgroundColor: paper,
        surfaceTintColor: Colors.transparent,
        leading: task == null
            ? IconButton(
                tooltip: '대화로 돌아가기',
                icon: const Icon(Icons.arrow_back_rounded),
                onPressed: _openChat,
              )
            : IconButton(
                tooltip: '작업함으로',
                icon: const Icon(Icons.arrow_back_rounded),
                onPressed: () => setState(() => focus = null),
              ),
        titleSpacing: task == null ? 10 : 0,
        title: Text(
          task == null ? '포비' : '작업 상세',
          style: const TextStyle(
            fontSize: 20,
            fontWeight: FontWeight.w700,
            letterSpacing: -.8,
          ),
        ),
        actions: [
          if (task != null)
            IconButton(
              tooltip: '대화로 돌아가기',
              onPressed: _resumeWriting,
              icon: const Icon(Icons.chat_bubble_outline),
            ),
          if (task == null)
            Padding(
              padding: const EdgeInsets.only(right: 4),
              child: Row(
                children: [
                  Icon(
                    Icons.circle,
                    size: 7,
                    color: desk.online ? brandBlue : const Color(0xff9c742d),
                  ),
                  const SizedBox(width: 5),
                  Text(
                    desk.online ? '맥 연결됨' : '연결 확인 필요',
                    style: const TextStyle(fontSize: 12, color: dim),
                  ),
                ],
              ),
            ),
          IconButton(
            tooltip: '새로고침',
            onPressed: desk.busy ? null : _reload,
            icon: const Icon(Icons.refresh_rounded),
          ),
          const SizedBox(width: 7),
        ],
      ),
      body: SafeArea(
        top: false,
        child: Column(
          children: [
            SizedBox(
              height: 2,
              child: desk.busy
                  ? const LinearProgressIndicator(minHeight: 2)
                  : null,
            ),
            Expanded(
              child: RefreshIndicator(
                onRefresh: _reload,
                child: ListView(
                  padding: EdgeInsets.fromLTRB(gutter, 12, gutter, 28),
                  physics: const AlwaysScrollableScrollPhysics(),
                  children: [
                    if (desk.error != null) Note(desk.error!, attention: true),
                    if (task != null)
                      TaskDetail(desk: desk, task: task)
                    else if (tab == 1)
                      DevicesPage(desk: desk)
                    else ...[
                      Home(
                        desk: desk,
                        repurchaseRevision: repurchaseRevision,
                        open: _show,
                        compose: _compose,
                        chat: _openChat,
                      ),
                      ListTile(
                        leading: const Icon(
                          Icons.account_balance_wallet_outlined,
                        ),
                        title: const Text('토스에서 카드·보험 찾기'),
                        subtitle: const Text('부족한 항목을 보완해 한 번에 비교'),
                        onTap: _openFinancePortfolio,
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
      bottomNavigationBar: task == null
          ? NavigationBar(
              selectedIndex: tab,
              onDestinationSelected: desk.busy
                  ? null
                  : (v) {
                      setState(() => tab = v);
                      _reload();
                    },
              destinations: const [
                NavigationDestination(
                  icon: Icon(Icons.inbox_outlined),
                  selectedIcon: Icon(Icons.inbox_rounded),
                  label: '작업함',
                ),
                NavigationDestination(
                  icon: Icon(Icons.devices_outlined),
                  selectedIcon: Icon(Icons.devices_rounded),
                  label: '내 기기',
                ),
              ],
            )
          : null,
    );
  }
}

class PairPage extends StatefulWidget {
  const PairPage({super.key, required this.desk, required this.chat});
  final Desk desk;
  final VoidCallback chat;
  @override
  State<PairPage> createState() => _PairPageState();
}

class _PairPageState extends State<PairPage> {
  final server = TextEditingController(),
      code = TextEditingController(),
      label = TextEditingController(text: Platform.isIOS ? '내 아이폰' : '내 안드로이드');
  bool _showCode = false;

  Future<void> _pastePairBundle() async {
    final clip = await Clipboard.getData('text/plain');
    final raw = (clip?.text ?? '').trim();
    if (!mounted || raw.isEmpty) return;
    final parts = raw.split('|');
    if (parts.length == 3) {
      server.text = parts[0].trim();
      code.text = parts[1].trim();
      final lbl = parts[2].trim();
      if (lbl.isNotEmpty) label.text = lbl;
    } else if (raw.startsWith('https://')) {
      server.text = raw;
    } else {
      code.text = raw;
    }
  }

  @override
  void dispose() {
    server.dispose();
    code.dispose();
    label.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final desk = widget.desk;
    return ListenableBuilder(
      listenable: desk,
      builder: (context, _) => Scaffold(
        appBar: AppBar(
          leading: IconButton(
            tooltip: '대화로 돌아가기',
            onPressed: widget.chat,
            icon: const Icon(Icons.arrow_back_rounded),
          ),
          title: const Text('기기 연결'),
        ),
        body: SafeArea(
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 550),
              child: ListView(
                padding: const EdgeInsets.fromLTRB(24, 36, 24, 32),
                children: [
                  const Text(
                    '내 맥에 연결하기',
                    style: TextStyle(
                      fontSize: 30,
                      height: 1.2,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -1.4,
                    ),
                  ),
                  const SizedBox(height: 9),
                  const AssistantPrompt(
                    '맥에서 받은 주소와 일회용 코드를 알려 주세요. 연결하면 이 휴대폰에서 작업을 부탁하고 결과를 볼 수 있어요.',
                  ),
                  const SizedBox(height: 24),
                  if (desk.error != null) Note(desk.error!, attention: true),
                  if (desk.storageBlocked)
                    FilledButton(
                      onPressed: desk.busy ? null : desk.start,
                      child: const Text('보안 저장소 다시 열기'),
                    )
                  else ...[
                    Align(
                      alignment: Alignment.centerLeft,
                      child: OutlinedButton.icon(
                        key: const ValueKey('pair-paste-bundle-btn'),
                        onPressed: desk.busy ? null : _pastePairBundle,
                        icon: const Icon(Icons.content_paste_go_rounded, size: 18),
                        label: const Text('클립보드에서 연결 정보 채우기'),
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: server,
                      keyboardType: TextInputType.url,
                      autocorrect: false,
                      enableSuggestions: false,
                      textInputAction: TextInputAction.next,
                      decoration: const InputDecoration(
                        labelText: '맥의 HTTPS 주소',
                        hintText: 'https://내맥.tail00000.ts.net:18875',
                        helperText: 'IP 숫자(100.x.x.x) 대신 Tailscale 도메인(ts.net)을 입력하세요.',
                        helperMaxLines: 2,
                      ),
                    ),
                    const SizedBox(height: 14),
                    TextField(
                      controller: code,
                      obscureText: !_showCode,
                      autocorrect: false,
                      enableSuggestions: false,
                      textInputAction: TextInputAction.next,
                      decoration: InputDecoration(
                        labelText: '일회용 등록 코드',
                        suffixIcon: IconButton(
                          tooltip: _showCode ? '코드 가리기' : '코드 보기',
                          onPressed: () => setState(() => _showCode = !_showCode),
                          icon: Icon(_showCode ? Icons.visibility_off : Icons.visibility),
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    TextField(
                      controller: label,
                      maxLength: 48,
                      decoration: const InputDecoration(
                        labelText: '이 기기 이름',
                        counterText: '',
                      ),
                    ),
                    const SizedBox(height: 24),
                    FilledButton.icon(
                      onPressed: desk.busy
                          ? null
                          : () {
                              FocusScope.of(context).unfocus();
                              desk.pair(server.text, code.text, label.text);
                            },
                      icon: const Icon(Icons.link),
                      label: Text(desk.busy ? '연결하는 중…' : '기기 연결'),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class DevicesPage extends StatelessWidget {
  const DevicesPage({super.key, required this.desk});
  final Desk desk;
  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      const Text(
        '내 기기',
        style: TextStyle(
          fontSize: 30,
          fontWeight: FontWeight.w700,
          letterSpacing: -1.4,
        ),
      ),
      ListTile(
        leading: const Icon(Icons.link),
        title: const Text('콘텐츠 보관함'),
        onTap: () => CreatorConnectionPage.open(context),
      ),
      const AssistantPrompt('어느 기기에서 부탁을 처리할까요? 등록한 기기와 마지막 연결 시간을 살펴보세요.'),
      const Heading('부탁을 보내는 기기'),
      if (desk.devices.isEmpty)
        SheetBox(
          child: Text(
            desk.busy ? '기기 목록을 불러오는 중이에요.' : '새로고침해서 등록 기기를 확인해 주세요.',
          ),
        )
      else
        SheetBox(
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              for (final device in desk.devices)
                ListTile(
                  title: Text('${device['label'] ?? '등록 기기'}'),
                  subtitle: Text(
                    "${device['revoked'] == true
                        ? '등록 해제됨'
                        : device['id'] == desk.deviceId
                        ? '현재 기기 · 등록됨'
                        : '등록됨'}\n마지막 연결  ${moment(device['last_seen_at'] is String ? device['last_seen_at'] as String : null)}",
                  ),
                  leading: const Icon(Icons.smartphone),
                  trailing: device['revoked'] == true || device['id'] is! String
                      ? null
                      : IconButton(
                          tooltip: '이 기기 등록 해제',
                          icon: const Icon(Icons.link_off),
                          onPressed: desk.busy
                              ? null
                              : () async {
                                  if (await confirm(
                                    context,
                                    '기기 등록을 해제할까요?',
                                    '이 기기에서 작업을 보거나 승인하려면 맥이 발급한 새 코드가 필요해요.',
                                    '등록 해제',
                                  )) {
                                    await desk.revoke(device['id'] as String);
                                  }
                                },
                        ),
                ),
            ],
          ),
        ),
      // A Mac that no longer answers cannot revoke this phone, and the pairing
      // page stays hidden while a session exists. Offer a local-only reset.
      if (desk.paired && !desk.online && !desk.busy)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: TextButton.icon(
            icon: const Icon(Icons.phonelink_erase),
            label: const Text('이 휴대폰 연결 정보 지우기'),
            onPressed: () async {
              if (await confirm(
                context,
                '이 휴대폰의 연결 정보를 지울까요?',
                '맥에 연결되지 않을 때만 쓰세요. 맥에 남은 등록은 그대로라, 맥이 다시 켜지면 맥에서 이 기기를 해제해 주세요. 다시 쓰려면 맥에서 새 등록 코드를 받아야 해요.',
                '연결 정보 지우기',
              )) {
                await desk.forgetThisPhone();
              }
            },
          ),
        ),
      if (desk.readiness.isNotEmpty) ...[
        const Heading('맥 서비스 준비 상태'),
        SheetBox(
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              for (final item in desk.readiness)
                ListTile(
                  leading: Icon(
                    item['ready'] == true
                        ? Icons.check_circle_outline
                        : Icons.info_outline,
                    color: item['ready'] == true
                        ? brandBlue
                        : const Color(0xff9c742d),
                  ),
                  title: Text(item['label'] as String? ?? ''),
                  subtitle: Text(item['note'] as String? ?? ''),
                ),
            ],
          ),
        ),
      ],
      const Heading('실행 위치'),
      const SheetBox(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('맥 웹', style: TextStyle(fontWeight: FontWeight.bold)),
            Text('공개 장소 · 서울역 → 부산역 열차 조회', style: TextStyle(color: dim)),
            Divider(height: 24),
            Text(
              '집 안드로이드 · Google 지도',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            Text(
              'USB로 연결한 폰에서 서울역 상세 카드의 제목을 읽으면 완료돼요. 잠겨 있으면 작업이 기다려요.',
              style: TextStyle(color: dim, height: 1.5),
            ),
            Divider(height: 24),
            Text(
              '맥 근처 아이폰 · Apple 지도',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            Text(
              '아이폰에서 지도를 열어 직접 확인할 수 있어요. 자동 판독은 아직 지원하지 않아요.',
              style: TextStyle(color: dim, height: 1.5),
            ),
            Divider(height: 24),
            Text('쿠팡 · 토스쇼핑', style: TextStyle(fontWeight: FontWeight.bold)),
            Text(
              '집 안드로이드에서 오늘 상품의 이름과 표시 가격을 읽어요. 지정 아이폰에서는 직접 확인한 상품을 입력할 수 있어요.',
              style: TextStyle(color: dim, height: 1.5),
            ),
          ],
        ),
      ),
      const Heading('개인 비서'),
      SheetBox(
        padding: EdgeInsets.zero,
        child: ListTile(
          title: const Text('개인 비서 DM'),
          subtitle: const Text('Discord 개인 DM 열기'),
          leading: const Icon(Icons.chat_bubble_outline),
          trailing: const Icon(Icons.open_in_new, size: 18),
          onTap: desk.busy
              ? null
              : () => desk.openAdvisor(
                  (url) => const MethodChannel(
                    'pobi/private',
                  ).invokeMethod<void>('openAdvisor', url),
                ),
        ),
      ),
      const SizedBox(height: 20),
      Text(
        '연결 주소  ${desk.serverHost}',
        style: const TextStyle(color: dim, fontSize: 12),
      ),
    ],
  );
}
