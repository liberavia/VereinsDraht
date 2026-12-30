<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  fetchBrandingSettings,
  updateBrandingSettings,
  type BrandingUpdatePayload,
} from '../api/admin';
import { useAuthStore } from '../stores/auth';
import {
  DEFAULT_BRANDING,
  DEFAULT_FAVICON_URL,
  isSafeFaviconUrl,
  useBrandingStore,
} from '../stores/branding';

const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

const authStore = useAuthStore();
const brandingStore = useBrandingStore();

const form = reactive({
  club_name: DEFAULT_BRANDING.club_name,
  logo_url: '',
  primary_color: DEFAULT_BRANDING.primary_color,
  secondary_color: DEFAULT_BRANDING.secondary_color,
  matrix_homeserver_url: '',
  companion_api_url: '',
  imprint_url: '',
  privacy_url: '',
  gdpr_controller_notice: '',
  enabled_modules_text: '',
});

const loading = ref(false);
const saving = ref(false);
const loadError = ref<string | null>(null);
const saveError = ref<string | null>(null);
const saveSuccess = ref<string | null>(null);

const previewPrimaryColor = computed(() =>
  HEX_COLOR_RE.test(form.primary_color.trim())
    ? form.primary_color.trim()
    : DEFAULT_BRANDING.primary_color,
);

const previewSecondaryColor = computed(() =>
  HEX_COLOR_RE.test(form.secondary_color.trim())
    ? form.secondary_color.trim()
    : DEFAULT_BRANDING.secondary_color,
);

const parsedEnabledModules = computed(() =>
  form.enabled_modules_text
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean),
);

const previewFaviconUrl = computed(() =>
  isSafeFaviconUrl(form.logo_url) ? form.logo_url.trim() : DEFAULT_FAVICON_URL,
);

const previewTabTitle = computed(
  () => `${form.club_name.trim() || DEFAULT_BRANDING.club_name} – Admin`,
);

