import 'package:flutter/foundation.dart';

/// Semantic room grouping matching VereinsDraht's hybrid E2EE Matrix architecture.
enum MatrixRoomCategory {
  announcements('Ankündigungen'),
  teamChat('Team-Chats (E2EE)'),
  direct('Direktnachrichten');

  const MatrixRoomCategory(this.sectionLabel);

  final String sectionLabel;
}

/// Single chat message event rendered inside a Matrix room timeline.
@immutable
class MatrixChatMessage {
  const MatrixChatMessage({
    required this.eventId,
    required this.sender,
    required this.body,
    required this.timestamp,
    this.isEncrypted = false,
  });

  final String eventId;
  final String sender;
  final String body;
  final DateTime timestamp;
  final bool isEncrypted;
}

/// Summary and timeline for a joined Matrix room.
@immutable
class MatrixRoomSummary {
  const MatrixRoomSummary({
    required this.roomId,
    required this.name,
    required this.category,
    required this.isEncrypted,
    required this.canSend,
    required this.messages,
    this.canonicalAlias,
  });

  final String roomId;
  final String name;
  final String? canonicalAlias;
  final MatrixRoomCategory category;
  final bool isEncrypted;
  final bool canSend;
  final List<MatrixChatMessage> messages;

  MatrixRoomSummary appendMessage(MatrixChatMessage message) {
    if (messages.any((m) => m.eventId == message.eventId)) {
      return this;
    }
    return MatrixRoomSummary(
      roomId: roomId,
      name: name,
      canonicalAlias: canonicalAlias,
      category: category,
      isEncrypted: isEncrypted,
      canSend: canSend,
      messages: [...messages, message],
    );
  }
}

/// Parsed response from `GET /_matrix/client/v3/sync`.
@immutable
class MatrixSyncPayload {
  const MatrixSyncPayload({
    required this.nextBatch,
    required this.rooms,
  });

  final String nextBatch;
  final List<MatrixRoomSummary> rooms;
}
