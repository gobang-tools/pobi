import 'package:flutter/material.dart';

import 'design.dart';

enum ChatProvider {
  chatgpt('ChatGPT'),
  gemini('Gemini'),
  openclaw('OpenClaw'),
  hub('무료·로컬 AI 허브'),
  claude('Claude');

  const ChatProvider(this.label);
  final String label;
}

Future<ChatProvider?> chooseChatProvider(
  BuildContext context, {
  required ChatProvider selected,
  required bool plan,
  required bool checking,
}) {
  final status = checking
      ? '연결 확인 중'
      : plan
      ? '계정 연결됨'
      : '연결 설정';
  final choices = [
    (
      ChatProvider.gemini,
      selected == ChatProvider.gemini
          ? '기본 · 선택됨 · $status'
          : '기본 · Google 플랜 한도 적용 (추가 사용 시 크레딧 차감)',
      selected == ChatProvider.gemini
          ? Icons.check_rounded
          : Icons.auto_awesome_outlined,
    ),
    (
      ChatProvider.hub,
      selected == ChatProvider.hub
          ? '선택됨 · Groq·Gemini 무료 체인 · 로컬 Gemma 4 E4B · MCP 허브'
          : 'Groq·Gemini 무료 체인 · 로컬 젬마 이포비(Gemma 4 E4B) · MCP 허브',
      selected == ChatProvider.hub
          ? Icons.check_rounded
          : Icons.bolt_rounded,
    ),
    (
      ChatProvider.openclaw,
      selected == ChatProvider.openclaw
          ? '선택됨 · $status'
          : '맥의 OpenClaw 상시 비서와 장기 기억 세션 연결',
      selected == ChatProvider.openclaw
          ? Icons.check_rounded
          : Icons.hub_outlined,
    ),
    (
      ChatProvider.chatgpt,
      selected == ChatProvider.chatgpt
          ? '선택됨 · $status · 설정 열기'
          : '이 대화에서 ChatGPT 사용',
      selected == ChatProvider.chatgpt
          ? Icons.tune_rounded
          : Icons.chat_bubble_outline,
    ),
    (ChatProvider.claude, 'Claude 공식 웹사이트에서 대화', Icons.open_in_new),
  ];
  return showModalBottomSheet<ChatProvider>(
    context: context,
    useSafeArea: true,
    showDragHandle: true,
    builder: (context) => SafeArea(
      top: false,
      child: ListView(
        shrinkWrap: true,
        padding: const EdgeInsets.only(bottom: 12),
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
            child: Text(
              '대화할 AI 선택',
              style: Theme.of(context).textTheme.titleLarge,
            ),
          ),
          for (final (entry, detail, icon) in choices)
            ListTile(
              title: Text(entry.label),
              subtitle: Text(detail),
              trailing: Icon(icon),
              onTap: () => Navigator.pop(context, entry),
            ),
        ],
      ),
    ),
  );
}

class OfficialClaudePage extends StatefulWidget {
  const OfficialClaudePage({super.key, required this.open});
  final Future<void> Function(String) open;

  @override
  State<OfficialClaudePage> createState() => _OfficialClaudePageState();
}

class _OfficialClaudePageState extends State<OfficialClaudePage> {
  bool opening = false;
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && ModalRoute.of(context)?.isCurrent == true) _open();
    });
  }

  Future<void> _open() async {
    if (opening) return;
    setState(() => opening = true);
    try {
      await widget.open('https://claude.ai/new');
    } finally {
      if (mounted) setState(() => opening = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Claude 공식 사이트')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(24, 28, 24, 18),
          children: [
            Text(
              'Claude에서 대화하기',
              style: Theme.of(context).textTheme.headlineSmall,
            ),
            const SizedBox(height: 10),
            const Text(
              '구독 중인 계정으로 claude.ai에서 로그인하세요. 질문과 답변은 그곳에서 주고받아요.',
              style: TextStyle(color: dim, height: 1.5),
            ),
            const SizedBox(height: 24),
            FilledButton.icon(
              onPressed: opening ? null : _open,
              icon: const Icon(Icons.open_in_new),
              label: const Text('Claude 열기'),
            ),
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('포비 대화로 돌아가기'),
            ),
          ],
        ),
      ),
    );
  }
}
