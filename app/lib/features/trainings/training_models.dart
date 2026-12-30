import 'package:flutter/foundation.dart';

/// Member response for a training session (`YES` / `MAYBE` / `NO`).
enum AttendanceStatus {
  yes('YES', 'Zusage'),
  maybe('MAYBE', 'Vielleicht'),
  no('NO', 'Absage');

  const AttendanceStatus(this.apiValue, this.label);

  final String apiValue;
  final String label;

  static AttendanceStatus? fromApi(String? raw) {
    if (raw == null) {
      return null;
    }
    for (final value in AttendanceStatus.values) {
      if (value.apiValue == raw.toUpperCase()) {
        return value;
      }
    }
    return null;
  }
}

/// Sports facility master data returned by `GET /api/v1/facilities`.
@immutable
class FacilityInfo {
  const FacilityInfo({
    required this.id,
    required this.name,
    required this.address,
    this.hallSection,
    this.mapsUrl,
    this.notes,
  });

  factory FacilityInfo.fromJson(Map<String, dynamic> json) {
    return FacilityInfo(
      id: json['id'] as String,
      name: json['name'] as String,
      address: json['address'] as String,
      hallSection: json['hall_section'] as String?,
      mapsUrl: json['maps_url'] as String?,
      notes: json['notes'] as String?,
    );
  }

  final String id;
  final String name;
  final String address;
  final String? hallSection;
  final String? mapsUrl;
  final String? notes;

  String get displayLabel {
    final section = hallSection?.trim();
    if (section != null && section.isNotEmpty) {
      return '$name ($section)';
    }
    return name;
  }
}

/// Materialized training session with live participant counts.
@immutable
class TrainingSessionItem {
  const TrainingSessionItem({
    required this.id,
    required this.divisionId,
    required this.title,
    required this.startsAt,
    required this.endsAt,
    required this.cancelled,
    required this.yesCount,
    required this.noCount,
    required this.maybeCount,
    this.facilityId,
    this.myStatus,
  });

  factory TrainingSessionItem.fromJson(Map<String, dynamic> json) {
    return TrainingSessionItem(
      id: json['id'] as String,
      divisionId: json['division_id'] as String,
      facilityId: json['facility_id'] as String?,
      title: json['title'] as String,
      startsAt: DateTime.parse(json['starts_at'] as String),
      endsAt: DateTime.parse(json['ends_at'] as String),
      cancelled: json['cancelled'] as bool? ?? false,
      yesCount: (json['yes_count'] as num?)?.toInt() ?? 0,
      noCount: (json['no_count'] as num?)?.toInt() ?? 0,
      maybeCount: (json['maybe_count'] as num?)?.toInt() ?? 0,
      myStatus: AttendanceStatus.fromApi(json['my_status'] as String?),
    );
  }

  final String id;
  final String divisionId;
  final String? facilityId;
  final String title;
  final DateTime startsAt;
  final DateTime endsAt;
  final bool cancelled;
  final int yesCount;
  final int noCount;
  final int maybeCount;
  final AttendanceStatus? myStatus;

  /// Computes optimistic local counts when the member changes their response.
  TrainingSessionItem withOptimisticStatus(AttendanceStatus next) {
    if (myStatus == next) {
      return this;
    }
    var nextYes = yesCount;
    var nextMaybe = maybeCount;
    var nextNo = noCount;

    switch (myStatus) {
      case AttendanceStatus.yes:
        if (nextYes > 0) nextYes -= 1;
      case AttendanceStatus.maybe:
        if (nextMaybe > 0) nextMaybe -= 1;
      case AttendanceStatus.no:
        if (nextNo > 0) nextNo -= 1;
      case null:
        break;
    }

    switch (next) {
      case AttendanceStatus.yes:
        nextYes += 1;
      case AttendanceStatus.maybe:
        nextMaybe += 1;
      case AttendanceStatus.no:
        nextNo += 1;
    }

    return TrainingSessionItem(
      id: id,
      divisionId: divisionId,
      facilityId: facilityId,
      title: title,
      startsAt: startsAt,
      endsAt: endsAt,
      cancelled: cancelled,
      yesCount: nextYes,
      noCount: nextNo,
      maybeCount: nextMaybe,
      myStatus: next,
    );
  }
}
