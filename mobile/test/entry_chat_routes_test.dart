import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/main.dart';
import 'package:pobi_mobile/desk.dart';
import 'package:pobi_mobile/dacon_entry.dart';
import 'package:pobi_mobile/dining_booking.dart';
import 'package:pobi_mobile/dining_agent.dart';
import 'package:pobi_mobile/creative_entry.dart';
import 'package:pobi_mobile/event_chat_cards.dart';
import 'widget_test.dart' show Memory, FakeApi;

void main() {
  test(
    'keeps the district and party for current dining, preserves future intent',
    () {
      final request = diningRequestDetails(
        '지금 서대문구 식당 두 명 빈자리 찾아줘',
        agent: true,
      );
      expect((request.venue, request.party), ('서대문구', 2));
      expect(diningVisitHint('강남식당 다음 주 저녁 예약'), contains('다음 주'));
      expect(useDiningAgent('KTX 두 명 빈자리 찾아줘'), isFalse);
      expect(useDiningAgent('테이블링으로 줄서기 해줘'), isFalse);
    },
  );
  for (final scenario in [
    ('데이콘 236111 대회에 내 파일 제출해줘', '데이콘 제출 준비', DaconEntryPage),
    ('내가 만든 포스터 공모전에 응모해줘', '작품 제출 준비', CreativeEntryPage),
    ('테이블링으로 토요일 저녁 두 명 예약해줘', '식당 예약·줄서기', DiningBookingPage),
    ('지금 식당 두 명 빈자리 찾아줘', '빈자리 찾고 예약 부탁하기', DiningAgentPage),
    ('강남식당 예약해줘', '빈자리 찾고 예약 부탁하기', DiningAgentPage),
    ('캐치테이블에서 줄 서줘', '식당 예약·줄서기', DiningBookingPage),
  ]) {
    testWidgets('chat routes locally: ${scenario.$1}', (t) async {
      final store = Memory(), api = FakeApi(store);
      await t.pumpWidget(PobiApp(desk: Desk(api, store)));
      await t.pumpAndSettle();
      await t.enterText(find.byType(TextField), scenario.$1);
      await t.testTextInput.receiveAction(TextInputAction.send);
      await t.pumpAndSettle();
      expect(find.byType(EventChatCards), findsNothing);
      final action = find.text(scenario.$2);
      await t.ensureVisible(action);
      await t.tap(action);
      await t.pumpAndSettle();
      expect(find.byType(scenario.$3), findsOneWidget);
      expect(api.requests, isEmpty);
      expect(t.takeException(), isNull);
    });
  }
}
