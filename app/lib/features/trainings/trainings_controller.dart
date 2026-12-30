import 'dart:convert';

import 'package:flutter/foundation.dart';

import '../../core/api/api_client.dart';
import '../onboarding/onboarding_controller.dart';
import 'training_models.dart';

/// Loads upcoming training sessions and manages optimistic 1-tap attendance updates.
class TrainingsController extends ChangeNotifier {
  TrainingsController({required this.sessionController});

  final AppSessionController sessionController;

  List<TrainingSessionItem> _sessions = const [];
  Map<String, FacilityInfo> _facilitiesById = const {};
  bool _loading = false;
  String? _error;
  final Set<String> _submittingSessionIds = <String>{};

  List<TrainingSessionItem> get sessions => _sessions;
  Map<String, FacilityInfo> get facilitiesById => _facilitiesById;
  bool get loading => _loading;
  String? get error => _error;
  bool isSubmitting(String sessionId) => _submittingSessionIds.contains(sessionId);

  FacilityInfo? facilityFor(TrainingSessionItem item) {
    final facilityId = item.facilityId;
    if (facilityId == null) {
      return null;
    }
    return _facilitiesById[facilityId];
  }

  /// Loads facilities and upcoming training sessions from the Companion API.
  Future<void> loadTrainings() async {
    final currentSession = sessionController.session;
    if (currentSession == null) {
      return;
    }
    _loading = true;
    _error = null;
    notifyListeners();

    try {
      final (facilitiesResp, sessionAfterFac) =
          await sessionController.apiClient.sendAuthenticated(
        session: currentSession,
        method: 'GET',
        path: '/api/v1/facilities',
      );
      final rawFacilities = jsonDecode(facilitiesResp.body);
      final facMap = <String, FacilityInfo>{};
      if (rawFacilities is List) {
        for (final entry in rawFacilities.whereType<Map<String, dynamic>>()) {
          final parsed = FacilityInfo.fromJson(entry);
          facMap[parsed.id] = parsed;
        }
      }

      final (sessionsResp, _) = await sessionController.apiClient.sendAuthenticated(
        session: sessionAfterFac,
        method: 'GET',
        path: '/api/v1/trainings/sessions',
      );
      final rawSessions = jsonDecode(sessionsResp.body);
      final loaded = rawSessions is List
          ? rawSessions
              .whereType<Map<String, dynamic>>()
              .map(TrainingSessionItem.fromJson)
              .toList(growable: false)
          : const <TrainingSessionItem>[];

      _facilitiesById = facMap;
      _sessions = loaded;
    } on ApiException catch (exc) {
      _error = exc.detail;
    } catch (exc) {
      _error = 'Trainingstermine konnten nicht geladen werden: $exc';
    } finally {
      _loading = false;
      notifyListeners();
    }
  }

  /// Applies an optimistic 1-tap attendance status and rolls back cleanly on API failure.
  Future<bool> submitAttendance({
    required String sessionId,
    required AttendanceStatus nextStatus,
  }) async {
    final currentSession = sessionController.session;
    if (currentSession == null) {
      return false;
    }

    final idx = _sessions.indexWhere((item) => item.id == sessionId);
    if (idx < 0) {
      return false;
    }
    final previous = _sessions[idx];
    if (previous.cancelled || previous.myStatus == nextStatus) {
      return false;
    }

    // Optimistic update
    final updatedList = List<TrainingSessionItem>.of(_sessions);
    updatedList[idx] = previous.withOptimisticStatus(nextStatus);
    _sessions = updatedList;
    _submittingSessionIds.add(sessionId);
    _error = null;
    notifyListeners();

    try {
      await sessionController.apiClient.sendAuthenticated(
        session: currentSession,
        method: 'PUT',
        path: '/api/v1/trainings/sessions/${Uri.encodeComponent(sessionId)}/rsvp',
        jsonBody: {'status': nextStatus.apiValue},
      );
      return true;
    } on ApiException catch (exc) {
      _rollback(sessionId, previous, 'Rückmeldung konnte nicht gespeichert werden: ${exc.detail}');
      return false;
    } catch (_) {
      _rollback(
        sessionId,
        previous,
        'Rückmeldung konnte nicht gespeichert werden. Bitte später erneut versuchen.',
      );
      return false;
    } finally {
      _submittingSessionIds.remove(sessionId);
      notifyListeners();
    }
  }

  void _rollback(String sessionId, TrainingSessionItem previous, String message) {
    final idx = _sessions.indexWhere((item) => item.id == sessionId);
    if (idx >= 0) {
      final restored = List<TrainingSessionItem>.of(_sessions);
      restored[idx] = previous;
      _sessions = restored;
    }
    _error = message;
  }
}
