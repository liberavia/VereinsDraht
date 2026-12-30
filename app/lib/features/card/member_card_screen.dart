import 'package:material_ui/material_ui.dart';

import '../onboarding/onboarding_controller.dart';
import 'member_card_cache.dart';
import 'qr_matrix_widget.dart';

/// Controller that fetches, caches, and serves the offline-verifiable SD-JWT Vereinsausweis.
class MemberCardController extends ChangeNotifier {
  MemberCardController({
    required this.sessionController,
    MemberCardCache? cache,
  }) : cache = cache ?? InMemoryMemberCardCache();

  final AppSessionController sessionController;
  final MemberCardCache cache;

  CachedMemberCard? card;
  bool loading = false;
  bool servingOfflineCache = false;
  bool minimalDisclosure = false;
  String? errorMessage;

  Future<void> loadCard({bool forceRefresh = false}) async {
    final session = sessionController.session;
    if (session == null) {
      errorMessage = 'Keine aktive Sitzung gefunden.';
      notifyListeners();
      return;
    }

    loading = true;
    errorMessage = null;
    notifyListeners();

    final cached = await cache.read();
    if (cached != null && !forceRefresh && card == null) {
      card = cached;
      notifyListeners();
    }

    try {
      final (json, updatedSession) = await sessionController.apiClient.issueMemberCard(session);
      await sessionController.handleSessionUpdated(updatedSession);
      final freshCard = CachedMemberCard.fromApiJson(json);
      await cache.write(freshCard);
      card = freshCard;
      servingOfflineCache = false;
      errorMessage = null;
    } catch (err) {
      if (cached != null) {
        card = cached;
        servingOfflineCache = true;
        errorMessage = null;
      } else {
        errorMessage = 'Vereinsausweis konnte nicht geladen werden: $err';
      }
    } finally {
      loading = false;
      notifyListeners();
    }
  }

  void toggleMinimalDisclosure(bool value) {
    minimalDisclosure = value;
    notifyListeners();
  }
}

Color _parseHexColor(String hex, Color fallback) {
  final cleaned = hex.trim().replaceFirst('#', '');
  if (cleaned.length != 6) {
    return fallback;
  }
  final parsed = int.tryParse('FF$cleaned', radix: 16);
  return parsed != null ? Color(parsed) : fallback;
}

/// Digital Vereinsausweis tab displaying the club-branded SD-JWT card & offline QR code (#57).
class MemberCardScreen extends StatefulWidget {
  const MemberCardScreen({
    super.key,
    required this.controller,
  });

  final MemberCardController controller;

  @override
  State<MemberCardScreen> createState() => _MemberCardScreenState();
}

class _MemberCardScreenState extends State<MemberCardScreen> {
  @override
  void initState() {
    super.initState();
    widget.controller.loadCard();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.controller,
      builder: (context, _) {
        final ctrl = widget.controller;
        final card = ctrl.card;

        if (ctrl.loading && card == null) {
          return const Center(child: CircularProgressIndicator());
        }

        if (card == null) {
          return Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    ctrl.errorMessage ?? 'Kein Vereinsausweis verfügbar.',
                    key: const Key('member-card-error'),
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 12),
                  FilledButton(
                    onPressed: () => ctrl.loadCard(forceRefresh: true),
                    child: const Text('Erneut laden'),
                  ),
                ],
              ),
            ),
          );
        }

        final accent = _parseHexColor(
          card.template.accentColor,
          Theme.of(context).colorScheme.primary,
        );
        final expiresLabel =
            '${card.expiresAt.day.toString().padLeft(2, '0')}.${card.expiresAt.month.toString().padLeft(2, '0')}.${card.expiresAt.year}';

        return SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (ctrl.servingOfflineCache)
                Container(
                  key: const Key('member-card-offline-banner'),
                  margin: const EdgeInsets.only(bottom: 12),
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFEF3C7),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: const Text(
                    'Offline-Kopie aktiv · Dein signierter SD-JWT-Ausweis bleibt offline prüfbar.',
                    style: TextStyle(fontSize: 12, color: Color(0xFF92400E)),
                  ),
                ),
              Card(
                elevation: 2,
                clipBehavior: Clip.antiAlias,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Container(
                      color: accent,
                      padding: const EdgeInsets.all(16),
                      child: Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  card.clubName,
                                  key: const Key('member-card-club-name'),
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontSize: 18,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                                const SizedBox(height: 2),
                                Text(
                                  card.template.subtitle,
                                  key: const Key('member-card-subtitle'),
                                  style: const TextStyle(color: Colors.white70, fontSize: 12),
                                ),
                              ],
                            ),
                          ),
                          if (card.template.showStatusBadge)
                            Container(
                              key: const Key('member-card-status-badge'),
                              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                              decoration: BoxDecoration(
                                color: Colors.white24,
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                card.membershipStatus == 'ACTIVE' ? 'AKTIV' : card.membershipStatus,
                                style: const TextStyle(
                                  color: Colors.white,
                                  fontWeight: FontWeight.bold,
                                  fontSize: 11,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.all(16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.center,
                        children: [
                          if (!ctrl.minimalDisclosure) ...[
                            Text(
                              card.displayName,
                              key: const Key('member-card-display-name'),
                              style: Theme.of(context).textTheme.titleLarge,
                            ),
                            if (card.template.showDivisions && card.divisions.isNotEmpty) ...[
                              const SizedBox(height: 8),
                              Wrap(
                                spacing: 6,
                                runSpacing: 6,
                                alignment: WrapAlignment.center,
                                children: card.divisions
                                    .map((d) => Chip(label: Text(d)))
                                    .toList(growable: false),
                              ),
                            ],
                          ] else
                            const Text(
                              'Anonyme Nachweis-Ansicht (nur Mitgliedsstatus)',
                              key: Key('member-card-minimal-label'),
                            ),
                          const SizedBox(height: 16),
                          QrMatrixWidget(data: card.sdJwt, size: 190),
                          const SizedBox(height: 12),
                          if (card.template.showMemberId)
                            Text(
                              'Ausweis-ID: ${card.credentialId} · Gültig bis $expiresLabel',
                              key: const Key('member-card-meta'),
                              style: Theme.of(context).textTheme.bodySmall,
                            ),
                          const SizedBox(height: 8),
                          Text(
                            card.template.validityNotice,
                            key: const Key('member-card-validity-notice'),
                            textAlign: TextAlign.center,
                            style: Theme.of(context).textTheme.bodySmall,
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
              SwitchListTile(
                key: const Key('member-card-minimal-toggle'),
                title: const Text('Datensparsame Anzeige (Selective Disclosure)'),
                subtitle: const Text('Blendet Namen & Abteilungen auf dem Bildschirm aus.'),
                value: ctrl.minimalDisclosure,
                onChanged: ctrl.toggleMinimalDisclosure,
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                key: const Key('member-card-refresh-btn'),
                onPressed: ctrl.loading ? null : () => ctrl.loadCard(forceRefresh: true),
                icon: const Icon(Icons.refresh),
                label: const Text('Ausweis aktualisieren'),
              ),
            ],
          ),
        );
      },
    );
  }
}
