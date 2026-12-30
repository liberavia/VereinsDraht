import 'package:material_ui/material_ui.dart';

import '../../core/api/api_client.dart';
import '../../core/qr/qr_link_parser.dart';
import '../../core/theme/club_theme.dart';
import 'onboarding_controller.dart';

/// Callback type for injecting a native camera QR scanner into [OnboardingScreen].
typedef QrScanHandler = Future<String?> Function();

/// Zero-knowledge QR onboarding screen supporting personal invites & division OTP self-join.
class OnboardingScreen extends StatefulWidget {
  const OnboardingScreen({
    super.key,
    required this.sessionController,
    this.onScanQr,
  });

  final AppSessionController sessionController;
  final QrScanHandler? onScanQr;

  @override
  State<OnboardingScreen> createState() => _OnboardingScreenState();
}

class _OnboardingScreenState extends State<OnboardingScreen> {
  final _qrInputController = TextEditingController();
  final _nameController = TextEditingController();
  final _emailController = TextEditingController();
  final _otpController = TextEditingController();

  ParsedQrPayload? _parsedQr;
  ClubDiscoveryDocument? _discovery;
  bool _gdprAccepted = false;
  bool _busy = false;
  bool _otpSent = false;
  bool _pendingApprovalCompleted = false;
  String? _error;

  @override
  void dispose() {
    _qrInputController.dispose();
    _nameController.dispose();
    _emailController.dispose();
    _otpController.dispose();
    super.dispose();
  }

  Future<void> _scanWithCamera() async {
    final scanner = widget.onScanQr;
    if (scanner == null) {
      return;
    }
    final scanned = await scanner();
    if (scanned != null && scanned.trim().isNotEmpty) {
      _qrInputController.text = scanned.trim();
      await _loadClubFromQr();
    }
  }

