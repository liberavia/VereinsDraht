/// Club-configured layout options for the digital Vereinsausweis (`card_template.json`).
class CardTemplate {
  const CardTemplate({
    this.accentColor = '#1e40af',
    this.subtitle = 'Digitaler Vereinsausweis',
    this.validityNotice =
        'Offline prüfbar via Ed25519 / did:web · Nur gültig bei aktiver Mitgliedschaft.',
    this.showDivisions = true,
    this.showMemberId = true,
    this.showStatusBadge = true,
  });

  factory CardTemplate.fromJson(Map<String, dynamic>? json) {
    if (json == null) {
      return const CardTemplate();
    }
    return CardTemplate(
      accentColor: (json['accent_color'] as String?) ?? '#1e40af',
      subtitle: (json['subtitle'] as String?) ?? 'Digitaler Vereinsausweis',
      validityNotice: (json['validity_notice'] as String?) ??
          'Offline prüfbar via Ed25519 / did:web · Nur gültig bei aktiver Mitgliedschaft.',
      showDivisions: (json['show_divisions'] as bool?) ?? true,
      showMemberId: (json['show_member_id'] as bool?) ?? true,
      showStatusBadge: (json['show_status_badge'] as bool?) ?? true,
    );
  }

  final String accentColor;
  final String subtitle;
  final String validityNotice;
  final bool showDivisions;
  final bool showMemberId;
  final bool showStatusBadge;
}

/// Signed SD-JWT digital membership card bundle cached locally for offline usage.
class CachedMemberCard {
  const CachedMemberCard({
    required this.sdJwt,
    required this.issuerDid,
    required this.credentialId,
    required this.issuedAt,
    required this.expiresAt,
    required this.clubName,
    required this.displayName,
    required this.divisions,
    required this.membershipStatus,
    required this.template,
  });

  factory CachedMemberCard.fromApiJson(Map<String, dynamic> json) {
    final claims = json['disclosed_claims'] is Map<String, dynamic>
        ? json['disclosed_claims'] as Map<String, dynamic>
        : const <String, dynamic>{};
    final rawDivisions = claims['divisions'];
    final divisions = rawDivisions is List
        ? rawDivisions.map((item) => item.toString()).toList(growable: false)
        : const <String>[];
    final rawTemplate = json['card_template'] is Map<String, dynamic>
        ? json['card_template'] as Map<String, dynamic>
        : null;

    return CachedMemberCard(
      sdJwt: (json['sd_jwt'] as String?) ?? '',
      issuerDid: (json['issuer_did'] as String?) ?? '',
      credentialId: (json['credential_id'] as String?) ?? '',
      issuedAt: DateTime.parse(json['issued_at'] as String),
      expiresAt: DateTime.parse(json['expires_at'] as String),
      clubName: (json['club_name'] as String?) ?? (claims['club_name'] as String?) ?? 'Verein',
      displayName: (claims['display_name'] as String?) ?? 'Mitglied',
      divisions: divisions,
      membershipStatus: (claims['membership_status'] as String?) ?? 'ACTIVE',
      template: CardTemplate.fromJson(rawTemplate),
    );
  }

  final String sdJwt;
  final String issuerDid;
  final String credentialId;
  final DateTime issuedAt;
  final DateTime expiresAt;
  final String clubName;
  final String displayName;
  final List<String> divisions;
  final String membershipStatus;
  final CardTemplate template;
}

/// Local cache abstraction so the signed SD-JWT remains usable without network connectivity.
abstract class MemberCardCache {
  Future<CachedMemberCard?> read();
  Future<void> write(CachedMemberCard card);
  Future<void> clear();
}

/// In-memory cache implementation used as default and in automated widget tests.
class InMemoryMemberCardCache implements MemberCardCache {
  InMemoryMemberCardCache({CachedMemberCard? initial}) : _cached = initial;

  CachedMemberCard? _cached;

  @override
  Future<CachedMemberCard?> read() async => _cached;

  @override
  Future<void> write(CachedMemberCard card) async {
    _cached = card;
  }

  @override
  Future<void> clear() async {
    _cached = null;
  }
}
