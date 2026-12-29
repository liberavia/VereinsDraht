<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  exportAuditLogs,
  fetchAuditLogs,
  verifyAuditChain,
  type AuditActorType,
  type AuditExportResult,
  type AuditLogEntry,
  type AuditVerificationResponse,
} from '../api/admin';
import { useAuthStore } from '../stores/auth';

const PAGE_LIMIT = 50;

const ACTOR_TYPE_OPTIONS: ReadonlyArray<{ value: AuditActorType | ''; label: string }> = [
  { value: '', label: 'Alle' },
  { value: 'user', label: 'user' },
  { value: 'admin', label: 'admin' },
  { value: 'mcp_token', label: 'mcp_token' },
  { value: 'webhook', label: 'webhook' },
  { value: 'system', label: 'system' },
];

const authStore = useAuthStore();

const filters = reactive<{
  action: string;
  actor_type: AuditActorType | '';
  from: string;
  to: string;
}>({
  action: '',
  actor_type: '',
  from: '',
  to: '',
});

const items = ref<AuditLogEntry[]>([]);
const total = ref(0);
const offset = ref(0);
const loading = ref(false);
const error = ref<string | null>(null);

const verifying = ref(false);
const verificationResult = ref<AuditVerificationResponse | null>(null);
const verificationError = ref<string | null>(null);

const exportingFormat = ref<'json' | 'csv' | null>(null);
const exportError = ref<string | null>(null);

const expandedIds = ref<Record<number, boolean>>({});

const canGoPrev = computed(() => offset.value > 0 && !loading.value);
const canGoNext = computed(() => offset.value + items.value.length < total.value && !loading.value);

const currentRangeLabel = computed(() => {
  if (total.value === 0) {
    return '0 Einträge';
  }
  const start = offset.value + 1;
  const end = Math.min(offset.value + items.value.length, total.value);
  return `${start}–${end} von ${total.value} Einträgen`;
});

function formatTimestamp(isoValue: string): string {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) {
    return isoValue;
  }
  return parsed.toLocaleString('de-DE');
}

function shortenHash(hash: string): string {
  if (hash.length <= 14) {
    return hash;
  }
  return `${hash.slice(0, 12)}…`;
}

function formatDiff(diff: Record<string, unknown>): string {
  return JSON.stringify(diff ?? {}, null, 2);
}

function toggleExpanded(id: number): void {
  expandedIds.value = {
    ...expandedIds.value,
    [id]: !expandedIds.value[id],
  };
}

function triggerBlobDownload(result: AuditExportResult): void {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return;
  }
  const blob = new Blob([result.content], { type: result.mimeType });
  const objectUrl = URL.createObjectURL(blob);
  try {
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = result.filename;
    link.style.display = 'none';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}

async function loadLogs(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    error.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loading.value = true;
  error.value = null;

  try {
    const response = await fetchAuditLogs(token, {
      action: filters.action,
      actor_type: filters.actor_type,
      from: filters.from,
      to: filters.to,
      limit: PAGE_LIMIT,
      offset: offset.value,
    });
    items.value = response.items;
    total.value = response.total;
  } catch (err) {
    error.value =
      err instanceof Error ? err.message : 'Audit-Logs konnten nicht geladen werden.';
  } finally {
    loading.value = false;
  }
}

async function handleFilterSubmit(): Promise<void> {
  offset.value = 0;
  await loadLogs();
}

async function handleResetFilters(): Promise<void> {
  filters.action = '';
  filters.actor_type = '';
  filters.from = '';
  filters.to = '';
  offset.value = 0;
  await loadLogs();
}

async function handlePrevPage(): Promise<void> {
  if (!canGoPrev.value) {
    return;
  }
  offset.value = Math.max(0, offset.value - PAGE_LIMIT);
  await loadLogs();
}

async function handleNextPage(): Promise<void> {
  if (!canGoNext.value) {
    return;
  }
  offset.value += PAGE_LIMIT;
  await loadLogs();
}

async function handleVerifyChain(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    verificationError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  verifying.value = true;
  verificationError.value = null;

  try {
    verificationResult.value = await verifyAuditChain(token);
  } catch (err) {
    verificationResult.value = null;
    verificationError.value =
      err instanceof Error ? err.message : 'Hash-Ketten-Prüfung fehlgeschlagen.';
  } finally {
    verifying.value = false;
  }
}

