<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  createFacility,
  deleteFacility,
  fetchFacilities,
  updateFacility,
  type Facility,
  type FacilityCreatePayload,
} from '../api/trainings';
import HelpTooltip from '../components/HelpTooltip.vue';
import { useAuthStore } from '../stores/auth';

const authStore = useAuthStore();

const facilities = ref<Facility[]>([]);
const loading = ref(false);
const saving = ref(false);
const deletingId = ref<string | null>(null);
const confirmDeleteId = ref<string | null>(null);
const editingId = ref<string | null>(null);

const loadError = ref<string | null>(null);
const formError = ref<string | null>(null);
const statusSuccess = ref<string | null>(null);
const deleteError = ref<string | null>(null);

const form = reactive({
  name: '',
  address: '',
  hall_section: '',
  maps_url: '',
  notes: '',
});

const isEditing = computed(() => editingId.value !== null);

function isSafeHttpUrl(rawUrl: string | null | undefined): boolean {
  if (!rawUrl) {
    return false;
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return false;
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

function normalizeOptional(value: string): string | null {
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function resetForm(): void {
  editingId.value = null;
  form.name = '';
  form.address = '';
  form.hall_section = '';
  form.maps_url = '';
  form.notes = '';
  formError.value = null;
}

function startEdit(facility: Facility): void {
  editingId.value = facility.id;
  form.name = facility.name;
  form.address = facility.address;
  form.hall_section = facility.hall_section ?? '';
  form.maps_url = facility.maps_url ?? '';
  form.notes = facility.notes ?? '';
  formError.value = null;
  statusSuccess.value = null;
  deleteError.value = null;
  confirmDeleteId.value = null;
}

async function loadFacilities(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loading.value = true;
  loadError.value = null;

  try {
    facilities.value = await fetchFacilities(token);
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Sportstätten konnten nicht geladen werden.';
  } finally {
    loading.value = false;
  }
}

async function handleSubmit(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    formError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  formError.value = null;
  statusSuccess.value = null;
  deleteError.value = null;

  const name = form.name.trim();
  const address = form.address.trim();
  if (!name) {
    formError.value = 'Der Name der Sportstätte darf nicht leer sein.';
    return;
  }
  if (!address) {
    formError.value = 'Die Adresse darf nicht leer sein.';
    return;
  }

  const mapsUrl = normalizeOptional(form.maps_url);
  if (mapsUrl && !isSafeHttpUrl(mapsUrl)) {
    formError.value = 'Der Maps-Link muss eine gültige http://- oder https://-URL sein.';
    return;
  }

  const payload: FacilityCreatePayload = {
    name,
    address,
    hall_section: normalizeOptional(form.hall_section),
    maps_url: mapsUrl,
    notes: normalizeOptional(form.notes),
  };

  saving.value = true;

  try {
    if (editingId.value) {
      const updated = await updateFacility(token, editingId.value, payload);
      facilities.value = facilities.value.map((item) =>
        item.id === updated.id ? updated : item,
      );
      resetForm();
      statusSuccess.value = `Sportstätte „${updated.name}“ wurde aktualisiert.`;
    } else {
      const created = await createFacility(token, payload);
      facilities.value = [...facilities.value, created].sort((a, b) =>
        a.name.localeCompare(b.name, 'de'),
      );
      resetForm();
      statusSuccess.value = `Sportstätte „${created.name}“ wurde angelegt.`;
    }
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : 'Speichern der Sportstätte fehlgeschlagen.';
  } finally {
    saving.value = false;
  }
}

function requestDelete(facilityId: string): void {
  deleteError.value = null;
  statusSuccess.value = null;
  confirmDeleteId.value = facilityId;
}

function cancelDelete(): void {
  confirmDeleteId.value = null;
}

async function confirmDelete(facility: Facility): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    deleteError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  deletingId.value = facility.id;
  deleteError.value = null;
  statusSuccess.value = null;

  try {
    await deleteFacility(token, facility.id);
    facilities.value = facilities.value.filter((item) => item.id !== facility.id);
    if (editingId.value === facility.id) {
      resetForm();
    }
    confirmDeleteId.value = null;
    statusSuccess.value = `Sportstätte „${facility.name}“ wurde gelöscht.`;
  } catch (err) {
    deleteError.value =
      err instanceof Error ? err.message : 'Löschen der Sportstätte fehlgeschlagen.';
  } finally {
    deletingId.value = null;
  }
}

onMounted(() => {
  void loadFacilities();
});
</script>

<template>
  <div class="space-y-6">
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Sportstätten-Stammdaten</h1>
      <p class="mt-1 text-sm text-slate-600">
        Sporthallen, Sportplätze, Schwimmbäder, Adressen und Anfahrtslinks zentral verwalten.
      </p>
    </section>

    <div
      v-if="loadError"
      role="alert"
      data-testid="facilities-load-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ loadError }}
    </div>

    <div
      v-if="statusSuccess"
      role="status"
      data-testid="facility-status-success"
      class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800"
    >
      {{ statusSuccess }}
    </div>

    <div
      v-if="deleteError"
      role="alert"
      data-testid="facility-delete-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ deleteError }}
    </div>

    <div class="grid gap-6 lg:grid-cols-3">
      <!-- Create / Edit Form -->
      <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs lg:col-span-1">
        <div class="flex items-center justify-between gap-2">
          <h2 data-testid="facility-form-title" class="text-lg font-semibold text-slate-900">
            {{ isEditing ? 'Sportstätte bearbeiten' : 'Neue Sportstätte' }}
          </h2>
          <button
            v-if="isEditing"
            type="button"
            data-testid="facility-cancel-edit-btn"
            class="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            @click="resetForm"
          >
            Abbrechen
          </button>
        </div>

        <form data-testid="facility-form" class="mt-4 space-y-4" @submit.prevent="handleSubmit">
          <div>
            <label for="facility-name" class="block text-sm font-medium text-slate-700">
              Name *
            </label>
            <input
              id="facility-name"
              v-model="form.name"
              type="text"
              required
              maxlength="200"
              placeholder="z. B. Sporthalle Nord"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label for="facility-address" class="block text-sm font-medium text-slate-700">
              Adresse *
            </label>
            <input
              id="facility-address"
              v-model="form.address"
              type="text"
              required
              maxlength="300"
              placeholder="z. B. Jahnstraße 12, 12345 Musterstadt"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <div class="flex items-center gap-1.5">
              <label for="facility-hall-section" class="block text-sm font-medium text-slate-700">
                Bereich / Hallenteil
              </label>
              <HelpTooltip
                label="Hilfe zu Bereich / Hallenteil"
                text="Optionale Unterteilung innerhalb einer Sportstätte, z. B. Hallenteil, Spielfeld, Schwimmbahn oder Raum."
              />
            </div>
            <input
              id="facility-hall-section"
              v-model="form.hall_section"
              type="text"
              maxlength="100"
              placeholder="z. B. Feld A / Großhalle / Bahn 3"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <div class="flex items-center gap-1.5">
              <label for="facility-maps-url" class="block text-sm font-medium text-slate-700">
                Maps-Link
              </label>
              <HelpTooltip
                label="Hilfe zum Maps-Link"
                text="Optionaler Navigationslink (z. B. OpenStreetMap oder Google Maps), der Mitgliedern für die Anfahrt angezeigt wird."
              />
            </div>
            <input
              id="facility-maps-url"
              v-model="form.maps_url"
              type="url"
              maxlength="500"
              placeholder="https://maps.example.org/..."
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label for="facility-notes" class="block text-sm font-medium text-slate-700">
              Notizen
            </label>
            <textarea
              id="facility-notes"
              v-model="form.notes"
              rows="3"
              placeholder="Zugang über Seiteneingang, Schlüssel beim Hausmeister..."
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div
            v-if="formError"
            role="alert"
            data-testid="facility-form-error"
            class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
          >
            {{ formError }}
          </div>

          <button
            type="submit"
            data-testid="facility-submit-btn"
            :disabled="saving"
            class="w-full rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {{
              saving
                ? 'Speichern…'
                : isEditing
                  ? 'Änderungen speichern'
                  : 'Sportstätte anlegen'
            }}
          </button>
        </form>
      </section>

      <!-- Facilities List -->
      <section class="space-y-4 lg:col-span-2">
        <div
          v-if="loading"
          data-testid="facilities-loading"
          class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
        >
          Sportstätten werden geladen…
        </div>

        <div
          v-else-if="facilities.length === 0"
          data-testid="facilities-empty"
          class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
        >
          Noch keine Sportstätten hinterlegt.
        </div>

        <div v-else class="grid gap-4 sm:grid-cols-2">
          <article
            v-for="facility in facilities"
            :key="facility.id"
            data-testid="facility-card"
            :data-facility-id="facility.id"
            class="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
          >
            <div class="space-y-2">
              <div class="flex flex-wrap items-start justify-between gap-2">
                <h3 class="text-base font-semibold text-slate-900">
                  {{ facility.name }}
                </h3>
                <span
                  v-if="facility.hall_section"
                  data-testid="facility-hall-section-badge"
                  class="inline-flex rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
                >
                  {{ facility.hall_section }}
                </span>
              </div>

              <p class="text-sm text-slate-600">
                {{ facility.address }}
              </p>

              <p v-if="facility.notes" class="text-xs text-slate-500">
                {{ facility.notes }}
              </p>

              <div v-if="isSafeHttpUrl(facility.maps_url)" class="pt-1">
                <a
                  data-testid="facility-maps-link"
                  :href="facility.maps_url!"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="inline-flex items-center text-xs font-semibold text-[var(--brand-primary)] underline hover:opacity-80"
                >
                  Auf Karte öffnen
                </a>
              </div>
            </div>

            <div class="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 pt-3">
              <button
                type="button"
                :data-testid="`facility-edit-btn-${facility.id}`"
                class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
                @click="startEdit(facility)"
              >
                Bearbeiten
              </button>

              <template v-if="confirmDeleteId === facility.id">
                <span class="text-xs font-medium text-rose-700">Wirklich löschen?</span>
                <button
                  type="button"
                  :data-testid="`facility-confirm-delete-btn-${facility.id}`"
                  :disabled="deletingId === facility.id"
                  class="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-rose-700 disabled:opacity-60"
                  @click="confirmDelete(facility)"
                >
                  {{ deletingId === facility.id ? 'Lösche…' : 'Löschen bestätigen' }}
                </button>
                <button
                  type="button"
                  :data-testid="`facility-cancel-delete-btn-${facility.id}`"
                  class="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  @click="cancelDelete"
                >
                  Abbrechen
                </button>
              </template>

              <button
                v-else
                type="button"
                :data-testid="`facility-delete-btn-${facility.id}`"
                class="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-100"
                @click="requestDelete(facility.id)"
              >
                Löschen
              </button>
            </div>
          </article>
        </div>
      </section>
    </div>
  </div>
</template>
