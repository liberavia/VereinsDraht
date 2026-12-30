import 'dart:convert';

import 'package:http/http.dart' as http;

import '../security/session_store.dart';
import '../theme/club_theme.dart';

/// Error raised when the VereinsDraht Companion API returns a non-2xx response.
class ApiException implements Exception {
  const ApiException({
    required this.statusCode,
    required this.detail,
  });

  final int statusCode;
  final String detail;

  @override
  String toString() => 'ApiException($statusCode): $detail';
}

/// Public club discovery response from `/.well-known/vereinsdraht.json`.
class ClubDiscoveryDocument {
  const ClubDiscoveryDocument({
    required this.serverBaseUrl,
    required this.branding,
    this.matrixHomeserverUrl,
  });

  final String serverBaseUrl;
  final ClubBranding branding;
  final String? matrixHomeserverUrl;
}

/// Active mobile device session item from `GET /api/v1/auth/devices`.
class DeviceSessionInfo {
  const DeviceSessionInfo({
    required this.deviceId,
    required this.createdAt,
    required this.lastUsedAt,
    required this.expiresAt,
    required this.current,
    this.deviceName,
  });

  factory DeviceSessionInfo.fromJson(Map<String, dynamic> json) {
    return DeviceSessionInfo(
      deviceId: json['device_id'] as String,
      deviceName: json['device_name'] as String?,
      createdAt: DateTime.parse(json['created_at'] as String),
      lastUsedAt: DateTime.parse(json['last_used_at'] as String),
      expiresAt: DateTime.parse(json['expires_at'] as String),
      current: json['current'] as bool? ?? false,
    );
  }

  final String deviceId;
  final String? deviceName;
  final DateTime createdAt;
  final DateTime lastUsedAt;
  final DateTime expiresAt;
  final bool current;
}

/// Authenticated Companion API client with automatic silent refresh-token rotation (#36).
class VereinsDrahtApiClient {
  VereinsDrahtApiClient({
    http.Client? httpClient,
    this.onSessionRotated,
    this.onSessionRevoked,
  })  : _httpClient = httpClient ?? http.Client(),
        _ownsClient = httpClient == null;

  final http.Client _httpClient;
  final bool _ownsClient;
  final Future<void> Function(StoredSession updated)? onSessionRotated;
  final Future<void> Function()? onSessionRevoked;

  void close() {
    if (_ownsClient) {
      _httpClient.close();
    }
  }

  String _normalizeBase(String serverBaseUrl) => serverBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');

  /// Fetch public club branding & endpoints from `/.well-known/vereinsdraht.json`.
  Future<ClubDiscoveryDocument> fetchWellKnown(String serverBaseUrl) async {
    final base = _normalizeBase(serverBaseUrl);
    final resp = await _httpClient.get(
      Uri.parse('$base/.well-known/vereinsdraht.json'),
      headers: const {'Accept': 'application/json'},
    );
    final data = _decodeJsonMap(resp);
    final matrix = data['matrix'];
    final matrixUrl = matrix is Map<String, dynamic> ? matrix['homeserver_url'] as String? : null;
    return ClubDiscoveryDocument(
      serverBaseUrl: base,
      branding: ClubBranding.fromJson(data),
      matrixHomeserverUrl: matrixUrl,
    );
  }

  /// Exchange a personal invite QR token for mobile session + passwordless Matrix tokens.
  Future<StoredSession> activatePersonalInvite({
    required String serverBaseUrl,
    required String inviteToken,
    String deviceName = 'VereinsDraht Mobile',
  }) async {
    final base = _normalizeBase(serverBaseUrl);
    final resp = await _httpClient.post(
      Uri.parse('$base/api/v1/onboarding/activate'),
      headers: const {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      },
      body: jsonEncode({
        'token': inviteToken,
        'device_name': deviceName,
      }),
    );
    final data = _decodeJsonMap(resp);
    final member = data['member'] as Map<String, dynamic>;
    return StoredSession(
      serverBaseUrl: base,
      accessToken: data['access_token'] as String,
      refreshToken: data['refresh_token'] as String,
      deviceId: data['device_id'] as String,
      memberId: member['id'] as String,
      displayName: member['display_name'] as String,
      email: member['email'] as String,
      matrixUserId: data['matrix_user_id'] as String?,
      matrixHomeserverUrl: data['matrix_homeserver_url'] as String?,
      matrixAccessToken: data['matrix_access_token'] as String?,
      matrixDeviceId: data['matrix_device_id'] as String?,
    );
  }

