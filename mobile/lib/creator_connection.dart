import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'desk.dart';
import 'design.dart';

String _error(Object? problem) =>
    problem is Problem ? problem.message : '맥에 연결해 다시 시도해 주세요.';

class CreatorConnectionPage extends StatelessWidget {
  const CreatorConnectionPage({super.key, required this.desk});
  final Desk desk;
  static const routeName = '/account/creator';
  static Future<void> open(BuildContext context) =>
      Navigator.of(context).pushNamed<void>(routeName);

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('콘텐츠 보관함')),
    body: SafeArea(
      child: ListenableBuilder(
        listenable: desk,
        builder: (_, _) => desk.paired
            ? _DraftLibrary(
                key: ValueKey((desk.serverHost, desk.deviceId)),
                desk: desk,
              )
            : const Padding(
                padding: EdgeInsets.all(16),
                child: AssistantPrompt(
                  '내 맥을 먼저 연결해 주세요. 그러면 여기서 저장한 글을 읽을 수 있어요.',
                ),
              ),
      ),
    ),
  );
}

class _DraftLibrary extends StatefulWidget {
  const _DraftLibrary({super.key, required this.desk});
  final Desk desk;
  @override
  State<_DraftLibrary> createState() => _DraftLibraryState();
}

class _DraftLibraryState extends State<_DraftLibrary> {
  bool sample = false;
  late Future<Json> rows = widget.desk.creatorDrafts(sample: sample);
  void load(bool mode) => setState(() {
    sample = mode;
    rows = widget.desk.creatorDrafts(sample: mode);
  });

  @override
  Widget build(BuildContext context) => ListView(
    padding: const EdgeInsets.all(16),
    children: [
      const AssistantPrompt('어떤 글을 이어 쓸까요? 내 맥에 저장한 대본과 블로그 글을 열어 보세요.'),
      Heading(
        '저장한 글',
        trailing: IconButton(
          tooltip: '보관함 새로고침',
          icon: const Icon(Icons.refresh),
          onPressed: () => load(sample),
        ),
      ),
      const SizedBox(height: 12),
      SegmentedButton<bool>(
        segments: const [
          ButtonSegment(value: false, label: Text('내 가격 비교')),
          ButtonSegment(value: true, label: Text('예시')),
        ],
        selected: {sample},
        onSelectionChanged: (values) => load(values.single),
      ),
      FutureBuilder<Json>(
        future: rows,
        builder: (_, snap) {
          if (snap.connectionState != ConnectionState.done) {
            return const LinearProgressIndicator();
          }
          if (snap.hasError || snap.data?['drafts'] is! List) {
            return Column(
              children: [
                Text(_error(snap.error)),
                TextButton(
                  onPressed: () => load(sample),
                  child: const Text('다시 불러오기'),
                ),
              ],
            );
          }
          final drafts = (snap.data!['drafts'] as List).whereType<Json>();
          if (drafts.isEmpty) {
            return const ListTile(
              title: Text('아직 저장한 글이 없어요.'),
              subtitle: Text('가격 비교 화면에서 ‘이 가격으로 글 만들기’를 누른 뒤 저장해 보세요.'),
            );
          }
          return Column(
            children: [
              for (final d in drafts)
                Card(
                  child: ListTile(
                    title: Text(d['title']),
                    subtitle: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(d['scope']),
                        if (!sample && d['reader'] is Json)
                          _ReaderStats(reader: d['reader']),
                      ],
                    ),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () async {
                      await openCreatorDraft(
                        context,
                        widget.desk,
                        draft: d,
                        saved: true,
                      );
                      if (mounted) load(sample);
                    },
                  ),
                ),
            ],
          );
        },
      ),
      const Divider(),
      const ListTile(
        leading: Icon(Icons.link_off),
        title: Text('아직 연결한 게시 계정이 없어요'),
        subtitle: Text('작성한 글은 내 맥에 보관해요.'),
      ),
    ],
  );
}

