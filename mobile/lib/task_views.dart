import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'desk.dart';
import 'design.dart';
import 'ai_contests.dart';
import 'popular_products.dart';
import 'rail_booking.dart';
import 'repurchase.dart';
import 'grocery_entry.dart';
import 'request_text.dart';

Future<bool> confirm(
  BuildContext context,
  String title,
  String message,
  String action,
) async =>
    (await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('돌아가기'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(action),
          ),
        ],
      ),
    )) ??
    false;

class ChatEntry extends StatelessWidget {
  const ChatEntry({super.key, required this.open});
  final VoidCallback open;

  @override
  Widget build(BuildContext context) => FilledButton.icon(
    onPressed: open,
    icon: const Icon(Icons.chat_bubble_outline_rounded),
    label: const Text('포비와 채팅'),
  );
}

class Home extends StatelessWidget {
  const Home({
    super.key,
    required this.desk,
    required this.open,
    required this.compose,
    required this.chat,
    this.repurchaseRevision = 0,
  });
  final Desk desk;
  final void Function(Task task) open;
  final int repurchaseRevision;
  final VoidCallback compose;
  final VoidCallback chat;
  @override
  Widget build(BuildContext context) {
    final attention = desk.tasks.where((t) => t.needsAttention).toList();
    final others = desk.tasks.where((t) => !t.needsAttention).toList();
    final pending = desk.pending;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            const Text(
              '내 작업함',
              style: TextStyle(
                fontSize: 38,
                height: 1.18,
                letterSpacing: -1.8,
                fontWeight: FontWeight.w800,
              ),
            ),
            GroceryEntry(desk: desk),
          ],
        ),
        const SizedBox(height: 8),
        AssistantPrompt(
          !desk.hasTaskSnapshot
              ? '맥에 연결하면 작업 목록을 볼 수 있어요.'
              : !desk.online
              ? '마지막으로 확인한 작업을 보고 있어요.'
              : attention.isNotEmpty
              ? '내 확인이 필요한 부탁이 ${attention.length}건 있어요.'
              : desk.tasks.any((t) => !t.closed)
              ? '진행 상황을 아래에서 확인하세요.'
              : desk.tasks.isEmpty
              ? '첫 부탁을 보내 보세요.'
              : '지금은 확인할 부탁이 없어요.',
        ),
        const SizedBox(height: 18),
        Row(
          children: [
            Expanded(flex: 3, child: ChatEntry(open: chat)),
            const SizedBox(width: 8),
            Expanded(
              flex: 2,
              child: FilledButton.tonalIcon(
                onPressed: desk.busy || pending != null ? null : compose,
                icon: const Icon(Icons.add_rounded),
                label: const Text('새 부탁'),
              ),
            ),
          ],
        ),
        if (pending != null) ...[
          const Heading('접수 확인 중'),
          SheetBox(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  pending['kind'] == 'mock_order'
                      ? '모의 주문 1건'
                      : pending['kind'] == 'web_rail'
                      ? '내일 오전 서울 → 부산 열차'
                      : isShopTask(pending['kind'])
                      ? '${shops[pending['place']] ?? '쇼핑'} 오늘 상품 · ${destinations[pending['kind']]}'
                      : '${pending['place']} · ${destinations[pending['kind']]}',
                  style: const TextStyle(
                    fontWeight: FontWeight.w700,
                    fontSize: 16,
                  ),
                ),
                const SizedBox(height: 6),
                const Text(
                  '맥의 접수 응답을 기다리고 있어요. 같은 부탁으로 다시 확인할 수 있어요.',
                  style: TextStyle(color: dim),
                ),
                TextButton.icon(
                  onPressed: desk.busy ? null : desk.retry,
                  icon: const Icon(Icons.sync_rounded),
                  label: const Text('접수 다시 확인'),
                ),
              ],
            ),
          ),
        ],
        if (attention.isNotEmpty) ...[
          Heading('내 확인이 필요한 일', trailing: _count(attention.length)),
          _group(attention),
        ],
        RepurchaseEntry(key: ValueKey(repurchaseRevision), desk: desk),
        const CreatorAccountEntry(),
        const PopularProductsEntry(),
        RailBookingEntry(desk: desk),
        AiContestsEntry(desk: desk),
        Heading(
          '작업 기록',
          trailing: desk.hasTaskSnapshot ? _count(others.length) : null,
        ),
        if (others.isEmpty && !desk.hasTaskSnapshot)
          const SheetBox(
            child: Row(
              children: [
                Mark.briefing(size: 40),
                SizedBox(width: 12),
                Expanded(
                  child: Text(
                    '맥에 연결하면 작업 기록을 확인할 수 있어요.',
                    style: TextStyle(color: dim),
                  ),
                ),
              ],
            ),
          )
        else if (others.isEmpty)
          const SheetBox(
            child: Padding(
              padding: EdgeInsets.symmetric(vertical: 6),
              child: Row(
                children: [
                  Mark.briefing(size: 40),
                  SizedBox(width: 12),
                  Expanded(
                    child: Text(
                      '새 부탁을 보내면 여기에서 진행 상황을 볼 수 있어요.',
                      style: TextStyle(color: dim, height: 1.5),
                    ),
                  ),
                ],
              ),
            ),
          )
        else
          _group(others),
        const SizedBox(height: 18),
        Text(
          '마지막 동기화  ${moment(desk.lastSync)}',
          style: const TextStyle(color: dim, fontSize: 12),
        ),
      ],
    );
  }

  Widget _count(int n) =>
      Text('$n건', style: const TextStyle(fontSize: 13, color: dim));
  Widget _group(List<Task> rows) => SheetBox(
    padding: EdgeInsets.zero,
    child: Column(
      children: [
        for (var i = 0; i < rows.length; i++) ...[
          if (i > 0) const Divider(indent: 15, endIndent: 15),
          Semantics(
            container: true,
            button: true,
            child: Material(
              type: MaterialType.transparency,
              child: InkWell(
                borderRadius: BorderRadius.circular(10),
                onTap: () => open(rows[i]),
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 13,
                    vertical: 15,
                  ),
                  child: Row(
                    children: [
                      Container(
                        width: 38,
                        height: 42,
                        decoration: BoxDecoration(
                          color: rows[i].needsAttention
                              ? const Color(0xfffff1db)
                              : blueTint,
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: Icon(
                          targetIcon(rows[i].kind),
                          color: rows[i].needsAttention
                              ? const Color(0xff885623)
                              : brandBlue,
                          size: 21,
                        ),
                      ),
                      const SizedBox(width: 11),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              rows[i].summary,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontWeight: FontWeight.w700,
                                fontSize: 15,
                              ),
                            ),
                            const SizedBox(height: 4),
                            Text(
                              '${rows[i].target} · ${rows[i].label}',
                              style: const TextStyle(color: dim, fontSize: 13),
                            ),
                          ],
                        ),
                      ),
                      const Icon(
                        Icons.chevron_right_rounded,
                        color: dim,
                        size: 19,
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ],
    ),
  );
}

class Compose extends StatefulWidget {
  const Compose({super.key, this.initial});
  final (String, String)? initial;
  @override
  State<Compose> createState() => _ComposeState();
}

class _ComposeState extends State<Compose> {
  final text = TextEditingController();
  String kind = 'web_place', place = places.first;
  bool unsupported = false;

  @override
  void initState() {
    super.initState();
    final initial = widget.initial;
    if (initial != null) {
      kind = initial.$1;
      place = initial.$2;
    }
  }

  void _parse(String value) {
    final parsed = readRequest(value);
    setState(() {
      unsupported = value.trim().isNotEmpty && parsed == null;
      if (parsed != null) {
        kind = parsed.$1;
        if (parsed.$2.isNotEmpty) place = parsed.$2;
      }
    });
  }

  void _choose({String? type, String? destination}) {
    FocusScope.of(context).unfocus();
    setState(() {
      text.clear();
      unsupported = false;
      if (type != null) kind = type;
      if (type != null && isShopTask(type) && !shops.containsKey(place)) {
        place = shops.keys.first;
      } else if (type != null && !isShopTask(type) && !places.contains(place)) {
        place = places.first;
      }
      if (destination != null) place = destination;
    });
  }

  @override
  void dispose() {
    text.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SingleChildScrollView(
    padding: EdgeInsets.fromLTRB(
      22,
      0,
      22,
      24 +
          MediaQuery.viewInsetsOf(context).bottom +
          MediaQuery.paddingOf(context).bottom,
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        const Text(
          '새 부탁',
          style: TextStyle(
            fontSize: 26,
            fontWeight: FontWeight.w700,
            letterSpacing: -1.2,
          ),
        ),
        const SizedBox(height: 16),
        TextField(
          controller: text,
          onChanged: _parse,
          maxLength: 120,
          maxLines: 1,
          enableIMEPersonalizedLearning: false,
          enableSuggestions: false,
          autocorrect: false,
          autofillHints: const [],
          textInputAction: TextInputAction.done,
          decoration: InputDecoration(
            labelText: '부탁을 한 문장으로',
            hintText: '예) 토스 앱에서 오늘 상품 봐줘',
            counterText: '',
            errorMaxLines: 2,
            errorText: unsupported
                ? '장소, 열차 시간표, 오늘 상품 조회 중 하나를 입력하거나 아래에서 골라 주세요.'
                : null,
          ),
        ),
        const Heading('무엇을 할까요?'),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            for (final group in [
              ('장소 찾기', const ['web_place', 'android_place', 'ios_place']),
              ('오늘 상품', const ['android_shop', 'ios_shop']),
              ('내 카드·보험', const ['finance_portfolio']),
              ('열차 시간표', const ['web_rail']),
              ('모의 주문', const ['mock_order']),
            ])
              ChoiceChip(
                label: Text(group.$1),
                selected: group.$2.contains(kind),
                onSelected: (_) {
                  _choose(
                    type: group.$2.contains(kind) ? kind : group.$2.first,
                  );
                },
              ),
          ],
        ),
        if (isShopTask(kind) || kind.endsWith('_place')) ...[
          const Heading('어디에서 실행할까요?'),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              for (final target
                  in isShopTask(kind)
                      ? const ['android_shop', 'ios_shop']
                      : const ['web_place', 'android_place', 'ios_place'])
                ChoiceChip(
                  label: Text(destinations[target]!),
                  selected: target == kind,
                  onSelected: (_) => _choose(type: target),
                ),
            ],
          ),
        ],
        if (kind == 'finance_portfolio') ...[
          const Note('토스 목록을 먼저 확인한 후 부족한 항목을 카드사나 공식 웹에서 보완해요.'),
        ] else if (kind == 'mock_order') ...[
          const Heading('모의 주문'),
          const Note('모의 서비스에서 1,000원 주문 한 건의 승인 절차를 시험해요.'),
        ] else if (kind == 'web_rail') ...[
          const Heading('조회 조건'),
          const Note('내일 오전 서울역에서 부산역으로 가는 열차 시간표를 맥에서 조회해요.'),
        ] else ...[
          Heading(isShopTask(kind) ? '쇼핑 앱' : '조회할 장소'),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final p in isShopTask(kind) ? shops.keys : places)
                ChoiceChip(
                  label: Text(shops[p] ?? p),
                  selected: place == p,
                  onSelected: (_) => _choose(destination: p),
                ),
            ],
          ),
          if (isShopTask(kind))
            Note(
              kind == 'ios_shop'
                  ? '맥 근처 아이폰에서 ${shops[place]} 앱을 열어요. 상품명과 가격은 직접 보고 입력해 주세요.'
                  : place == 'toss'
                  ? '집 안드로이드에서 토스쇼핑 탭을 열고 상품명과 가격을 읽어요. 화면을 읽을 수 없으면 이유를 알려드려요.'
                  : '집 안드로이드에서 ${shops[place]}의 오늘 상품명과 표시 가격을 읽어요.',
            ),
        ],
        const SizedBox(height: 22),
        FilledButton.icon(
          onPressed: unsupported
              ? null
              : () => Navigator.pop(context, (kind, place)),
          icon: const Icon(Icons.arrow_upward_rounded),
          label: Text(switch (kind) {
            'finance_portfolio' => '내 카드·보험 찾기',
            'mock_order' => '모의 주문 부탁하기',
            'web_rail' => '서울 → 부산 열차 부탁하기',
            'android_shop' || 'ios_shop' => '${shops[place]} 오늘 상품 부탁하기',
            _ => '$place 조회 부탁하기',
          }),
        ),
      ],
    ),
  );
}

