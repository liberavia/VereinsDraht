import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';

import 'package:vereinsdraht_app/features/chat/chat_controller.dart';
import 'package:vereinsdraht_app/features/chat/chat_screen.dart';
import 'package:vereinsdraht_app/features/chat/matrix_client.dart';

void main() {
  testWidgets('MatrixChatScreen syncs grouped rooms, enforces read-only announcements, and sends team chat messages', (
    tester,
  ) async {
    String? sentMessageBody;

    final mockHttp = MockClient((request) async {
      expect(request.headers['Authorization'], 'Bearer mat-tok-secret');

      if (request.url.path == '/_matrix/client/v3/sync') {
        return http.Response(
          jsonEncode({
            'next_batch': 's100',
            'rooms': {
              'join': {
                '!space:verein.localhost': {
                  'state': {
                    'events': [
                      {
                        'type': 'm.room.create',
                        'content': {'type': 'm.space'},
                      },
                      {
                        'type': 'm.room.name',
                        'content': {'name': 'TSV Musterstadt'},
                      },
                    ],
                  },
                },
                '!ann:verein.localhost': {
                  'state': {
                    'events': [
                      {
                        'type': 'm.room.name',
                        'content': {'name': 'Basketball Ankündigungen'},
                      },
                      {
                        'type': 'm.room.canonical_alias',
                        'content': {'alias': '#vd_basketball_ankuendigungen:verein.localhost'},
                      },
                      {
                        'type': 'm.room.power_levels',
                        'content': {
                          'events_default': 50,
                          'users_default': 0,
                          'users': {'@vd_max:verein.localhost': 0},
                        },
                      },
                    ],
                  },
                  'timeline': {
                    'events': [
                      {
                        'event_id': '\$ev1',
                        'type': 'm.room.message',
                        'sender': '@vd_coach:verein.localhost',
                        'origin_server_ts': 1798600000000,
                        'content': {'msgtype': 'm.text', 'body': 'Halle heute ab 18 Uhr offen!'},
                      },
                    ],
                  },
                },
                '!team:verein.localhost': {
                  'state': {
                    'events': [
                      {
                        'type': 'm.room.name',
                        'content': {'name': 'Basketball Team-Chat'},
                      },
                      {
                        'type': 'm.room.canonical_alias',
                        'content': {'alias': '#vd_basketball_team-chat:verein.localhost'},
                      },
                      {
                        'type': 'm.room.encryption',
                        'content': {'algorithm': 'm.megolm.v1.aes-sha2'},
                      },
                      {
                        'type': 'm.room.power_levels',
                        'content': {
                          'events_default': 0,
                          'users_default': 0,
                        },
                      },
                    ],
                  },
                  'timeline': {'events': const []},
                },
              },
            },
          }),
          200,
        );
      }

      if (request.url.path.contains('/send/m.room.message/') && request.method == 'PUT') {
        final decoded = jsonDecode(request.body) as Map<String, dynamic>;
        sentMessageBody = decoded['body'] as String?;
        return http.Response(jsonEncode({'event_id': '\$ev_sent_1'}), 200);
      }

      return http.Response('Not found', 404);
    });

    final client = MatrixSessionClient(
      homeserverUrl: 'https://verein.localhost',
      accessToken: 'mat-tok-secret',
      userId: '@vd_max:verein.localhost',
      deviceId: 'VDDEV01',
      httpClient: mockHttp,
    );
    final controller = ChatController(matrixClient: client);

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: MatrixChatScreen(controller: controller)),
      ),
    );
    await tester.pumpAndSettle();

    // Spaces are filtered out; announcements & encrypted team chat are grouped cleanly
    expect(find.text('Ankündigungen'), findsOneWidget);
    expect(find.text('Team-Chats (E2EE)'), findsOneWidget);
    expect(find.text('Basketball Ankündigungen'), findsOneWidget);
    expect(find.text('Basketball Team-Chat'), findsOneWidget);
    expect(find.text('TSV Musterstadt'), findsNothing);

    // Open read-only announcement room -> composer hidden, read-only banner visible
    await tester.tap(find.byKey(const Key('chat-room-tile-!ann:verein.localhost')));
    await tester.pumpAndSettle();
    expect(find.text('Halle heute ab 18 Uhr offen!'), findsOneWidget);
    expect(find.byKey(const Key('chat-readonly-banner')), findsOneWidget);
    expect(find.byKey(const Key('chat-message-input')), findsNothing);

    // Go back and open writable E2EE team chat -> send message
    await tester.tap(find.byKey(const Key('chat-back-btn')));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('chat-room-tile-!team:verein.localhost')));
    await tester.pumpAndSettle();
    expect(find.text('Ende-zu-Ende-verschlüsselt (E2EE)'), findsOneWidget);

    await tester.enterText(find.byKey(const Key('chat-message-input')), 'Bin gleich da!');
    await tester.tap(find.byKey(const Key('chat-send-btn')));
    await tester.pumpAndSettle();

    expect(sentMessageBody, 'Bin gleich da!');
    expect(find.text('Bin gleich da!'), findsOneWidget);
  });
}
