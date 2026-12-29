<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  createTrainingSeries,
  fetchDivisions,
  fetchFacilities,
  fetchSessionRsvps,
  fetchTrainingSeries,
  fetchTrainingSessions,
  generateTrainingSessions,
  updateTrainingSeries,
  type Division,
  type Facility,
  type SessionRsvpSummary,
  type TrainingSeries,
  type TrainingSession,
} from '../api/trainings';
import HelpTooltip from '../components/HelpTooltip.vue';
import RsvpSummaryCard from '../components/RsvpSummaryCard.vue';
import { useAuthStore } from '../stores/auth';

const WEEKDAYS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 0, label: 'Montag' },
  { value: 1, label: 'Dienstag' },
  { value: 2, label: 'Mittwoch' },
  { value: 3, label: 'Donnerstag' },
  { value: 4, label: 'Freitag' },
  { value: 5, label: 'Samstag' },
  { value: 6, label: 'Sonntag' },
];

const authStore = useAuthStore();

const allDivisions = ref<Division[]>([]);
const facilities = ref<Facility[]>([]);
const seriesList = ref<TrainingSeries[]>([]);
const sessions = ref<TrainingSession[]>([]);

const selectedDivisionId = ref<string>('');
const editingSeriesId = ref<string | null>(null);

const loadingInitial = ref(false);
const loadingLists = ref(false);
const savingSeries = ref(false);
const togglingSeriesId = ref<string | null>(null);
const generating = ref(false);

const loadError = ref<string | null>(null);
const seriesFormError = ref<string | null>(null);
const seriesSuccess = ref<string | null>(null);
const generateSuccess = ref<string | null>(null);
const generateError = ref<string | null>(null);

const rsvpBySessionId = ref<Record<string, SessionRsvpSummary>>({});
const rsvpLoadingBySessionId = ref<Record<string, boolean>>({});
const rsvpErrorBySessionId = ref<Record<string, string | null>>({});

const seriesForm = reactive({
  division_id: '',
  facility_id: '',
  title: '',
  weekday: 0,
  start_time: '18:00',
  end_time: '19:30',
  lead_time_hours: 24,
  active: true,
});

const managedDivisionIds = computed(() => {
  const ids = new Set<string>();
  for (const division of authStore.user?.divisions ?? []) {
    if (division.role === 'division_head' || division.role === 'coach') {
      ids.add(division.division_id);
    }
  }
  return ids;
});

const visibleDivisions = computed<Division[]>(() => {
  if (authStore.isBoard) {
    return allDivisions.value;
  }
  return allDivisions.value.filter((division) => managedDivisionIds.value.has(division.id));
});

const visibleDivisionIdSet = computed(
  () => new Set(visibleDivisions.value.map((division) => division.id)),
);

const divisionNameById = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const division of allDivisions.value) {
    map[division.id] = division.name;
  }
  return map;
});

const facilityNameById = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {};
  for (const facility of facilities.value) {
    map[facility.id] = facility.hall_section
      ? `${facility.name} (${facility.hall_section})`
      : facility.name;
  }
  return map;
});

const isEditingSeries = computed(() => editingSeriesId.value !== null);

const filteredSeries = computed(() =>
  seriesList.value.filter((series) => visibleDivisionIdSet.value.has(series.division_id)),
);

const filteredSessions = computed(() =>
  sessions.value.filter((session) => visibleDivisionIdSet.value.has(session.division_id)),
);

function weekdayLabel(weekday: number): string {
  return WEEKDAYS.find((entry) => entry.value === weekday)?.label ?? `Tag ${weekday}`;
}

function formatTimeShort(timeValue: string): string {
  return timeValue.slice(0, 5);
}

function normalizeTimeForApi(timeValue: string): string {
  const trimmed = timeValue.trim();
  if (/^\d{2}:\d{2}$/.test(trimmed)) {
    return `${trimmed}:00`;
  }
  return trimmed;
}