function normalizeOptional(value: string): string | null {
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function populateFormFromResponse(data: {
  club_name: string;
  logo_url: string | null;
  primary_color: string;
  secondary_color: string;
  matrix_homeserver_url: string;
  companion_api_url: string;
  imprint_url: string | null;
  privacy_url: string | null;
  gdpr_controller_notice: string | null;
  enabled_modules: string[];
}): void {
  form.club_name = data.club_name;
  form.logo_url = data.logo_url ?? '';
  form.primary_color = data.primary_color;
  form.secondary_color = data.secondary_color;
  form.matrix_homeserver_url = data.matrix_homeserver_url ?? '';
  form.companion_api_url = data.companion_api_url ?? '';
  form.imprint_url = data.imprint_url ?? '';
  form.privacy_url = data.privacy_url ?? '';
  form.gdpr_controller_notice = data.gdpr_controller_notice ?? '';
  form.enabled_modules_text = data.enabled_modules.join(', ');
}

async function loadSettings(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loading.value = true;
  loadError.value = null;

  try {
    const settings = await fetchBrandingSettings(token);
    populateFormFromResponse(settings);
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Branding-Einstellungen konnten nicht geladen werden.';
  } finally {
    loading.value = false;
  }
}

async function handleSubmit(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    saveError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  saveError.value = null;
  saveSuccess.value = null;

  const clubName = form.club_name.trim();
  if (!clubName) {
    saveError.value = 'Der Vereinsname darf nicht leer sein.';
    return;
  }

  const primaryColor = form.primary_color.trim();
  const secondaryColor = form.secondary_color.trim();
  if (!HEX_COLOR_RE.test(primaryColor) || !HEX_COLOR_RE.test(secondaryColor)) {
    saveError.value = 'Farben müssen im 6-stelligen Hex-Format (#RRGGBB) angegeben werden.';
    return;
  }

  const payload: BrandingUpdatePayload = {
    club_name: clubName,
    logo_url: normalizeOptional(form.logo_url),
    primary_color: primaryColor,
    secondary_color: secondaryColor,
    matrix_homeserver_url: normalizeOptional(form.matrix_homeserver_url),
    companion_api_url: normalizeOptional(form.companion_api_url),
    imprint_url: normalizeOptional(form.imprint_url),
    privacy_url: normalizeOptional(form.privacy_url),
    gdpr_controller_notice: normalizeOptional(form.gdpr_controller_notice),
    enabled_modules: parsedEnabledModules.value,
  };

  saving.value = true;

  try {
    const updated = await updateBrandingSettings(token, payload);
    populateFormFromResponse(updated);
    await brandingStore.loadBranding();
    saveSuccess.value = 'Branding & Rechtstexte wurden erfolgreich gespeichert.';
  } catch (err) {
    saveError.value =
      err instanceof Error ? err.message : 'Speichern der Branding-Einstellungen fehlgeschlagen.';
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void loadSettings();
});
</script>

<template>
  <div class="space-y-6">
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Branding & Rechtstexte</h1>
      <p class="mt-1 text-sm text-slate-600">
        Vereinsname, Farben, Logo, Discovery-Endpunkte sowie Impressum- und Datenschutzhinweise
        zentral konfigurieren.
      </p>
    </section>

    <div
      v-if="loadError"
      role="alert"
      data-testid="branding-load-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ loadError }}
    </div>

    <div class="grid gap-6 lg:grid-cols-3">
      <!-- Form -->
      <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs lg:col-span-2">
        <div v-if="loading" class="py-8 text-center text-sm text-slate-500">
          Einstellungen werden geladen…
        </div>

        <form v-else data-testid="branding-form" class="space-y-5" @submit.prevent="handleSubmit">
          <div class="grid gap-4 sm:grid-cols-2">
            <div class="sm:col-span-2">
              <label for="branding-club-name" class="block text-sm font-medium text-slate-700">
                Vereinsname *
              </label>
              <input
                id="branding-club-name"
                v-model="form.club_name"
                type="text"
                required
                maxlength="200"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>

            <div class="sm:col-span-2">
              <label for="branding-logo-url" class="block text-sm font-medium text-slate-700">
                Logo-URL
              </label>
              <input
                id="branding-logo-url"
                v-model="form.logo_url"
                type="url"
                placeholder="https://verein.de/logo.svg"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
              <p class="mt-1 text-xs text-slate-500">
                Wird auch automatisch als Browser-Tab-Favicon verwendet (bei leerer oder ungültiger URL greift das VereinsDraht-Icon).
              </p>
            </div>

            <div>
              <label for="branding-primary-color" class="block text-sm font-medium text-slate-700">
                Primärfarbe
              </label>
              <div class="mt-1 flex items-center gap-2">
                <input
                  aria-label="Primärfarbe wählen"
                  type="color"
                  :value="previewPrimaryColor"
                  class="h-10 w-12 cursor-pointer rounded border border-slate-300 bg-white p-0.5"
                  @input="form.primary_color = ($event.target as HTMLInputElement).value"
                />
                <input
                  id="branding-primary-color"
                  v-model="form.primary_color"
                  type="text"
                  maxlength="7"
                  placeholder="#1e40af"
                  class="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label for="branding-secondary-color" class="block text-sm font-medium text-slate-700">
                Sekundärfarbe
              </label>
              <div class="mt-1 flex items-center gap-2">
                <input
                  aria-label="Sekundärfarbe wählen"
                  type="color"
                  :value="previewSecondaryColor"
                  class="h-10 w-12 cursor-pointer rounded border border-slate-300 bg-white p-0.5"
                  @input="form.secondary_color = ($event.target as HTMLInputElement).value"
                />
                <input
                  id="branding-secondary-color"
                  v-model="form.secondary_color"
                  type="text"
                  maxlength="7"
                  placeholder="#0f172a"
                  class="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label for="branding-matrix-url" class="block text-sm font-medium text-slate-700">
                Matrix-Homeserver-URL
              </label>
              <input
                id="branding-matrix-url"
                v-model="form.matrix_homeserver_url"
                type="url"
                placeholder="https://matrix.verein.de"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>

            <div>
              <label for="branding-companion-url" class="block text-sm font-medium text-slate-700">
                Companion-API-URL
              </label>
              <input
                id="branding-companion-url"
                v-model="form.companion_api_url"
                type="url"
                placeholder="https://api.verein.de"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>

            <div>
              <label for="branding-imprint-url" class="block text-sm font-medium text-slate-700">
                Impressum-URL
              </label>
              <input
                id="branding-imprint-url"
                v-model="form.imprint_url"
                type="url"
                placeholder="https://verein.de/impressum"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>

            <div>
              <label for="branding-privacy-url" class="block text-sm font-medium text-slate-700">
                Datenschutz-URL
              </label>
              <input
                id="branding-privacy-url"
                v-model="form.privacy_url"
                type="url"
                placeholder="https://verein.de/datenschutz"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>

            <div class="sm:col-span-2">
              <label for="branding-gdpr-notice" class="block text-sm font-medium text-slate-700">
                DSGVO-Verantwortlichen-Hinweis
              </label>
              <textarea
                id="branding-gdpr-notice"
                v-model="form.gdpr_controller_notice"
                rows="3"
                placeholder="Verantwortlicher i. S. d. DSGVO: ..."
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>

            <div class="sm:col-span-2">
              <label for="branding-enabled-modules" class="block text-sm font-medium text-slate-700">
                Aktivierte Module (kommagetrennt)
              </label>
              <input
                id="branding-enabled-modules"
                v-model="form.enabled_modules_text"
                type="text"
                placeholder="members, divisions, facilities, trainings"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              />
            </div>
          </div>

          <div
            v-if="saveError"
            role="alert"
            data-testid="branding-save-error"
            class="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
          >
            {{ saveError }}
          </div>

          <div
            v-if="saveSuccess"
            role="status"
            data-testid="branding-save-success"
            class="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800"
          >
            {{ saveSuccess }}
          </div>

          <div class="flex justify-end">
            <button
              type="submit"
              data-testid="branding-save-btn"
              :disabled="saving"
              class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {{ saving ? 'Speichern…' : 'Einstellungen speichern' }}
            </button>
          </div>
        </form>
      </section>

      <!-- Live Preview Card -->
      <aside class="space-y-4">
        <div
          data-testid="branding-preview-card"
          class="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs"
        >
          <div
            data-testid="branding-preview-header"
            class="flex items-center gap-3 px-5 py-4 text-white"
            :style="{ backgroundColor: previewPrimaryColor }"
          >
            <img
              v-if="isSafeFaviconUrl(form.logo_url)"
              data-testid="branding-preview-logo"
              :src="form.logo_url.trim()"
              :alt="form.club_name || 'Vereinslogo'"
              class="h-10 w-10 rounded bg-white/20 object-contain p-1"
            />
            <div
              v-else
              class="flex h-10 w-10 items-center justify-center rounded bg-white/20 text-sm font-bold"
            >
              {{ (form.club_name.trim() || 'V').slice(0, 2).toUpperCase() }}
            </div>
            <div class="min-w-0">
              <p class="text-[11px] uppercase tracking-wider text-white/80">Live-Vorschau</p>
              <h2 data-testid="branding-preview-name" class="truncate text-base font-bold">
                {{ form.club_name.trim() || 'Vereinsname' }}
              </h2>
            </div>
          </div>

          <div class="space-y-4 p-5">
            <div>
              <h3
                data-testid="branding-preview-heading"
                class="text-sm font-semibold"
                :style="{ color: previewSecondaryColor }"
              >
                Willkommen im Mitgliederportal
              </h3>
              <p class="mt-1 text-xs text-slate-600">
                Primärfarbe <span class="font-mono">{{ previewPrimaryColor }}</span> · Sekundärfarbe
                <span class="font-mono">{{ previewSecondaryColor }}</span>
              </p>
            </div>

            <div>
              <p class="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-500">
                Browser-Tab-Vorschau (Favicon)
              </p>
              <div
                data-testid="branding-preview-favicon-pill"
                class="inline-flex max-w-full items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-700"
              >
                <img
                  data-testid="branding-preview-favicon-img"
                  :src="previewFaviconUrl"
                  alt="Favicon-Vorschau"
                  class="h-4 w-4 shrink-0 rounded-xs object-contain"
                />
                <span class="truncate font-medium">{{ previewTabTitle }}</span>
              </div>
            </div>

            <div v-if="parsedEnabledModules.length > 0" class="flex flex-wrap gap-1.5">
              <span
                v-for="mod in parsedEnabledModules"
                :key="mod"
                class="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
              >
                {{ mod }}
              </span>
            </div>

            <div class="border-t border-slate-100 pt-3 text-xs text-slate-600">
              <p
                v-if="form.gdpr_controller_notice.trim()"
                data-testid="branding-preview-gdpr"
                class="mb-2"
              >
                {{ form.gdpr_controller_notice.trim() }}
              </p>
              <p v-else class="mb-2 italic text-slate-400">
                Kein DSGVO-Hinweis hinterlegt.
              </p>

              <div class="flex flex-wrap gap-3">
                <a
                  v-if="form.imprint_url.trim()"
                  data-testid="branding-preview-imprint"
                  :href="form.imprint_url.trim()"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="font-medium underline"
                  :style="{ color: previewPrimaryColor }"
                >
                  Impressum
                </a>
                <a
                  v-if="form.privacy_url.trim()"
                  data-testid="branding-preview-privacy"
                  :href="form.privacy_url.trim()"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="font-medium underline"
                  :style="{ color: previewPrimaryColor }"
                >
                  Datenschutz
                </a>
              </div>
            </div>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>