Future<void> openCreatorDraft(
  BuildContext context,
  Desk desk, {
  Json? draft,
  Json? comparison,
  bool saved = false,
}) {
  final owner = (desk.serverHost, desk.deviceId);
  return Navigator.push<void>(
    context,
    MaterialPageRoute(
      builder: (_) => ListenableBuilder(
        listenable: desk,
        builder: (_, _) =>
            desk.paired && owner == (desk.serverHost, desk.deviceId)
            ? _DraftPage(
                desk: desk,
                initial: draft,
                comparison: comparison,
                alreadySaved: saved,
              )
            : Scaffold(
                appBar: AppBar(),
                body: const Center(child: Text('내 맥을 다시 연결해 주세요.')),
              ),
      ),
    ),
  );
}

class _DraftPage extends StatefulWidget {
  const _DraftPage({
    required this.desk,
    this.initial,
    this.comparison,
    required this.alreadySaved,
  });
  final Desk desk;
  final Json? initial, comparison;
  final bool alreadySaved;
  @override
  State<_DraftPage> createState() => _DraftPageState();
}

class _DraftPageState extends State<_DraftPage> {
  late Future<Json> preview = _read();
  Future<Json> _read() => widget.initial != null
      ? Future.value(widget.initial)
      : widget.desk.previewDisplayDraft(widget.comparison!);
  late bool saved = widget.alreadySaved;
  bool saving = false, updating = false;
  Json? savedDetails;
  String? error;

  Future<void> _refreshReader(Json draft) async {
    setState(() {
      updating = true;
      error = null;
    });
    try {
      final result = await widget.desk.creatorDrafts(sample: false);
      final data = result['drafts'];
      if (data is! List) throw Problem('비교표를 불러오지 못했어요. 다시 시도해 주세요.');
      final entry = data
          .whereType<Json>()
          .where((d) => d['id'] == draft['id'])
          .firstOrNull;
      if (entry == null) throw Problem('이 맥의 보관함에서 글을 찾지 못했어요.');
      if (mounted) setState(() => savedDetails = entry);
    } on Exception catch (e) {
      if (mounted) setState(() => error = _error(e));
    } finally {
      if (mounted) setState(() => updating = false);
    }
  }

