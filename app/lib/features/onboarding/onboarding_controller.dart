import 'package:flutter/foundation.dart';

import '../../core/api/api_client.dart';
import '../../core/security/session_store.dart';
import '../../core/theme/club_theme.dart';

enum AppAuthStatus {
  loading,
  unauthenticated,
  locked,
  authenticated,
}

/// Central session & biometric-lock controller for the VereinsDraht mobile client.
class AppSessionController extends ChangeNotifier {
  AppSessionController({
    required this.sessionStore,
    required this.biometricGate,
    required this.themeController,
    VereinsDrahtApiClient? apiClient,
  }) {
    _apiClient = apiClient ??
        VereinsDrahtApiClient(
          onSessionRotated: handleSessionUpdated,
          onSessionRevoked: clearLocalSession,
        );
  }

  final SecureSessionStore sessionStore;
  final BiometricGate biometricGate;
  final ClubThemeController themeController;
  late final VereinsDrahtApiClient _apiClient;

  AppAuthStatus _status = AppAuthStatus.loading;
  StoredSession? _session;
  String? _lockError;

  AppAuthStatus get status => _status;
  StoredSession? get session => _session;
  String? get lockError => _lockError;
  VereinsDrahtApiClient get apiClient => _apiClient;

  /// Restores an existing device session from secure storage and applies biometric lock if enabled.
  Future<void> initialize() async {
    _status = AppAuthStatus.loading;
    _lockError = null;
    notifyListeners();

    final saved = await sessionStore.readSession();
    if (saved == null) {
      _session = null;
      _status = AppAuthStatus.unauthenticated;
      notifyListeners();
      return;
    }

    _session = saved;
    try {
      final discovery = await _apiClient.fetchWellKnown(saved.serverBaseUrl);
      themeController.updateBranding(discovery.branding);
    } catch (_) {
      // Offline startup remains functional with cached defaults.
    }

    final biometricAvailable = await biometricGate.isAvailable();
    if (saved.biometricLockEnabled && biometricAvailable) {
      _status = AppAuthStatus.locked;
    } else {
      _status = AppAuthStatus.authenticated;
    }
    notifyListeners();
  }

  /// Unlocks a locked session via device biometrics (Fingerprint / Face ID).
  Future<bool> unlockWithBiometrics() async {
    _lockError = null;
    notifyListeners();

    final ok = await biometricGate.authenticate(
      reason: 'Mit Fingerabdruck oder Face ID bei ${themeController.branding.clubName} anmelden',
    );
    if (ok) {
      _status = AppAuthStatus.authenticated;
      notifyListeners();
      return true;
    }

    _lockError = 'Biometrische Entsperrung abgebrochen oder fehlgeschlagen.';
    notifyListeners();
    return false;
  }

  /// Stores a newly activated session and enters the authenticated app shell.
  Future<void> completeOnboarding(StoredSession session) async {
    _session = session;
    await sessionStore.writeSession(session);
    _status = AppAuthStatus.authenticated;
    _lockError = null;
    notifyListeners();
  }

  /// Persists rotated access/refresh tokens seamlessly.
  Future<void> handleSessionUpdated(StoredSession updated) async {
    _session = updated;
    await sessionStore.writeSession(updated);
    notifyListeners();
  }

  /// Toggles biometric lock preference for subsequent app launches.
  Future<void> setBiometricLockEnabled(bool enabled) async {
    final current = _session;
    if (current == null) {
      return;
    }
    final updated = current.copyWith(biometricLockEnabled: enabled);
    await handleSessionUpdated(updated);
  }

  /// Revokes remote session best-effort and wipes all local tokens.
  Future<void> logout() async {
    final current = _session;
    if (current != null) {
      await _apiClient.logout(current);
    }
    await clearLocalSession();
  }

  /// Wipes local session state (e.g. after remote revocation or replay detection).
  Future<void> clearLocalSession() async {
    await sessionStore.clearSession();
    _session = null;
    _status = AppAuthStatus.unauthenticated;
    _lockError = null;
    notifyListeners();
  }
}
