import '../../core/api/api_client.dart';
import '../../core/security/session_store.dart';

/// Interactive action button shown on a local notification (e.g. `[Ja]` / `[Nein]`).
class LocalNotificationAction {
  const LocalNotificationAction({
    required this.id,
    required this.label,
  });

  final String id;
  final String label;
}

/// Locally rendered notification built strictly after fetching event details from the club server.
class LocalNotificationPayload {
  const LocalNotificationPayload({
    required this.id,
    required this.eventId,
    required this.eventType,
    required this.title,
    required this.body,
    this.trainingSessionId,
    this.actions = const <LocalNotificationAction>[],
  });

  final String id;
  final String eventId;
  final String eventType;
  final String title;
  final String body;
  final String? trainingSessionId;
  final List<LocalNotificationAction> actions;
}

/// Platform abstraction for showing/cancelling local interactive notifications.
abstract class LocalNotificationPresenter {
  Future<void> show(LocalNotificationPayload notification);
  Future<void> cancel(String notificationId);
}

/// In-memory presenter used on platforms without native push UI and in automated tests.
class InMemoryNotificationPresenter implements LocalNotificationPresenter {
  final List<LocalNotificationPayload> shown = <LocalNotificationPayload>[];
  final List<String> cancelledIds = <String>[];

  @override
  Future<void> show(LocalNotificationPayload notification) async {
    shown.add(notification);
  }

  @override
  Future<void> cancel(String notificationId) async {
    cancelledIds.add(notificationId);
  }
}

/// Parsed zero-payload wake-up signal received from FCM / APNs / UnifiedPush.
class WakeupSignal {
  const WakeupSignal({
    required this.eventId,
    this.eventType,
  });

  /// Extract strictly opaque identifiers (`event_id`, optional `type`) from a raw push map.
  static WakeupSignal? tryParse(Map<String, dynamic> rawPayload) {
    final nested = rawPayload['notification'];
    final source = nested is Map<String, dynamic> ? nested : rawPayload;
    final rawEventId = source['event_id'];
    if (rawEventId is! String || rawEventId.trim().isEmpty) {
      return null;
    }
    final rawType = source['type'] ?? source['event_type'];
    return WakeupSignal(
      eventId: rawEventId.trim(),
      eventType: rawType is String && rawType.trim().isNotEmpty ? rawType.trim() : null,
    );
  }

  final String eventId;
  final String? eventType;
}

/// Coordinates anonymous pushkey registration, TLS event resolution, and `[Ja]`/`[Nein]` actions.
class WakeupPushService {
  WakeupPushService({
    required this.apiClient,
    required this.sessionProvider,
    required this.onSessionUpdated,
    required this.presenter,
  });

  final VereinsDrahtApiClient apiClient;
  final StoredSession? Function() sessionProvider;
  final Future<void> Function(StoredSession updated) onSessionUpdated;
  final LocalNotificationPresenter presenter;

  String? _registeredPushkey;
  String? get registeredPushkey => _registeredPushkey;

  /// Register an anonymous device pushkey with the club backend.
  Future<bool> registerDevice({
    required String pushkey,
    String appId = 'org.vereinsdraht.app',
    String platform = 'fcm',
    String? deviceLabel,
  }) async {
    final session = sessionProvider();
    if (session == null || pushkey.trim().isEmpty) {
      return false;
    }
    final updated = await apiClient.registerPushSubscription(
      session: session,
      pushkey: pushkey.trim(),
      appId: appId,
      platform: platform,
      deviceLabel: deviceLabel,
    );
    await onSessionUpdated(updated);
    _registeredPushkey = pushkey.trim();
    return true;
  }

  /// Unregister the active device pushkey (e.g. on logout).
  Future<void> unregisterDevice([String? pushkeyOverride]) async {
    final session = sessionProvider();
    final key = (pushkeyOverride ?? _registeredPushkey)?.trim();
    if (session == null || key == null || key.isEmpty) {
      return;
    }
    final updated = await apiClient.unregisterPushSubscription(
      session: session,
      pushkey: key,
    );
    await onSessionUpdated(updated);
    if (_registeredPushkey == key) {
      _registeredPushkey = null;
    }
  }

  /// Handle an incoming zero-payload wake-up signal by fetching the event over TLS.
  Future<LocalNotificationPayload?> handleWakeupMessage(Map<String, dynamic> rawPayload) async {
    final signal = WakeupSignal.tryParse(rawPayload);
    final session = sessionProvider();
    if (signal == null || session == null) {
      return null;
    }

    final (eventJson, updatedSession) = await apiClient.fetchPushEvent(
      session: session,
      eventId: signal.eventId,
    );
    await onSessionUpdated(updatedSession);

    final rawActions = eventJson['actions'];
    final mappedActions = <LocalNotificationAction>[];
    if (rawActions is List) {
      for (final item in rawActions) {
        if (item == 'rsvp_yes') {
          mappedActions.add(const LocalNotificationAction(id: 'rsvp_yes', label: 'Ja'));
        } else if (item == 'rsvp_no') {
          mappedActions.add(const LocalNotificationAction(id: 'rsvp_no', label: 'Nein'));
        } else if (item == 'rsvp_maybe') {
          mappedActions.add(const LocalNotificationAction(id: 'rsvp_maybe', label: 'Vielleicht'));
        }
      }
    }

    final notification = LocalNotificationPayload(
      id: 'vd_evt_${signal.eventId}',
      eventId: (eventJson['event_id'] as String?) ?? signal.eventId,
      eventType: (eventJson['event_type'] as String?) ?? signal.eventType ?? 'notification',
      title: (eventJson['title'] as String?) ?? 'VereinsDraht',
      body: (eventJson['body'] as String?) ?? '',
      trainingSessionId: eventJson['training_session_id'] as String?,
      actions: mappedActions,
    );
    await presenter.show(notification);
    return notification;
  }

  /// Dispatch an interactive `[Ja]` / `[Nein]` notification action directly to the RSVP API.
  Future<String?> handleNotificationAction({
    required String actionId,
    required String trainingSessionId,
    String? notificationId,
  }) async {
    final session = sessionProvider();
    if (session == null) {
      return null;
    }

    final String? rsvpStatus;
    switch (actionId) {
      case 'rsvp_yes':
        rsvpStatus = 'YES';
      case 'rsvp_no':
        rsvpStatus = 'NO';
      case 'rsvp_maybe':
        rsvpStatus = 'MAYBE';
      default:
        return null;
    }

    final updatedSession = await apiClient.submitTrainingRsvp(
      session: session,
      trainingSessionId: trainingSessionId,
      rsvpStatus: rsvpStatus,
    );
    await onSessionUpdated(updatedSession);

    if (notificationId != null && notificationId.isNotEmpty) {
      await presenter.cancel(notificationId);
    }
    return rsvpStatus;
  }
}
