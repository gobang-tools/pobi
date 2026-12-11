import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/creator_connection.dart';
import 'package:pobi_mobile/design.dart';
import 'package:pobi_mobile/desk.dart';

import 'widget_test.dart' show FakeApi, Memory, paired, screenshot, screenFont;

const _url = 'https://reader.example/c/test';
const _blogUrl = 'https://reader.example/b/test';
const _draft = {
  'id': 'episode1',
  'title': '무향 세제 두 통',
  'scope': '11월 27일 · 쿠팡과 네이버 가격 비교',
  'reel': '쿠폰가 23,070원인데 배송비까지 내면 얼마예요?\n배송비 3,000원을 더하면 26,070원이에요.',
  'blog': '배송비까지 더하면 26,070원이에요.',
  'sample': false,
};
const _facts = {
  'title': '무향 세제 두 통',
  'day': '2026-11-27',
  'sample': false,
  'offers': [
    {'name': '네이버', 'price': 24070, 'shipping': 3000},
    {'name': '쿠팡', 'price': 25500, 'shipping': 0},
  ],
};

class _ReaderApi extends FakeApi {
  _ReaderApi(super.memory);
  bool saved = true,
      available = true,
      eligible = true,
      hasReader = true,
      fail = false,
      showSecond = false;
  int opens = 14;
  String? url;
  int activations = 0;
  Json get reader => {
    'enabled': available,
    'eligible': eligible,
    'opens': opens,
    'calculations': 7,
    'url': url,
    'blog_url': url == null ? null : _blogUrl,
    'requests': [
      {'product': '주방 세제', 'count': 3},
    ],
  };
  @override
  Future<Json> call(
    Uri origin,
    String method,
    String path, {
    String? token,
    Json? body,
    Map<String, String>? headers,
  }) async {
    if (!path.startsWith('/v1/repurchase/')) {
      return super.call(origin, method, path, token: token, body: body);
    }
    if (fail) throw const Problem('맥에 연결해 다시 시도해 주세요.');
    expect(token, isNotNull);
    if (path == '/v1/repurchase/owner/drafts') {
      return {
        'drafts': [
          if (saved)
            {..._draft, 'calculator': _facts, if (hasReader) 'reader': reader},
          if (showSecond)
            {
              ..._draft,
              'id': 'episode2',
              'title': '칫솔 네 개',
              'scope': '11월 26일 · 쿠팡과 토스쇼핑 가격 비교',
              'calculator': {
                ..._facts,
                'title': '칫솔 네 개',
                'day': '2026-11-26',
                'offers': [
                  {'name': '쿠팡', 'price': 8900, 'shipping': null},
                  {'name': '토스쇼핑', 'price': 9300, 'shipping': null},
                ],
              },
              'reader': {
                ...reader,
                'opens': 9,
                'calculations': 2,
                'requests': [],
              },
            },
        ],
      };
    }
    expect(method, 'POST');
    expect(body, {'id': 'episode1'});
    if (path.endsWith('/save-draft')) {
      saved = true;
      return {'saved': true};
    }
    if (path.endsWith('/reader-link')) {
      activations++;
      url = _url;
    } else {
      expect(path, '/v1/repurchase/owner/reader-close');
      url = null;
    }
    return reader;
  }
}

Future<void> _tap(WidgetTester t, Finder finder) async {
  await t.ensureVisible(finder);
  await t.pumpAndSettle();
  await t.tap(finder);
  await t.pumpAndSettle();
}

