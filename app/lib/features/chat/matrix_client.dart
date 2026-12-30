import 'dart:convert';

import 'package:http/http.dart' as http;

import 'matrix_models.dart';

/// Error raised when a Matrix Client-Server API request fails.
class MatrixApiException implements Exception {
  const MatrixApiException({
    required this.statusCode,
    required this.detail,
  });

  final int statusCode;
  final String detail;

  @override
  String toString() => 'MatrixApiException($statusCode): $detail';
}

/// Passwordless Matrix CS API v3 client initialized from `matrix_access_token` (#37).
class MatrixSessionClient {
  MatrixSessionClient({
    required String homeserverUrl,
    required this.accessToken,
    required this.userId,
    required this.deviceId,
    http.Client? httpClient,
  })  : homeserverUrl = homeserverUrl.trim().replaceAll(RegExp(r'/+$'), ''),
        _httpClient = httpClient ?? http.Client(),
        _ownsClient = httpClient == null;

  final String homeserverUrl;
  final String accessToken;
  final String userId;
  final String deviceId;
  final http.Client _httpClient;
  final bool _ownsClient;
  int _txnCounter = 0;

  void close() {
    if (_ownsClient) {
      _httpClient.close();
    }
  }

  /// Sync joined rooms, power levels, encryption state, and recent timeline events.
  Future<MatrixSyncPayload> sync({String? since}) async {
    final query = <String, String>{
      'timeout': '0',
      if (since != null && since.isNotEmpty) 'since': since,
    };
    final uri = Uri.parse('$homeserverUrl/_matrix/client/v3/sync').replace(queryParameters: query);
    final resp = await _httpClient.get(
      uri,
      headers: {
        'Authorization': 'Bearer $accessToken',
        'Accept': 'application/json',
      },
    );
    final data = _decodeJsonMap(resp);
    final nextBatch = (data['next_batch'] as String?) ?? since ?? '';

    final roomsBlock = data['rooms'];
    final joined = roomsBlock is Map<String, dynamic> && roomsBlock['join'] is Map<String, dynamic>
        ? roomsBlock['join'] as Map<String, dynamic>
        : const <String, dynamic>{};

    final parsedRooms = <MatrixRoomSummary>[];
    for (final entry in joined.entries) {
      final roomId = entry.key;
      final roomData = entry.value;
      if (roomData is! Map<String, dynamic>) {
        continue;
      }
      final summary = _parseJoinedRoom(roomId, roomData);
      if (summary != null) {
        parsedRooms.add(summary);
      }
    }

    parsedRooms.sort((a, b) {
      final catCmp = a.category.index.compareTo(b.category.index);
      return catCmp != 0 ? catCmp : a.name.toLowerCase().compareTo(b.name.toLowerCase());
    });

    return MatrixSyncPayload(nextBatch: nextBatch, rooms: parsedRooms);
  }

  /// Send a plain text message (`m.room.message`) into a joined Matrix room.
  Future<String> sendTextMessage({
    required String roomId,
    required String body,
  }) async {
    _txnCounter += 1;
    final txnId = 'vd_${DateTime.now().millisecondsSinceEpoch}_$_txnCounter';
    final encodedRoom = Uri.encodeComponent(roomId);
    final uri = Uri.parse(
      '$homeserverUrl/_matrix/client/v3/rooms/$encodedRoom/send/m.room.message/$txnId',
    );
    final resp = await _httpClient.put(
      uri,
      headers: {
        'Authorization': 'Bearer $accessToken',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      },
      body: jsonEncode({
        'msgtype': 'm.text',
        'body': body,
      }),
    );
    final data = _decodeJsonMap(resp);
    return (data['event_id'] as String?) ?? txnId;
  }