async function handleExport(format: 'json' | 'csv'): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    exportError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  exportingFormat.value = format;
  exportError.value = null;

  try {
    const result = await exportAuditLogs(token, format, {
      action: filters.action,
      actor_type: filters.actor_type,
      from: filters.from,
      to: filters.to,
    });
    triggerBlobDownload(result);
  } catch (err) {
    exportError.value =
      err instanceof Error ? err.message : `Export (${format.toUpperCase()}) fehlgeschlagen.`;
  } finally {
    exportingFormat.value = null;
  }
}

onMounted(() => {
  void loadLogs();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Header + Hash-Chain Integrity Panel -->
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <div class="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Audit-Log</h1>
          <p class="mt-1 text-sm text-slate-600">
            Revisionssichere Protokollierung sicherheits- und datenrelevanter Aktionen mit
            kryptografischer Hash-Kette.
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="verify-chain-btn"
            :disabled="verifying"
            class="rounded-lg bg-[var(--brand-primary)] px-3.5 py-2 text-sm font-medium text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
            @click="handleVerifyChain"
          >
            {{ verifying ? 'Prüfe…' : 'Hash-Kette prüfen' }}
          </button>

          <button
            type="button"
            data-testid="export-json-btn"
            :disabled="exportingFormat !== null"
            class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
            @click="handleExport('json')"
          >
            JSON exportieren
          </button>

          <button
            type="button"
            data-testid="export-csv-btn"
            :disabled="exportingFormat !== null"
            class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
            @click="handleExport('csv')"
          >
            CSV exportieren
          </button>
        </div>
      </div>

      <!-- Hash-Chain Verification Status -->
      <div
        v-if="verificationResult?.valid === true"
        role="status"
        data-testid="verify-success-badge"
        class="mt-4 inline-flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm font-semibold text-emerald-800"
      >
        Hash-Kette intakt ({{ verificationResult.checked_entries }} Einträge geprüft)
      </div>

      <div
        v-else-if="verificationResult?.valid === false"
        role="alert"
        data-testid="verify-tamper-alert"
        class="mt-4 rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm font-semibold text-red-800"
      >
        Manipulation erkannt (Eintrag #{{ verificationResult.broken_entry_id ?? '?' }}:
        {{ verificationResult.reason ?? 'Hash-Kette unterbrochen' }})
      </div>

      <div
        v-if="verificationError"
        role="alert"
        class="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700"
      >
        {{ verificationError }}
      </div>

      <div
        v-if="exportError"
        role="alert"
        class="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700"
      >
        {{ exportError }}
      </div>
    </section>

    <!-- Filter Bar -->
    <section class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
      <form
        data-testid="audit-filter-form"
        class="grid gap-4 sm:grid-cols-2 lg:grid-cols-5"
        @submit.prevent="handleFilterSubmit"
      >
        <div>
          <label for="audit-filter-action" class="block text-xs font-semibold text-slate-600">
            Aktion
          </label>
          <input
            id="audit-filter-action"
            v-model="filters.action"
            type="text"
            placeholder="z. B. settings.branding.updated"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
          />
        </div>

        <div>
          <label for="audit-filter-actor-type" class="block text-xs font-semibold text-slate-600">
            Akteur-Typ
          </label>
          <select
            id="audit-filter-actor-type"
            v-model="filters.actor_type"
            class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
          >
            <option
              v-for="option in ACTOR_TYPE_OPTIONS"
              :key="option.label"
              :value="option.value"
            >
              {{ option.label }}
            </option>
          </select>
        </div>

        <div>
          <label for="audit-filter-from" class="block text-xs font-semibold text-slate-600">
            Von
          </label>
          <input
            id="audit-filter-from"
            v-model="filters.from"
            type="datetime-local"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
          />
        </div>

        <div>
          <label for="audit-filter-to" class="block text-xs font-semibold text-slate-600">
            Bis
          </label>
          <input
            id="audit-filter-to"
            v-model="filters.to"
            type="datetime-local"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
          />
        </div>

        <div class="flex items-end gap-2">
          <button
            type="submit"
            data-testid="audit-filter-submit"
            class="flex-1 rounded-lg bg-slate-900 px-3.5 py-2 text-sm font-medium text-white transition hover:bg-slate-800"
          >
            Filtern
          </button>
          <button
            type="button"
            data-testid="audit-filter-reset"
            class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
            @click="handleResetFilters"
          >
            Zurücksetzen
          </button>
        </div>
      </form>
    </section>

    <!-- Audit Table -->
    <section class="rounded-xl border border-slate-200 bg-white shadow-2xs">
      <div
        v-if="error"
        role="alert"
        data-testid="audit-error"
        class="m-5 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
      >
        {{ error }}
      </div>

      <div v-if="loading" class="p-8 text-center text-sm text-slate-500">
        Audit-Logs werden geladen…
      </div>

      <div v-else-if="items.length === 0" class="p-8 text-center text-sm text-slate-500">
        Keine passenden Audit-Log-Einträge gefunden.
      </div>

      <div v-else class="overflow-x-auto">
        <table class="min-w-full divide-y divide-slate-200 text-left text-sm">
          <thead class="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
            <tr>
              <th class="px-4 py-3">ID</th>
              <th class="px-4 py-3">Zeitstempel</th>
              <th class="px-4 py-3">Akteur</th>
              <th class="px-4 py-3">Typ</th>
              <th class="px-4 py-3">Aktion</th>
              <th class="px-4 py-3">Zielressource</th>
              <th class="px-4 py-3">Hash (gekürzt)</th>
              <th class="px-4 py-3 text-right">Details</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-200 bg-white">
            <template v-for="entry in items" :key="entry.id">
              <tr data-testid="audit-row" class="hover:bg-slate-50">
                <td class="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-600">
                  #{{ entry.id }}
                </td>
                <td class="whitespace-nowrap px-4 py-3 text-xs text-slate-600">
                  {{ formatTimestamp(entry.timestamp) }}
                </td>
                <td class="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-800">
                  {{ entry.actor_id }}
                </td>
                <td class="whitespace-nowrap px-4 py-3">
                  <span
                    class="inline-flex rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
                  >
                    {{ entry.actor_type }}
                  </span>
                </td>
                <td class="whitespace-nowrap px-4 py-3 font-medium text-slate-900">
                  {{ entry.action }}
                </td>
                <td class="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-700">
                  {{ entry.target_resource }}
                </td>
                <td
                  class="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-500"
                  :title="entry.entry_hash"
                >
                  {{ shortenHash(entry.entry_hash) }}
                </td>
                <td class="whitespace-nowrap px-4 py-3 text-right">
                  <button
                    type="button"
                    :data-testid="`toggle-diff-${entry.id}`"
                    class="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                    @click="toggleExpanded(entry.id)"
                  >
                    {{ expandedIds[entry.id] ? 'Ausblenden' : 'Diff anzeigen' }}
                  </button>
                </td>
              </tr>

              <tr v-if="expandedIds[entry.id]" class="bg-slate-50/80">
                <td colspan="8" class="px-4 py-3">
                  <div class="space-y-2 text-xs">
                    <div class="flex flex-wrap gap-4 font-mono text-slate-600">
                      <span>entry_hash: {{ entry.entry_hash }}</span>
                      <span>prev_hash: {{ entry.prev_hash }}</span>
                    </div>
                    <pre
                      :data-testid="`metadata-diff-${entry.id}`"
                      class="overflow-x-auto rounded-lg border border-slate-200 bg-slate-900 p-3 font-mono text-xs text-slate-100"
                    >{{ formatDiff(entry.metadata_diff) }}</pre>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <!-- Pagination Footer -->
      <div
        class="flex flex-col items-center justify-between gap-3 border-t border-slate-200 px-4 py-3 text-sm text-slate-600 sm:flex-row"
      >
        <p data-testid="audit-total">
          Gesamt: <span class="font-semibold text-slate-900">{{ total }}</span> ({{
            currentRangeLabel
          }})
        </p>

        <div class="flex items-center gap-2">
          <button
            type="button"
            data-testid="audit-prev-btn"
            :disabled="!canGoPrev"
            class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            @click="handlePrevPage"
          >
            Zurück
          </button>
          <button
            type="button"
            data-testid="audit-next-btn"
            :disabled="!canGoNext"
            class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            @click="handleNextPage"
          >
            Weiter
          </button>
        </div>
      </div>
    </section>
  </div>
</template>
