import 'package:flutter/material.dart';

import 'desk.dart';
import 'event_applications.dart';

/// A conversation result for one discovery request. Re-read personal status
/// when the owner returns from a review or a scheduled submission.
class EventChatCards extends StatefulWidget {
  const EventChatCards({super.key, required this.desk, required this.request});
  final Desk desk;
  final String request;

  @override
  State<EventChatCards> createState() => _EventChatCardsState();
}

class _EventChatCardsState extends State<EventChatCards> {
  late Future<List<Json>> response = _load();

  Future<List<Json>> _load() async {
    if (!widget.desk.paired) return publicEventListings();
    final reply = await widget.desk.eventList();
    return (reply['events'] as List).cast<Json>();
  }

  void _refresh() => setState(() {
    response = _load();
  });

  Future<void> _open([String? id]) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) =>
            EventApplicationsPage(desk: widget.desk, initialEventId: id),
      ),
    );
    if (mounted) _refresh();
  }

  @override
  Widget build(BuildContext context) {
    final request = widget.request.replaceAll(RegExp(r'\s+'), '');
    final mine = RegExp('내신청|내응모|내예약|신청내역|응모내역|예약내역|접수내역').hasMatch(request);
    final entry = RegExp('응모|경품|이벤트').hasMatch(request);
    final booking = request.contains('예약');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        FutureBuilder<List<Json>>(
          future: response,
          builder: (context, snapshot) {
            if (snapshot.connectionState != ConnectionState.done) {
              return const LinearProgressIndicator(
                semanticsLabel: '행사 목록을 읽는 중',
              );
            }
            if (snapshot.hasError) {
              return TextButton.icon(
                onPressed: _refresh,
                icon: const Icon(Icons.refresh),
                label: const Text('행사를 읽지 못했어요. 다시 조회'),
              );
            }
            final all = snapshot.requireData;
            final named = all.where((e) {
              final title = (e['title'] as String).replaceAll(
                RegExp(r'\s+'),
                '',
              );
              final agency = e['organizer'] as String?;
              return title.isNotEmpty && request.contains(title) ||
                  agency != null &&
                      agency.isNotEmpty &&
                      request.contains(agency);
            }).toList();
            final choices = (named.isEmpty ? all : named)
                .where((e) {
                  if (mine) return e['application'] != null;
                  return entry == booking ||
                      e['kind'] == (entry ? 'entry' : 'reservation');
                })
                .take(3);
            if (choices.isEmpty) {
              return Text(
                mine
                    ? (widget.desk.paired
                          ? '기록된 신청이 아직 없어요.'
                          : '내 맥을 연결하면 신청 내역을 확인할 수 있어요.')
                    : '현재 목록에 조건에 맞는 행사가 없어요.',
              );
            }
            return Column(
              children: [
                for (final e in choices)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(e['title']),
                    subtitle: Text(
                      [
                        e['organizer'] ?? (e['kind'] == 'entry' ? '응모' : '예약'),
                        if (e['application'] != null)
                          eventApplicationLabel(
                            e['application']['state'] as String,
                          ),
                      ].join(' · '),
                    ),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () => _open(e['id']),
                  ),
              ],
            );
          },
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton(onPressed: _open, child: const Text('예약·응모 전체 보기')),
        ),
      ],
    );
  }
}
