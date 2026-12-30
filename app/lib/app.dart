import 'package:material_ui/material_ui.dart';

import 'core/theme/club_theme.dart';

/// Root Flutter application for the VereinsDraht Thin Client & PWA.
class VereinsDrahtApp extends StatefulWidget {
  const VereinsDrahtApp({
    super.key,
    this.themeController,
    this.home,
  });

  final ClubThemeController? themeController;
  final Widget? home;

  @override
  State<VereinsDrahtApp> createState() => _VereinsDrahtAppState();
}

class _VereinsDrahtAppState extends State<VereinsDrahtApp> {
  late final ClubThemeController _themeController;
  late final bool _ownsThemeController;

  @override
  void initState() {
    super.initState();
    _ownsThemeController = widget.themeController == null;
    _themeController = widget.themeController ?? ClubThemeController();
  }

  @override
  void dispose() {
    if (_ownsThemeController) {
      _themeController.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: _themeController,
      builder: (context, _) {
        final branding = _themeController.branding;
        return MaterialApp(
          title: branding.clubName,
          debugShowCheckedModeBanner: false,
          theme: _themeController.themeData,
          home: widget.home ?? _WelcomePlaceholderScreen(branding: branding),
        );
      },
    );
  }
}

class _WelcomePlaceholderScreen extends StatelessWidget {
  const _WelcomePlaceholderScreen({required this.branding});

  final ClubBranding branding;

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: Text(branding.clubName)),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 480),
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Card(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Willkommen bei ${branding.clubName}',
                      style: textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      'Datenschutzfreundliche Vereins-App für Trainings, Zu-/Absagen und '
                      'verschlüsselte Team-Kommunikation.',
                      style: textTheme.bodyMedium,
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
