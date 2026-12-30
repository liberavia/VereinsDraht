import 'package:material_ui/material_ui.dart';

import 'core/security/session_store.dart';
import 'core/theme/club_theme.dart';
import 'features/onboarding/onboarding_controller.dart';
import 'features/onboarding/onboarding_screen.dart';

/// Root Flutter application for the VereinsDraht Thin Client & PWA.
class VereinsDrahtApp extends StatefulWidget {
  const VereinsDrahtApp({
    super.key,
    this.themeController,
    this.sessionController,
    this.home,
    this.authenticatedBuilder,
  });

  final ClubThemeController? themeController;
  final AppSessionController? sessionController;
  final Widget? home;
  final Widget Function(BuildContext context, AppSessionController controller)?
      authenticatedBuilder;

  @override
  State<VereinsDrahtApp> createState() => _VereinsDrahtAppState();
}

class _VereinsDrahtAppState extends State<VereinsDrahtApp> {
  late final ClubThemeController _themeController;
  late final bool _ownsThemeController;
  late final AppSessionController? _sessionController;
  late final bool _ownsSessionController;

  @override
  void initState() {
    super.initState();
    _ownsThemeController = widget.themeController == null;
    _themeController = widget.themeController ?? ClubThemeController();

    if (widget.home != null) {
      _ownsSessionController = false;
      _sessionController = widget.sessionController;
    } else if (widget.sessionController != null) {
      _ownsSessionController = false;
      _sessionController = widget.sessionController;
    } else {
      _ownsSessionController = true;
      final created = AppSessionController(
        sessionStore: InMemorySessionStore(),
        biometricGate: const LocalBiometricGate(),
        themeController: _themeController,
      );
      _sessionController = created;
      created.initialize();
    }
  }

  @override
  void dispose() {
    if (_ownsSessionController) {
      _sessionController?.dispose();
    }
    if (_ownsThemeController) {
      _themeController.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final sessionController = _sessionController;
    final listenable = sessionController != null
        ? Listenable.merge([_themeController, sessionController])
        : _themeController;

    return ListenableBuilder(
      listenable: listenable,
      builder: (context, _) {
        final branding = _themeController.branding;
        return MaterialApp(
          title: branding.clubName,
          debugShowCheckedModeBanner: false,
          theme: _themeController.themeData,
          home: widget.home ?? _buildRoutedHome(context, sessionController!),
        );
      },
    );
  }

  Widget _buildRoutedHome(BuildContext context, AppSessionController controller) {
    switch (controller.status) {
      case AppAuthStatus.loading:
        return const Scaffold(
          body: Center(child: CircularProgressIndicator()),
        );
      case AppAuthStatus.unauthenticated:
        return OnboardingScreen(sessionController: controller);
      case AppAuthStatus.locked:
        return BiometricLockScreen(sessionController: controller);
      case AppAuthStatus.authenticated:
        if (widget.authenticatedBuilder != null) {
          return widget.authenticatedBuilder!(context, controller);
        }
        return _AuthenticatedHomePlaceholder(sessionController: controller);
    }
  }
}

class _AuthenticatedHomePlaceholder extends StatelessWidget {
  const _AuthenticatedHomePlaceholder({required this.sessionController});

  final AppSessionController sessionController;

  @override
  Widget build(BuildContext context) {
    final session = sessionController.session;
    final branding = sessionController.themeController.branding;
    return Scaffold(
      appBar: AppBar(
        title: Text(branding.clubName),
        actions: [
          IconButton(
            key: const Key('home-logout-btn'),
            tooltip: 'Abmelden',
            onPressed: sessionController.logout,
            icon: const Icon(Icons.logout),
          ),
        ],
      ),
      body: Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Text(
            'Willkommen, ${session?.displayName ?? 'Mitglied'}!',
            key: const Key('authenticated-welcome-text'),
          ),
        ),
      ),
    );
  }
}