function parseTimeToMinutes(timeValue: string): number | null {
  const match = /^(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(timeValue.trim());
  if (!match) {
    return null;
  }
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours < 0 || hours > 23 || minutes < 0 || minutes > 59) {
    return null;
  }
  return hours * 60 + minutes;
}

function resetSeriesForm(): void {
  editingSeriesId.value = null;
  seriesForm.division_id = selectedDivisionId.value || visibleDivisions.value[0]?.id || '';
  seriesForm.facility_id = '';
  seriesForm.title = '';
  seriesForm.weekday = 0;
  seriesForm.start_time = '18:00';
  seriesForm.end_time = '19:30';
  seriesForm.lead_time_hours = 24;
  seriesForm.active = true;
  seriesFormError.value = null;
}

function startEditSeries(series: TrainingSeries): void {
  editingSeriesId.value = series.id;
  seriesForm.division_id = series.division_id;
  seriesForm.facility_id = series.facility_id ?? '';
  seriesForm.title = series.title;
  seriesForm.weekday = series.weekday;
  seriesForm.start_time = formatTimeShort(series.start_time);
  seriesForm.end_time = formatTimeShort(series.end_time);
  seriesForm.lead_time_hours = series.lead_time_hours;
  seriesForm.active = series.active;
  seriesFormError.value = null;
  seriesSuccess.value = null;
}

function activeDivisionQueryParam(): string | null {
  if (selectedDivisionId.value) {
    return selectedDivisionId.value;
  }
  return null;
}

async function loadSeriesAndSessions(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  if (!authStore.isBoard && visibleDivisions.value.length === 0) {
    seriesList.value = [];
    sessions.value = [];
    return;
  }

  loadingLists.value = true;
  loadError.value = null;

  try {
    const divisionParam = activeDivisionQueryParam();
    const [loadedSeries, loadedSessions] = await Promise.all([
      fetchTrainingSeries(token, divisionParam),
      fetchTrainingSessions(token, divisionParam),
    ]);
    seriesList.value = loadedSeries;
    sessions.value = loadedSessions;
    rsvpBySessionId.value = {};
    rsvpErrorBySessionId.value = {};
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Trainingsdaten konnten nicht geladen werden.';
  } finally {
    loadingLists.value = false;
  }
}

async function loadInitialData(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loadingInitial.value = true;
  loadError.value = null;

  try {
    const [loadedDivisions, loadedFacilities] = await Promise.all([
      fetchDivisions(token),
      fetchFacilities(token),
    ]);
    allDivisions.value = loadedDivisions;
    facilities.value = loadedFacilities;

    if (!authStore.isBoard) {
      selectedDivisionId.value = visibleDivisions.value[0]?.id ?? '';
    } else {
      selectedDivisionId.value = '';
    }

    resetSeriesForm();
    await loadSeriesAndSessions();
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Stammdaten konnten nicht geladen werden.';
  } finally {
    loadingInitial.value = false;
  }
}

async function handleDivisionFilterChange(): Promise<void> {
  if (!isEditingSeries.value) {
    seriesForm.division_id = selectedDivisionId.value || visibleDivisions.value[0]?.id || '';
  }
  await loadSeriesAndSessions();
}