  Future<void> _loadClubFromQr() async {
    setState(() {
      _busy = true;
      _error = null;
      _otpSent = false;
      _pendingApprovalCompleted = false;
    });

    try {
      final parsed = QrLinkParser.parse(_qrInputController.text);
      if (parsed is AdminQrLoginPayload) {
        throw const QrParseException(
          'Dieser QR-Code dient zur Desktop-Admin-Anmeldung. Bitte melde dich zuerst mit deiner '
          'Vereins-Einladung in der App an.',
        );
      }
      final serverUrl = switch (parsed) {
        PersonalInviteQr(:final serverBaseUrl) => serverBaseUrl,
        DivisionJoinQr(:final serverBaseUrl) => serverBaseUrl,
        AdminQrLoginPayload() => '',
      };

      final discovery = await widget.sessionController.apiClient.fetchWellKnown(serverUrl);
      widget.sessionController.themeController.updateBranding(discovery.branding);

      if (!mounted) {
        return;
      }
      setState(() {
        _parsedQr = parsed;
        _discovery = discovery;
        _gdprAccepted = false;
      });
    } on QrParseException catch (exc) {
      if (mounted) {
        setState(() => _error = exc.message);
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _error = exc.detail);
      }
    } catch (exc) {
      if (mounted) {
        setState(() => _error = 'Vereins-Server konnte nicht erreicht werden: $exc');
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _activatePersonalInvite() async {
    final parsed = _parsedQr;
    if (parsed is! PersonalInviteQr || !_gdprAccepted) {
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });

    try {
      final session = await widget.sessionController.apiClient.activatePersonalInvite(
        serverBaseUrl: parsed.serverBaseUrl,
        inviteToken: parsed.inviteToken,
      );
      await widget.sessionController.completeOnboarding(session);
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _error = exc.detail);
      }
    } catch (exc) {
      if (mounted) {
        setState(() => _error = 'Aktivierung fehlgeschlagen: $exc');
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _requestOtp() async {
    final parsed = _parsedQr;
    if (parsed is! DivisionJoinQr || !_gdprAccepted) {
      return;
    }
    if (_nameController.text.trim().isEmpty || _emailController.text.trim().isEmpty) {
      setState(() => _error = 'Bitte Namen und E-Mail-Adresse eingeben.');
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });

    try {
      await widget.sessionController.apiClient.requestDivisionJoinOtp(
        serverBaseUrl: parsed.serverBaseUrl,
        joinCode: parsed.joinCode,
        email: _emailController.text,
        displayName: _nameController.text,
      );
      if (mounted) {
        setState(() => _otpSent = true);
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _error = exc.detail);
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _verifyOtp() async {
    final parsed = _parsedQr;
    if (parsed is! DivisionJoinQr) {
      return;
    }
    if (_otpController.text.trim().length != 6) {
      setState(() => _error = 'Bitte den 6-stelligen Code aus deiner E-Mail eingeben.');
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });

    try {
      await widget.sessionController.apiClient.verifyDivisionJoinOtp(
        serverBaseUrl: parsed.serverBaseUrl,
        joinCode: parsed.joinCode,
        email: _emailController.text,
        otp: _otpController.text,
        displayName: _nameController.text,
      );
      if (mounted) {
        setState(() => _pendingApprovalCompleted = true);
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _error = exc.detail);
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final branding = _discovery?.branding ?? widget.sessionController.themeController.branding;
    final textTheme = Theme.of(context).textTheme;

    return Scaffold(
      appBar: AppBar(title: Text(branding.clubName)),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 520),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Verein per QR-Code verbinden',
                          style: textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold),
                        ),
                        const SizedBox(height: 8),
                        Text(
                          'Scanne deinen persönlichen Einladungs-QR-Code oder einen '
                          'Abteilungs-Aushang — ganz ohne Passwort.',
                          style: textTheme.bodyMedium,
                        ),
                        const SizedBox(height: 16),
                        TextField(
                          key: const Key('onboarding-qr-input'),
                          controller: _qrInputController,
                          decoration: const InputDecoration(
                            labelText: 'Einladungs- oder Beitritts-Link',
                            hintText: 'https://verein.de/join?server=...&token=...',
                          ),
                        ),
                        const SizedBox(height: 12),
                        Wrap(
                          spacing: 12,
                          runSpacing: 8,
                          children: [
                            FilledButton.icon(
                              key: const Key('onboarding-load-club-btn'),
                              onPressed: _busy ? null : _loadClubFromQr,
                              icon: const Icon(Icons.search),
                              label: Text(_busy ? 'Prüfe…' : 'Verein laden'),
                            ),
                            if (widget.onScanQr != null)
                              OutlinedButton.icon(
                                key: const Key('onboarding-scan-qr-btn'),
                                onPressed: _busy ? null : _scanWithCamera,
                                icon: const Icon(Icons.qr_code_scanner),
                                label: const Text('QR scannen'),
                              ),
                          ],
                        ),
                      ],
                    ),
                  ),
                ),
                if (_error != null) ...[
                  const SizedBox(height: 12),
                  Card(
                    color: Theme.of(context).colorScheme.errorContainer,
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Text(
                        _error!,
                        key: const Key('onboarding-error-text'),
                        style: TextStyle(
                          color: Theme.of(context).colorScheme.onErrorContainer,
                        ),
                      ),
                    ),
                  ),
                ],
                if (_discovery != null && _parsedQr != null) ...[
                  const SizedBox(height: 16),
                  _buildClubConsentCard(context, _discovery!.branding),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildClubConsentCard(BuildContext context, ClubBranding branding) {
    final textTheme = Theme.of(context).textTheme;
    final parsed = _parsedQr;

    return Card(
      key: const Key('onboarding-club-preview-card'),
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              branding.clubName,
              style: textTheme.titleLarge?.copyWith(
                fontWeight: FontWeight.bold,
                color: branding.primaryColor,
              ),
            ),
            const SizedBox(height: 6),
            Text(
              branding.gdprControllerNotice ??
                  'Verantwortliche Stelle gemäß DSGVO: ${branding.clubName}',
              style: textTheme.bodySmall,
            ),
            if (branding.imprintUrl != null || branding.privacyUrl != null) ...[
              const SizedBox(height: 8),
              Wrap(
                spacing: 12,
                children: [
                  if (branding.imprintUrl != null)
                    Text('Impressum: ${branding.imprintUrl}', style: textTheme.labelSmall),
                  if (branding.privacyUrl != null)
                    Text('Datenschutz: ${branding.privacyUrl}', style: textTheme.labelSmall),
                ],
              ),
            ],
            const SizedBox(height: 12),
            CheckboxListTile(
              key: const Key('onboarding-gdpr-checkbox'),
              value: _gdprAccepted,
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              title: const Text(
                'Ich habe die Datenschutzhinweise des Vereins gelesen und möchte mein Gerät '
                'mit diesem Vereins-Server verbinden.',
              ),
              onChanged: _busy ? null : (val) => setState(() => _gdprAccepted = val ?? false),
            ),
            const SizedBox(height: 12),
            if (parsed is PersonalInviteQr)
              FilledButton.icon(
                key: const Key('onboarding-activate-btn'),
                onPressed: (_busy || !_gdprAccepted) ? null : _activatePersonalInvite,
                icon: const Icon(Icons.verified_user),
                label: Text(_busy ? 'Aktiviere…' : 'Beitreten & Konto aktivieren'),
              )
            else if (parsed is DivisionJoinQr)
              _buildDivisionOtpSection(context),
          ],
        ),
      ),
    );
  }

  Widget _buildDivisionOtpSection(BuildContext context) {
    if (_pendingApprovalCompleted) {
      return Container(
        key: const Key('onboarding-pending-banner'),
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: Theme.of(context).colorScheme.primaryContainer,
          borderRadius: BorderRadius.circular(12),
        ),
        child: const Text(
          'Deine Beitrittsanfrage wurde übermittelt! Sobald dein Trainer, Abteilungsleiter '
          'oder Vorstand sie freigibt, erhältst du deinen persönlichen Aktivierungs-Link.',
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TextField(
          key: const Key('onboarding-name-input'),
          controller: _nameController,
          decoration: const InputDecoration(labelText: 'Vor- und Nachname'),
        ),
        const SizedBox(height: 10),
        TextField(
          key: const Key('onboarding-email-input'),
          controller: _emailController,
          keyboardType: TextInputType.emailAddress,
          decoration: const InputDecoration(labelText: 'E-Mail-Adresse'),
        ),
        const SizedBox(height: 12),
        if (!_otpSent)
          FilledButton(
            key: const Key('onboarding-request-otp-btn'),
            onPressed: (_busy || !_gdprAccepted) ? null : _requestOtp,
            child: Text(_busy ? 'Sende Code…' : '6-stelligen Bestätigungscode anfordern'),
          )
        else ...[
          TextField(
            key: const Key('onboarding-otp-input'),
            controller: _otpController,
            keyboardType: TextInputType.number,
            maxLength: 6,
            decoration: const InputDecoration(labelText: '6-stelliger E-Mail-Code'),
          ),
          const SizedBox(height: 8),
          FilledButton(
            key: const Key('onboarding-verify-otp-btn'),
            onPressed: _busy ? null : _verifyOtp,
            child: Text(_busy ? 'Prüfe Code…' : 'Code bestätigen & Beitritt anfragen'),
          ),
        ],
      ],
    );
  }
}

