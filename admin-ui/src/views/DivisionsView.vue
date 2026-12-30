<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  createDivision,
  createDivisionJoinQr,
  fetchDivisions,
  updateDivision,
  type Division,
} from '../api/members';
import HelpTooltip from '../components/HelpTooltip.vue';
import QrPosterModal from '../components/QrPosterModal.vue';
import { useAuthStore } from '../stores/auth';

const SLUG_REGEX = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const DEFAULT_QR_TTL_HOURS = 72;

const authStore = useAuthStore();

const divisions = ref<Division[]>([]);
const loading = ref(false);
const saving = ref(false);
const editingId = ref<string | null>(null);
const generatingQrId = ref<string | null>(null);

const loadError = ref<string | null>(null);
const formError = ref<string | null>(null);
const statusSuccess = ref<string | null>(null);
const qrError = ref<string | null>(null);

const form = reactive({
  slug: '',
  name: '',
  matrix_space_id: '',
  announcements_room_id: '',
  team_chat_room_id: '',
});

const qrConfigByDivisionId = ref<Record<string, { ttl_hours: number; label: string }>>({});

const qrModal = reactive({
  open: false,
  title: '',
  subtitle: '' as string | null,
  joinUrl: '',
  expiresAt: '' as string | null,
});

const isEditing = computed(() => editingId.value !== null);