  Future<void> _changeLink(Json draft, {required bool close}) async {
    final calculator = draft['calculator'];
    if (!close && calculator is! Json) return;
    final desk = widget.desk;
    final owner = (desk.serverHost, desk.deviceId);
    bool sameOwner() =>
        desk.paired && owner == (desk.serverHost, desk.deviceId);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => ListenableBuilder(
        listenable: desk,
        builder: (_, _) => !sameOwner()
            ? AlertDialog(
                content: const Text('내 맥을 다시 연결해 주세요.'),
                actions: [
                  TextButton(
                    onPressed: () => Navigator.pop(context, false),
                    child: const Text('닫기'),
                  ),
                ],
              )
            : AlertDialog(
                title: Text(close ? '공개 링크를 닫을까요?' : '독자가 볼 비교표'),
                content: SingleChildScrollView(
                  child: close
                      ? const Text('공유한 링크에서는 이 비교 글과 계산기를 더 이상 열 수 없어요.')
                      : _PublicFacts(calculator: calculator as Json),
                ),
                actions: [
                  TextButton(
                    onPressed: () => Navigator.pop(context, false),
                    child: const Text('취소'),
                  ),
                  FilledButton(
                    onPressed: () => Navigator.pop(context, true),
                    child: Text(close ? '링크 닫기' : '확인하고 링크 만들기'),
                  ),
                ],
              ),
      ),
    );
    if (confirmed != true || !mounted || !sameOwner()) return;
    setState(() {
      updating = true;
      error = null;
    });
    try {
      final reader = close
          ? await widget.desk.closeReaderLink(draft['id'])
          : await widget.desk.createReaderLink(draft['id']);
      if (mounted) setState(() => savedDetails = {...draft, 'reader': reader});
    } on Exception catch (e) {
      if (mounted) setState(() => error = _error(e));
    } finally {
      if (mounted) setState(() => updating = false);
    }
  }

  Future<void> _copy(String content, String confirmation) async {
    try {
      await Clipboard.setData(ClipboardData(text: content));
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(confirmation)));
      }
    } on PlatformException {
      if (mounted) setState(() => error = '복사하지 못했어요. 글을 길게 눌러 복사해 주세요.');
    }
  }

  Future<void> _save(Json draft) async {
    setState(() {
      saving = true;
      error = null;
    });
    try {
      await widget.desk.saveCreatorDraft(
        draft['id'],
        sample: draft['sample'] == true,
      );
      if (!mounted) return;
      setState(() => saved = true);
      if (draft['sample'] != true) await _refreshReader(draft);
    } on Exception catch (e) {
      if (mounted) setState(() => error = _error(e));
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('릴스 대본과 블로그 글')),
    body: SafeArea(
      child: FutureBuilder<Json>(
        future: preview,
        builder: (_, snap) {
          if (snap.connectionState != ConnectionState.done) {
            return const Center(child: CircularProgressIndicator());
          }
          final draft = savedDetails ?? snap.data;
          if (draft == null || snap.hasError) {
            return Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(_error(snap.error)),
                  TextButton(
                    onPressed: () => setState(() {
                      preview = _read();
                    }),
                    child: const Text('다시 불러오기'),
                  ),
                ],
              ),
            );
          }
          final reader = draft['reader'] is Json
              ? draft['reader'] as Json
              : null;
          final showReader = saved && draft['sample'] != true;
          final url = showReader && reader?['url'] is String
              ? reader!['url'] as String
              : null;
          final blogUrl = url != null && reader?['blog_url'] is String
              ? reader!['blog_url'] as String
              : null;
          final reel = blogUrl == null
              ? draft['reel'] as String
              : "${draft['reel']}\n\n내 쿠폰을 쓰면 얼마인지 블로그에서 ‘내 쿠폰으로 계산하기’를 눌러 보세요.";
          final reelCaption = blogUrl == null
              ? null
              : '$reel\n\n블로그 비교 글\n$blogUrl';
          final blog = url == null
              ? draft['blog'] as String
              : "${draft['blog']}\n\n내 쿠폰으로 계산하기\n$url";
          return ListView(
            padding: const EdgeInsets.all(20),
            children: [
              Text(
                draft['title'],
                style: Theme.of(context).textTheme.headlineSmall,
              ),
              const SizedBox(height: 8),
              Text(draft['scope']),
              const Heading('릴스 대본'),
              SheetBox(child: SelectableText(reel)),
              if (reelCaption != null)
                TextButton.icon(
                  icon: const Icon(Icons.copy),
                  label: const Text('릴스 문구와 블로그 링크 복사'),
                  onPressed: updating
                      ? null
                      : () => _copy(reelCaption, '릴스 문구와 블로그 링크를 복사했어요.'),
                ),
              const Heading('블로그 글'),
              SheetBox(child: SelectableText(blog)),
              if (url != null)
                TextButton.icon(
                  icon: const Icon(Icons.copy),
                  label: const Text('외부 블로그용 본문과 계산기 링크 복사'),
                  onPressed: updating
                      ? null
                      : () => _copy(blog, '블로그 본문과 계산기 링크를 복사했어요.'),
                ),
              if (error != null) Text(error!),
              const SizedBox(height: 16),
              FilledButton.icon(
                onPressed: saving || saved ? null : () => _save(draft),
                icon: Icon(saved ? Icons.check : Icons.save_outlined),
                label: Text(
                  saved
                      ? '내 맥에 저장했어요'
                      : saving
                      ? '저장 중…'
                      : '내 맥에 저장하기',
                ),
              ),
              if (showReader) ...[
                Heading(
                  '독자용 비교표',
                  trailing: IconButton(
                    tooltip: '독자 반응 새로고침',
                    icon: const Icon(Icons.refresh),
                    onPressed: updating ? null : () => _refreshReader(draft),
                  ),
                ),
                if (updating)
                  const LinearProgressIndicator()
                else if (reader == null && error != null)
                  const Text('새로고침을 눌러 비교표 상태를 다시 확인해 주세요.')
                else if (reader == null ||
                    reader['eligible'] != true ||
                    (url == null && draft['calculator'] is! Json))
                  const Text('이 글에는 독자용 비교표를 만들 가격 자료가 없어요. 새 가격 비교를 저장해 주세요.')
                else if (reader['enabled'] != true)
                  const Text('공개 비교표 주소를 설정하면 블로그에서 내 쿠폰으로 계산할 수 있어요.')
                else if (url == null && draft['calculator'] is Json)
                  OutlinedButton.icon(
                    onPressed: () => _changeLink(draft, close: false),
                    icon: const Icon(Icons.link),
                    label: const Text('공개할 내용 확인하기'),
                  )
                else if (url != null) ...[
                  SelectableText(
                    blogUrl == null ? '계산기 주소\n$url' : '비교 글 주소\n$blogUrl',
                  ),
                  Wrap(
                    spacing: 8,
                    children: [
                      if (blogUrl != null)
                        OutlinedButton.icon(
                          icon: const Icon(Icons.article_outlined),
                          onPressed: () =>
                              _copy(blogUrl, '블로그 비교 글 링크를 복사했어요.'),
                          label: const Text('블로그 비교 글 링크 복사'),
                        ),
                      OutlinedButton.icon(
                        icon: const Icon(Icons.link),
                        onPressed: () => _copy(url, '비교표 링크를 복사했어요.'),
                        label: const Text('비교표 링크 복사'),
                      ),
                      TextButton(
                        onPressed: () => _changeLink(draft, close: true),
                        child: const Text('공개 링크 닫기'),
                      ),
                    ],
                  ),
                ],
                if (reader != null) _ReaderStats(reader: reader),
              ],
            ],
          );
        },
      ),
    ),
  );
}

