import 'package:material_ui/material_ui.dart';

import '../../core/api/api_client.dart';
import '../onboarding/onboarding_controller.dart';
import '../trainings/training_models.dart';

/// Category options matching backend `FacilityIssueCategory`.
const Map<String, String> kFacilityIssueCategories = {
  'EQUIPMENT': 'Geräte / Ausstattung',
  'CLEANLINESS': 'Sauberkeit',
  'SAFETY': 'Sicherheit',
  'LIGHTING_HEATING': 'Licht / Heizung',
  'ACCESS': 'Zugang / Schlüssel',
  'OTHER': 'Sonstiges',
};

/// Shows a quick sports facility defect report dialog submitting to `POST /api/v1/facility-issues`.
Future<bool> showFacilityIssueReportDialog(
  BuildContext context, {
  required AppSessionController sessionController,
  required FacilityInfo facility,
}) async {
  final result = await showDialog<bool>(
    context: context,
    builder: (dialogContext) => _FacilityIssueReportDialog(
      sessionController: sessionController,
      facility: facility,
    ),
  );
  return result == true;
}

class _FacilityIssueReportDialog extends StatefulWidget {
  const _FacilityIssueReportDialog({
    required this.sessionController,
    required this.facility,
  });

  final AppSessionController sessionController;
  final FacilityInfo facility;

  @override
  State<_FacilityIssueReportDialog> createState() => _FacilityIssueReportDialogState();
}

class _FacilityIssueReportDialogState extends State<_FacilityIssueReportDialog> {
  final _titleController = TextEditingController();
  final _descriptionController = TextEditingController();
  String _category = 'EQUIPMENT';
  bool _submitting = false;
  String? _error;

  @override
  void dispose() {
    _titleController.dispose();
    _descriptionController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final session = widget.sessionController.session;
    if (session == null) {
      return;
    }
    final title = _titleController.text.trim();
    final description = _descriptionController.text.trim();
    if (title.length < 3 || description.length < 3) {
      setState(() => _error = 'Bitte Titel und Beschreibung (mind. 3 Zeichen) eingeben.');
      return;
    }

    setState(() {
      _submitting = true;
      _error = null;
    });

    try {
      await widget.sessionController.apiClient.sendAuthenticated(
        session: session,
        method: 'POST',
        path: '/api/v1/facility-issues',
        jsonBody: {
          'facility_id': widget.facility.id,
          'category': _category,
          'title': title,
          'description': description,
        },
      );
      if (mounted) {
        Navigator.of(context).pop(true);
      }
    } on ApiException catch (exc) {
      if (mounted) {
        setState(() => _error = exc.detail);
      }
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Meldung konnte nicht übermittelt werden.');
      }
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      key: const Key('facility-issue-dialog'),
      title: const Text('Mangel melden'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              'Sportstätte: ${widget.facility.displayLabel}',
              style: Theme.of(context).textTheme.bodySmall?.copyWith(fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String>(
              key: const Key('facility-issue-category-dropdown'),
              initialValue: _category,
              decoration: const InputDecoration(labelText: 'Kategorie'),
              items: [
                for (final entry in kFacilityIssueCategories.entries)
                  DropdownMenuItem(value: entry.key, child: Text(entry.value)),
              ],
              onChanged: _submitting
                  ? null
                  : (val) {
                      if (val != null) {
                        setState(() => _category = val);
                      }
                    },
            ),
            const SizedBox(height: 10),
            TextField(
              key: const Key('facility-issue-title-input'),
              controller: _titleController,
              decoration: const InputDecoration(
                labelText: 'Titel',
                hintText: 'z. B. Basketballkorb locker',
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              key: const Key('facility-issue-desc-input'),
              controller: _descriptionController,
              maxLines: 3,
              decoration: const InputDecoration(
                labelText: 'Beschreibung',
                hintText: 'Kurze Beschreibung des Schadens…',
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: 10),
              Text(
                _error!,
                key: const Key('facility-issue-error'),
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _submitting ? null : () => Navigator.of(context).pop(false),
          child: const Text('Abbrechen'),
        ),
        FilledButton(
          key: const Key('facility-issue-submit-btn'),
          onPressed: _submitting ? null : _submit,
          child: Text(_submitting ? 'Sende…' : 'Mangel absenden'),
        ),
      ],
    );
  }
}
