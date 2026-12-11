// Phone handoff ("아이폰에서 바로 열기") URL rules, the Layer-3 stop reading, and the
// checks that keep the Dart, iOS and Android host lists and the rail veto words in step.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/rail_booking.dart';
import 'package:pobi_mobile/web_handoff.dart';
import 'package:pobi_mobile/web_session_page.dart' show webSiteLabel;

void main() {
  group('safeHandoffUri', () {
    test('every built-in host opens over https', () {
      for (final host in pobiHandoffHosts) {
        expect(safeHandoffUri('https://$host/path?q=1'), isNotNull, reason: host);
      }
    });

    test('refuses what could reach a login, a bank, the Mac or another site', () {
      for (final raw in [
        'http://www.oliveyoung.co.kr/',
        'https://user:pw@www.oliveyoung.co.kr/',
        'https://www.oliveyoung.co.kr@evil.example/',
        'https://www.oliveyoung.co.kr:8443/',
        'https://123.45.67.89/',
        'https://[::1]/',
        'https://mac.local/',
        'https://pobi.localhost/',
        'https://desk.tail1234.ts.net/',
        'https://www.kbstar.com/',
        'https://obank.kbstar.com/',
        'https://evil.example/',
        'https://msearch.shopping.naver.com.evil.example/',
        'https://nid.naver.com/nidlogin.login',
        'javascript:alert(1)',
        'intent://scan/#Intent;scheme=zxing;end',
        '',
        'not a url',
      ]) {
        expect(safeHandoffUri(raw), isNull, reason: raw);
      }
    });

    test('host case does not matter, explicit 443 is the default port', () {
      expect(safeHandoffUri('https://WWW.Korail.com/ticket/search/general'), isNotNull);
      expect(safeHandoffUri('https://www.korail.com:443/'), isNotNull);
    });
  });

  group('handoffUrlFor', () {
    test('search sites carry the query on an allowed host', () {
      final url = handoffUrlFor('oliveyoung', '립밤 수분크림')!;
      expect(url, startsWith('https://www.oliveyoung.co.kr/store/search/getSearchMain.do?query='));
      expect(Uri.parse(url).queryParameters['query'], '립밤 수분크림');
      expect(Uri.parse(handoffUrlFor('naver_booking', '강남 미용실')!).host, 'm.place.naver.com');
      expect(Uri.parse(handoffUrlFor('naver_shopping', '립밤')!).host, 'msearch.shopping.naver.com');
    });

    test('sites without an allowed search page open their home page', () {
      expect(handoffUrlFor('korail', '서울 부산'), 'https://www.korail.com/ticket/search/general');
      expect(handoffUrlFor('srt', ''), 'https://etk.srail.kr/');
      expect(handoffUrlFor('11st', '립밤'), 'https://www.11st.co.kr/');
      expect(handoffUrlFor('gmarket', '립밤'), 'https://m.gmarket.co.kr/');
    });

    test('unknown or custom sites get no phone link', () {
      expect(handoffUrlFor('custom_mall', '립밤'), isNull);
      expect(handoffUrlFor('cgv', ''), isNull);
    });

    test('every link it builds passes the safety check', () {
      for (final site in handoffSiteIds) {
        final url = handoffUrlFor(site, '테스트 검색');
        expect(url == null || safeHandoffUri(url) != null, isTrue, reason: site);
      }
    });
  });

  group('handoffUrlFromResult', () {
    test('uses a safe mobile_handoff.url from Layer 3', () {
      expect(
        handoffUrlFromResult(
          {'mobile_handoff': {'url': 'https://booking.naver.com/booking/13/bizes/1'}},
          site: 'naver_booking',
          query: '미용실',
        ),
        'https://booking.naver.com/booking/13/bizes/1',
      );
    });

    test('an unsafe mobile_handoff.url falls back to the site link', () {
      final url = handoffUrlFromResult(
        {'mobile_handoff': {'url': 'https://nid.naver.com/nidlogin.login'}},
        site: 'naver_shopping',
        query: '립밤',
      )!;
      expect(Uri.parse(url).host, 'msearch.shopping.naver.com');
    });
  });

  group('layer3StopFrom', () {
    Layer3Stop? read(Map<String, dynamic> res) => layer3StopFrom(res, site: 'naver_booking', query: '미용실');

    test('a finished run is not a stop', () {
      expect(read({'acted': '3단계 확인 완료', 'reason': null, 'drift_detected': false, 'observation': {'gate': null}}), isNull);
    });

    test('login, captcha and payment gates stop with a reason', () {
      final s = read({'acted': null, 'observation': {'gate': 'login', 'host': 'nid.naver.com'}})!;
      expect(s.kind, 'gate');
      expect(s.reason, contains('로그인'));
    });

    test('a changed screen stops with the Layer-3 reason', () {
      final s = read({'acted': null, 'reason': '사이트 화면 구조가 바뀌어 멈췄어요.', 'drift_detected': true})!;
      expect((s.kind, s.reason), ('drift', '사이트 화면 구조가 바뀌어 멈췄어요.'));
    });

    test('a confirm step waiting for the owner is a stop', () {
      final s = read({'acted': '예약 정보 입력', 'pending_approval': {'target_id': 7, 'label': '예약 확정'}})!;
      expect(s.kind, 'approval');
      expect(s.reason, contains('예약 확정'));
    });

    test('a sold-out train is a stop', () {
      final s = layer3StopFrom(
        {'acted': '조회 완료', 'observation': {'rail_analysis': {'status': 'sold_out', 'sold_out_reason': '모든 열차 매진'}}},
        site: 'korail',
        query: '서울 부산',
      )!;
      expect((s.kind, s.reason), ('sold_out', '모든 열차 매진'));
    });

    test('a waitlist-only train is a stop', () {
      final s = layer3StopFrom(
        {'acted': '조회 완료', 'observation': {'rail_analysis': {'status': 'waitlist_only'}}},
        site: 'korail',
        query: '서울 부산',
      )!;
      expect(s.kind, 'sold_out');
    });

    test('Layer 3 stopping after a click (reason_code) is a stop even though it acted', () {
      // Server (web_session.py) stops naver_booking sold out / kobus next month after clicking an
      // earlier step, so `acted` is set; only mobile_handoff.reason_code says it stopped.
      for (final (code, kind) in [
        ('sold_out', 'sold_out'),
        ('next_month', 'stopped'),
        ('policy_inquiry', 'stopped'),
        ('generic_list', 'stopped'),
      ]) {
        final s = read({
          'acted': '날짜 선택',
          'reason': 'Layer-3 이유 $code',
          'observation': {'gate': null},
          'mobile_handoff': {'url': 'https://m.place.naver.com/x', 'reason_code': code, 'reason': '휴대폰 이유 $code'},
        });
        expect(s, isNotNull, reason: code);
        expect((s!.kind, s.reason), (kind, '휴대폰 이유 $code'), reason: code);
        expect(s.handoffUrl, 'https://m.place.naver.com/x');
      }
    });

    test('reason_code stop falls back to the run reason, and reads the handoff inside observation', () {
      final s = layer3StopFrom(
        {
          'acted': '버스 조회',
          'reason': '다음 달 날짜라 멈췄어요.',
          'observation': {'mobile_handoff': {'url': 'https://www.kobus.co.kr/main.do', 'reason_code': 'next_month'}},
        },
        site: 'kobus',
        query: '',
      )!;
      expect((s.kind, s.reason, s.handoffUrl), ('stopped', '다음 달 날짜라 멈췄어요.', 'https://www.kobus.co.kr/main.do'));
    });

    test('ready or gate reason_code alone does not make a finished click a stop', () {
      expect(
        read({'acted': '조회 완료', 'mobile_handoff': {'url': 'https://m.place.naver.com/', 'reason_code': 'ready'}}),
        isNull,
      );
    });

    test('a captcha gate shows the specific Layer-3 reason when there is one', () {
      final s = read({'acted': null, 'reason': '접속 대기열(1,200명)이 떠서 멈췄어요.', 'observation': {'gate': 'captcha'}})!;
      expect((s.kind, s.reason), ('gate', '접속 대기열(1,200명)이 떠서 멈췄어요.'));
      final plain = read({'acted': null, 'observation': {'gate': 'captcha'}})!;
      expect(plain.reason, contains('보안 문자'));
    });

    test('the same stop on another site is reported again', () {
      final a = layer3StopFrom({'acted': null, 'observation': {'gate': 'login'}}, site: 'naver_booking', query: '')!;
      final b = layer3StopFrom({'acted': null, 'observation': {'gate': 'login'}}, site: 'catchtable', query: '')!;
      expect(layer3StopKey(a), isNot(layer3StopKey(b)));
      expect(layer3StopKey(a), layer3StopKey(layer3StopFrom({'acted': null, 'observation': {'gate': 'login'}}, site: 'naver_booking', query: '')!));
    });

    test('a run that acted on nothing and says why is a stop', () {
      final s = read({'acted': null, 'reason': '신규 예약이 아니라 기존 예약 변경·수수료 문의로 보여 멈췄어요.'})!;
      expect(s.kind, 'stopped');
      expect(s.reason, contains('수수료'));
      expect(Uri.parse(s.handoffUrl!).host, 'm.place.naver.com');
    });
  });

  group('opening on the phone', () {
    testWidgets('tells the owner when the phone could not open the link', (t) async {
      final calls = <MethodCall>[];
      t.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('pobi/private'), (call) async {
        calls.add(call);
        throw PlatformException(code: 'NO_BROWSER');
      });
      addTearDown(() => t.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('pobi/private'), null));
      await t.pumpWidget(MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (context) => TextButton(
              onPressed: () => openWebHandoffOrTell(context, 'https://m.place.naver.com/'),
              child: const Text('open'),
            ),
          ),
        ),
      ));
      await t.tap(find.text('open'));
      await t.pumpAndSettle();
      expect(find.byType(SnackBar), findsOneWidget);
      expect(find.textContaining('열지 못했어요'), findsOneWidget);
      expect(calls.single.method, 'openWebHandoff');
    });
  });

  group('lists that must stay in step', () {
    test('every phone-link site id is a site id the app and server use', () {
      // Mistake: the phone link was keyed 'seoul_yeyak' while every caller says 'yeyak_seoul'.
      final unknown = handoffSiteIds.where((id) => webSiteLabel(id) == id).toList();
      expect(unknown, isEmpty, reason: 'Rename these in _siteLinks (lib/web_handoff.dart) to the ids in _defaultSitePresets: $unknown');
      expect(Uri.parse(handoffUrlFor('yeyak_seoul', '수영장')!).host, 'yeyak.seoul.go.kr');
      final server = File('../server/web_session.py');
      if (!server.existsSync()) return; // the exported app ships without the server
      final text = server.readAsStringSync();
      final missing = handoffSiteIds.where((id) => !text.contains("'$id': {")).toList();
      expect(missing, isEmpty, reason: 'Not a SITES key in server/web_session.py: $missing');
    });

    Set<String> hostsIn(String path) {
      final file = File(path);
      expect(file.existsSync(), isTrue, reason: '$path is missing');
      final text = file.readAsStringSync();
      final start = text.indexOf('POBI_HANDOFF_HOSTS_BEGIN');
      final end = text.indexOf('POBI_HANDOFF_HOSTS_END');
      expect(start >= 0 && end > start, isTrue,
          reason: '$path must list the handoff hosts between POBI_HANDOFF_HOSTS_BEGIN and POBI_HANDOFF_HOSTS_END');
      return RegExp(r'"([a-z0-9.-]+\.[a-z]{2,})"').allMatches(text.substring(start, end)).map((m) => m[1]!).toSet();
    }

    test('iOS and Android open exactly the hosts lib/web_handoff.dart allows', () {
      final dart = pobiHandoffHosts.toSet();
      final ios = hostsIn('ios/Runner/AppDelegate.swift');
      final android = hostsIn('android/app/src/main/kotlin/dev/pobi/pobi_mobile/MainActivity.kt');
      expect(ios, dart, reason: 'Update the host list in ios/Runner/AppDelegate.swift (openWebHandoff) to match pobiHandoffHosts in lib/web_handoff.dart');
      expect(android, dart, reason: 'Update the host list in MainActivity.kt (openWebHandoff) to match pobiHandoffHosts in lib/web_handoff.dart');
    });

    test('every non-restaurant place the server books is a non-rail word in the app', () {
      // Repeat mistake: a rail turn swallowed "그럼 미용실 예약해줘" because the word the server already
      // routes to naver_booking was missing from the app's rail veto (886b71d, d8f241d, 2026-12-07).
      final server = File('../server/agent_chat.py');
      if (!server.existsSync()) return; // the exported app ships without the server
      final aliases = RegExp(r"'([^']+)':\s*'naver_booking'")
          .allMatches(server.readAsStringSync())
          .map((m) => m[1]!)
          .where((w) => !w.contains('네이버'))
          .toList();
      expect(aliases, isNotEmpty);
      final missing = aliases.where((w) => !nonRailDomainCue.hasMatch(w)).toList();
      expect(missing, isEmpty, reason: 'Add these to nonRailDomainCue in lib/rail_booking.dart: $missing');
    });
  });
}
