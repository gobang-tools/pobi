// One city can have several express-bus stops. The sentence reader must keep
// them apart, and must not pick one silently when the owner only named the city.
import 'package:flutter_test/flutter_test.dart';
import 'package:pobi_mobile/bus_booking.dart';
import 'package:pobi_mobile/bus_terminals.dart';

void main() {
  test('stops are named the way the booking site names them', () {
    expect(kobusStops, containsAll(['진주', '진주개양', '진주혁신', '광주(유·스퀘어)', '서울경부']));
    expect(kobusStops.toSet().length, kobusStops.length);
  });

  test('hand-written city lists and aliases only point at stops the site lists', () {
    for (final stop in [...busCityStops.values.expand((v) => v), ...busStopAliases.values]) {
      expect(kobusStops, contains(stop));
    }
  });

  test('a spoken city lists every stop it has, main stop first', () {
    expect(busStopsFor('진주'), ['진주', '진주개양', '진주혁신']);
    expect(busStopsFor('서울'), ['서울경부', '센트럴시티(서울)', '동서울']);
    expect(busStopsFor('동서울'), ['동서울']);
    expect(busStopsFor('없는곳'), isEmpty);
  });

  test('every city the reader accepts without a strong cue has at least one stop', () {
    for (final city in busSpokenCities) {
      expect(busStopsFor(city), isNotEmpty, reason: city);
    }
  });

  test('a city alone leaves its stop open instead of picking one', () {
    final r = parseBusRequest('금요일 18시 진주에서 서울 가는 버스');
    expect(r.origin, '진주');
    expect(r.originChoices, ['진주', '진주개양', '진주혁신']);
    expect(r.destination, '서울');
    expect(r.destinationChoices, ['서울경부', '센트럴시티(서울)', '동서울']);
    expect(r.routeRead, isTrue);
  });

  test('a qualifier after the city picks that stop', () {
    final spaced = parseBusRequest('진주 개양에서 서울경부 가는 고속버스');
    expect((spaced.origin, spaced.destination), ('진주개양', '서울경부'));
    expect(spaced.originChoices + spaced.destinationChoices, isEmpty);

    final bracketed = parseBusRequest('진주(혁신도시)에서 동서울 가는 버스 예매');
    expect((bracketed.origin, bracketed.destination), ('진주혁신', '동서울'));
    expect(bracketed.originChoices + bracketed.destinationChoices, isEmpty);
  });

  test('a qualifier that many cities share does not name a stop on its own', () {
    final r = parseBusRequest('혁신도시에서 서울 가는 버스');
    expect(r.origin, '');
    expect(r.destination, '서울');
  });
}