function normalizeOptional(value: string): string | null {
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function ensureQrConfig(divisionId: string): { ttl_hours: number; label: string } {
  const existing = qrConfigByDivisionId.value[divisionId];
  if (existing) {
    return existing;
  }
  const initial = { ttl_hours: DEFAULT_QR_TTL_HOURS, label: '' };
  qrConfigByDivisionId.value = {
    ...qrConfigByDivisionId.value,
    [divisionId]: initial,
  };
  return initial;
}

function getQrTtl(divisionId: string): number {
  return qrConfigByDivisionId.value[divisionId]?.ttl_hours ?? DEFAULT_QR_TTL_HOURS;
}

function setQrTtl(divisionId: string, value: string): void {
  const parsed = Number(value);
  const current = ensureQrConfig(divisionId);
  qrConfigByDivisionId.value = {
    ...qrConfigByDivisionId.value,
    [divisionId]: {
      ...current,
      ttl_hours: Number.isFinite(parsed) ? parsed : DEFAULT_QR_TTL_HOURS,
    },
  };
}

function getQrLabel(divisionId: string): string {
  return qrConfigByDivisionId.value[divisionId]?.label ?? '';
}

function setQrLabel(divisionId: string, value: string): void {
  const current = ensureQrConfig(divisionId);
  qrConfigByDivisionId.value = {
    ...qrConfigByDivisionId.value,
    [divisionId]: {
      ...current,
      label: value,
    },
  };
}

function resetForm(): void {
  editingId.value = null;
  form.slug = '';
  form.name = '';
  form.matrix_space_id = '';
  form.announcements_room_id = '';
  form.team_chat_room_id = '';
  formError.value = null;
}

function startEdit(division: Division): void {
  editingId.value = division.id;
  form.slug = division.slug;
  form.name = division.name;
  form.matrix_space_id = division.matrix_space_id ?? '';
  form.announcements_room_id = division.announcements_room_id ?? '';
  form.team_chat_room_id = division.team_chat_room_id ?? '';
  formError.value = null;
  statusSuccess.value = null;
  qrError.value = null;
}

async function loadDivisions(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loading.value = true;
  loadError.value = null;

  try {
    const loaded = await fetchDivisions(token);
    divisions.value = loaded;
    for (const div of loaded) {
      ensureQrConfig(div.id);
    }
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Abteilungen konnten nicht geladen werden.';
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
  qrError.value = null;

  const slug = form.slug.trim().toLowerCase();
  const name = form.name.trim();

  if (!isEditing.value && !SLUG_REGEX.test(slug)) {
    formError.value =
      'Der Slug darf nur Kleinbuchstaben, Ziffern und Bindestriche enthalten (z. B. jugend-turnen).';
    return;
  }
  if (!name) {
    formError.value = 'Der Abteilungsname darf nicht leer sein.';
    return;
  }

  saving.value = true;

  try {
    if (editingId.value) {
      const updated = await updateDivision(token, editingId.value, {
        name,
        matrix_space_id: normalizeOptional(form.matrix_space_id),
        announcements_room_id: normalizeOptional(form.announcements_room_id),
        team_chat_room_id: normalizeOptional(form.team_chat_room_id),
      });
      divisions.value = divisions.value.map((item) =>
        item.id === updated.id ? updated : item,
      );
      resetForm();
      statusSuccess.value = `Abteilung „${updated.name}“ wurde aktualisiert.`;
    } else {
      const created = await createDivision(token, {
        slug,
        name,
        matrix_space_id: normalizeOptional(form.matrix_space_id),
        announcements_room_id: normalizeOptional(form.announcements_room_id),
        team_chat_room_id: normalizeOptional(form.team_chat_room_id),
      });
      divisions.value = [...divisions.value, created].sort((a, b) =>
        a.slug.localeCompare(b.slug, 'de'),
      );
      ensureQrConfig(created.id);
      resetForm();
      statusSuccess.value = `Abteilung „${created.name}“ wurde angelegt.`;
    }
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : 'Speichern der Abteilung fehlgeschlagen.';
  } finally {
    saving.value = false;
  }
}

async function handleGenerateJoinQr(division: Division): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    qrError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  const config = ensureQrConfig(division.id);
  const ttlHours = Math.round(Number(config.ttl_hours));
  if (!Number.isFinite(ttlHours) || ttlHours < 1 || ttlHours > 168) {
    qrError.value = 'Die Gültigkeitsdauer (TTL) muss zwischen 1 und 168 Stunden liegen.';
    return;
  }

  generatingQrId.value = division.id;
  qrError.value = null;

  try {
    const label = normalizeOptional(config.label);
    const result = await createDivisionJoinQr(token, division.id, {
      ttl_hours: ttlHours,
      label,
    });
    qrModal.title = `Beitritt: ${division.name}`;
    qrModal.subtitle = result.label
      ? `${result.label} · Code: ${result.join_code}`
      : `Abteilungscode: ${result.join_code}`;
    qrModal.joinUrl = result.join_url;
    qrModal.expiresAt = result.expires_at;
    qrModal.open = true;
  } catch (err) {
    qrError.value =
      err instanceof Error
        ? err.message
        : 'Beitritts-QR-Code konnte nicht erstellt werden.';
  } finally {
    generatingQrId.value = null;
  }
}

onMounted(() => {
  void loadDivisions();
});
</script>

<template>
  <div class="space-y-6">
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Abteilungen & Matrix-Räume</h1>
      <p class="mt-1 text-sm text-slate-600">
        Vereinsabteilungen verwalten, Matrix-Räume verknüpfen und Aushang-QR-Codes für den Selbstbeitritt erzeugen.
      </p>
    </section>

    <div
      v-if="loadError"
      role="alert"
      data-testid="divisions-load-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ loadError }}
    </div>

    <div
      v-if="statusSuccess"
      role="status"
      data-testid="division-status-success"
      class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800"
    >
      {{ statusSuccess }}
    </div>

    <div
      v-if="qrError"
      role="alert"
      data-testid="division-qr-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ qrError }}
    </div>

    <div class="grid gap-6 lg:grid-cols-3">
      <!-- Create / Edit Form -->
      <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs lg:col-span-1">
        <div class="flex items-center justify-between gap-2">
          <h2 data-testid="division-form-title" class="text-lg font-semibold text-slate-900">
            {{ isEditing ? 'Abteilung bearbeiten' : 'Neue Abteilung' }}
          </h2>
          <button
            v-if="isEditing"
            type="button"
            data-testid="division-cancel-edit-btn"
            class="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            @click="resetForm"
          >
            Abbrechen
          </button>
        </div>

        <form data-testid="division-form" class="mt-4 space-y-4" @submit.prevent="handleSubmit">
          <div>
            <div class="flex items-center gap-1.5">
              <label for="division-slug" class="block text-sm font-medium text-slate-700">
                Slug *
              </label>
              <HelpTooltip
                label="Hilfe zum Slug"
                text="Technischer, URL-sicherer Kurzschlüssel (nur Kleinbuchstaben, Ziffern und Bindestriche). Wird intern und für Matrix-Raumaliase verwendet."
              />
            </div>
            <input
              id="division-slug"
              v-model="form.slug"
              type="text"
              required
              :disabled="isEditing"
              maxlength="100"
              placeholder="z. B. turnen-jugend"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none disabled:bg-slate-100 disabled:text-slate-500"
            />
            <p class="mt-1 text-xs text-slate-500">
              Nur Kleinbuchstaben, Ziffern und Bindestriche.
            </p>
          </div>

          <div>
            <label for="division-name" class="block text-sm font-medium text-slate-700">
              Name *
            </label>
            <input
              id="division-name"
              v-model="form.name"
              type="text"
              required
              maxlength="200"
              placeholder="z. B. Turnen Jugend"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <div class="flex items-center gap-1.5">
              <label for="division-matrix-space" class="block text-sm font-medium text-slate-700">
                Matrix Space ID
              </label>
              <HelpTooltip
                label="Hilfe zur Matrix Space ID"
                text="Optionaler Verweis auf einen bereits bestehenden Matrix-Space (z. B. !space:verein.de). Im Regelfall werden Space und Räume automatisch angelegt."
              />
            </div>
            <input
              id="division-matrix-space"
              v-model="form.matrix_space_id"
              type="text"
              maxlength="255"
              placeholder="!space:verein.de"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <div class="flex items-center gap-1.5">
              <label
                for="division-announcements-room"
                class="block text-sm font-medium text-slate-700"
              >
                Ankündigungs-Raum ID
              </label>
              <HelpTooltip
                label="Hilfe zur Ankündigungs-Raum ID"
                text="Optionaler Verweis auf einen bestehenden Matrix-Ankündigungsraum. Leer lassen, wenn die Räume automatisch verwaltet werden."
              />
            </div>
            <input
              id="division-announcements-room"
              v-model="form.announcements_room_id"
              type="text"
              maxlength="255"
              placeholder="!announcements:verein.de"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <div class="flex items-center gap-1.5">
              <label for="division-team-chat-room" class="block text-sm font-medium text-slate-700">
                Team-Chat Raum ID
              </label>
              <HelpTooltip
                label="Hilfe zur Team-Chat Raum ID"
                text="Optionaler Verweis auf einen bestehenden Matrix-Team-Chat-Raum. Leer lassen, wenn die Räume automatisch verwaltet werden."
              />
            </div>
            <input
              id="division-team-chat-room"
              v-model="form.team_chat_room_id"
              type="text"
              maxlength="255"
              placeholder="!teamchat:verein.de"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div
            v-if="formError"
            role="alert"
            data-testid="division-form-error"
            class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
          >
            {{ formError }}
          </div>

          <button
            type="submit"
            data-testid="division-submit-btn"
            :disabled="saving"
            class="w-full rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {{
              saving
                ? 'Speichern…'
                : isEditing
                  ? 'Änderungen speichern'
                  : 'Abteilung anlegen'
            }}
          </button>
        </form>
      </section>

      <!-- Divisions List -->
      <section class="space-y-4 lg:col-span-2">
        <div
          v-if="loading"
          data-testid="divisions-loading"
          class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
        >
          Abteilungen werden geladen…
        </div>

        <div
          v-else-if="divisions.length === 0"
          data-testid="divisions-empty"
          class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
        >
          Noch keine Abteilungen vorhanden.
        </div>

        <div v-else class="space-y-4">
          <article
            v-for="division in divisions"
            :key="division.id"
            data-testid="division-card"
            :data-division-id="division.id"
            class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div class="flex flex-wrap items-center gap-2">
                  <h3 class="text-lg font-semibold text-slate-900">
                    {{ division.name }}
                  </h3>
                  <span class="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-xs font-medium text-slate-700">
                    {{ division.slug }}
                  </span>
                </div>

                <!-- Matrix Status Badges -->
                <div class="mt-3 flex flex-wrap gap-2 text-xs">
                  <span
                    class="inline-flex items-center rounded-full px-2.5 py-0.5 font-medium"
                    :class="
                      division.matrix_space_id
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-slate-100 text-slate-600'
                    "
                  >
                    Space: {{ division.matrix_space_id ? 'Verknüpft' : 'Offen' }}
                  </span>
                  <span
                    class="inline-flex items-center rounded-full px-2.5 py-0.5 font-medium"
                    :class="
                      division.announcements_room_id
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-slate-100 text-slate-600'
                    "
                  >
                    Ankündigungen: {{ division.announcements_room_id ? 'Verknüpft' : 'Offen' }}
                  </span>
                  <span
                    class="inline-flex items-center rounded-full px-2.5 py-0.5 font-medium"
                    :class="
                      division.team_chat_room_id
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-slate-100 text-slate-600'
                    "
                  >
                    Team-Chat: {{ division.team_chat_room_id ? 'Verknüpft' : 'Offen' }}
                  </span>
                </div>
              </div>

              <button
                type="button"
                :data-testid="`division-edit-btn-${division.id}`"
                class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
                @click="startEdit(division)"
              >
                Bearbeiten
              </button>
            </div>

            <!-- Self-Join QR Poster Controls -->
            <div class="mt-4 flex flex-wrap items-end gap-3 border-t border-slate-100 pt-4">
              <div class="w-32">
                <div class="flex items-center gap-1">
                  <label
                    :for="`division-qr-ttl-${division.id}`"
                    class="block text-xs font-medium text-slate-600"
                  >
                    Gültig (Std.)
                  </label>
                  <HelpTooltip
                    label="Hilfe zur Gültigkeitsdauer"
                    text="Legt fest, wie viele Stunden der erzeugte Beitritts-QR-Code (1–168 Stunden) für die Selbstregistrierung gültig bleibt."
                  />
                </div>
                <input
                  :id="`division-qr-ttl-${division.id}`"
                  :data-testid="`division-qr-ttl-${division.id}`"
                  type="number"
                  min="1"
                  max="168"
                  :value="getQrTtl(division.id)"
                  class="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                  @input="setQrTtl(division.id, ($event.target as HTMLInputElement).value)"
                />
              </div>

              <div class="min-w-44 flex-1">
                <label
                  :for="`division-qr-label-${division.id}`"
                  class="block text-xs font-medium text-slate-600"
                >
                  Aushang-Hinweis (optional)
                </label>
                <input
                  :id="`division-qr-label-${division.id}`"
                  :data-testid="`division-qr-label-${division.id}`"
                  type="text"
                  maxlength="200"
                  placeholder="z. B. Halleneingang Sommerhalbjahr"
                  :value="getQrLabel(division.id)"
                  class="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                  @input="setQrLabel(division.id, ($event.target as HTMLInputElement).value)"
                />
              </div>

              <button
                type="button"
                :data-testid="`division-qr-btn-${division.id}`"
                :disabled="generatingQrId === division.id"
                class="rounded-lg bg-[var(--brand-primary)] px-3.5 py-2 text-xs font-semibold text-white transition hover:opacity-90 disabled:opacity-60"
                @click="handleGenerateJoinQr(division)"
              >
                {{
                  generatingQrId === division.id
                    ? 'Erstelle QR…'
                    : 'Beitritts-QR erstellen (Aushang)'
                }}
              </button>
            </div>
          </article>
        </div>
      </section>
    </div>

    <QrPosterModal
      :open="qrModal.open"
      :title="qrModal.title"
      :subtitle="qrModal.subtitle"
      :join-url="qrModal.joinUrl"
      :expires-at="qrModal.expiresAt"
      kind="division"
      @close="qrModal.open = false"
    />
  </div>
</template>