class _ReaderStats extends StatelessWidget {
  const _ReaderStats({required this.reader});
  final Json reader;

  @override
  Widget build(BuildContext context) {
    final requests = reader['requests'];
    final suggestions = requests is List
        ? requests.whereType<Json>()
        : const <Json>[];
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '비교표 열기 ${reader['opens'] ?? 0}회 · 계산 완료 ${reader['calculations'] ?? 0}회',
            style: const TextStyle(
              fontWeight: FontWeight.w600,
              color: brandBlue,
            ),
          ),
          if (suggestions.isEmpty)
            const Text('아직 다음 비교 요청이 없어요.')
          else ...[
            const Text('다음에 비교해 달라는 상품'),
            for (final item in suggestions)
              Text("${item['product']} · ${item['count']}건"),
          ],
        ],
      ),
    );
  }
}

class _PublicFacts extends StatelessWidget {
  const _PublicFacts({required this.calculator});
  final Json calculator;

  String won(int value) =>
      '${value.toString().replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => ',')}원';

  @override
  Widget build(BuildContext context) {
    final offers = (calculator['offers'] as List).whereType<Json>();
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          calculator['title'],
          style: Theme.of(context).textTheme.titleMedium,
        ),
        Text("${calculator['day']} 기준"),
        for (final offer in offers)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(
              "${offer['name']}\n상품가 ${won(offer['price'])} · 배송비 ${offer['shipping'] is int ? won(offer['shipping']) : '독자가 입력'}",
            ),
          ),
        const SizedBox(height: 16),
        const Text('링크를 열면 누구나 비교 글에서 이 가격을 보고 ‘내 쿠폰으로 계산하기’를 누를 수 있어요.'),
      ],
    );
  }
}