  /// Request a 6-digit email OTP using a division self-join QR code.
  Future<void> requestDivisionJoinOtp({
    required String serverBaseUrl,
    required String joinCode,
    required String email,
    required String displayName,
  }) async {
    final base = _normalizeBase(serverBaseUrl);
    final resp = await _httpClient.post(
      Uri.parse('$base/api/v1/join/request-otp'),
      headers: const {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      },
      body: jsonEncode({
        'join_code': joinCode,
        'email': email.trim(),
        'display_name': displayName.trim(),
      }),
    );
    _ensureSuccess(resp);
  }

  /// Verify a 6-digit email OTP and create a PENDING_APPROVAL membership request.
  Future<Map<String, dynamic>> verifyDivisionJoinOtp({
    required String serverBaseUrl,
    required String joinCode,
    required String email,
    required String otp,
    required String displayName,
  }) async {
    final base = _normalizeBase(serverBaseUrl);
    final resp = await _httpClient.post(
      Uri.parse('$base/api/v1/join/verify-otp'),
      headers: const {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      },
      body: jsonEncode({
        'join_code': joinCode,
        'email': email.trim(),
        'otp': otp.trim(),
        'display_name': displayName.trim(),
      }),
    );
    return _decodeJsonMap(resp);
  }

  /// Rotate a refresh token atomically via `POST /api/v1/auth/refresh`.
  Future<StoredSession> refreshSession(StoredSession current) async {
    final base = _normalizeBase(current.serverBaseUrl);
    final resp = await _httpClient.post(
      Uri.parse('$base/api/v1/auth/refresh'),
      headers: const {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      },
      body: jsonEncode({'refresh_token': current.refreshToken}),
    );
    final data = _decodeJsonMap(resp);
    return current.copyWith(
      accessToken: data['access_token'] as String,
      refreshToken: data['refresh_token'] as String,
      deviceId: data['device_id'] as String? ?? current.deviceId,
    );
  }

  /// Sends an authenticated HTTP request and silently rotates tokens once on HTTP 401.
  Future<(http.Response, StoredSession)> sendAuthenticated({
    required StoredSession session,
    required String method,
    required String path,
    Map<String, String>? queryParameters,
    Object? jsonBody,
  }) async {
    var activeSession = session;
    var response = await _rawAuthedRequest(
      session: activeSession,
      method: method,
      path: path,
      queryParameters: queryParameters,
      jsonBody: jsonBody,
    );

    if (response.statusCode == 401 && activeSession.refreshToken.isNotEmpty) {
      try {
        activeSession = await refreshSession(activeSession);
        if (onSessionRotated != null) {
          await onSessionRotated!(activeSession);
        }
      } on ApiException {
        if (onSessionRevoked != null) {
          await onSessionRevoked!();
        }
        rethrow;
      }

      response = await _rawAuthedRequest(
        session: activeSession,
        method: method,
        path: path,
        queryParameters: queryParameters,
        jsonBody: jsonBody,
      );
    }

    _ensureSuccess(response);
    return (response, activeSession);
  }

  /// Approve a desktop Admin-UI QR login challenge from this authenticated mobile device.
  Future<StoredSession> approveAdminQrLogin({
    required StoredSession session,
    required String qrToken,
  }) async {
    final (_, updated) = await sendAuthenticated(
      session: session,
      method: 'POST',
      path: '/api/v1/auth/qr/approve',
      jsonBody: {'qr_token': qrToken},
    );
    return updated;
  }

  /// List active mobile device sessions for the authenticated member.
  Future<(List<DeviceSessionInfo>, StoredSession)> fetchDevices(StoredSession session) async {
    final (resp, updated) = await sendAuthenticated(
      session: session,
      method: 'GET',
      path: '/api/v1/auth/devices',
    );
    final raw = jsonDecode(resp.body);
    if (raw is! List) {
      return (const <DeviceSessionInfo>[], updated);
    }
    final items = raw
        .whereType<Map<String, dynamic>>()
        .map(DeviceSessionInfo.fromJson)
        .toList(growable: false);
    return (items, updated);
  }

  /// Revoke all tokens of a single mobile device.
  Future<StoredSession> revokeDevice({
    required StoredSession session,
    required String deviceId,
  }) async {
    final (_, updated) = await sendAuthenticated(
      session: session,
      method: 'DELETE',
      path: '/api/v1/auth/devices/${Uri.encodeComponent(deviceId)}',
    );
    return updated;
  }

  /// Register an anonymous pushkey for zero-payload wake-up notifications (#54/#55).
  Future<StoredSession> registerPushSubscription({
    required StoredSession session,
    required String pushkey,
    String appId = 'org.vereinsdraht.app',
    String platform = 'fcm',
    String? deviceLabel,
  }) async {
    final (_, updated) = await sendAuthenticated(
      session: session,
      method: 'POST',
      path: '/api/v1/push/subscriptions',
      jsonBody: {
        'pushkey': pushkey,
        'app_id': appId,
        'platform': platform,
        if (deviceLabel != null && deviceLabel.isNotEmpty) 'device_label': deviceLabel,
      },
    );
    return updated;
  }