async function handleSeriesSubmit(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    seriesFormError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  seriesFormError.value = null;
  seriesSuccess.value = null;

  const divisionId = seriesForm.division_id;
  if (!divisionId || !visibleDivisionIdSet.value.has(divisionId)) {
    seriesFormError.value = 'Bitte eine gültige Abteilung auswählen.';
    return;
  }

  const title = seriesForm.title.trim();
  if (!title) {
    seriesFormError.value = 'Der Serientitel darf nicht leer sein.';
    return;
  }

  const startMinutes = parseTimeToMinutes(seriesForm.start_time);
  const endMinutes = parseTimeToMinutes(seriesForm.end_time);
  if (startMinutes === null || endMinutes === null) {
    seriesFormError.value = 'Bitte gültige Start- und Endzeiten angeben.';
    return;
  }
  if (endMinutes <= startMinutes) {
    seriesFormError.value = 'Die Endzeit muss nach der Startzeit liegen.';
    return;
  }

  if (Number(seriesForm.lead_time_hours) < 0 || Number.isNaN(Number(seriesForm.lead_time_hours))) {
    seriesFormError.value = 'Die Vorlaufzeit muss mindestens 0 Stunden betragen.';
    return;
  }

  savingSeries.value = true;

  try {
    const startTimeApi = normalizeTimeForApi(seriesForm.start_time);
    const endTimeApi = normalizeTimeForApi(seriesForm.end_time);
    const facilityId = seriesForm.facility_id || null;
    const leadTimeHours = Number(seriesForm.lead_time_hours);

    if (editingSeriesId.value) {
      const updated = await updateTrainingSeries(token, editingSeriesId.value, {
        facility_id: facilityId,
        title,
        weekday: Number(seriesForm.weekday),
        start_time: startTimeApi,
        end_time: endTimeApi,
        lead_time_hours: leadTimeHours,
        active: seriesForm.active,
      });
      seriesList.value = seriesList.value.map((item) =>
        item.id === updated.id ? updated : item,
      );
      resetSeriesForm();
      seriesSuccess.value = `Trainingsserie „${updated.title}“ wurde aktualisiert.`;
    } else {
      const created = await createTrainingSeries(token, {
        division_id: divisionId,
        facility_id: facilityId,
        title,
        weekday: Number(seriesForm.weekday),
        start_time: startTimeApi,
        end_time: endTimeApi,
        lead_time_hours: leadTimeHours,
        active: seriesForm.active,
      });
      seriesList.value = [...seriesList.value, created];
      resetSeriesForm();
      seriesSuccess.value = `Trainingsserie „${created.title}“ wurde angelegt.`;
    }
  } catch (err) {
    seriesFormError.value =
      err instanceof Error ? err.message : 'Speichern der Trainingsserie fehlgeschlagen.';
  } finally {
    savingSeries.value = false;
  }
}

async function handleToggleSeriesActive(series: TrainingSeries): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    seriesFormError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  togglingSeriesId.value = series.id;
  seriesFormError.value = null;
  seriesSuccess.value = null;

  try {
    const updated = await updateTrainingSeries(token, series.id, {
      active: !series.active,
    });
    seriesList.value = seriesList.value.map((item) => (item.id === updated.id ? updated : item));
    seriesSuccess.value = updated.active
      ? `Trainingsserie „${updated.title}“ wurde aktiviert.`
      : `Trainingsserie „${updated.title}“ wurde deaktiviert.`;
  } catch (err) {
    seriesFormError.value =
      err instanceof Error ? err.message : 'Statuswechsel der Trainingsserie fehlgeschlagen.';
  } finally {
    togglingSeriesId.value = null;
  }
}

async function handleGenerateSessions(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    generateError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  generating.value = true;
  generateError.value = null;
  generateSuccess.value = null;

  try {
    const result = await generateTrainingSessions(token, {
      horizon_days: 14,
      division_id: activeDivisionQueryParam(),
    });
    generateSuccess.value =
      result.created_count === 1
        ? '1 neuer Trainingstermin wurde für die nächsten 14 Tage generiert.'
        : `${result.created_count} neue Trainingstermine wurden für die nächsten 14 Tage generiert.`;

    const refreshed = await fetchTrainingSessions(token, activeDivisionQueryParam());
    sessions.value = refreshed;
    rsvpBySessionId.value = {};
    rsvpErrorBySessionId.value = {};
  } catch (err) {
    generateError.value =
      err instanceof Error ? err.message : 'Termingenerierung fehlgeschlagen.';
  } finally {
    generating.value = false;
  }
}

