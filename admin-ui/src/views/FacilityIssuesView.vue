<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import {
  ISSUE_CATEGORY_LABELS,
  ISSUE_STATUS_LABELS,
  createFacilityIssue,
  downloadFacilityIssuesCsv,
  fetchFacilityIssues,
  updateFacilityIssue,
  type FacilityIssueCategory,
  type FacilityIssueItem,
  type FacilityIssueStatus,
} from '../api/facilityIssues';
import { fetchFacilities, type Facility } from '../api/trainings';
import { useAuthStore } from '../stores/auth';

const STATUS_BADGE_CLASS: Record<FacilityIssueStatus, string> = {
  OPEN: 'bg-amber-100 text-amber-800',
  REPORTED_TO_MUNICIPALITY: 'bg-sky-100 text-sky-800',
  RESOLVED: 'bg-emerald-100 text-emerald-800',
};

const authStore = useAuthStore();

const facilities = ref<Facility[]>([]);
const issues = ref<FacilityIssueItem[]>([]);
const loading = ref(false);
const loadError = ref<string | null>(null);
const actionSuccess = ref<string | null>(null);
const actionError = ref<string | null>(null);

const filterFacilityId = ref('');
const filterStatus = ref<FacilityIssueStatus | ''>('');

const formOpen = ref(false);
const submitting = ref(false);
const createForm = reactive<{
  facility_id: string;
  category: FacilityIssueCategory;
  title: string;
  description: string;
}>({
  facility_id: '',
  category: 'EQUIPMENT',
  title: '',
  description: '',
});

const updatingId = ref<string | null>(null);
const exporting = ref(false);
const referenceByIssueId = reactive<Record<string, string>>({});

function formatDate(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleString('de-DE', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

async function loadData(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    return;
  }
  loading.value = true;
  loadError.value = null;
  try {
    const [loadedFacilities, loadedIssues] = await Promise.all([
      fetchFacilities(token),
      fetchFacilityIssues(token, {
        facility_id: filterFacilityId.value || undefined,
        status: filterStatus.value || undefined,
      }),
    ]);
    facilities.value = loadedFacilities;
    issues.value = loadedIssues;
    if (!createForm.facility_id && loadedFacilities.length > 0) {
      createForm.facility_id = loadedFacilities[0].id;
    }
    for (const issue of loadedIssues) {
      if (!(issue.id in referenceByIssueId)) {
        referenceByIssueId[issue.id] = issue.municipality_reference ?? '';
      }
    }
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : 'Mängelmeldungen konnten nicht geladen werden.';
  } finally {
    loading.value = false;
  }
}

async function submitNewIssue(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    return;
  }
  if (!createForm.facility_id || !createForm.title.trim() || !createForm.description.trim()) {
    actionError.value = 'Bitte Sportstätte, Titel und Beschreibung ausfüllen.';
    return;
  }

  submitting.value = true;
  actionError.value = null;
  actionSuccess.value = null;
  try {
    const created = await createFacilityIssue(token, {
      facility_id: createForm.facility_id,
      category: createForm.category,
      title: createForm.title.trim(),
      description: createForm.description.trim(),
    });
    issues.value = [created, ...issues.value];
    createForm.title = '';
    createForm.description = '';
    formOpen.value = false;
    actionSuccess.value = `Mangel „${created.title}“ wurde gemeldet.`;
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'Mangel konnte nicht gemeldet werden.';
  } finally {
    submitting.value = false;
  }
}

async function changeIssueStatus(
  issue: FacilityIssueItem,
  nextStatus: FacilityIssueStatus,
): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    return;
  }
  updatingId.value = issue.id;
  actionError.value = null;
  actionSuccess.value = null;

  try {
    const refValue = (referenceByIssueId[issue.id] ?? '').trim();
    const updated = await updateFacilityIssue(token, issue.id, {
      status: nextStatus,
      municipality_reference: refValue || null,
    });
    issues.value = issues.value.map((item) => (item.id === updated.id ? updated : item));
    actionSuccess.value = `Status für „${updated.title}“ auf „${ISSUE_STATUS_LABELS[updated.status]}“ gesetzt.`;
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'Statuswechsel fehlgeschlagen.';
  } finally {
    updatingId.value = null;
  }
}

