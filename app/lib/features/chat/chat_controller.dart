import 'package:flutter/foundation.dart';

import 'matrix_client.dart';
import 'matrix_models.dart';

/// State controller for passwordless Matrix rooms and message sending.
class ChatController extends ChangeNotifier {
  ChatController({
    required this.matrixClient,
  });

  final MatrixSessionClient? matrixClient;

  List<MatrixRoomSummary> _rooms = const [];
  String? _selectedRoomId;
  String? _nextBatch;
  bool _syncing = false;
  bool _sending = false;
  bool _offline = false;
  String? _error;

  List<MatrixRoomSummary> get rooms => _rooms;
  String? get selectedRoomId => _selectedRoomId;
  bool get syncing => _syncing;
  bool get sending => _sending;
  bool get offline => _offline;
  String? get error => _error;
  bool get isConfigured => matrixClient != null;

  MatrixRoomSummary? get selectedRoom {
    if (_selectedRoomId == null) {
      return null;
    }
    for (final room in _rooms) {
      if (room.roomId == _selectedRoomId) {
        return room;
      }
    }
    return null;
  }

  void selectRoom(String? roomId) {
    _selectedRoomId = roomId;
    _error = null;
    notifyListeners();
  }

  /// Sync joined rooms from the Matrix homeserver without any password prompt.
  Future<void> syncRooms() async {
    final client = matrixClient;
    if (client == null) {
      return;
    }
    _syncing = true;
    _error = null;
    notifyListeners();

    try {
      final payload = await client.sync(since: _nextBatch);
      _nextBatch = payload.nextBatch;
      _offline = false;

      if (_rooms.isEmpty) {
        _rooms = payload.rooms;
      } else {
        final mergedById = <String, MatrixRoomSummary>{
          for (final existing in _rooms) existing.roomId: existing,
        };
        for (final incoming in payload.rooms) {
          final existing = mergedById[incoming.roomId];
          if (existing == null) {
            mergedById[incoming.roomId] = incoming;
          } else {
            var updated = existing;
            for (final msg in incoming.messages) {
              updated = updated.appendMessage(msg);
            }
            mergedById[incoming.roomId] = updated;
          }
        }
        final list = mergedById.values.toList()
          ..sort((a, b) {
            final catCmp = a.category.index.compareTo(b.category.index);
            return catCmp != 0 ? catCmp : a.name.toLowerCase().compareTo(b.name.toLowerCase());
          });
        _rooms = list;
      }
    } on MatrixApiException catch (exc) {
      _offline = true;
      _error = exc.detail;
    } catch (_) {
      _offline = true;
      _error = 'Verbindung zum Matrix-Server fehlgeschlagen (Offline).';
    } finally {
      _syncing = false;
      notifyListeners();
    }
  }

  /// Sends a text message to the currently selected room.
  Future<bool> sendMessage(String rawText) async {
    final client = matrixClient;
    final room = selectedRoom;
    final body = rawText.trim();
    if (client == null || room == null || !room.canSend || body.isEmpty) {
      return false;
    }

    _sending = true;
    _error = null;
    notifyListeners();

    try {
      final eventId = await client.sendTextMessage(roomId: room.roomId, body: body);
      final sent = MatrixChatMessage(
        eventId: eventId,
        sender: client.userId,
        body: body,
        timestamp: DateTime.now().toUtc(),
      );
      _rooms = _rooms
          .map((item) => item.roomId == room.roomId ? item.appendMessage(sent) : item)
          .toList(growable: false);
      _offline = false;
      return true;
    } on MatrixApiException catch (exc) {
      _error = exc.detail;
      return false;
    } catch (_) {
      _offline = true;
      _error = 'Nachricht konnte nicht gesendet werden (Offline).';
      return false;
    } finally {
      _sending = false;
      notifyListeners();
    }
  }
}
