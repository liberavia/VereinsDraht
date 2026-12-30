import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'package:vereinsdraht_app/app.dart';
import 'package:vereinsdraht_app/core/theme/club_theme.dart';

void main() {
  group('ClubBranding & ClubThemeController', () {
    test('parses .well-known payload and updates Material 3 theme dynamically', () {
      final controller = ClubThemeController();
      expect(controller.branding.clubName, 'VereinsDraht');
      expect(controller.branding.primaryColor, const Color(0xFF1E40AF));

      final parsed = ClubBranding.fromJson(const {
        'club_name': 'TSV Musterstadt',
        'branding': {
          'primary_color': '#15803D',
          'secondary_color': '#0F172A',
          'imprint_url': 'https://tsv-musterstadt.de/impressum',
          'privacy_url': 'https://tsv-musterstadt.de/datenschutz',
        },
        'enabled_modules': ['trainings', 'matrix_chat'],
      });
      controller.updateBranding(parsed);

      expect(controller.branding.clubName, 'TSV Musterstadt');
      expect(controller.branding.primaryColor, const Color(0xFF15803D));
      expect(controller.branding.enabledModules, ['trainings', 'matrix_chat']);
    });

    test('falls back safely on invalid hex colors', () {
      expect(
        ClubBranding.parseHexColor('not-a-color', fallback: const Color(0xFF1E40AF)),
        const Color(0xFF1E40AF),
      );
    });
  });

  testWidgets('VereinsDrahtApp renders dynamic club branding title on onboarding screen', (
    tester,
  ) async {
    final controller = ClubThemeController(
      initialBranding: const ClubBranding(
        clubName: 'TSV Musterstadt',
        primaryColorHex: '#1D4ED8',
        secondaryColorHex: '#0F172A',
      ),
    );

    await tester.pumpWidget(VereinsDrahtApp(themeController: controller));
    await tester.pumpAndSettle();

    expect(find.text('TSV Musterstadt'), findsOneWidget);
    expect(find.text('Verein per QR-Code verbinden'), findsOneWidget);
  });
}