void main() {
  testWidgets(
    'save comparison, review public facts, copy live URL and retire it',
    (t) async {
      final memory = Memory(), api = _ReaderApi(memory)..saved = false;
      final desk = await paired(memory, api);
      String? clipboard;
      t.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        SystemChannels.platform,
        (call) async {
          if (call.method == 'Clipboard.setData') {
            clipboard = call.arguments['text'];
          }
          return null;
        },
      );
      addTearDown(
        () => t.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          null,
        ),
      );
      await t.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (context) => Scaffold(
              body: TextButton(
                onPressed: () => openCreatorDraft(context, desk, draft: _draft),
                child: const Text('가격 비교'),
              ),
            ),
          ),
        ),
      );
      await _tap(t, find.text('가격 비교'));
      await _tap(t, find.text('내 맥에 저장하기'));
      expect(api.saved, true);
      await _tap(t, find.text('공개할 내용 확인하기'));
      expect(find.textContaining('상품가 24,070원 · 배송비 3,000원'), findsOneWidget);
      expect(find.textContaining('상품가 25,500원 · 배송비 0원'), findsOneWidget);
      expect(api.activations, 0);
      await _tap(t, find.text('취소'));
      expect(api.activations, 0);
      await _tap(t, find.text('공개할 내용 확인하기'));
      await _tap(t, find.text('확인하고 링크 만들기'));
      expect(api.activations, 1);
      await _tap(t, find.text('릴스 문구와 블로그 링크 복사'));
      expect(
        clipboard,
        "${_draft['reel']}\n\n내 쿠폰을 쓰면 얼마인지 블로그에서 ‘내 쿠폰으로 계산하기’를 눌러 보세요.\n\n블로그 비교 글\n$_blogUrl",
      );
      await _tap(t, find.text('외부 블로그용 본문과 계산기 링크 복사'));
      expect(clipboard, "${_draft['blog']}\n\n내 쿠폰으로 계산하기\n$_url");
      await _tap(t, find.text('블로그 비교 글 링크 복사'));
      expect(clipboard, _blogUrl);
      await _tap(t, find.text('비교표 링크 복사'));
      expect(clipboard, _url);
      await _tap(t, find.text('공개 링크 닫기'));
      await _tap(t, find.text('링크 닫기'));
      expect(api.url, isNull);
      expect(find.text('릴스 문구와 블로그 링크 복사'), findsNothing);
      expect(find.text('블로그 비교 글 링크 복사'), findsNothing);
      expect(find.text('외부 블로그용 본문과 계산기 링크 복사'), findsNothing);
    },
  );

  testWidgets(
    'owner sees updated opens, completed calculations and topic counts on the episode',
    (t) async {
      final memory = Memory(), api = _ReaderApi(memory)..showSecond = true;
      final desk = await paired(memory, api);
      final font = await screenFont(t);
      await t.binding.setSurfaceSize(const Size(410, 810));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        RepaintBoundary(
          key: const ValueKey('screen'),
          child: MaterialApp(
            debugShowCheckedModeBanner: false,
            theme: pobiTheme(font: font),
            home: CreatorConnectionPage(desk: desk),
          ),
        ),
      );
      await t.pumpAndSettle();
      expect(find.text('비교표 열기 14회 · 계산 완료 7회'), findsOneWidget);
      expect(find.text('주방 세제 · 3건'), findsOneWidget);
      expect(
        find.descendant(
          of: find.widgetWithText(Card, '칫솔 네 개'),
          matching: find.text('비교표 열기 9회 · 계산 완료 2회'),
        ),
        findsOneWidget,
      );
      await screenshot(t, 'owner-reader-library');
      await _tap(t, find.text('칫솔 네 개'));
      await _tap(t, find.text('공개할 내용 확인하기'));
      expect(find.textContaining('배송비 독자가 입력'), findsNWidgets(2));
      await _tap(t, find.text('취소'));
      await t.pageBack();
      await t.pumpAndSettle();
      api.opens++;
      await _tap(t, find.byTooltip('보관함 새로고침'));
      expect(find.text('비교표 열기 15회 · 계산 완료 7회'), findsOneWidget);
      await _tap(t, find.text(_draft['title'] as String));
      api.url = _url;
      await _tap(t, find.byTooltip('독자 반응 새로고침'));
      await t.ensureVisible(find.text('릴스 대본'));
      await t.pumpAndSettle();
      await screenshot(t, 'owner-reader-reel');
      await t.ensureVisible(find.text('블로그 비교 글 링크 복사'));
      await t.pumpAndSettle();
      await screenshot(t, 'owner-reader-links');
      api.url = null;
      api.fail = true;
      await _tap(t, find.byTooltip('독자 반응 새로고침'));
      expect(find.text('맥에 연결해 다시 시도해 주세요.'), findsOneWidget);
      api.fail = false;
      api.available = false;
      await _tap(t, find.byTooltip('독자 반응 새로고침'));
      expect(find.textContaining('공개 비교표 주소를 설정하면'), findsOneWidget);
      expect(find.text('공개할 내용 확인하기'), findsNothing);
      api.hasReader = false;
      await _tap(t, find.byTooltip('독자 반응 새로고침'));
      expect(
        find.textContaining('이 글에는 독자용 비교표를 만들 가격 자료가 없어요'),
        findsOneWidget,
      );
    },
  );
}