async function handleToggleRsvpDetails(sessionId: string): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    rsvpErrorBySessionId.value = {
      ...rsvpErrorBySessionId.value,
      [sessionId]: 'Keine aktive Sitzung gefunden.',
    };
    return;
  }

  if (rsvpBySessionId.value[sessionId]) {
    return;
  }

  rsvpLoadingBySessionId.value = {
    ...rsvpLoadingBySessionId.value,
    [sessionId]: true,
  };
  rsvpErrorBySessionId.value = {
    ...rsvpErrorBySessionId.value,
    [sessionId]: null,
  };

  try {
    const summary = await fetchSessionRsvps(token, sessionId);
    rsvpBySessionId.value = {
      ...rsvpBySessionId.value,
      [sessionId]: summary,
    };
  } catch (err) {
    rsvpErrorBySessionId.value = {
      ...rsvpErrorBySessionId.value,
      [sessionId]:
        err instanceof Error ? err.message : 'Rückmeldungen konnten nicht geladen werden.',
    };
  } finally {
    rsvpLoadingBySessionId.value = {
      ...rsvpLoadingBySessionId.value,
      [sessionId]: false,
    };
  }
}

onMounted(() => {
  void loadInitialData();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Page Header & Division Filter -->
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <div class="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Trainingszeiten & Zu-/Absagen</h1>
          <p class="mt-1 text-sm text-slate-600">
            Hier verwalten Sie wiederkehrende Trainingsserien, erzeugen kommende Termine und sehen
            die aktuellen Zu-/Absagen der Teilnehmenden je Trainingseinheit.
          </p>
        </div>

        <div class="flex flex-wrap items-end gap-3">
          <div>
            <label for="trainings-division-filter" class="block text-xs font-semibold text-slate-600">
              Abteilung filtern
            </label>
            <select
              id="trainings-division-filter"
              v-model="selectedDivisionId"
              data-testid="division-filter"
              :disabled="loadingInitial || visibleDivisions.length === 0"
              class="mt-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              @change="handleDivisionFilterChange"
            >
              <option v-if="authStore.isBoard" value="">Alle Abteilungen</option>
              <option
                v-for="division in visibleDivisions"
                :key="division.id"
                :value="division.id"
              >
                {{ division.name }}
              </option>
            </select>
          </div>

          <div class="flex items-center gap-1.5">
            <button
              type="button"
              data-testid="generate-sessions-btn"
              :disabled="generating || visibleDivisions.length === 0"
              class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
              @click="handleGenerateSessions"
            >
              {{ generating ? 'Generiere…' : 'Kommende Termine generieren (14 Tage)' }}
            </button>
            <HelpTooltip
              label="Hilfe zum Termine generieren"
              text="Erzeugt aus allen aktiven Trainingsserien konkrete Trainingstermine für die nächsten 14 Tage. Bereits vorhandene Termine werden dabei nicht überschrieben."
            />
          </div>
        </div>
      </div>

      <div
        v-if="generateSuccess"
        role="status"
        data-testid="generate-success"
        class="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800"
      >
        {{ generateSuccess }}
      </div>

      <div
        v-if="generateError"
        role="alert"
        data-testid="generate-error"
        class="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
      >
        {{ generateError }}
      </div>
    </section>

    <div
      v-if="loadError"
      role="alert"
      data-testid="trainings-load-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ loadError }}
    </div>

    <div
      v-if="loadingInitial"
      data-testid="trainings-loading"
      class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
    >
      Trainingsdaten werden geladen…
    </div>

    <div
      v-else-if="visibleDivisions.length === 0"
      data-testid="trainings-no-divisions"
      class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
    >
      Für Ihr Konto sind aktuell keine verwaltbaren Abteilungen zugewiesen.
    </div>

    <template v-else>
      <!-- Section 1: Recurring Training Series -->
      <section class="space-y-4">
        <h2 class="text-lg font-semibold text-slate-900">Wiederkehrende Trainingsserien</h2>

        <div
          v-if="seriesSuccess"
          role="status"
          data-testid="series-success"
          class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800"
        >
          {{ seriesSuccess }}
        </div>

        <div class="grid gap-6 lg:grid-cols-3">
          <!-- Series Form -->
          <div class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs lg:col-span-1">
            <div class="flex items-center justify-between gap-2">
              <h3 data-testid="series-form-title" class="text-base font-semibold text-slate-900">
                {{ isEditingSeries ? 'Trainingsserie bearbeiten' : 'Neue Trainingsserie' }}
              </h3>
              <button
                v-if="isEditingSeries"
                type="button"
                data-testid="series-cancel-edit-btn"
                class="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                @click="resetSeriesForm"
              >
                Abbrechen
              </button>
            </div>

            <form data-testid="series-form" class="mt-4 space-y-3.5" @submit.prevent="handleSeriesSubmit">
              <div>
                <label for="series-division" class="block text-xs font-semibold text-slate-700">
                  Abteilung *
                </label>
                <select
                  id="series-division"
                  v-model="seriesForm.division_id"
                  data-testid="series-division-select"
                  :disabled="isEditingSeries"
                  required
                  class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none disabled:bg-slate-100"
                >
                  <option
                    v-for="division in visibleDivisions"
                    :key="division.id"
                    :value="division.id"
                  >
                    {{ division.name }}
                  </option>
                </select>
              </div>

              <div>
                <label for="series-title" class="block text-xs font-semibold text-slate-700">
                  Titel *
                </label>
                <input
                  id="series-title"
                  v-model="seriesForm.title"
                  type="text"
                  required
                  maxlength="200"
                  placeholder="z. B. Herren-Training"
                  class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                />
              </div>

              <div>
                <label for="series-facility" class="block text-xs font-semibold text-slate-700">
                  Sportstätte (optional)
                </label>
                <select
                  id="series-facility"
                  v-model="seriesForm.facility_id"
                  class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                >
                  <option value="">Keine Sportstätte</option>
                  <option
                    v-for="facility in facilities"
                    :key="facility.id"
                    :value="facility.id"
                  >
                    {{ facilityNameById[facility.id] }}
                  </option>
                </select>
              </div>

              <div>
                <label for="series-weekday" class="block text-xs font-semibold text-slate-700">
                  Wochentag *
                </label>
                <select
                  id="series-weekday"
                  v-model.number="seriesForm.weekday"
                  class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                >
                  <option
                    v-for="day in WEEKDAYS"
                    :key="day.value"
                    :value="day.value"
                  >
                    {{ day.label }}
                  </option>
                </select>
              </div>

              <div class="grid grid-cols-2 gap-3">
                <div>
                  <label for="series-start-time" class="block text-xs font-semibold text-slate-700">
                    Startzeit *
                  </label>
                  <input
                    id="series-start-time"
                    v-model="seriesForm.start_time"
                    type="time"
                    required
                    class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                  />
                </div>
                <div>
                  <label for="series-end-time" class="block text-xs font-semibold text-slate-700">
                    Endzeit *
                  </label>
                  <input
                    id="series-end-time"
                    v-model="seriesForm.end_time"
                    type="time"
                    required
                    class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <div class="flex items-center gap-1.5">
                  <label for="series-lead-time" class="block text-xs font-semibold text-slate-700">
                    Vorlaufzeit (Stunden)
                  </label>
                  <HelpTooltip
                    label="Hilfe zur Vorlaufzeit"
                    text="Gibt an, wie viele Stunden vor Trainingsbeginn die Erinnerung und die Abfrage für Zu- und Absagen in der App geöffnet werden."
                  />
                </div>
                <input
                  id="series-lead-time"
                  v-model.number="seriesForm.lead_time_hours"
                  type="number"
                  min="0"
                  required
                  class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                />
              </div>

              <div class="flex items-center gap-2">
                <label class="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    id="series-active"
                    v-model="seriesForm.active"
                    type="checkbox"
                    class="h-4 w-4 rounded border-slate-300 text-[var(--brand-primary)]"
                  />
                  <span>Serie aktiv</span>
                </label>
                <HelpTooltip
                  label="Hilfe zu Serie aktiv"
                  text="Nur aktive Serien erzeugen beim Generieren neue kommende Trainingstermine. Pausierte Serien bleiben gespeichert, legen aber keine Termine an."
                />
              </div>

              <div
                v-if="seriesFormError"
                role="alert"
                data-testid="series-form-error"
                class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
              >
                {{ seriesFormError }}
              </div>

              <button
                type="submit"
                data-testid="series-submit-btn"
                :disabled="savingSeries"
                class="w-full rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {{
                  savingSeries
                    ? 'Speichern…'
                    : isEditingSeries
                      ? 'Serie aktualisieren'
                      : 'Trainingsserie anlegen'
                }}
              </button>
            </form>
          </div>

          <!-- Series List -->
          <div class="space-y-3 lg:col-span-2">
            <div
              v-if="loadingLists"
              class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
            >
              Serien werden geladen…
            </div>

            <div
              v-else-if="filteredSeries.length === 0"
              data-testid="series-empty"
              class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
            >
              Keine Trainingsserien für diese Auswahl vorhanden.
            </div>

            <article
              v-for="series in filteredSeries"
              :key="series.id"
              data-testid="series-card"
              :data-series-id="series.id"
              class="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-5 shadow-2xs sm:flex-row sm:items-center sm:justify-between"
            >
              <div class="space-y-1.5">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 class="text-base font-semibold text-slate-900">
                    {{ series.title }}
                  </h3>
                  <span
                    class="inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold"
                    :class="
                      series.active
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-slate-200 text-slate-700'
                    "
                  >
                    {{ series.active ? 'Aktiv' : 'Inaktiv' }}
                  </span>
                  <span
                    v-if="divisionNameById[series.division_id]"
                    class="inline-flex rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
                  >
                    {{ divisionNameById[series.division_id] }}
                  </span>
                  <span
                    v-if="series.facility_id && facilityNameById[series.facility_id]"
                    class="inline-flex rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 text-xs font-medium text-sky-800"
                  >
                    {{ facilityNameById[series.facility_id] }}
                  </span>
                </div>

                <p class="text-sm text-slate-600">
                  {{ weekdayLabel(series.weekday) }}, {{ formatTimeShort(series.start_time) }} –
                  {{ formatTimeShort(series.end_time) }} Uhr · Vorlauf:
                  {{ series.lead_time_hours }} Std.
                </p>
              </div>

              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  :data-testid="`series-edit-btn-${series.id}`"
                  class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
                  @click="startEditSeries(series)"
                >
                  Bearbeiten
                </button>
                <button
                  type="button"
                  :data-testid="`series-toggle-active-btn-${series.id}`"
                  :disabled="togglingSeriesId === series.id"
                  class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
                  @click="handleToggleSeriesActive(series)"
                >
                  {{ series.active ? 'Deaktivieren' : 'Aktivieren' }}
                </button>
              </div>
            </article>
          </div>
        </div>
      </section>

      <!-- Section 2: Upcoming Sessions & Responses -->
      <section class="space-y-4">
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-lg font-semibold text-slate-900">Kommende Trainingstermine & Rückmeldungen</h2>
          <button
            type="button"
            data-testid="refresh-sessions-btn"
            :disabled="loadingLists"
            class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
            @click="loadSeriesAndSessions"
          >
            Aktualisieren
          </button>
        </div>

        <div
          v-if="loadingLists"
          class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
        >
          Termine werden geladen…
        </div>

        <div
          v-else-if="filteredSessions.length === 0"
          data-testid="sessions-empty"
          class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
        >
          Keine kommenden Trainingstermine vorhanden. Nutzen Sie „Kommende Termine generieren“, um
          Termine aus aktiven Serien zu erzeugen.
        </div>

        <div v-else class="space-y-4">
          <RsvpSummaryCard
            v-for="session in filteredSessions"
            :key="session.id"
            :session="session"
            :division-name="divisionNameById[session.division_id] ?? null"
            :facility-name="session.facility_id ? facilityNameById[session.facility_id] ?? null : null"
            :rsvp-summary="rsvpBySessionId[session.id] ?? null"
            :loading-details="Boolean(rsvpLoadingBySessionId[session.id])"
            :details-error="rsvpErrorBySessionId[session.id] ?? null"
            @toggle-details="handleToggleRsvpDetails"
          />
        </div>
      </section>
    </template>
  </div>
</template>
