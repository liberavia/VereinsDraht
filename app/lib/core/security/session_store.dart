import 'dart:convert';

import 'package:flutter/foundation.dart';

/// Persisted mobile device session (Companion API + passwordless Matrix credentials).
@immutable
class StoredSession {
  const StoredSession({
    required this.serverBaseUrl,
    required this.accessToken,
    required this.refreshToken,
    required this.deviceId,
    required this.memberId,
    required this.displayName,
    required this.email,
    this.matrixUserId,
    this.matrixHomeserverUrl,
    this.matrixAccessToken,
    this.matrixDeviceId,
    this.biometricLockEnabled = true,
  });

  factory StoredSession.fromJson(Map<String, dynamic> json) {
    return StoredSession(
      serverBaseUrl: json['server_base_url'] as String,
      accessToken: json['access_token'] as String,
      refreshToken: json['refresh_token'] as String,
      deviceId: json['device_id'] as String,
      memberId: json['member_id'] as String,
      displayName: json['display_name'] as String,
      email: json['email'] as String,
      matrixUserId: json['matrix_user_id'] as String?,
      matrixHomeserverUrl: json['matrix_homeserver_url'] as String?,
      matrixAccessToken: json['matrix_access_token'] as String?,
      matrixDeviceId: json['matrix_device_id'] as String?,
      biometricLockEnabled: json['biometric_lock_enabled'] as bool? ?? true,
    );
  }

  final String serverBaseUrl;
  final String accessToken;
  final String refreshToken;
  final String deviceId;
  final String memberId;
  final String displayName;
  final String email;
  final String? matrixUserId;
  final String? matrixHomeserverUrl;
  final String? matrixAccessToken;
  final String? matrixDeviceId;
  final bool biometricLockEnabled;

  StoredSession copyWith({
    String? accessToken,
    String? refreshToken,
    String? deviceId,
    String? displayName,
    bool? biometricLockEnabled,
  }) {
    return StoredSession(
      serverBaseUrl: serverBaseUrl,
      accessToken: accessToken ?? this.accessToken,
      refreshToken: refreshToken ?? this.refreshToken,
      deviceId: deviceId ?? this.deviceId,
      memberId: memberId,
      displayName: displayName ?? this.displayName,
      email: email,
      matrixUserId: matrixUserId,
      matrixHomeserverUrl: matrixHomeserverUrl,
      matrixAccessToken: matrixAccessToken,
      matrixDeviceId: matrixDeviceId,
      biometricLockEnabled: biometricLockEnabled ?? this.biometricLockEnabled,
    );
  }

  Map<String, dynamic> toJson() {
    return {
      'server_base_url': serverBaseUrl,
      'access_token': accessToken,
      'refresh_token': refreshToken,
      'device_id': deviceId,
      'member_id': memberId,
      'display_name': displayName,
      'email': email,
      'matrix_user_id': matrixUserId,
      'matrix_homeserver_url': matrixHomeserverUrl,
      'matrix_access_token': matrixAccessToken,
      'matrix_device_id': matrixDeviceId,
      'biometric_lock_enabled': biometricLockEnabled,
    };
  }

  String toJsonString() => jsonEncode(toJson());
}

/// Hardware-backed token storage contract (Android Keystore / iOS Keychain / memory test double).
abstract interface class SecureSessionStore {
  Future<StoredSession?> readSession();
  Future<void> writeSession(StoredSession session);
  Future<void> clearSession();
}

/// Default in-memory secure store (safe for Web PWA sessions & deterministic widget tests).
class InMemorySessionStore implements SecureSessionStore {
  InMemorySessionStore({StoredSession? initialSession}) : _session = initialSession;

  StoredSession? _session;

  @override
  Future<StoredSession?> readSession() async => _session;

  @override
  Future<void> writeSession(StoredSession session) async {
    _session = session;
  }

  @override
  Future<void> clearSession() async {
    _session = null;
  }
}

/// Platform biometric gate abstraction (Fingerprint / Face ID / device credential).
abstract interface class BiometricGate {
  Future<bool> isAvailable();
  Future<bool> authenticate({required String reason});
}

/// Default biometric gate suitable for tests and non-biometric Web environments.
class LocalBiometricGate implements BiometricGate {
  const LocalBiometricGate({this.available = true, this.succeed = true});

  final bool available;
  final bool succeed;

  @override
  Future<bool> isAvailable() async => available;

  @override
  Future<bool> authenticate({required String reason}) async => succeed;
}