  MatrixRoomSummary? _parseJoinedRoom(String roomId, Map<String, dynamic> roomData) {
    final stateEvents = _extractEvents(roomData['state']);
    final timelineEvents = _extractEvents(roomData['timeline']);
    final allState = [...stateEvents, ...timelineEvents];

    String? roomName;
    String? canonicalAlias;
    var isSpace = false;
    var isEncrypted = false;
    var eventsDefault = 0;
    var usersDefault = 0;
    var userPowerLevel = 0;
    var hasExplicitUserLevel = false;

    for (final ev in allState) {
      final type = ev['type'] as String?;
      final content = ev['content'];
      if (content is! Map<String, dynamic>) {
        continue;
      }
      if (type == 'm.room.create' && content['type'] == 'm.space') {
        isSpace = true;
      } else if (type == 'm.room.name' && content['name'] is String) {
        roomName = (content['name'] as String).trim();
      } else if (type == 'm.room.canonical_alias' && content['alias'] is String) {
        canonicalAlias = (content['alias'] as String).trim();
      } else if (type == 'm.room.encryption') {
        isEncrypted = true;
      } else if (type == 'm.room.power_levels') {
        eventsDefault = (content['events_default'] as num?)?.toInt() ?? 0;
        usersDefault = (content['users_default'] as num?)?.toInt() ?? 0;
        final users = content['users'];
        if (users is Map<String, dynamic> && users[userId] is num) {
          userPowerLevel = (users[userId] as num).toInt();
          hasExplicitUserLevel = true;
        }
      }
    }

    if (isSpace) {
      return null;
    }

    final effectivePowerLevel = hasExplicitUserLevel ? userPowerLevel : usersDefault;
    final canSend = effectivePowerLevel >= eventsDefault;

    final category = _classifyRoom(canonicalAlias: canonicalAlias, name: roomName);

    final messages = <MatrixChatMessage>[];
    for (final ev in timelineEvents) {
      final type = ev['type'] as String?;
      final content = ev['content'];
      final eventId = ev['event_id'] as String?;
      final sender = ev['sender'] as String? ?? 'Unbekannt';
      final tsMs = (ev['origin_server_ts'] as num?)?.toInt();
      final ts = tsMs != null
          ? DateTime.fromMillisecondsSinceEpoch(tsMs, isUtc: true)
          : DateTime.now().toUtc();

      if (type == 'm.room.message' && content is Map<String, dynamic>) {
        final body = content['body'];
        if (body is String && body.trim().isNotEmpty) {
          messages.add(
            MatrixChatMessage(
              eventId: eventId ?? '${ts.millisecondsSinceEpoch}',
              sender: sender,
              body: body,
              timestamp: ts,
              isEncrypted: false,
            ),
          );
        }
      } else if (type == 'm.room.encrypted') {
        messages.add(
          MatrixChatMessage(
            eventId: eventId ?? '${ts.millisecondsSinceEpoch}',
            sender: sender,
            body: 'Ende-zu-Ende-verschlüsselte Nachricht',
            timestamp: ts,
            isEncrypted: true,
          ),
        );
      }
    }

    return MatrixRoomSummary(
      roomId: roomId,
      name: (roomName != null && roomName.isNotEmpty) ? roomName : (canonicalAlias ?? roomId),
      canonicalAlias: canonicalAlias,
      category: category,
      isEncrypted: isEncrypted,
      canSend: canSend,
      messages: messages,
    );
  }

  List<Map<String, dynamic>> _extractEvents(Object? container) {
    if (container is Map<String, dynamic> && container['events'] is List) {
      return (container['events'] as List)
          .whereType<Map<String, dynamic>>()
          .toList(growable: false);
    }
    return const <Map<String, dynamic>>[];
  }

  MatrixRoomCategory _classifyRoom({String? canonicalAlias, String? name}) {
    final aliasLower = (canonicalAlias ?? '').toLowerCase();
    final nameLower = (name ?? '').toLowerCase();
    if (aliasLower.contains('ankuendigungen') ||
        nameLower.contains('ankündigungen') ||
        nameLower.contains('ankuendigungen')) {
      return MatrixRoomCategory.announcements;
    }
    if (aliasLower.contains('team-chat') ||
        aliasLower.contains('hallenwart') ||
        nameLower.contains('team-chat')) {
      return MatrixRoomCategory.teamChat;
    }
    return MatrixRoomCategory.direct;
  }

  Map<String, dynamic> _decodeJsonMap(http.Response resp) {
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      var detail = 'Matrix-Anfrage fehlgeschlagen (HTTP ${resp.statusCode})';
      if (resp.body.isNotEmpty) {
        try {
          final parsed = jsonDecode(resp.body);
          if (parsed is Map<String, dynamic> && parsed['error'] is String) {
            detail = parsed['error'] as String;
          }
        } catch (_) {
          // Keep default detail
        }
      }
      throw MatrixApiException(statusCode: resp.statusCode, detail: detail);
    }
    if (resp.body.isEmpty) {
      return const <String, dynamic>{};
    }
    final decoded = jsonDecode(resp.body);
    return decoded is Map<String, dynamic> ? decoded : const <String, dynamic>{};
  }
}
