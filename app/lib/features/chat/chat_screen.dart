import 'package:material_ui/material_ui.dart';

import 'chat_controller.dart';
import 'matrix_models.dart';

/// Passwordless Matrix chat tab supporting grouped rooms, E2EE badges, and read-only channels.
class MatrixChatScreen extends StatefulWidget {
  const MatrixChatScreen({
    super.key,
    required this.controller,
    this.autoSync = true,
  });

  final ChatController controller;
  final bool autoSync;

  @override
  State<MatrixChatScreen> createState() => _MatrixChatScreenState();
}

class _MatrixChatScreenState extends State<MatrixChatScreen> {
  final _messageInputController = TextEditingController();

  @override
  void initState() {
    super.initState();
    if (widget.autoSync && widget.controller.isConfigured) {
      widget.controller.syncRooms();
    }
  }

  @override
  void dispose() {
    _messageInputController.dispose();
    super.dispose();
  }

  Future<void> _handleSend() async {
    final text = _messageInputController.text;
    final ok = await widget.controller.sendMessage(text);
    if (ok) {
      _messageInputController.clear();
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.controller,
      builder: (context, _) {
        final controller = widget.controller;
        if (!controller.isConfigured) {
          return const Center(
            child: Padding(
              padding: EdgeInsets.all(24),
              child: Text(
                'Für dieses Konto ist noch keine Matrix-Sitzung aktiv. Bitte verbinde dich über '
                'deinen persönlichen Einladungs-QR-Code.',
                key: Key('chat-unconfigured-notice'),
                textAlign: TextAlign.center,
              ),
            ),
          );
        }

        final selected = controller.selectedRoom;
        if (selected != null) {
          return _buildRoomConversation(context, selected);
        }
        return _buildRoomList(context);
      },
    );
  }

  Widget _buildRoomList(BuildContext context) {
    final controller = widget.controller;
    final textTheme = Theme.of(context).textTheme;
    final colorScheme = Theme.of(context).colorScheme;

    return RefreshIndicator(
      onRefresh: controller.syncRooms,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Vereins-Chat',
                      style: textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      controller.offline
                          ? 'Offline — zum Aktualisieren herunterziehen'
                          : 'Passwortlos verbunden (${controller.matrixClient!.deviceId})',
                      key: const Key('chat-connection-status'),
                      style: textTheme.bodySmall?.copyWith(
                        color: controller.offline ? colorScheme.error : colorScheme.primary,
                      ),
                    ),
                  ],
                ),
              ),
              IconButton(
                key: const Key('chat-sync-btn'),
                tooltip: 'Aktualisieren',
                onPressed: controller.syncing ? null : controller.syncRooms,
                icon: const Icon(Icons.sync),
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (controller.error != null) ...[
            Card(
              color: colorScheme.errorContainer,
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Text(
                  controller.error!,
                  key: const Key('chat-error-banner'),
                  style: TextStyle(color: colorScheme.onErrorContainer),
                ),
              ),
            ),
            const SizedBox(height: 12),
          ],
          if (controller.syncing && controller.rooms.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 48),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (controller.rooms.isEmpty)
            const Card(
              child: Padding(
                padding: EdgeInsets.all(20),
                child: Text(
                  'Noch keine Vereinsräume synchronisiert.',
                  key: Key('chat-empty-state'),
                ),
              ),
            )
          else
            for (final category in MatrixRoomCategory.values) ...[
              if (controller.rooms.any((r) => r.category == category)) ...[
                Padding(
                  padding: const EdgeInsets.only(top: 12, bottom: 6),
                  child: Text(
                    category.sectionLabel,
                    style: textTheme.titleSmall?.copyWith(fontWeight: FontWeight.bold),
                  ),
                ),
                for (final room in controller.rooms.where((r) => r.category == category))
                  Card(
                    child: ListTile(
                      key: Key('chat-room-tile-${room.roomId}'),
                      leading: Icon(
                        room.category == MatrixRoomCategory.announcements
                            ? Icons.campaign_outlined
                            : room.isEncrypted
                                ? Icons.lock_outline
                                : Icons.forum_outlined,
                      ),
                      title: Text(room.name),
                      subtitle: Text(
                        room.messages.isNotEmpty
                            ? room.messages.last.body
                            : (room.isEncrypted
                                ? 'Ende-zu-Ende-verschlüsselt'
                                : 'Keine Nachrichten'),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => controller.selectRoom(room.roomId),
                    ),
                  ),
              ],
            ],
        ],
      ),
    );
  }

  Widget _buildRoomConversation(BuildContext context, MatrixRoomSummary room) {
    final controller = widget.controller;
    final colorScheme = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;

    return Column(
      children: [
        Material(
          color: colorScheme.surfaceContainerLow,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
            child: Row(
              children: [
                IconButton(
                  key: const Key('chat-back-btn'),
                  onPressed: () => controller.selectRoom(null),
                  icon: const Icon(Icons.arrow_back),
                ),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        room.name,
                        style: textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                      ),
                      if (room.isEncrypted)
                        Text(
                          'Ende-zu-Ende-verschlüsselt (E2EE)',
                          style: textTheme.labelSmall?.copyWith(color: colorScheme.primary),
                        ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
        Expanded(
          child: room.messages.isEmpty
              ? const Center(child: Text('Noch keine Nachrichten in diesem Raum.'))
              : ListView.builder(
                  padding: const EdgeInsets.all(16),
                  itemCount: room.messages.length,
                  itemBuilder: (context, idx) {
                    final msg = room.messages[idx];
                    return Padding(
                      padding: const EdgeInsets.only(bottom: 10),
                      child: Card(
                        child: Padding(
                          padding: const EdgeInsets.all(12),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                msg.sender,
                                style: textTheme.labelSmall?.copyWith(fontWeight: FontWeight.bold),
                              ),
                              const SizedBox(height: 4),
                              Text(msg.body),
                            ],
                          ),
                        ),
                      ),
                    );
                  },
                ),
        ),
        if (room.canSend)
          Padding(
            padding: const EdgeInsets.all(12),
            child: Row(
              children: [
                Expanded(
                  child: TextField(
                    key: const Key('chat-message-input'),
                    controller: _messageInputController,
                    decoration: const InputDecoration(
                      hintText: 'Nachricht schreiben…',
                    ),
                    onSubmitted: (_) => _handleSend(),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton.icon(
                  key: const Key('chat-send-btn'),
                  onPressed: controller.sending ? null : _handleSend,
                  icon: const Icon(Icons.send, size: 18),
                  label: const Text('Senden'),
                ),
              ],
            ),
          )
        else
          Container(
            key: const Key('chat-readonly-banner'),
            width: double.infinity,
            padding: const EdgeInsets.all(12),
            color: colorScheme.surfaceContainerHighest,
            child: const Text(
              'Nur Trainer, Abteilungsleiter und Vorstand können in diesem Ankündigungsraum '
              'schreiben.',
              textAlign: TextAlign.center,
            ),
          ),
      ],
    );
  }
}