  /// Remove a previously registered anonymous pushkey.
  Future<StoredSession> unregisterPushSubscription({
    required StoredSession session,
    required String pushkey,
  }) async {
    final (_, updated) = await sendAuthenticated(
      session: session,
      method: 'DELETE',
      path: '/api/v1/push/subscriptions/${Uri.encodeComponent(pushkey)}',
    );
    return updated;
  }

  /// Resolve an opaque wake-up event_id directly from the club server over TLS.
  Future<(Map<String, dynamic>, StoredSession)> fetchPushEvent({
    required StoredSession session,
    required String eventId,
  }) async {
    final (resp, updated) = await sendAuthenticated(
      session: session,
      method: 'GET',
      path: '/api/v1/push/events/${Uri.encodeComponent(eventId)}',
    );
    return (_decodeJsonMap(resp), updated);
  }

  /// Submit a training RSVP (`YES`, `NO`, or `MAYBE`) directly from the app or notification action.
  Future<StoredSession> submitTrainingRsvp({
    required StoredSession session,
    required String trainingSessionId,
    required String rsvpStatus,
    String? note,
  }) async {
    final (_, updated) = await sendAuthenticated(
      session: session,
      method: 'POST',
      path: '/api/v1/trainings/sessions/${Uri.encodeComponent(trainingSessionId)}/rsvp',
      jsonBody: {
        'status': rsvpStatus,
        if (note != null && note.isNotEmpty) 'note': note,
      },
    );
    return updated;
  }

  /// Issue or refresh the member's offline-verifiable EdDSA SD-JWT club card (#56/#57).
  Future<(Map<String, dynamic>, StoredSession)> issueMemberCard(StoredSession session) async {
    final (resp, updated) = await sendAuthenticated(
      session: session,
      method: 'POST',
      path: '/api/v1/member-card/issue',
    );
    return (_decodeJsonMap(resp), updated);
  }

  /// Log out the current device session and its refresh token family.
  Future<void> logout(StoredSession session) async {
    try {
      await _rawAuthedRequest(
        session: session,
        method: 'POST',
        path: '/api/v1/auth/logout',
      );
    } catch (_) {
      // Best-effort remote revocation; local session is always wiped.
    }
  }

  Future<http.Response> _rawAuthedRequest({
    required StoredSession session,
    required String method,
    required String path,
    Map<String, String>? queryParameters,
    Object? jsonBody,
  }) async {
    final base = _normalizeBase(session.serverBaseUrl);
    final uri = Uri.parse('$base$path').replace(queryParameters: queryParameters);
    final headers = <String, String>{
      'Authorization': 'Bearer ${session.accessToken}',
      'Accept': 'application/json',
      if (jsonBody != null) 'Content-Type': 'application/json',
    };
    final encodedBody = jsonBody != null ? jsonEncode(jsonBody) : null;

    switch (method.toUpperCase()) {
      case 'GET':
        return _httpClient.get(uri, headers: headers);
      case 'POST':
        return _httpClient.post(uri, headers: headers, body: encodedBody);
      case 'PUT':
        return _httpClient.put(uri, headers: headers, body: encodedBody);
      case 'PATCH':
        return _httpClient.patch(uri, headers: headers, body: encodedBody);
      case 'DELETE':
        return _httpClient.delete(uri, headers: headers, body: encodedBody);
      default:
        throw ArgumentError.value(method, 'method', 'Unsupported HTTP method');
    }
  }

  void _ensureSuccess(http.Response resp) {
    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      return;
    }
    var detail = 'Anfrage fehlgeschlagen (HTTP ${resp.statusCode})';
    if (resp.body.isNotEmpty) {
      try {
        final decoded = jsonDecode(resp.body);
        if (decoded is Map<String, dynamic> && decoded['detail'] is String) {
          detail = decoded['detail'] as String;
        }
      } catch (_) {
        // Keep fallback message
      }
    }
    throw ApiException(statusCode: resp.statusCode, detail: detail);
  }

  Map<String, dynamic> _decodeJsonMap(http.Response resp) {
    _ensureSuccess(resp);
    if (resp.body.isEmpty) {
      return const <String, dynamic>{};
    }
    final decoded = jsonDecode(resp.body);
    if (decoded is Map<String, dynamic>) {
      return decoded;
    }
    throw const ApiException(statusCode: 502, detail: 'Unerwartetes Antwortformat vom Server.');
  }
}