async function handleExportCsv(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    return;
  }
  exporting.value = true;
  actionError.value = null;
  actionSuccess.value = null;

  try {
    const csvContent = await downloadFacilityIssuesCsv(token, {
      facility_id: filterFacilityId.value || undefined,
      status: filterStatus.value || undefined,
    });
    if (typeof window !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'sportamt-maengelbericht.csv';
      link.click();
      URL.revokeObjectURL(url);
    }
    actionSuccess.value = 'Sportamt-CSV-Bericht wurde exportiert.';
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'Sportamt-Export fehlgeschlagen.';
  } finally {
    exporting.value = false;
  }
}

onMounted(() => {
  void loadData();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Header -->
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Sportstätten-Mängelmelder</h1>
          <p class="mt-1 text-sm text-slate-600">
            Schäden, Sicherheitsmängel und Reinigungsbedarf zentral erfassen, an das Sportamt melden
            und bis zur Behebung nachverfolgen.
          </p>
        </div>

        <div class="flex flex-wrap gap-2">
          <button
            type="button"
            data-testid="toggle-create-issue-btn"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90"
            @click="formOpen = !formOpen"
          >
            {{ formOpen ? 'Formular schließen' : '+ Mangel melden' }}
          </button>

          <button
            v-if="authStore.isDivisionHead"
            type="button"
            data-testid="export-issues-csv-btn"
            :disabled="exporting"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
            @click="handleExportCsv"
          >
            {{ exporting ? 'Exportiere…' : 'Sportamt-CSV exportieren' }}
          </button>
        </div>
      </div>

      <!-- Create Issue Form -->
      <form
        v-if="formOpen"
        data-testid="create-issue-form"
        class="mt-6 space-y-4 rounded-xl border border-slate-200 bg-slate-50 p-4"
        @submit.prevent="submitNewIssue"
      >
        <div class="grid gap-4 sm:grid-cols-2">
          <div>
            <label for="issue-facility" class="block text-sm font-medium text-slate-700">
              Sportstätte *
            </label>
            <select
              id="issue-facility"
              v-model="createForm.facility_id"
              data-testid="issue-facility-select"
              required
              class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="" disabled>Sportstätte wählen…</option>
              <option v-for="fac in facilities" :key="fac.id" :value="fac.id">
                {{ fac.name }}{{ fac.hall_section ? ` (${fac.hall_section})` : '' }}
              </option>
            </select>
          </div>

          <div>
            <label for="issue-category" class="block text-sm font-medium text-slate-700">
              Kategorie *
            </label>
            <select
              id="issue-category"
              v-model="createForm.category"
              data-testid="issue-category-select"
              class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option
                v-for="(label, key) in ISSUE_CATEGORY_LABELS"
                :key="key"
                :value="key"
              >
                {{ label }}
              </option>
            </select>
          </div>

          <div class="sm:col-span-2">
            <label for="issue-title" class="block text-sm font-medium text-slate-700">
              Kurzbeschreibung / Titel *
            </label>
            <input
              id="issue-title"
              v-model="createForm.title"
              data-testid="issue-title-input"
              type="text"
              required
              minlength="3"
              maxlength="200"
              placeholder="z. B. Hallenbeleuchtung Feld B defekt"
              class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            />
          </div>

          <div class="sm:col-span-2">
            <label for="issue-description" class="block text-sm font-medium text-slate-700">
              Details *
            </label>
            <textarea
              id="issue-description"
              v-model="createForm.description"
              data-testid="issue-description-input"
              rows="3"
              required
              minlength="3"
              maxlength="4000"
              placeholder="Genauer Ort, Ausmaß des Mangels, ggf. Sicherheitsrisiko…"
              class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            />
          </div>
        </div>

        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
            @click="formOpen = false"
          >
            Abbrechen
          </button>
          <button
            type="submit"
            data-testid="issue-submit-btn"
            :disabled="submitting"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white hover:opacity-90 disabled:opacity-60"
          >
            {{ submitting ? 'Melde…' : 'Mangel absenden' }}
          </button>
        </div>
      </form>
    </section>

    <!-- Feedback Banners -->
    <div
      v-if="actionSuccess"
      data-testid="issues-success-banner"
      class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
    >
      {{ actionSuccess }}
    </div>
    <div
      v-if="actionError || loadError"
      role="alert"
      data-testid="issues-error-banner"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ actionError || loadError }}
    </div>

    <!-- Filters -->
    <section class="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
      <div class="grid gap-3 sm:grid-cols-3">
        <select
          v-model="filterFacilityId"
          data-testid="filter-issue-facility"
          class="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          @change="loadData"
        >
          <option value="">Alle Sportstätten</option>
          <option v-for="fac in facilities" :key="fac.id" :value="fac.id">
            {{ fac.name }}
          </option>
        </select>

        <select
          v-model="filterStatus"
          data-testid="filter-issue-status"
          class="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          @change="loadData"
        >
          <option value="">Alle Status</option>
          <option value="OPEN">Offen</option>
          <option value="REPORTED_TO_MUNICIPALITY">An Sportamt gemeldet</option>
          <option value="RESOLVED">Behoben</option>
        </select>

        <button
          type="button"
          class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          @click="loadData"
        >
          Aktualisieren
        </button>
      </div>
    </section>

    <!-- Issues List -->
    <section class="space-y-3">
      <div v-if="loading" class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Mängelmeldungen werden geladen…
      </div>

      <div
        v-else-if="issues.length === 0"
        data-testid="issues-empty-state"
        class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500"
      >
        Keine Mängelmeldungen für die aktuellen Filter vorhanden.
      </div>

      <article
        v-for="issue in issues"
        :key="issue.id"
        :data-testid="`issue-card-${issue.id}`"
        class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
      >
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <span
                :data-testid="`issue-status-badge-${issue.id}`"
                class="inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold"
                :class="STATUS_BADGE_CLASS[issue.status]"
              >
                {{ ISSUE_STATUS_LABELS[issue.status] }}
              </span>
              <span class="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                {{ ISSUE_CATEGORY_LABELS[issue.category] }}
              </span>
              <span class="text-xs text-slate-500">
                {{ issue.facility_name }}{{ issue.facility_hall_section ? ` (${issue.facility_hall_section})` : '' }}
              </span>
            </div>
            <h2 class="mt-2 text-base font-bold text-slate-900">{{ issue.title }}</h2>
            <p class="mt-1 text-sm text-slate-700">{{ issue.description }}</p>
            <p class="mt-2 text-xs text-slate-500">
              Gemeldet am {{ formatDate(issue.created_at) }}
              <span v-if="issue.reported_by_name"> von {{ issue.reported_by_name }}</span>
              <span v-if="issue.municipality_reference"> · Sportamt-Az.: {{ issue.municipality_reference }}</span>
            </p>
          </div>
        </div>

        <div
          v-if="authStore.isDivisionHead"
          class="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3"
        >
          <input
            v-model="referenceByIssueId[issue.id]"
            :data-testid="`issue-ref-input-${issue.id}`"
            type="text"
            maxlength="120"
            placeholder="Sportamt-Aktenzeichen (optional)"
            class="w-56 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <button
            v-if="issue.status !== 'REPORTED_TO_MUNICIPALITY'"
            type="button"
            :data-testid="`issue-report-btn-${issue.id}`"
            :disabled="updatingId === issue.id"
            class="rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-60"
            @click="changeIssueStatus(issue, 'REPORTED_TO_MUNICIPALITY')"
          >
            An Sportamt melden
          </button>
          <button
            v-if="issue.status !== 'RESOLVED'"
            type="button"
            :data-testid="`issue-resolve-btn-${issue.id}`"
            :disabled="updatingId === issue.id"
            class="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100 disabled:opacity-60"
            @click="changeIssueStatus(issue, 'RESOLVED')"
          >
            Als behoben markieren
          </button>
          <button
            v-if="issue.status === 'RESOLVED'"
            type="button"
            :data-testid="`issue-reopen-btn-${issue.id}`"
            :disabled="updatingId === issue.id"
            class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            @click="changeIssueStatus(issue, 'OPEN')"
          >
            Wieder öffnen
          </button>
        </div>
      </article>
    </section>
  </div>
</template>