class TaskDetail extends StatelessWidget {
  const TaskDetail({super.key, required this.desk, required this.task});
  final Desk desk;
  final Task task;
  @override
  Widget build(BuildContext context) {
    final data = task.data, approval = task.approval;
    final detail = data['detail'], result = data['result'];
    final query = data['product_query'];
    final shopName = isShopTask(task.kind) ? shops[data['place']] : null;
    // Older tasks carry the server's prose. Only shorten a known, complete
    // handoff. New or different reasons stay visible in their original form.
    final nextStep = task.kind == 'ios_shop' && task.state == 'needs_user'
        ? switch ((data['place'], detail)) {
            (
              'toss',
              '맥이 지정한 보조 아이폰에 토스 앱 열기를 요청했고 실행 응답을 받았습니다. 지정한 보조 아이폰에서 토스 쇼핑 탭의 오늘 상품을 확인하고 상품명과 표시 가격을 포비에 기록해 주세요.',
            ) =>
              (
                '토스 앱 실행을 확인했어요',
                '아이폰에서 쇼핑 탭을 누르고, 오늘 상품의 이름과 가격을 여기에 입력해 주세요.',
              ),
            (
              'coupang',
              '지정한 보조 아이폰에 쿠팡 골드박스 링크를 보냈고 쿠팡의 실행 응답을 받았습니다. 지정한 보조 아이폰에서 쿠팡의 오늘 상품을 확인하고 상품명과 표시 가격을 포비에 기록해 주세요.',
            ) =>
              (
                '쿠팡 앱 실행을 확인했어요',
                '아이폰에서 골드박스 상품이 보이는지 확인한 뒤, 상품명과 가격을 여기에 입력해 주세요.',
              ),
            _ => null,
          }
        : null;
    final source = task.publicSource;
    final actionsEnabled = !desk.busy && desk.online;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Align(
          alignment: Alignment.centerLeft,
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: task.needsAttention ? const Color(0xffffedd8) : blueTint,
              borderRadius: BorderRadius.circular(6),
            ),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
              child: Text(
                task.label,
                style: const TextStyle(color: ink, fontWeight: FontWeight.w700),
              ),
            ),
          ),
        ),
        const SizedBox(height: 7),
        Text(
          shopName == null
              ? task.summary
              : query is String
              ? '$shopName 상품 검색'
              : '$shopName 오늘 상품',
          style: const TextStyle(
            fontSize: 26,
            height: 1.28,
            fontWeight: FontWeight.w700,
            letterSpacing: -1,
          ),
        ),
        if (shopName != null) ...[
          const SizedBox(height: 6),
          if (query is String)
            Text(query, style: const TextStyle(fontSize: 18)),
          Text(task.target, style: const TextStyle(color: dim, fontSize: 15)),
        ],
        if (result is String && result.isNotEmpty) ...[
          Heading(task.state == 'succeeded' ? '확인된 결과' : '저장된 내용'),
          _ResultPanel(task: task, text: result),
          if (source != null)
            OutlinedButton.icon(
              onPressed: () async {
                try {
                  await const MethodChannel(
                    'pobi/private',
                  ).invokeMethod<void>('openSource', source);
                } on PlatformException {
                  if (context.mounted) {
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(content: Text('원문을 열 수 없어요.')),
                    );
                  }
                }
              },
              icon: const Icon(Icons.open_in_new_rounded),
              label: const Text('원문 열기'),
            ),
        ],
        if (detail is String && detail.isNotEmpty) ...[
          Heading(
            nextStep?.$1 ?? (task.needsAttention ? '지금 확인할 내용' : '진행 상황'),
          ),
          Note(nextStep?.$2 ?? detail, attention: task.needsAttention),
        ],
        if (task.state == 'uncertain')
          const Note(
            '실행 결과가 아직 확정되지 않았어요. 같은 부탁을 다시 보내기 전에 원래 서비스 기록을 확인해 주세요.',
            attention: true,
          ),
        if (task.state == 'needs_approval' && approval != null) ...[
          const Heading('승인할 조건'),
          SheetBox(
            child: Column(
              children: [
                _Row('판매처', approval['merchant'].toString()),
                _Row('품목', approval['item'].toString()),
                _Row(
                  '금액',
                  approval['amount'] == 1000 && approval['currency'] == 'KRW'
                      ? '1,000원'
                      : '${approval['amount']} ${approval['currency']}',
                ),
                _Row('수량', '${approval['quantity']}개'),
                _Row('유효 시간', moment(approval['expires_at'])),
              ],
            ),
          ),
          const SizedBox(height: 14),
          if (!desk.registeredProof)
            const Note('승인용 생체 인증이 등록된 기기에서 이 주문을 승인해 주세요.'),
          if (!task.matchesMock)
            const Note('승인 조건이 바뀌었거나 시간이 지났어요. 새로고침해 주세요.', attention: true),
          FilledButton.icon(
            icon: const Icon(Icons.fingerprint),
            label: const Text('본인 확인 후 승인'),
            onPressed:
                actionsEnabled && desk.registeredProof && task.matchesMock
                ? () => desk.action(task, 'approve')
                : null,
          ),
          TextButton(
            onPressed: actionsEnabled
                ? () async {
                    if (await confirm(
                      context,
                      '이 주문을 거절할까요?',
                      '이 작업의 모의 주문은 진행되지 않아요.',
                      '주문 거절',
                    )) {
                      await desk.action(task, 'reject');
                    }
                  }
                : null,
            child: const Text('주문 거절'),
          ),
        ],
        if (Theme.of(context).platform == TargetPlatform.iOS &&
            task.kind == 'ios_place' &&
            task.state == 'needs_user' &&
            places.contains(data['place'])) ...[
          const Heading('이 iPhone에서 직접 보기'),
          Note(
            "Apple 지도에서 ${data['place']} 검색 결과를 확인하세요. iOS 18.4 미만에서는 저장된 핀이 열려요. 포비 작업은 확인 대기로 유지돼요.",
          ),
          OutlinedButton.icon(
            onPressed: desk.busy
                ? null
                : () async {
                    try {
                      await const MethodChannel(
                        'pobi/private',
                      ).invokeMethod<void>('openPlace', data['place']);
                    } on PlatformException {
                      if (context.mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('Apple 지도를 열 수 없어요.')),
                        );
                      }
                    }
                  },
            icon: const Icon(Icons.map_outlined),
            label: const Text('이 iPhone의 Apple 지도 열기'),
          ),
        ],
        if (query == null &&
            isShopTask(task.kind) &&
            shops.containsKey(data['place']) &&
            task.state == 'needs_user')
          _ShopReport(
            key: ValueKey(('report-shop', task.id, task.version)),
            desk: desk,
            task: task,
          ),
        if (task.canResume) ...[
          const SizedBox(height: 14),
          if (!(task.kind == 'ios_shop' && task.state == 'needs_user'))
            Note(
              task.kind == 'ios_place'
                  ? '다른 iPhone에 요청이 뜨면 맥의 미러링 대상을 먼저 확인하세요. macOS 26.4 이상에서는 시스템 설정 → 일반 → AirDrop 및 연속성에서 확인할 수 있어요.'
                  : query == null &&
                        task.kind == 'android_shop' &&
                        data['place'] == 'toss'
                  ? '집 안드로이드에서 토스가 열리면 쇼핑 탭을 확인하세요. 자동으로 열리지 않으면 직접 누른 뒤 오늘 상품 화면을 잠시 열어 두세요.'
                  : '${task.target}에서 필요한 조치를 마쳤다면 이어가세요. 실행기가 대상과 현재 단계를 다시 확인해요.',
            ),
          if (Theme.of(context).platform == TargetPlatform.android &&
              (task.kind == 'android_place' || task.kind == 'android_shop') &&
              task.state == 'needs_user' &&
              data['handoff'] == 'android_home_on_target')
            _HomeHandoff(
              key: ValueKey((task.id, task.version)),
              desk: desk,
              task: task,
            ),
          if (task.kind == 'ios_shop')
            OutlinedButton.icon(
              icon: const Icon(Icons.refresh_rounded),
              onPressed: actionsEnabled
                  ? () => desk.action(task, 'resume')
                  : null,
              label: const Text('아이폰에서 다시 시도'),
            )
          else
            FilledButton.icon(
              icon: const Icon(Icons.play_arrow_rounded),
              onPressed: actionsEnabled
                  ? () => desk.action(task, 'resume')
                  : null,
              label: const Text('이어하기'),
            ),
        ],
        if (!task.closed &&
            task.state != 'uncertain' &&
            task.state != 'needs_approval')
          TextButton(
            onPressed: actionsEnabled
                ? () async {
                    if (await confirm(
                      context,
                      '작업을 중단할까요?',
                      '맥에 남은 단계의 중단을 요청합니다.',
                      '중단 요청',
                    )) {
                      await desk.action(task, 'cancel');
                    }
                  }
                : null,
            child: const Text('작업 중단'),
          ),
        const Heading('작업 정보'),
        SheetBox(
          child: Column(
            children: [
              _Row('실행 위치', task.target),
              if (task.kind != 'mock_order' && (data['place'] ?? '') != '')
                _Row(
                  switch (task.kind) {
                    'web_rail' => '출발 날짜',
                    'android_shop' || 'ios_shop' => '쇼핑 앱',
                    _ => '조회 장소',
                  },
                  isShopTask(task.kind)
                      ? shops[data['place']] ?? '앱 확인 필요'
                      : data['place'],
                ),
              _Row('마지막 변경', moment(task.updated)),
              _Row('작업 번호', task.id, selectable: true),
            ],
          ),
        ),
        if (task.closed)
          Padding(
            padding: const EdgeInsets.only(top: 18),
            child: OutlinedButton.icon(
              onPressed: actionsEnabled
                  ? () async {
                      if (await confirm(
                        context,
                        '작업 기록을 삭제할까요?',
                        '포비 작업함에서 이 작업과 저장된 결과를 삭제합니다.',
                        '기록 삭제',
                      )) {
                        await desk.deleteTask(task.id);
                      }
                    }
                  : null,
              icon: const Icon(Icons.delete_outline),
              label: const Text('작업 기록 삭제'),
            ),
          ),
      ],
    );
  }
}

