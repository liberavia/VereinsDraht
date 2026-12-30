import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:vereinsdraht_app/core/api/api_client.dart';
import 'package:vereinsdraht_app/core/security/session_store.dart';
import 'package:vereinsdraht_app/features/push/wakeup_push_service.dart';

StoredSession _makeSession({String accessToken = 'acc_1', String refreshToken = 'ref_1'}) {
  return StoredSession(
    serverBaseUrl: 'https://verein.example.org',
    accessToken: accessToken,
    refreshToken: refreshToken,
    deviceId: 'dev_01',
    memberId: 'mem_01',
    displayName: 'Erika Muster',
    email: 'erika@verein.example.org',
  );
}

void main() {
  group('WakeupPushService (#55)', () {
    test('registers and unregisters anonymous pushkey with backend', () async {
      final calls = <String>[];
      var session = _makeSession();

      final mockHttp = MockClient((req) async {
        calls.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/v1/push/subscriptions') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          expect(body['pushkey'], 'pk_android_01');
          expect(body['platform'], 'fcm');
          return http.Response(jsonEncode({'id': 'sub_1', ...body}), 201);
        }
        if (req.method == 'DELETE' && req.url.path == '/api/v1/push/subscriptions/pk_android_01') {
          return http.Response('', 204);
        }
        return http.Response('Not Found', 404);
      });

      final service = WakeupPushService(
        apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
        sessionProvider: () => session,
        onSessionUpdated: (updated) async => session = updated,
        presenter: InMemoryNotificationPresenter(),
      );

      final registered = await service.registerDevice(
        pushkey: 'pk_android_01',
        platform: 'fcm',
        deviceLabel: 'Pixel 9',
      );
      expect(registered, isTrue);
      expect(service.registeredPushkey, 'pk_android_01');

      await service.unregisterDevice();
      expect(service.registeredPushkey, isNull);
      expect(calls, [
        'POST /api/v1/push/subscriptions',
        'DELETE /api/v1/push/subscriptions/pk_android_01',
      ]);
    });

    test('resolves opaque event_id over TLS and renders local [Ja]/[Nein] notification', () async {
      var session = _makeSession();
      final presenter = InMemoryNotificationPresenter();

      final mockHttp = MockClient((req) async {
        if (req.method == 'GET' && req.url.path == '/api/v1/push/events/evt_wakeup_42') {
          expect(req.headers['Authorization'], 'Bearer acc_1');
          return http.Response(
            jsonEncode({
              'event_id': 'evt_wakeup_42',
              'event_type': 'training_reminder',
              'training_session_id': 'sess_99',
              'title': 'Trainingserinnerung: Basketball Herren',
              'body': 'Start: 18:30 in Sporthalle Nord. Bist du dabei?',
              'actions': ['rsvp_yes', 'rsvp_no'],
            }),
            200,
          );
        }
        return http.Response('Not Found', 404);
      });

      final service = WakeupPushService(
        apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
        sessionProvider: () => session,
        onSessionUpdated: (updated) async => session = updated,
        presenter: presenter,
      );

      final shown = await service.handleWakeupMessage({
        'notification': {
          'event_id': 'evt_wakeup_42',
          'type': 'training_reminder',
        },
      });

      expect(shown, isNotNull);
      expect(presenter.shown, hasLength(1));
      expect(shown!.title, 'Trainingserinnerung: Basketball Herren');
      expect(shown.trainingSessionId, 'sess_99');
      expect(shown.actions.map((a) => '${a.id}:${a.label}').toList(), [
        'rsvp_yes:Ja',
        'rsvp_no:Nein',
      ]);
    });

    test('dispatches [Ja] and [Nein] interactive actions to training RSVP API & cancels notification',
        () async {
      var session = _makeSession();
      final presenter = InMemoryNotificationPresenter();
      final submittedStatuses = <String>[];

      final mockHttp = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/v1/trainings/sessions/sess_99/rsvp') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          submittedStatuses.add(body['status'] as String);
          return http.Response(jsonEncode({'status': body['status']}), 200);
        }
        return http.Response('Not Found', 404);
      });

      final service = WakeupPushService(
        apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
        sessionProvider: () => session,
        onSessionUpdated: (updated) async => session = updated,
        presenter: presenter,
      );

      final yesResult = await service.handleNotificationAction(
        actionId: 'rsvp_yes',
        trainingSessionId: 'sess_99',
        notificationId: 'vd_evt_evt_wakeup_42',
      );
      expect(yesResult, 'YES');
      expect(presenter.cancelledIds, ['vd_evt_evt_wakeup_42']);

      final noResult = await service.handleNotificationAction(
        actionId: 'rsvp_no',
        trainingSessionId: 'sess_99',
      );
      expect(noResult, 'NO');
      expect(submittedStatuses, ['YES', 'NO']);
    });

    test('silently rotates expired access token during wake-up event resolution', () async {
      var session = _makeSession(accessToken: 'expired_acc', refreshToken: 'ref_valid');
      final presenter = InMemoryNotificationPresenter();

      final mockHttp = MockClient((req) async {
        if (req.url.path == '/api/v1/push/events/evt_rot') {
          if (req.headers['Authorization'] == 'Bearer expired_acc') {
            return http.Response(jsonEncode({'detail': 'Expired'}), 401);
          }
          expect(req.headers['Authorization'], 'Bearer fresh_acc');
          return http.Response(
            jsonEncode({
              'event_id': 'evt_rot',
              'event_type': 'training_updated',
              'training_session_id': 'sess_100',
              'title': 'Hallenwechsel',
              'body': 'Heute in Halle Süd.',
              'actions': ['rsvp_yes', 'rsvp_no'],
            }),
            200,
          );
        }
        if (req.url.path == '/api/v1/auth/refresh') {
          return http.Response(
            jsonEncode({
              'access_token': 'fresh_acc',
              'refresh_token': 'ref_rotated',
              'device_id': 'dev_01',
            }),
            200,
          );
        }
        return http.Response('Not Found', 404);
      });

      final service = WakeupPushService(
        apiClient: VereinsDrahtApiClient(httpClient: mockHttp),
        sessionProvider: () => session,
        onSessionUpdated: (updated) async => session = updated,
        presenter: presenter,
      );

      final result = await service.handleWakeupMessage({'event_id': 'evt_rot'});
      expect(result, isNotNull);
      expect(result!.title, 'Hallenwechsel');
      expect(session.accessToken, 'fresh_acc');
      expect(session.refreshToken, 'ref_rotated');
    });

    test('ignores malformed wake-up payloads without event_id', () async {
      var session = _makeSession();
      final presenter = InMemoryNotificationPresenter();
      final service = WakeupPushService(
        apiClient: VereinsDrahtApiClient(
          httpClient: MockClient((_) async => throw StateError('must not call network')),
        ),
        sessionProvider: () => session,
        onSessionUpdated: (updated) async => session = updated,
        presenter: presenter,
      );

      expect(await service.handleWakeupMessage(const {}), isNull);
      expect(presenter.shown, isEmpty);
    });
  });
}
