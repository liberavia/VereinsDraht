import 'package:material_ui/material_ui.dart';

import '../chat/chat_controller.dart';
import '../chat/chat_screen.dart';
import '../chat/matrix_client.dart';
import '../onboarding/onboarding_controller.dart';
import '../trainings/trainings_controller.dart';
import '../trainings/trainings_screen.dart';

/// Main authenticated bottom-navigation shell for the VereinsDraht Thin Client.
class HomeShell extends StatefulWidget {
  const HomeShell({
    super.key,
    required this.sessionController,
    this.trainingsController,
    this.chatController,
    this.chatTabBuilder,
    this.idCardTabBuilder,
    this.accountTabBuilder,
  });

  final AppSessionController sessionController;
  final TrainingsController? trainingsController;
  final ChatController? chatController;
  final WidgetBuilder? chatTabBuilder;
  final WidgetBuilder? idCardTabBuilder;
  final WidgetBuilder? accountTabBuilder;

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _selectedIndex = 0;
  late final TrainingsController _trainingsController;
  late final bool _ownsTrainingsController;
  late final ChatController _chatController;
  late final bool _ownsChatController;

  @override
  void initState() {
    super.initState();
    _ownsTrainingsController = widget.trainingsController == null;
    _trainingsController = widget.trainingsController ??
        TrainingsController(sessionController: widget.sessionController);

    _ownsChatController = widget.chatController == null;
    if (widget.chatController != null) {
      _chatController = widget.chatController!;
    } else {
      final session = widget.sessionController.session;
      final hasMatrix = session != null &&
          session.matrixHomeserverUrl != null &&
          session.matrixAccessToken != null &&
          session.matrixUserId != null &&
          session.matrixDeviceId != null;
      _chatController = ChatController(
        matrixClient: hasMatrix
            ? MatrixSessionClient(
                homeserverUrl: session.matrixHomeserverUrl!,
                accessToken: session.matrixAccessToken!,
                userId: session.matrixUserId!,
                deviceId: session.matrixDeviceId!,
              )
            : null,
      );
    }
  }

  @override
  void dispose() {
    if (_ownsTrainingsController) {
      _trainingsController.dispose();
    }
    if (_ownsChatController) {
      _chatController.matrixClient?.close();
      _chatController.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final branding = widget.sessionController.themeController.branding;
    final session = widget.sessionController.session;

    final tabs = <Widget>[
      TrainingsScreen(controller: _trainingsController),
      widget.chatTabBuilder?.call(context) ?? MatrixChatScreen(controller: _chatController),
      widget.idCardTabBuilder?.call(context) ??
          const _SectionPlaceholder(
            title: 'Vereinsausweis',
            subtitle: 'Dein offline-prüfbarer digitaler Vereinsausweis erscheint hier in Welle 5.',
          ),
      widget.accountTabBuilder?.call(context) ??
          Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    'Angemeldet als ${session?.displayName ?? 'Mitglied'}',
                  ),
                  const SizedBox(height: 12),
                  OutlinedButton.icon(
                    key: const Key('home-logout-btn'),
                    onPressed: widget.sessionController.logout,
                    icon: const Icon(Icons.logout),
                    label: const Text('Abmelden'),
                  ),
                ],
              ),
            ),
          ),
    ];

    return Scaffold(
      appBar: AppBar(
        title: Text(branding.clubName),
        actions: [
          if (session != null)
            Padding(
              padding: const EdgeInsets.only(right: 12),
              child: Center(
                child: Text(
                  session.displayName,
                  key: const Key('authenticated-welcome-text'),
                  style: Theme.of(context).textTheme.labelMedium,
                ),
              ),
            ),
        ],
      ),
      body: IndexedStack(
        index: _selectedIndex,
        children: tabs,
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _selectedIndex,
        onDestinationSelected: (idx) => setState(() => _selectedIndex = idx),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.calendar_today_outlined),
            selectedIcon: Icon(Icons.calendar_today),
            label: 'Trainings',
          ),
          NavigationDestination(
            icon: Icon(Icons.chat_bubble_outline),
            selectedIcon: Icon(Icons.chat_bubble),
            label: 'Chat',
          ),
          NavigationDestination(
            icon: Icon(Icons.badge_outlined),
            selectedIcon: Icon(Icons.badge),
            label: 'Ausweis',
          ),
          NavigationDestination(
            icon: Icon(Icons.person_outline),
            selectedIcon: Icon(Icons.person),
            label: 'Konto',
          ),
        ],
      ),
    );
  }
}

class _SectionPlaceholder extends StatelessWidget {
  const _SectionPlaceholder({required this.title, required this.subtitle});

  final String title;
  final String subtitle;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(title, style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 8),
            Text(subtitle, textAlign: TextAlign.center),
          ],
        ),
      ),
    );
  }
}
