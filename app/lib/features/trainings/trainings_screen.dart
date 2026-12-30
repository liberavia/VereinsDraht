import 'package:material_ui/material_ui.dart';

import '../issues/facility_issue_sheet.dart';
import 'training_models.dart';
import 'trainings_controller.dart';

/// Mobile view for upcoming training sessions, sports facility details, and 1-tap attendance.
class TrainingsScreen extends StatefulWidget {
  const TrainingsScreen({
    super.key,
    required this.controller,
    this.autoLoad = true,
  });

  final TrainingsController controller;
  final bool autoLoad;

  @override
  State<TrainingsScreen> createState() => _TrainingsScreenState();
}

class _TrainingsScreenState extends State<TrainingsScreen> {
  @override
  void initState() {
    super.initState();
    if (widget.autoLoad) {
      widget.controller.loadTrainings();
    }
  }

  String _formatDateRange(DateTime start, DateTime end) {
    final localStart = start.toLocal();
    final localEnd = end.toLocal();
    const weekdays = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
    final wd = weekdays[(localStart.weekday - 1).clamp(0, 6)];
    String two(int n) => n.toString().padLeft(2, '0');
    return '$wd, ${two(localStart.day)}.${two(localStart.month)}.${localStart.year} · '
        '${two(localStart.hour)}:${two(localStart.minute)}–'
        '${two(localEnd.hour)}:${two(localEnd.minute)} Uhr';
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.controller,
      builder: (context, _) {
        final controller = widget.controller;
        return RefreshIndicator(
          onRefresh: controller.loadTrainings,
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              Text(
                'Trainings & Zu-/Absagen',
                style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                      fontWeight: FontWeight.bold,
                    ),
              ),
              const SizedBox(height: 4),
              Text(
                'Kommende Termine deiner Abteilungen mit Sportstätten-Infos und schneller '
                '1-Tippen-Rückmeldung.',
                style: Theme.of(context).textTheme.bodyMedium,
              ),
              const SizedBox(height: 16),
              if (controller.error != null) ...[
                Card(
                  color: Theme.of(context).colorScheme.errorContainer,
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Text(
                      controller.error!,
                      key: const Key('trainings-error-banner'),
                      style: TextStyle(color: Theme.of(context).colorScheme.onErrorContainer),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
              ],
              if (controller.loading && controller.sessions.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 48),
                  child: Center(child: CircularProgressIndicator()),
                )
              else if (controller.sessions.isEmpty)
                const Card(
                  child: Padding(
                    padding: EdgeInsets.all(24),
                    child: Text(
                      'Aktuell sind noch keine kommenden Trainingstermine geplant.',
                      key: Key('trainings-empty-state'),
                    ),
                  ),
                )
              else
                for (final item in controller.sessions) ...[
                  _buildSessionCard(context, item, controller.facilityFor(item)),
                  const SizedBox(height: 12),
                ],
            ],
          ),
        );
      },
    );
  }

  Widget _buildSessionCard(
    BuildContext context,
    TrainingSessionItem item,
    FacilityInfo? facility,
  ) {
    final colorScheme = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final busy = widget.controller.isSubmitting(item.id);

    return Card(
      key: Key('training-card-${item.id}'),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    item.title,
                    style: textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                  ),
                ),
                if (item.cancelled)
                  Chip(
                    label: const Text('Abgesagt'),
                    backgroundColor: colorScheme.errorContainer,
                    labelStyle: TextStyle(color: colorScheme.onErrorContainer),
                  ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              _formatDateRange(item.startsAt, item.endsAt),
              style: textTheme.bodyMedium,
            ),
            if (facility != null) ...[
              const SizedBox(height: 10),
              Container(
                key: Key('training-facility-${item.id}'),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: colorScheme.surfaceContainerHighest.withValues(alpha: 0.45),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Sportstätte: ${facility.displayLabel}',
                      style: textTheme.bodySmall?.copyWith(fontWeight: FontWeight.w600),
                    ),
                    Text(facility.address, style: textTheme.bodySmall),
                    if (facility.mapsUrl != null)
                      Text(
                        'Anfahrt: ${facility.mapsUrl}',
                        style: textTheme.labelSmall?.copyWith(color: colorScheme.primary),
                      ),
                    const SizedBox(height: 6),
                    TextButton.icon(
                      key: Key('training-report-issue-btn-${item.id}'),
                      style: TextButton.styleFrom(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        visualDensity: VisualDensity.compact,
                      ),
                      onPressed: () async {
                        final reported = await showFacilityIssueReportDialog(
                          context,
                          sessionController: widget.controller.sessionController,
                          facility: facility,
                        );
                        if (reported && context.mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            const SnackBar(
                              content: Text('Mangel wurde gemeldet und an den Hallenwart geleitet.'),
                            ),
                          );
                        }
                      },
                      icon: const Icon(Icons.report_problem_outlined, size: 16),
                      label: const Text('Mangel melden'),
                    ),
                  ],
                ),
              ),
            ],
            const SizedBox(height: 12),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                Chip(
                  key: Key('training-yes-count-${item.id}'),
                  label: Text('Zusagen: ${item.yesCount}'),
                ),
                Chip(
                  key: Key('training-maybe-count-${item.id}'),
                  label: Text('Vielleicht: ${item.maybeCount}'),
                ),
                Chip(
                  key: Key('training-no-count-${item.id}'),
                  label: Text('Absagen: ${item.noCount}'),
                ),
              ],
            ),
            if (!item.cancelled) ...[
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  _attendanceButton(
                    sessionId: item.id,
                    status: AttendanceStatus.yes,
                    selected: item.myStatus == AttendanceStatus.yes,
                    busy: busy,
                    label: 'Zusagen',
                    icon: Icons.check_circle_outline,
                  ),
                  _attendanceButton(
                    sessionId: item.id,
                    status: AttendanceStatus.maybe,
                    selected: item.myStatus == AttendanceStatus.maybe,
                    busy: busy,
                    label: 'Vielleicht',
                    icon: Icons.help_outline,
                  ),
                  _attendanceButton(
                    sessionId: item.id,
                    status: AttendanceStatus.no,
                    selected: item.myStatus == AttendanceStatus.no,
                    busy: busy,
                    label: 'Absagen',
                    icon: Icons.cancel_outlined,
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _attendanceButton({
    required String sessionId,
    required AttendanceStatus status,
    required bool selected,
    required bool busy,
    required String label,
    required IconData icon,
  }) {
    final key = Key('training-btn-${status.apiValue.toLowerCase()}-$sessionId');
    final onPressed = busy
        ? null
        : () => widget.controller.submitAttendance(
              sessionId: sessionId,
              nextStatus: status,
            );
    if (selected) {
      return FilledButton.icon(
        key: key,
        onPressed: onPressed,
        icon: Icon(icon, size: 18),
        label: Text(label),
      );
    }
    return OutlinedButton.icon(
      key: key,
      onPressed: onPressed,
      icon: Icon(icon, size: 18),
      label: Text(label),
    );
  }
}
