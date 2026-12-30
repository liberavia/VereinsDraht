import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';

import 'package:vereinsdraht_app/app.dart';
import 'package:vereinsdraht_app/core/api/api_client.dart';
import 'package:vereinsdraht_app/core/qr/qr_link_parser.dart';
import 'package:vereinsdraht_app/core/security/session_store.dart';
import 'package:vereinsdraht_app/core/theme/club_theme.dart';
import 'package:vereinsdraht_app/features/onboarding/onboarding_controller.dart';

StoredSession _sampleSession({
  String accessToken = 'acc-1',
  String refreshToken = 'ref-1',
  bool biometricLockEnabled = true,
}) {
  return StoredSession(
    serverBaseUrl: 'https://verein.localhost',
    accessToken: accessToken,
    refreshToken: refreshToken,
    deviceId: 'dev-1',
    memberId: 'mem-1',
    displayName: 'Max Mustermann',
    email: 'max@verein.localhost',
    matrixUserId: '@vd_max:verein.localhost',
    matrixHomeserverUrl: 'https://matrix.verein.localhost',
    matrixAccessToken: 'mat-tok-1',
    matrixDeviceId: 'MATDEV1',
    biometricLockEnabled: biometricLockEnabled,
  );
}

void main() {
  group('QrLinkParser', () {
    test('parses personal invite, division join, and admin QR login payloads', () {
      final personal = QrLinkParser.parse(
        'https://verein.localhost/join?server=verein.localhost&token=inv_abc123',
      );
      expect(personal, isA<PersonalInviteQr>());
      expect((personal as PersonalInviteQr).serverBaseUrl, 'https://verein.localhost');
      expect(personal.inviteToken, 'inv_abc123');

      final division = QrLinkParser.parse(
        'http://localhost:8000/join?server=http%3A%2F%2Flocalhost%3A8000&code=join_xyz',
      );
      expect(division, isA<DivisionJoinQr>());
      expect((division as DivisionJoinQr).serverBaseUrl, 'http://localhost:8000');
      expect(division.joinCode, 'join_xyz');

      final adminQr = QrLinkParser.parse('vereinsdraht://qr-login?token=qr_tok_999');
      expect(adminQr, isA<AdminQrLoginPayload>());
      expect((adminQr as AdminQrLoginPayload).qrToken, 'qr_tok_999');
    });

    test('rejects blank and unsupported schemes', () {
      expect(() => QrLinkParser.parse('   '), throwsA(isA<QrParseException>()));
      expect(() => QrLinkParser.parse('javascript:alert(1)'), throwsA(isA<QrParseException>()));
      expect(
        () => QrLinkParser.parse('https://verein.localhost/join'),
        throwsA(isA<QrParseException>()),
      );
    });
  });

  group('VereinsDrahtApiClient silent refresh interceptor', () {
    test('silently rotates refresh token on 401 and retries original request', () async {
      var deviceCalls = 0;
      var refreshCalls = 0;
      StoredSession? rotatedSaved;

      final mockHttp = MockClient((request) async {
        if (request.url.path == '/api/v1/auth/devices') {
          deviceCalls += 1;
          if (request.headers['Authorization'] == 'Bearer acc-expired') {
            return http.Response(jsonEncode({'detail': 'Expired'}), 401);
          }
          expect(request.headers['Authorization'], 'Bearer acc-fresh');
          return http.Response(jsonEncode(const []), 200);
        }
        if (request.url.path == '/api/v1/auth/refresh') {
          refreshCalls += 1;
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          expect(body['refresh_token'], 'ref-1');
          return http.Response(
            jsonEncode({
              'access_token': 'acc-fresh',
              'refresh_token': 'ref-2',
              'device_id': 'dev-1',
            }),
            200,
          );
        }
        return http.Response('Not found', 404);
      });

      final client = VereinsDrahtApiClient(
        httpClient: mockHttp,
        onSessionRotated: (updated) async => rotatedSaved = updated,
      );

      final (devices, updated) = await client.fetchDevices(
        _sampleSession(accessToken: 'acc-expired'),
      );

      expect(devices, isEmpty);
      expect(deviceCalls, 2);
      expect(refreshCalls, 1);
      expect(updated.accessToken, 'acc-fresh');
      expect(updated.refreshToken, 'ref-2');
      expect(rotatedSaved?.refreshToken, 'ref-2');
    });

    test('triggers onSessionRevoked when refresh token is rejected with 401', () async {
      var revokedCalled = false;

      final mockHttp = MockClient((request) async {
        return http.Response(jsonEncode({'detail': 'Revoked'}), 401);
      });

      final client = VereinsDrahtApiClient(
        httpClient: mockHttp,
        onSessionRevoked: () async => revokedCalled = true,
      );

      await expectLater(
        () => client.fetchDevices(_sampleSession(accessToken: 'acc-old')),
        throwsA(isA<ApiException>()),
      );
      expect(revokedCalled, isTrue);
    });
  });

  group('OnboardingScreen & BiometricLockScreen widgets', () {
    testWidgets('loads .well-known branding, enforces DSGVO consent, and activates personal invite', (
      tester,
    ) async {
      final mockHttp = MockClient((request) async {
        if (request.url.path == '/.well-known/vereinsdraht.json') {
          return http.Response(
            jsonEncode({
              'club_name': 'TSV Musterstadt',
              'branding': {
                'primary_color': '#15803D',
                'secondary_color': '#0F172A',
                'gdpr_controller_notice': 'TSV Musterstadt e.V. Vorstand',
              },
            }),
            200,
          );
        }
        if (request.url.path == '/api/v1/onboarding/activate') {
          return http.Response(
            jsonEncode({
              'access_token': 'acc-new',
              'refresh_token': 'ref-new',
              'device_id': 'dev-new',
              'matrix_user_id': '@vd_max:verein.localhost',
              'matrix_homeserver_url': 'https://verein.localhost',
              'matrix_access_token': 'mat-new',
              'matrix_device_id': 'MATDEVNEW',
              'member': {
                'id': 'mem-1',
                'display_name': 'Max Mustermann',
                'email': 'max@verein.localhost',
              },
            }),
            200,
          );
        }
        return http.Response('Not found', 404);
      });

      final store = InMemorySessionStore();
      final themeController = ClubThemeController();
      final sessionController = AppSessionController(
        sessionStore: store,
        biometricGate: const LocalBiometricGate(),
        themeController: themeController,
        apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
      );
      await sessionController.initialize();

      await tester.pumpWidget(
        VereinsDrahtApp(
          themeController: themeController,
          sessionController: sessionController,
        ),
      );

      await tester.enterText(
        find.byKey(const Key('onboarding-qr-input')),
        'https://verein.localhost/join?server=verein.localhost&token=inv_secret_1',
      );
      await tester.tap(find.byKey(const Key('onboarding-load-club-btn')));
      await tester.pumpAndSettle();

      // Branding & DSGVO notice loaded dynamically
      expect(find.text('TSV Musterstadt'), findsWidgets);
      expect(find.textContaining('TSV Musterstadt e.V. Vorstand'), findsOneWidget);

      // Activate button disabled until DSGVO checkbox ticked
      final activateBtn = tester.widget<FilledButton>(
        find.byKey(const Key('onboarding-activate-btn')),
      );
      expect(activateBtn.onPressed, isNull);

      await tester.ensureVisible(find.byKey(const Key('onboarding-gdpr-checkbox')));
      await tester.tap(find.byKey(const Key('onboarding-gdpr-checkbox')));
      await tester.pumpAndSettle();

      await tester.ensureVisible(find.byKey(const Key('onboarding-activate-btn')));
      await tester.tap(find.byKey(const Key('onboarding-activate-btn')));
      await tester.pumpAndSettle();

      // Now authenticated with stored session including Matrix credentials
      expect(find.byKey(const Key('authenticated-welcome-text')), findsOneWidget);
      final saved = await store.readSession();
      expect(saved?.accessToken, 'acc-new');
      expect(saved?.refreshToken, 'ref-new');
      expect(saved?.matrixAccessToken, 'mat-new');
    });

    testWidgets('locks restored session behind BiometricLockScreen and unlocks cleanly', (
      tester,
    ) async {
      final store = InMemorySessionStore(initialSession: _sampleSession());
      final themeController = ClubThemeController();
      final sessionController = AppSessionController(
        sessionStore: store,
        biometricGate: const LocalBiometricGate(available: true, succeed: true),
        themeController: themeController,
        apiClient: VereinsDrahtApiClient(
          httpClient: MockClient((_) async => http.Response('{}', 503)),
        ),
      );
      await sessionController.initialize();

      await tester.pumpWidget(
        VereinsDrahtApp(
          themeController: themeController,
          sessionController: sessionController,
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('biometric-unlock-btn')), findsOneWidget);
      await tester.tap(find.byKey(const Key('biometric-unlock-btn')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('authenticated-welcome-text')), findsOneWidget);
    });
  });
}
