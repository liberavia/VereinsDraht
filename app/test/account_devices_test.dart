import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';

import 'package:vereinsdraht_app/core/api/api_client.dart';
import 'package:vereinsdraht_app/core/security/session_store.dart';
import 'package:vereinsdraht_app/core/theme/club_theme.dart';
import 'package:vereinsdraht_app/features/account/account_devices_screen.dart';
import 'package:vereinsdraht_app/features/onboarding/onboarding_controller.dart';

StoredSession _makeSession() {
  return const StoredSession(
    serverBaseUrl: 'https://verein.localhost',
    accessToken: 'acc-1',
    refreshToken: 'ref-1',
    deviceId: 'dev-current',
    memberId: 'mem-1',
    displayName: 'Sabine Vorstand',
    email: 'vorstand@verein.localhost',
    matrixUserId: '@vd_vorstand:verein.localhost',
    biometricLockEnabled: true,
  );
}

void main() {
  testWidgets('AccountDevicesScreen approves desktop Admin QR login and revokes remote devices', (
    tester,
  ) async {
    String? approvedQrToken;
    String? revokedDeviceId;

    final mockHttp = MockClient((request) async {
      if (request.url.path == '/api/v1/auth/devices' && request.method == 'GET') {
        return http.Response(
          jsonEncode([
            {
              'device_id': 'dev-current',
              'device_name': 'Pixel 9',
              'created_at': '2026-12-29T10:00:00Z',
              'last_used_at': '2026-12-30T10:00:00Z',
              'expires_at': '2027-06-28T10:00:00Z',
              'current': true,
            },
            {
              'device_id': 'dev-tablet',
              'device_name': 'Vereins-Tablet',
              'created_at': '2026-12-20T10:00:00Z',
              'last_used_at': '2026-12-28T10:00:00Z',
              'expires_at': '2027-06-20T10:00:00Z',
              'current': false,
            },
          ]),
          200,
        );
      }
      if (request.url.path == '/api/v1/auth/qr/approve' && request.method == 'POST') {
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        approvedQrToken = body['qr_token'] as String?;
        return http.Response(jsonEncode({'status': 'approved'}), 200);
      }
      if (request.url.path == '/api/v1/auth/devices/dev-tablet' && request.method == 'DELETE') {
        revokedDeviceId = 'dev-tablet';
        return http.Response('', 204);
      }
      return http.Response('Not found', 404);
    });

    final store = InMemorySessionStore(initialSession: _makeSession());
    final sessionController = AppSessionController(
      sessionStore: store,
      biometricGate: const LocalBiometricGate(available: false),
      themeController: ClubThemeController(),
      apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
    );
    await sessionController.initialize();

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: AccountDevicesScreen(sessionController: sessionController),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // 1. Both devices listed
    expect(find.text('Pixel 9'), findsOneWidget);
    expect(find.text('Vereins-Tablet'), findsOneWidget);

    // 2. Enter Admin QR login payload -> confirmation dialog -> approve
    await tester.enterText(
      find.byKey(const Key('admin-qr-input')),
      'vereinsdraht://qr-login?token=qr_desktop_secret_123456',
    );
    await tester.ensureVisible(find.byKey(const Key('admin-qr-submit-btn')));
    await tester.tap(find.byKey(const Key('admin-qr-submit-btn')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('admin-qr-confirm-dialog')), findsOneWidget);
    await tester.tap(find.byKey(const Key('admin-qr-confirm-btn')));
    await tester.pumpAndSettle();

    expect(approvedQrToken, 'qr_desktop_secret_123456');
    expect(find.byKey(const Key('account-status-banner')), findsOneWidget);

    // 3. Revoke secondary tablet session
    await tester.ensureVisible(find.byKey(const Key('device-revoke-btn-dev-tablet')));
    await tester.tap(find.byKey(const Key('device-revoke-btn-dev-tablet')));
    await tester.pumpAndSettle();

    expect(revokedDeviceId, 'dev-tablet');
    expect(find.text('Vereins-Tablet'), findsNothing);
    expect(find.text('Pixel 9'), findsOneWidget);
  });
}
