import 'package:material_ui/material_ui.dart';

import '../../core/api/api_client.dart';
import '../../core/qr/qr_link_parser.dart';
import '../onboarding/onboarding_controller.dart';
import '../onboarding/onboarding_screen.dart';

/// Account tab with Admin-UI desktop QR login approval, active devices, biometrics, and logout.
class AccountDevicesScreen extends StatefulWidget {
  const AccountDevicesScreen({
    super.key,
    required this.sessionController,
    this.onScanQr,
    this.autoLoad = true,
  });

  final AppSessionController sessionController;
  final QrScanHandler? onScanQr;
  final bool autoLoad;

  @override
  State<AccountDevicesScreen> createState() => _AccountDevicesScreenState();
}

class _AccountDevicesScreenState extends State<AccountDevicesScreen> {
  final _qrInputController = TextEditingController();

  List<DeviceSessionInfo> _devices = const [];
  bool _loadingDevices = false;
  bool _approvingQr = false;
  String? _revokingDeviceId;
  String? _statusMessage;
  String? _errorMessage;

  @override
  void initState() {
    super.initState();
    if (widget.autoLoad) {
      _loadDevices();
    }
  }

  @override
  void dispose() {
    _qrInputController.dispose();
    super.dispose();
  }

  Future<void> _loadDevices() async {
    final session = widget.sessionController.session;
    if (session == null) {
      return;
    }
    setState(() {
      _loadingDevices = true;
      _errorMessage = null;
    });
    try {
      final (items, updated) = await widget.sessionController.apiClient.fetchDevices(session);
      if (updated != session) {
        await widget.sessionController.handleSessionUpdated(updated);
      }
      if (mounted) {
        setState(() => _devices = items);
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _errorMessage = exc.detail);
      }
    } catch (_) {
      if (mounted) {
        setState(() => _errorMessage = 'Aktive Geräte konnten nicht geladen werden.');
      }
    } finally {
      if (mounted) {
        setState(() => _loadingDevices = false);
      }
    }
  }

  Future<void> _scanAdminQr() async {
    final scanner = widget.onScanQr;
    if (scanner == null) {
      return;
    }
    final scanned = await scanner();
    if (scanned != null && scanned.trim().isNotEmpty) {
      _qrInputController.text = scanned.trim();
      await _promptAndApproveAdminQr();
    }
  }

  Future<void> _promptAndApproveAdminQr() async {
    final session = widget.sessionController.session;
    if (session == null) {
      return;
    }

    setState(() {
      _statusMessage = null;
      _errorMessage = null;
    });

    AdminQrLoginPayload parsedQr;
    try {
      final parsed = QrLinkParser.parse(_qrInputController.text);
      if (parsed is! AdminQrLoginPayload) {
        throw const QrParseException(
          'Bitte einen Admin-QR-Login-Code (vereinsdraht://qr-login?token=...) scannen.',
        );
      }
      parsedQr = parsed;
    } on QrParseException catch (exc) {
      setState(() => _errorMessage = exc.message);
      return;
    }

    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) {
        return AlertDialog(
          key: const Key('admin-qr-confirm-dialog'),
          title: const Text('Desktop-Anmeldung freigeben?'),
          content: Text(
            'Möchtest du die Anmeldung im Admin-Webinterface für '
            '„${session.displayName}“ auf dem Desktop-Browser freigeben?',
          ),
          actions: [
            TextButton(
              key: const Key('admin-qr-cancel-btn'),
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: const Text('Abbrechen'),
            ),
            FilledButton(
              key: const Key('admin-qr-confirm-btn'),
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: const Text('Freigeben'),
            ),
          ],
        );
      },
    );

    if (confirmed != true || !mounted) {
      return;
    }

    setState(() => _approvingQr = true);
    try {
      final updated = await widget.sessionController.apiClient.approveAdminQrLogin(
        session: session,
        qrToken: parsedQr.qrToken,
      );
      if (updated != session) {
        await widget.sessionController.handleSessionUpdated(updated);
      }
      if (mounted) {
        _qrInputController.clear();
        setState(() {
          _statusMessage = 'Desktop-Anmeldung im Admin-Webinterface wurde freigegeben.';
        });
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _errorMessage = exc.detail);
      }
    } finally {
      if (mounted) {
        setState(() => _approvingQr = false);
      }
    }
  }

  Future<void> _revokeDevice(DeviceSessionInfo device) async {
    final session = widget.sessionController.session;
    if (session == null) {
      return;
    }

    setState(() {
      _revokingDeviceId = device.deviceId;
      _statusMessage = null;
      _errorMessage = null;
    });

    try {
      if (device.current) {
        await widget.sessionController.logout();
        return;
      }
      final updated = await widget.sessionController.apiClient.revokeDevice(
        session: session,
        deviceId: device.deviceId,
      );
      if (updated != session) {
        await widget.sessionController.handleSessionUpdated(updated);
      }
      if (mounted) {
        setState(() {
          _devices = _devices.where((d) => d.deviceId != device.deviceId).toList(growable: false);
          _statusMessage =
              'Gerätesitzung „${device.deviceName ?? device.deviceId}“ wurde widerrufen.';
        });
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _errorMessage = exc.detail);
      }
    } finally {
      if (mounted) {
        setState(() => _revokingDeviceId = null);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.sessionController,
      builder: (context, _) {
        final session = widget.sessionController.session;
        final textTheme = Theme.of(context).textTheme;
        final colorScheme = Theme.of(context).colorScheme;

        if (session == null) {
          return const SizedBox.shrink();
        }

        return RefreshIndicator(
          onRefresh: _loadDevices,
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
              Text(
                'Konto & Geräte',
                style: textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 12),
              if (_statusMessage != null) ...[
                Card(
                  color: colorScheme.primaryContainer,
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Text(
                      _statusMessage!,
                      key: const Key('account-status-banner'),
                      style: TextStyle(color: colorScheme.onPrimaryContainer),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
              ],
              if (_errorMessage != null) ...[
                Card(
                  color: colorScheme.errorContainer,
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Text(
                      _errorMessage!,
                      key: const Key('account-error-banner'),
                      style: TextStyle(color: colorScheme.onErrorContainer),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
              ],
              // Profile & Biometrics
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        session.displayName,
                        style: textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                      ),
                      Text(session.email, style: textTheme.bodySmall),
                      if (session.matrixUserId != null)
                        Text(
                          'Matrix: ${session.matrixUserId}',
                          style: textTheme.labelSmall,
                        ),
                      const Divider(height: 24),
                      SwitchListTile(
                        key: const Key('account-biometric-switch'),
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Biometrie-Sperre beim App-Start'),
                        subtitle: const Text('Fingerabdruck oder Face ID zum Entsperren verlangen'),
                        value: session.biometricLockEnabled,
                        onChanged: widget.sessionController.setBiometricLockEnabled,
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 14),
              // Desktop Admin QR Login Approval
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Admin-Webinterface am Desktop freigeben',
                        style: textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: 6),
                      Text(
                        'Scanne den QR-Code auf /admin/login, um dich ohne E-Mail-Link am PC '
                        'anzumelden.',
                        style: textTheme.bodySmall,
                      ),
                      const SizedBox(height: 12),
                      TextField(
                        key: const Key('admin-qr-input'),
                        controller: _qrInputController,
                        decoration: const InputDecoration(
                          labelText: 'Admin-QR-Login-Link',
                          hintText: 'vereinsdraht://qr-login?token=...',
                        ),
                      ),
                      const SizedBox(height: 10),
                      Wrap(
                        spacing: 10,
                        runSpacing: 8,
                        children: [
                          FilledButton.icon(
                            key: const Key('admin-qr-submit-btn'),
                            onPressed: _approvingQr ? null : _promptAndApproveAdminQr,
                            icon: const Icon(Icons.qr_code_2),
                            label: Text(_approvingQr ? 'Prüfe…' : 'Desktop-Login prüfen'),
                          ),
                          if (widget.onScanQr != null)
                            OutlinedButton.icon(
                              key: const Key('admin-qr-scan-btn'),
                              onPressed: _approvingQr ? null : _scanAdminQr,
                              icon: const Icon(Icons.qr_code_scanner),
                              label: const Text('QR scannen'),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 14),
              // Active Devices
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              'Aktive Geräte & Sitzungen',
                              style: textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                            ),
                          ),
                          IconButton(
                            key: const Key('devices-reload-btn'),
                            tooltip: 'Aktualisieren',
                            onPressed: _loadingDevices ? null : _loadDevices,
                            icon: const Icon(Icons.refresh),
                          ),
                        ],
                      ),
                      if (_loadingDevices && _devices.isEmpty)
                        const Padding(
                          padding: EdgeInsets.symmetric(vertical: 16),
                          child: Center(child: CircularProgressIndicator()),
                        )
                      else if (_devices.isEmpty)
                        const Text('Keine aktiven Mobilgeräte gefunden.')
                      else
                        for (final device in _devices)
                          ListTile(
                            key: Key('device-row-${device.deviceId}'),
                            contentPadding: EdgeInsets.zero,
                            leading: Icon(
                              device.current ? Icons.smartphone : Icons.devices_other,
                            ),
                            title: Text(device.deviceName ?? 'Mobilgerät (${device.deviceId})'),
                            subtitle: Text(
                              device.current ? 'Dieses Gerät' : 'Geräte-ID: ${device.deviceId}',
                            ),
                            trailing: OutlinedButton(
                              key: Key('device-revoke-btn-${device.deviceId}'),
                              onPressed: _revokingDeviceId == device.deviceId
                                  ? null
                                  : () => _revokeDevice(device),
                              child: Text(device.current ? 'Abmelden' : 'Widerrufen'),
                            ),
                          ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 16),
              OutlinedButton.icon(
                key: const Key('home-logout-btn'),
                onPressed: widget.sessionController.logout,
                icon: const Icon(Icons.logout),
                label: const Text('Von diesem Gerät abmelden'),
              ),
              ],
            ),
          ),
        );
      },
    );
  }
}
