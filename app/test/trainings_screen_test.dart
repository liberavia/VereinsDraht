import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';

import 'package:vereinsdraht_app/core/api/api_client.dart';
import 'package:vereinsdraht_app/core/security/session_store.dart';
import 'package:vereinsdraht_app/core/theme/club_theme.dart';
import 'package:vereinsdraht_app/features/onboarding/onboarding_controller.dart';
import 'package:vereinsdraht_app/features/trainings/trainings_controller.dart';
import 'package:vereinsdraht_app/features/trainings/trainings_screen.dart';

StoredSession _authedSession() {
  return const StoredSession(
    serverBaseUrl: 'https://verein.localhost',
    accessToken: 'acc-1',
    refreshToken: 'ref-1',
    deviceId: 'dev-1',
    memberId: 'mem-1',
    displayName: 'Max Mustermann',
    email: 'max@verein.localhost',
    biometricLockEnabled: false,
  );
}

void main() {
  testWidgets('TrainingsScreen displays facility details, German wording, and optimistic 1-tap attendance', (
    tester,
  ) async {
    String? lastPutStatus;
    var failNextPut = false;

    final mockHttp = MockClient((request) async {
      if (request.url.path == '/api/v1/facilities') {
        return http.Response(
          jsonEncode([
            {
              'id': 'fac-1',
              'name': 'Sporthalle Nord',
              'address': 'Musterstraße 12, 12345 Musterstadt',
              'hall_section': 'Feld A',
              'maps_url': 'https://osm.org/go/abc',
            },
          ]),
          200,
        );
      }
      if (request.url.path == '/api/v1/trainings/sessions') {
        return http.Response(
          jsonEncode([
            {
              'id': 'sess-1',
              'division_id': 'div-1',
              'facility_id': 'fac-1',
              'title': 'Basketball Herren',
              'starts_at': '2026-12-31T18:00:00Z',
              'ends_at': '2026-12-31T19:30:00Z',
              'cancelled': false,
              'yes_count': 5,
              'no_count': 1,
              'maybe_count': 2,
            },
          ]),
          200,
        );
      }
      if (request.url.path == '/api/v1/trainings/sessions/sess-1/rsvp' &&
          request.method == 'PUT') {
        if (failNextPut) {
          return http.Response(jsonEncode({'detail': 'Server nicht erreichbar'}), 500);
        }
        final decoded = jsonDecode(request.body) as Map<String, dynamic>;
        lastPutStatus = decoded['status'] as String?;
        return http.Response(jsonEncode({'status': lastPutStatus}), 200);
      }
      return http.Response('Not found', 404);
    });

    final sessionController = AppSessionController(
      sessionStore: InMemorySessionStore(initialSession: _authedSession()),
      biometricGate: const LocalBiometricGate(available: false),
      themeController: ClubThemeController(),
      apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
    );
    await sessionController.initialize();

    final trainingsController = TrainingsController(sessionController: sessionController);

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: TrainingsScreen(controller: trainingsController),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // German wording (zero raw "RSVP" visible to members)
    expect(find.text('Trainings & Zu-/Absagen'), findsOneWidget);
    expect(find.textContaining('RSVP'), findsNothing);
    expect(find.textContaining('Sportstätte: Sporthalle Nord (Feld A)'), findsOneWidget);
    expect(find.text('Zusagen: 5'), findsOneWidget);

    // 1-Tap YES increments yes_count optimistically and sends PUT
    await tester.tap(find.byKey(const Key('training-btn-yes-sess-1')));
    await tester.pumpAndSettle();
    expect(lastPutStatus, 'YES');
    expect(find.text('Zusagen: 6'), findsOneWidget);

    // Failed PUT rolls back cleanly and displays German error banner
    failNextPut = true;
    await tester.tap(find.byKey(const Key('training-btn-no-sess-1')));
    await tester.pumpAndSettle();
    expect(find.text('Zusagen: 6'), findsOneWidget);
    expect(find.text('Absagen: 1'), findsOneWidget);
    expect(find.byKey(const Key('trainings-error-banner')), findsOneWidget);
  });
}
