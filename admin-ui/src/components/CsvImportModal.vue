<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { importMembersCsv, type CsvImportSummary } from '../api/members';
import { useAuthStore } from '../stores/auth';

const SAMPLE_CSV_HEADER = 'display_name;email;divisions;role;external_id';

const props = defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  close: [];
  imported: [summary: CsvImportSummary];
}>();

const authStore = useAuthStore();

const csvText = ref('');
const selectedFileName = ref<string | null>(null);
const dryRunLoading = ref(false);
const commitLoading = ref(false);
const errorMessage = ref<string | null>(null);
const dryRunSummary = ref<CsvImportSummary | null>(null);
const dryRunCheckedText = ref<string | null>(null);
const commitSummary = ref<CsvImportSummary | null>(null);

const hasCsvText = computed(() => csvText.value.trim().length > 0);
const isBusy = computed(() => dryRunLoading.value || commitLoading.value);
const canCommit = computed(
  () =>
    dryRunSummary.value !== null &&
    dryRunCheckedText.value === csvText.value &&
    hasCsvText.value &&
    !isBusy.value,
);

const activeSummary = computed(() => commitSummary.value ?? dryRunSummary.value);

watch(csvText, (nextValue) => {
  if (dryRunCheckedText.value !== null && nextValue !== dryRunCheckedText.value) {
    dryRunSummary.value = null;
    dryRunCheckedText.value = null;
    commitSummary.value = null;
  }
});

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) {
      return;
    }
    errorMessage.value = null;
    commitSummary.value = null;
  },
);

function delimiterLabel(delimiter: string): string {
  switch (delimiter) {
    case ';':
      return 'Semikolon (;)';
    case ',':
      return 'Komma (,)';
    case '\t':
      return 'Tabulator (\\t)';
    default:
      return delimiter;
  }
}

async function readFileAsText(file: File): Promise<string> {
  if (typeof file.text === 'function') {
    return file.text();
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : '');
    reader.onerror = () => reject(new Error('Datei konnte nicht gelesen werden.'));
    reader.readAsText(file, 'utf-8');
  });
}

async function handleFileChange(event: Event): Promise<void> {
  const target = event.target as HTMLInputElement | null;
  const file = target?.files?.[0];
  if (!file) {
    return;
  }

  errorMessage.value = null;
  selectedFileName.value = file.name;
  try {
    csvText.value = await readFileAsText(file);
  } catch (err) {
    errorMessage.value =
      err instanceof Error ? err.message : 'CSV-Datei konnte nicht eingelesen werden.';
  }
}

async function runDryRun(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    errorMessage.value = 'Keine aktive Sitzung gefunden.';
    return;
  }
  if (!hasCsvText.value) {
    errorMessage.value = 'Bitte zunächst eine CSV-Datei wählen oder CSV-Daten einfügen.';
    return;
  }

  dryRunLoading.value = true;
  errorMessage.value = null;
  commitSummary.value = null;

  try {
    const snapshot = csvText.value;
    const summary = await importMembersCsv(token, snapshot, true);
    dryRunSummary.value = summary;
    dryRunCheckedText.value = snapshot;
  } catch (err) {
    dryRunSummary.value = null;
    dryRunCheckedText.value = null;
    errorMessage.value =
      err instanceof Error ? err.message : 'Dry-Run-Prüfung fehlgeschlagen.';
  } finally {
    dryRunLoading.value = false;
  }
}

async function runCommit(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    errorMessage.value = 'Keine aktive Sitzung gefunden.';
    return;
  }
  if (!canCommit.value) {
    return;
  }

  commitLoading.value = true;
  errorMessage.value = null;

  try {
    const summary = await importMembersCsv(token, csvText.value, false);
    commitSummary.value = summary;
    emit('imported', summary);
  } catch (err) {
    errorMessage.value =
      err instanceof Error ? err.message : 'CSV-Import konnte nicht abgeschlossen werden.';
  } finally {
    commitLoading.value = false;
  }
}

function handleClose(): void {
  if (isBusy.value) {
    return;
  }
  emit('close');
}
</script>