/// Biometric unlock screen shown on app launch when a device session is stored.
class BiometricLockScreen extends StatelessWidget {
  const BiometricLockScreen({
    super.key,
    required this.sessionController,
  });

  final AppSessionController sessionController;

  @override
  Widget build(BuildContext context) {
    final branding = sessionController.themeController.branding;
    final textTheme = Theme.of(context).textTheme;

    return Scaffold(
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Card(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.fingerprint,
                      size: 56,
                      color: branding.primaryColor,
                    ),
                    const SizedBox(height: 16),
                    Text(
                      branding.clubName,
                      style: textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      'Bitte entsperre die App mit Fingerabdruck oder Face ID.',
                      textAlign: TextAlign.center,
                      style: textTheme.bodyMedium,
                    ),
                    if (sessionController.lockError != null) ...[
                      const SizedBox(height: 12),
                      Text(
                        sessionController.lockError!,
                        key: const Key('biometric-lock-error'),
                        style: TextStyle(color: Theme.of(context).colorScheme.error),
                      ),
                    ],
                    const SizedBox(height: 20),
                    FilledButton.icon(
                      key: const Key('biometric-unlock-btn'),
                      onPressed: sessionController.unlockWithBiometrics,
                      icon: const Icon(Icons.lock_open),
                      label: const Text('Jetzt entsperren'),
                    ),
                    const SizedBox(height: 8),
                    TextButton(
                      key: const Key('biometric-logout-btn'),
                      onPressed: sessionController.logout,
                      child: const Text('Abmelden'),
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
