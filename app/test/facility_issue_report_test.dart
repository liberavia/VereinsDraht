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

void main() {
  testWidgets('TrainingsScreen opens facility defect report dialog and posts to /api/v1/facility-issues', (
    tester,
  ) async {
    Map<String, dynamic>? postedIssue;

    final mockHttp = MockClient((request) async {
      if (request.url.path == '/api/v1/facilities') {
        return http.Response(
          jsonEncode([
            {
              'id': 'fac-1',
              'name': 'Sporthalle Nord',
              'address': 'Musterstraße 12',
              'hall_section': 'Feld A',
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
              'yes_count': 4,
              'no_count': 0,
              'maybe_count': 0,
            },
          ]),
          200,
        );
      }
      if (request.url.path == '/api/v1/facility-issues' && request.method == 'POST') {
        postedIssue = jsonDecode(request.body) as Map<String, dynamic>;
        return http.Response(jsonEncode({'id': 'iss-99', ...postedIssue!}), 201);
      }
      return http.Response('Not found', 404);
    });

    final sessionController = AppSessionController(
      sessionStore: InMemorySessionStore(
        initialSession: const StoredSession(
          serverBaseUrl: 'https://verein.localhost',
          accessToken: 'acc-1',
          refreshToken: 'ref-1',
          deviceId: 'dev-1',
          memberId: 'mem-1',
          displayName: 'Lukas Trainer',
          email: 'coach@verein.localhost',
          biometricLockEnabled: false,
        ),
      ),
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

    await tester.tap(find.byKey(const Key('training-report-issue-btn-sess-1')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('facility-issue-dialog')), findsOneWidget);

    await tester.enterText(
      find.byKey(const Key('facility-issue-title-input')),
      'Hallenboden rutschig',
    );
    await tester.enterText(
      find.byKey(const Key('facility-issue-desc-input')),
      'Wasserfleck unter dem Nordkorb.',
    );
    await tester.tap(find.byKey(const Key('facility-issue-submit-btn')));
    await tester.pumpAndSettle();

    expect(postedIssue?['facility_id'], 'fac-1');
    expect(postedIssue?['title'], 'Hallenboden rutschig');
    expect(find.byKey(const Key('facility-issue-dialog')), findsNothing);
    expect(find.textContaining('Mangel wurde gemeldet'), findsOneWidget);
  });
}