<template>
  <div
    v-if="open"
    role="dialog"
    aria-modal="true"
    aria-label="CSV-Mitgliederimport"
    data-testid="csv-import-modal"
    class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/60 p-4 sm:items-center sm:p-6"
    @click.self="handleClose"
  >
    <div class="w-full max-w-3xl rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
      <div class="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">
            2-Schritt-Massenimport
          </p>
          <h2 class="text-xl font-bold text-[var(--brand-secondary)]">
            CSV-Mitgliederimport
          </h2>
          <p class="mt-1 text-sm text-slate-600">
            Schritt 1: Vorschau prüfen (Dry-Run). Schritt 2: Geprüften Import verbindlich ausführen.
          </p>
        </div>

        <button
          type="button"
          data-testid="csv-close-btn"
          :disabled="isBusy"
          class="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
          @click="handleClose"
        >
          Schließen
        </button>
      </div>

      <div class="mt-5 space-y-5">
        <!-- File Upload & Textarea -->
        <div class="space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-3">
            <div>
              <label
                for="csv-file-upload"
                class="block text-sm font-medium text-slate-800"
              >
                CSV-Datei auswählen (.csv)
              </label>
              <p class="text-xs text-slate-500">
                UTF-8-kodiert, Semikolon oder Komma als Trennzeichen.
                <span v-if="selectedFileName" class="font-medium text-slate-700">
                  Gewählt: {{ selectedFileName }}
                </span>
              </p>
            </div>
            <input
              id="csv-file-upload"
              data-testid="csv-file-input"
              type="file"
              accept=".csv,text/csv"
              class="text-xs text-slate-700 file:mr-3 file:rounded-lg file:border file:border-slate-300 file:bg-white file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-slate-700 hover:file:bg-slate-100"
              @change="handleFileChange"
            />
          </div>

          <div>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <label for="csv-text-area" class="block text-sm font-medium text-slate-700">
                Oder CSV-Inhalt direkt einfügen
              </label>
              <span class="font-mono text-xs text-slate-500">
                Kopfzeile: {{ SAMPLE_CSV_HEADER }}
              </span>
            </div>
            <textarea
              id="csv-text-area"
              v-model="csvText"
              data-testid="csv-text-input"
              rows="7"
              :placeholder="`${SAMPLE_CSV_HEADER}\nMax Mustermann;max@verein.de;turnen;member;EXT-101`"
              class="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>
        </div>

        <!-- Error Banner -->
        <div
          v-if="errorMessage"
          role="alert"
          data-testid="csv-import-error"
          class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
        >
          {{ errorMessage }}
        </div>

        <!-- Action Buttons -->
        <div class="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            data-testid="csv-dry-run-btn"
            :disabled="!hasCsvText || isBusy"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            @click="runDryRun"
          >
            {{ dryRunLoading ? 'Prüfe Vorschau…' : 'Vorschau prüfen (Dry-Run)' }}
          </button>

          <button
            type="button"
            data-testid="csv-commit-btn"
            :disabled="!canCommit"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            @click="runCommit"
          >
            {{ commitLoading ? 'Importiere…' : 'Import verbindlich ausführen' }}
          </button>
        </div>

        <!-- Dry-Run / Final Summary Report -->
        <section
          v-if="activeSummary"
          data-testid="csv-import-report"
          class="space-y-4 rounded-xl border p-4"
          :class="
            activeSummary.dry_run
              ? 'border-amber-200 bg-amber-50/50'
              : 'border-emerald-200 bg-emerald-50/60'
          "
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-sm font-bold text-slate-900">
              {{
                activeSummary.dry_run
                  ? 'Dry-Run-Vorschau (noch nicht gespeichert)'
                  : 'Import erfolgreich abgeschlossen'
              }}
            </h3>
            <span class="rounded-full bg-white px-2.5 py-0.5 text-xs font-medium text-slate-700 ring-1 ring-slate-200">
              Trennzeichen: {{ delimiterLabel(activeSummary.delimiter) }}
            </span>
          </div>

          <dl class="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div class="rounded-lg bg-white p-3 ring-1 ring-slate-200">
              <dt class="text-xs text-slate-500">Zeilen gesamt</dt>
              <dd data-testid="csv-total-rows" class="mt-0.5 text-lg font-bold text-slate-900">
                {{ activeSummary.total_rows }}
              </dd>
            </div>
            <div class="rounded-lg bg-white p-3 ring-1 ring-emerald-200">
              <dt class="text-xs text-emerald-700">Neu angelegt</dt>
              <dd data-testid="csv-created-count" class="mt-0.5 text-lg font-bold text-emerald-700">
                {{ activeSummary.created_count }}
              </dd>
            </div>
            <div class="rounded-lg bg-white p-3 ring-1 ring-blue-200">
              <dt class="text-xs text-blue-700">Aktualisiert</dt>
              <dd data-testid="csv-updated-count" class="mt-0.5 text-lg font-bold text-blue-700">
                {{ activeSummary.updated_count }}
              </dd>
            </div>
            <div class="rounded-lg bg-white p-3 ring-1 ring-amber-200">
              <dt class="text-xs text-amber-700">Übersprungen</dt>
              <dd data-testid="csv-skipped-count" class="mt-0.5 text-lg font-bold text-amber-700">
                {{ activeSummary.skipped_count }}
              </dd>
            </div>
          </dl>

          <div v-if="activeSummary.errors.length > 0" class="space-y-2">
            <h4 class="text-xs font-semibold uppercase tracking-wide text-rose-700">
              Gefundene Zeilenfehler ({{ activeSummary.errors.length }})
            </h4>
            <div class="overflow-x-auto rounded-lg border border-rose-200 bg-white">
              <table data-testid="csv-errors-table" class="min-w-full divide-y divide-rose-100 text-left text-xs">
                <thead class="bg-rose-50 text-rose-800">
                  <tr>
                    <th class="px-3 py-2 font-semibold">Zeile</th>
                    <th class="px-3 py-2 font-semibold">Feld</th>
                    <th class="px-3 py-2 font-semibold">Fehler</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-slate-100 text-slate-700">
                  <tr
                    v-for="(errItem, idx) in activeSummary.errors"
                    :key="`${errItem.row_number}-${idx}`"
                    data-testid="csv-error-row"
                  >
                    <td class="px-3 py-2 font-mono font-semibold">{{ errItem.row_number }}</td>
                    <td class="px-3 py-2 font-mono">{{ errItem.field ?? '–' }}</td>
                    <td class="px-3 py-2">{{ errItem.message }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
