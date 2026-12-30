import 'package:material_ui/material_ui.dart';

/// Runtime club branding resolved from `/.well-known/vereinsdraht.json`.
@immutable
class ClubBranding {
  const ClubBranding({
    required this.clubName,
    required this.primaryColorHex,
    required this.secondaryColorHex,
    this.logoUrl,
    this.faviconUrl,
    this.imprintUrl,
    this.privacyUrl,
    this.gdprControllerNotice,
    this.enabledModules = const <String>[],
  });

  factory ClubBranding.defaults() {
    return const ClubBranding(
      clubName: 'VereinsDraht',
      primaryColorHex: '#1E40AF',
      secondaryColorHex: '#0F172A',
    );
  }

  factory ClubBranding.fromJson(Map<String, dynamic> json) {
    final branding = json['branding'] is Map<String, dynamic>
        ? json['branding'] as Map<String, dynamic>
        : json;

    final rawModules = json['enabled_modules'] ?? branding['enabled_modules'];
    final modules = rawModules is List
        ? rawModules.whereType<String>().map((e) => e.trim()).where((e) => e.isNotEmpty).toList()
        : const <String>[];

    return ClubBranding(
      clubName: _nonEmptyString(json['club_name'] ?? branding['club_name']) ?? 'VereinsDraht',
      primaryColorHex:
          _nonEmptyString(branding['primary_color'] ?? json['primary_color']) ?? '#1E40AF',
      secondaryColorHex:
          _nonEmptyString(branding['secondary_color'] ?? json['secondary_color']) ?? '#0F172A',
      logoUrl: _nonEmptyString(branding['logo_url'] ?? json['logo_url']),
      faviconUrl: _nonEmptyString(branding['favicon_url'] ?? json['favicon_url']),
      imprintUrl: _nonEmptyString(branding['imprint_url'] ?? json['imprint_url']),
      privacyUrl: _nonEmptyString(branding['privacy_url'] ?? json['privacy_url']),
      gdprControllerNotice: _nonEmptyString(
        branding['gdpr_controller_notice'] ?? json['gdpr_controller_notice'],
      ),
      enabledModules: modules,
    );
  }

  final String clubName;
  final String primaryColorHex;
  final String secondaryColorHex;
  final String? logoUrl;
  final String? faviconUrl;
  final String? imprintUrl;
  final String? privacyUrl;
  final String? gdprControllerNotice;
  final List<String> enabledModules;

  Color get primaryColor => parseHexColor(primaryColorHex, fallback: const Color(0xFF1E40AF));
  Color get secondaryColor => parseHexColor(secondaryColorHex, fallback: const Color(0xFF0F172A));

  /// Parses `#RRGGBB` or `#AARRGGBB` hex strings safely with a deterministic fallback.
  static Color parseHexColor(String? rawHex, {required Color fallback}) {
    if (rawHex == null) {
      return fallback;
    }
    final cleaned = rawHex.trim().replaceFirst('#', '');
    if (cleaned.length == 6) {
      final value = int.tryParse('FF$cleaned', radix: 16);
      if (value != null) {
        return Color(value);
      }
    } else if (cleaned.length == 8) {
      final value = int.tryParse(cleaned, radix: 16);
      if (value != null) {
        return Color(value);
      }
    }
    return fallback;
  }

  static String? _nonEmptyString(Object? value) {
    if (value is! String) {
      return null;
    }
    final trimmed = value.trim();
    return trimmed.isEmpty ? null : trimmed;
  }
}

/// Manages runtime club branding and constructs the Material 3 theme.
class ClubThemeController extends ChangeNotifier {
  ClubThemeController({ClubBranding? initialBranding})
      : _branding = initialBranding ?? ClubBranding.defaults();

  ClubBranding _branding;

  ClubBranding get branding => _branding;

  ThemeData get themeData => buildTheme(_branding);

  void updateBranding(ClubBranding next) {
    _branding = next;
    notifyListeners();
  }

  static ThemeData buildTheme(ClubBranding branding) {
    final colorScheme = ColorScheme.fromSeed(
      seedColor: branding.primaryColor,
      secondary: branding.secondaryColor,
      brightness: Brightness.light,
    );

    return ThemeData(
      useMaterial3: true,
      colorScheme: colorScheme,
      appBarTheme: AppBarTheme(
        backgroundColor: colorScheme.surface,
        foregroundColor: branding.secondaryColor,
        centerTitle: false,
        elevation: 0,
      ),
      cardTheme: CardThemeData(
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(14),
          side: BorderSide(color: colorScheme.outlineVariant),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        filled: true,
      ),
    );
  }
}
