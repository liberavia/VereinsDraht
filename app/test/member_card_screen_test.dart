import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:vereinsdraht_app/core/api/api_client.dart';
import 'package:vereinsdraht_app/core/security/session_store.dart';
import 'package:vereinsdraht_app/core/theme/club_theme.dart';
import 'package:vereinsdraht_app/features/card/member_card_cache.dart';
import 'package:vereinsdraht_app/features/card/member_card_screen.dart';
import 'package:vereinsdraht_app/features/onboarding/onboarding_controller.dart';

StoredSession _testSession() {
  return const StoredSession(
    serverBaseUrl: 'https://verein.example.org',
    accessToken: 'acc_card_1',
    refreshToken: 'ref_card_1',
    deviceId: 'dev_card_1',
    memberId: 'mem_card_1',
    displayName: 'Erika Muster',
    email: 'erika@verein.example.org',
  );
}

void main() {
  group('MemberCardScreen (#57)', () {
    testWidgets('fetches SD-JWT card, caches locally, renders QR & supports selective disclosure',
        (tester) async {
      final mockHttp = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/v1/member-card/issue') {
          return http.Response(
            jsonEncode({
              'sd_jwt': 'eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJ1cm46MSJ9.c2ln~disc1~',
              'issuer_did': 'did:web:verein.example.org',
              'key_id': 'did:web:verein.example.org#key-1',
              'credential_id': 'card_abc123',
              'issued_at': '2026-12-30T18:00:00Z',
              'expires_at': '2027-01-29T18:00:00Z',
              'club_name': 'TSV Musterstadt',
              'primary_color': '#1e40af',
              'secondary_color': '#0f172a',
              'disclosed_claims': {
                'display_name': 'Erika Muster',
                'divisions': ['Basketball', 'Turnen'],
                'membership_status': 'ACTIVE',
                'club_name': 'TSV Musterstadt',
              },
              'card_template': {
                'accent_color': '#0f766e',
                'subtitle': 'Mitgliedsausweis 2027',
                'validity_notice': 'Nur gültig bei aktiver Mitgliedschaft.',
                'show_divisions': true,
                'show_member_id': true,
                'show_status_badge': true,
              },
            }),
            200,
          );
        }
        return http.Response('Not found', 404);
      });

      final sessionController = AppSessionController(
        sessionStore: InMemorySessionStore(initialSession: _testSession()),
        biometricGate: const LocalBiometricGate(),
        themeController: ClubThemeController(),
        apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
      );
      await sessionController.initialize();
      await sessionController.unlockWithBiometrics();

      final cache = InMemoryMemberCardCache();
      final cardController = MemberCardController(
        sessionController: sessionController,
        cache: cache,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: MemberCardScreen(controller: cardController),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('TSV Musterstadt'), findsOneWidget);
      expect(find.text('Mitgliedsausweis 2027'), findsOneWidget);
      expect(find.text('Erika Muster'), findsOneWidget);
      expect(find.text('Basketball'), findsOneWidget);
      expect(find.byKey(const Key('member-card-qr-widget')), findsOneWidget);
      expect(await cache.read(), isNotNull);

      // Toggle selective disclosure hides name/divisions on screen
      final toggle = find.byKey(const Key('member-card-minimal-toggle'));
      await tester.ensureVisible(toggle);
      await tester.tap(toggle);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('member-card-minimal-label')), findsOneWidget);
      expect(find.text('Erika Muster'), findsNothing);
    });

    testWidgets('falls back cleanly to cached SD-JWT card when offline', (tester) async {
      final offlineHttp = MockClient((_) async => throw http.ClientException('No network'));

      final sessionController = AppSessionController(
        sessionStore: InMemorySessionStore(initialSession: _testSession()),
        biometricGate: const LocalBiometricGate(),
        themeController: ClubThemeController(),
        apiClient: VereinsDrahtApiClient(httpClient: offlineHttp),
      );
      await sessionController.initialize();
      await sessionController.unlockWithBiometrics();

      final cache = InMemoryMemberCardCache(
        initial: CachedMemberCard(
          sdJwt: 'eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJ1cm46MSJ9.c2ln~disc_offline~',
          issuerDid: 'did:web:verein.example.org',
          credentialId: 'card_offline_01',
          issuedAt: DateTime.utc(2026, 12, 30),
          expiresAt: DateTime.utc(2027, 1, 29),
          clubName: 'TSV Offline',
          displayName: 'Erika Offline',
          divisions: const ['Handball'],
          membershipStatus: 'ACTIVE',
          template: const CardTemplate(),
        ),
      );

      final cardController = MemberCardController(
        sessionController: sessionController,
        cache: cache,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: MemberCardScreen(controller: cardController),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('member-card-offline-banner')), findsOneWidget);
      expect(find.text('TSV Offline'), findsOneWidget);
      expect(find.text('Erika Offline'), findsOneWidget);
      expect(find.byKey(const Key('member-card-qr-widget')), findsOneWidget);
    });
  });
}