class _ResultPanel extends StatelessWidget {
  const _ResultPanel({required this.task, required this.text});
  final Task task;
  final String text;

  @override
  Widget build(BuildContext context) {
    final plain = SheetBox(
      child: SelectableText(text, style: const TextStyle(height: 1.5)),
    );
    if (!isShopTask(task.kind) || task.state != 'succeeded') return plain;
    final shop = shops[task.data['place']];
    final lines = text.split('\n');
    if (shop == null || lines.length < 2 || lines.length > 4) return plain;
    final header = lines.first.split(' · ');
    final searching = task.data['product_query'] is String;
    if (header.length != 3 ||
        header.first != '$shop ${searching ? '상품 검색' : '오늘 상품'}') {
      return plain;
    }
    final manual = header[1] == '사용자 확인';
    if (searching && manual) return plain;
    if (!manual && (header[1] != '집 안드로이드' || task.kind != 'android_shop')) {
      return plain;
    }
    final priceLabel = header.last;
    if (priceLabel != '화면 표시가' &&
        !(priceLabel == '와우회원 표시가' &&
            !manual &&
            task.data['place'] == 'coupang')) {
      return plain;
    }
    final items = <(String, String)>[];
    for (final row in lines.skip(1)) {
      final match = RegExp(
        r'^(.+) · ([1-9]\d{0,2}(?:,\d{3}){0,2}원)$',
      ).firstMatch(row);
      if (match == null) return plain;
      items.add((match[1]!, match[2]!));
    }
    return SheetBox(
      child: SelectionArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              manual ? '내가 직접 입력한 가격' : '포비가 화면에서 읽은 가격',
              style: const TextStyle(
                color: brandBlue,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 4),
            Text(priceLabel, style: const TextStyle(color: dim)),
            for (final item in items) ...[
              const SizedBox(height: 12),
              const Divider(),
              const SizedBox(height: 12),
              Wrap(
                alignment: WrapAlignment.spaceBetween,
                spacing: 12,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Text(item.$1, style: const TextStyle(fontSize: 16)),
                  Text(
                    item.$2,
                    style: const TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _ShopReport extends StatefulWidget {
  const _ShopReport({super.key, required this.desk, required this.task});
  final Desk desk;
  final Task task;

  @override
  State<_ShopReport> createState() => _ShopReportState();
}

class _ShopReportState extends State<_ShopReport> {
  final form = GlobalKey<FormState>();
  final items = <Json>[];
  String? submissionError;

  void addItem() => items.add({'name': '', 'price': null});

  @override
  Widget build(BuildContext context) {
    final enabled = widget.desk.online && !widget.desk.busy;
    if (items.isEmpty) {
      final button = widget.task.kind == 'ios_shop'
          ? FilledButton.icon
          : OutlinedButton.icon;
      return button(
        icon: const Icon(Icons.edit_outlined),
        onPressed: enabled ? () => setState(addItem) : null,
        label: const Text('직접 확인한 상품 입력'),
      );
    }
    final shop = shops[widget.task.data['place']]!;
    return Form(
      key: form,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Heading('직접 확인한 상품'),
          Text(
            '${widget.task.target}의 $shop 오늘 상품 화면에서 본 이름과 원 단위 가격을 입력하세요. 쿠폰·회원 조건이 붙은 가격은 제외해요.',
          ),
          for (var i = 0; i < items.length; i++) ...[
            const SizedBox(height: 16),
            TextFormField(
              decoration: InputDecoration(labelText: '상품명 ${i + 1}'),
              enabled: enabled,
              maxLength: 80,
              enableIMEPersonalizedLearning: false,
              autocorrect: false,
              enableSuggestions: false,
              autofillHints: const [],
              onSaved: (v) => items[i]['name'] = v!.trim(),
              validator: (v) =>
                  (v ?? '').trim().length < 2 ? '상품명을 두 글자 이상 입력하세요.' : null,
            ),
            TextFormField(
              decoration: InputDecoration(
                labelText: '표시 가격 ${i + 1}',
                suffixText: '원',
              ),
              enabled: enabled,
              keyboardType: TextInputType.number,
              enableIMEPersonalizedLearning: false,
              enableSuggestions: false,
              autofillHints: const [],
              validator: (v) =>
                  _price(v) == null ? '화면에 표시된 원 단위 금액을 입력하세요.' : null,
              onSaved: (v) => items[i]['price'] = _price(v),
            ),
          ],
          Wrap(
            spacing: 8,
            children: [
              if (items.length < 3)
                TextButton(
                  onPressed: enabled ? () => setState(addItem) : null,
                  child: const Text('상품 추가'),
                ),
              TextButton(
                onPressed: enabled
                    ? () => setState(() {
                        items.removeLast();
                        submissionError = null;
                      })
                    : null,
                child: Text(items.length > 1 ? '마지막 상품 빼기' : '입력 취소'),
              ),
            ],
          ),
          if (submissionError != null) Note(submissionError!, attention: true),
          FilledButton(
            onPressed: enabled
                ? () async {
                    if (!form.currentState!.validate()) return;
                    form.currentState!.save();
                    final saved = await widget.desk.reportShop(
                      widget.task,
                      items,
                    );
                    if (mounted && !saved) {
                      setState(() => submissionError = widget.desk.error);
                    }
                  }
                : null,
            child: const Text('사용자 확인 결과 저장'),
          ),
        ],
      ),
    );
  }

  int? _price(String? input) {
    final text = input?.trim() ?? '';
    if (!RegExp(r'^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$').hasMatch(text)) {
      return null;
    }
    final price = int.tryParse(text.replaceAll(',', ''));
    return price != null && price > 0 && price <= 99999999 ? price : null;
  }
}

class _HomeHandoff extends StatefulWidget {
  const _HomeHandoff({super.key, required this.desk, required this.task});
  final Desk desk;
  final Task task;

  @override
  State<_HomeHandoff> createState() => _HomeHandoffState();
}

class _HomeHandoffState extends State<_HomeHandoff> {
  static const bridge = MethodChannel('pobi/private');
  Json get args => {'id': widget.task.id, 'version': widget.task.version};
  late final Future<bool?> available = bridge.invokeMethod<bool>(
    'canReturnToHome',
    args,
  );

  @override
  Widget build(BuildContext context) => FutureBuilder<bool?>(
    future: available,
    builder: (context, snapshot) {
      if (snapshot.data != true) return const SizedBox.shrink();
      final desk = widget.desk;
      return OutlinedButton.icon(
        icon: const Icon(Icons.home_outlined),
        label: const Text('이 폰을 홈으로 보내고 이어하기'),
        onPressed: desk.online && !desk.busy
            ? () async {
                final marker = args;
                await desk.resumeFromAndroidHome(
                  widget.task,
                  (proof) => bridge.invokeMethod<void>('returnToHome', {
                    ...marker,
                    'proof': proof,
                  }),
                );
              }
            : null,
      );
    },
  );
}

class _Row extends StatelessWidget {
  const _Row(this.label, this.value, {this.selectable = false});
  final String label, value;
  final bool selectable;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 5),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          width: 84,
          child: Text(label, style: const TextStyle(color: dim, fontSize: 13)),
        ),
        Expanded(
          child: selectable
              ? SelectableText(value, style: const TextStyle(fontSize: 13))
              : Text(
                  value,
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
        ),
      ],
    ),
  );
}
