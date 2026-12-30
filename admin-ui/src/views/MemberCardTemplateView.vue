<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  DEFAULT_CARD_TEMPLATE,
  fetchCardTemplate,
  updateCardTemplate,
  type CardTemplateConfig,
} from '../api/memberCard';
import { useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';

const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

const authStore = useAuthStore();
const brandingStore = useBrandingStore();

const form = reactive<CardTemplateConfig>({
  ...DEFAULT_CARD_TEMPLATE,
});

const loading = ref(false);
const saving = ref(false);
const loadError = ref<string | null>(null);
const saveError = ref<string | null>(null);
const saveSuccess = ref<string | null>(null);

const previewAccent = computed(() =>
  HEX_COLOR_RE.test(form.accent_color.trim())
    ? form.accent_color.trim()
    : DEFAULT_CARD_TEMPLATE.accent_color,
);

const previewJson = computed(() =>
  JSON.stringify(
    {
      accent_color: previewAccent.value,
      subtitle: form.subtitle.trim() || DEFAULT_CARD_TEMPLATE.subtitle,
      validity_notice: form.validity_notice.trim() || DEFAULT_CARD_TEMPLATE.validity_notice,
      show_divisions: form.show_divisions,
      show_member_id: form.show_member_id,
      show_status_badge: form.show_status_badge,
    },
    null,
    2,
  ),
);

function applyTemplate(data: CardTemplateConfig): void {
  form.accent_color = data.accent_color;
  form.subtitle = data.subtitle;
  form.validity_notice = data.validity_notice;
  form.show_divisions = data.show_divisions;
  form.show_member_id = data.show_member_id;
  form.show_status_badge = data.show_status_badge;
}

async function loadTemplate(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loading.value = true;
  loadError.value = null;
  try {
    const data = await fetchCardTemplate(token);
    applyTemplate(data);
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Ausweis-Template konnte nicht geladen werden.';
  } finally {
    loading.value = false;
  }
}

async function handleSave(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    saveError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  saveError.value = null;
  saveSuccess.value = null;

  const accent = form.accent_color.trim();
  if (!HEX_COLOR_RE.test(accent)) {
    saveError.value = 'Akzentfarbe muss ein 6-stelliger Hex-Code sein (z. B. #1e40af).';
    return;
  }
  const subtitle = form.subtitle.trim();
  const validityNotice = form.validity_notice.trim();
  if (!subtitle || !validityNotice) {
    saveError.value = 'Untertitel und Gültigkeitshinweis dürfen nicht leer sein.';
    return;
  }

  saving.value = true;
  try {
    const updated = await updateCardTemplate(token, {
      accent_color: accent,
      subtitle,
      validity_notice: validityNotice,
      show_divisions: form.show_divisions,
      show_member_id: form.show_member_id,
      show_status_badge: form.show_status_badge,
    });
    applyTemplate(updated);
    saveSuccess.value = 'Ausweis-Template (card_template.json) wurde gespeichert.';
  } catch (err) {
    saveError.value =
      err instanceof Error ? err.message : 'Speichern des Ausweis-Templates fehlgeschlagen.';
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void loadTemplate();
});
</script>

<template>
  <section class="space-y-6">
    <div class="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 class="text-lg font-semibold text-slate-900">
        Ausweis-Template-Editor (<code>card_template.json</code>)
      </h2>
      <p class="mt-1 text-sm text-slate-600">
        Konfiguriere Layout, angezeigte Felder und Gültigkeitshinweis für den offline-prüfbaren
        SD-JWT-Vereinsausweis in der Mitglieder-App.
      </p>

      <div
        v-if="loadError"
        class="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
      >
        {{ loadError }}
      </div>

      <div class="mt-6 grid grid-cols-1 gap-8 lg:grid-cols-2">
        <!-- Form -->
        <form class="space-y-4" data-testid="card-template-form" @submit.prevent="handleSave">
          <div>
            <label class="block text-sm font-medium text-slate-700" for="card-accent-color">
              Akzentfarbe (#RRGGBB)
            </label>
            <div class="mt-1 flex items-center gap-3">
              <input
                v-model="form.accent_color"
                type="color"
                aria-label="Akzentfarbe wählen"
                class="h-10 w-12 cursor-pointer rounded border border-slate-300"
              />
              <input
                id="card-accent-color"
                v-model="form.accent_color"
                data-testid="card-accent-input"
                type="text"
                class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                placeholder="#1e40af"
              />
            </div>
          </div>

          <div>
            <label class="block text-sm font-medium text-slate-700" for="card-subtitle">
              Ausweis-Untertitel
            </label>
            <input
              id="card-subtitle"
              v-model="form.subtitle"
              data-testid="card-subtitle-input"
              type="text"
              maxlength="120"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label class="block text-sm font-medium text-slate-700" for="card-validity-notice">
              Gültigkeitshinweis
            </label>
            <textarea
              id="card-validity-notice"
              v-model="form.validity_notice"
              data-testid="card-validity-input"
              rows="2"
              maxlength="240"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          <fieldset class="space-y-2 rounded-lg border border-slate-200 p-3">
            <legend class="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
              Sichtbare Ausweis-Felder
            </legend>
            <label class="flex items-center gap-2 text-sm text-slate-700">
              <input
                v-model="form.show_divisions"
                data-testid="toggle-show-divisions"
                type="checkbox"
                class="h-4 w-4 rounded border-slate-300"
              />
              Abteilungen anzeigen
            </label>
            <label class="flex items-center gap-2 text-sm text-slate-700">
              <input
                v-model="form.show_member_id"
                data-testid="toggle-show-member-id"
                type="checkbox"
                class="h-4 w-4 rounded border-slate-300"
              />
              Mitglieds-ID (Kurzform) anzeigen
            </label>
            <label class="flex items-center gap-2 text-sm text-slate-700">
              <input
                v-model="form.show_status_badge"
                data-testid="toggle-show-status-badge"
                type="checkbox"
                class="h-4 w-4 rounded border-slate-300"
              />
              Status-Badge („AKTIV“) anzeigen
            </label>
          </fieldset>

          <div
            v-if="saveError"
            data-testid="card-template-error"
            class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
          >
            {{ saveError }}
          </div>
          <div
            v-if="saveSuccess"
            data-testid="card-template-success"
            class="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800"
          >
            {{ saveSuccess }}
          </div>

          <button
            type="submit"
            data-testid="card-template-save-btn"
            :disabled="saving || loading"
            class="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50"
          >
            {{ saving ? 'Wird gespeichert …' : 'Ausweis-Template speichern' }}
          </button>
        </form>

        <!-- Live Preview -->
        <div class="space-y-4">
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Live-Vorschau (Mitglieder-App)
          </p>
          <div
            data-testid="card-live-preview"
            class="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-md"
          >
            <div
              class="px-5 py-4 text-white"
              :style="{ backgroundColor: previewAccent }"
            >
              <div class="flex items-center justify-between gap-2">
                <div>
                  <div class="text-base font-bold">{{ brandingStore.branding.club_name }}</div>
                  <div class="text-xs opacity-90" data-testid="preview-subtitle">
                    {{ form.subtitle }}
                  </div>
                </div>
                <span
                  v-if="form.show_status_badge"
                  data-testid="preview-status-badge"
                  class="rounded-full bg-white/20 px-2.5 py-0.5 text-xs font-semibold"
                >
                  AKTIV
                </span>
              </div>
            </div>

            <div class="space-y-3 p-5">
              <div>
                <div class="text-xs text-slate-500">Mitglied</div>
                <div class="text-lg font-semibold text-slate-900">Erika Muster</div>
              </div>

              <div v-if="form.show_divisions" data-testid="preview-divisions" class="flex gap-2">
                <span class="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-700">
                  Basketball
                </span>
                <span class="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-700">
                  Turnen
                </span>
              </div>

              <div v-if="form.show_member_id" data-testid="preview-member-id" class="text-xs text-slate-500">
                Ausweis-ID: <code>card_demo_8f4a</code>
              </div>

              <div
                class="flex items-center justify-center rounded-xl border border-dashed border-slate-300 bg-slate-50 py-6 text-xs text-slate-500"
              >
                [ Offline-SD-JWT QR-Code (Ed25519 / did:web) ]
              </div>

              <p class="text-xs text-slate-500" data-testid="preview-validity-notice">
                {{ form.validity_notice }}
              </p>
            </div>
          </div>

          <details class="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
            <summary class="cursor-pointer font-medium text-slate-700">
              <code>card_template.json</code> Vorschau
            </summary>
            <pre class="mt-2 overflow-x-auto text-slate-700">{{ previewJson }}</pre>
          </details>
        </div>
      </div>
    </div>
  </section>
</template>
