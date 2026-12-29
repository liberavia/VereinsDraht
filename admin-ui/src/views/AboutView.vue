<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { fetchSystemHealth } from '../api/admin';
import { useBrandingStore } from '../stores/branding';

const FALLBACK_VERSION = '0.1.0';
const REPOSITORY_URL = 'https://github.com/liberavia/VereinsDraht';

const PURPOSE_ITEMS: readonly string[] = [
  'Mitglieder- & Abteilungsverwaltung mit klarer Rollen-Trennung (Vorstand, Abteilungsleiter, Trainer, Mitglieder)',
  'Passwortloses Onboarding (Direkt-Anlage, Abteilungs-Beitritts-QR mit 6-stelligem E-Mail-OTP & Freigabe, 2-Schritt-CSV-Import)',
  'Sportstätten-Stammdaten, wiederkehrende Trainingsserien & Live-Zu-/Absagen',
  'Datensparsame Vereins-Kommunikation über Matrix (Continuwuity) mit Hybrid-Ende-zu-Ende-Verschlüsselung (Team-Chats E2EE)',
  'Manipulationssicheres SHA-256-Audit-Log & sofortige Zugriffsentziehung bei Sperrung/Austritt',
];

const BOUNDARY_ITEMS: readonly string[] = [
  'Keine Buchhaltungs-, Kassen- oder Beitragsabrechnungssoftware (SEPA/Finanzen bleiben in spezialisierter Vereinsbuchhaltung bzw. optionalen späteren Schnittstellen)',
  'Kein öffentliches soziales Netzwerk und kein Werbe-/Cloud-Tracking',
  'Keine zentrale Überwachung privater Team-Chats: #team-chat und 1:1-Direktnachrichten sind Ende-zu-Ende-verschlüsselt und für Administratoren technisch nicht mitlesbar',
  'Kein Ersatz für Notruf- oder Sicherheitsmeldeketten',
];

function safeHttpUrl(rawUrl: string | null | undefined): string | null {
  if (!rawUrl) {
    return null;
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? trimmed : null;
  } catch {
    return null;
  }
}

const brandingStore = useBrandingStore();

const softwareVersion = ref(FALLBACK_VERSION);
const versionFromHealthz = ref(false);
const loadingVersion = ref(false);

const clubName = computed(() => brandingStore.branding.club_name);
const enabledModules = computed(() =>
  brandingStore.branding.enabled_modules.map((entry) => entry.trim()).filter(Boolean),
);
const gdprControllerNotice = computed(
  () => brandingStore.branding.gdpr_controller_notice?.trim() || null,
);
const safeImprintUrl = computed(() => safeHttpUrl(brandingStore.branding.imprint_url));
const safePrivacyUrl = computed(() => safeHttpUrl(brandingStore.branding.privacy_url));

async function loadSystemVersion(): Promise<void> {
  loadingVersion.value = true;
  try {
    const health = await fetchSystemHealth();
    const resolved = health.version?.trim();
    if (resolved) {
      softwareVersion.value = resolved;
      versionFromHealthz.value = true;
    } else {
      softwareVersion.value = FALLBACK_VERSION;
      versionFromHealthz.value = false;
    }
  } catch {
    softwareVersion.value = FALLBACK_VERSION;
    versionFromHealthz.value = false;
  } finally {
    loadingVersion.value = false;
  }
}

onMounted(() => {
  void loadSystemVersion();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Header Card -->
    <section
      data-testid="about-header"
      class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
    >
      <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">Über VereinsDraht</h1>
      <p class="mt-1 text-sm text-slate-600">
        Diese Instanz unterstützt
        <span class="font-semibold text-slate-900">{{ clubName }}</span>
        als selbstgehostete, datenschutzfreundliche Vereinsplattform („Privacy-First“).
      </p>
    </section>

    <div class="grid gap-6 lg:grid-cols-2">
      <!-- Card 1: Purpose & Phase 1 Scope -->
      <section
        data-testid="about-scope-card"
        class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
      >
        <h2 class="text-lg font-semibold text-slate-900">
          Wofür diese Software gedacht ist (Aktueller Funktionsumfang – Phase 1)
        </h2>
        <p class="mt-1 text-sm text-slate-600">
          Fokussierte Werkzeuge für die tägliche Organisation von Sport- und Mehrspartenvereinen:
        </p>
        <ul class="mt-4 space-y-2.5 text-sm text-slate-700">
          <li
            v-for="item in PURPOSE_ITEMS"
            :key="item"
            class="flex items-start gap-2.5"
          >
            <span
              aria-hidden="true"
              class="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-[var(--brand-primary)]"
            />
            <span>{{ item }}</span>
          </li>
        </ul>
      </section>

      <!-- Card 2: Clear Boundaries -->
      <section
        data-testid="about-boundaries-card"
        class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
      >
        <h2 class="text-lg font-semibold text-slate-900">
          Klare Abgrenzung (Was VereinsDraht bewusst NICHT ist)
        </h2>
        <p class="mt-1 text-sm text-slate-600">
          Bewusste Grenzen zum Schutz von Mitgliedern, Ehrenamtlichen und Vereinsdaten:
        </p>
        <ul class="mt-4 space-y-2.5 text-sm text-slate-700">
          <li
            v-for="item in BOUNDARY_ITEMS"
            :key="item"
            class="flex items-start gap-2.5"
          >
            <span
              aria-hidden="true"
              class="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-amber-500"
            />
            <span>{{ item }}</span>
          </li>
        </ul>
      </section>
    </div>

    <!-- Card 3: Instance & Club Information -->
    <section
      data-testid="about-instance-card"
      class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
    >
      <h2 class="text-lg font-semibold text-slate-900">Instanz- &amp; Vereinsinformationen</h2>

      <dl class="mt-4 grid gap-4 sm:grid-cols-2">
        <div class="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <dt class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Vereinsname
          </dt>
          <dd
            data-testid="about-club-name"
            class="mt-1.5 text-sm font-semibold text-slate-900"
          >
            {{ clubName }}
          </dd>
        </div>

        <div class="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <dt class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Software-Version
          </dt>
          <dd class="mt-1.5 flex items-center gap-2">
            <span
              data-testid="about-version"
              class="font-mono text-sm font-bold text-slate-900"
            >
              {{ softwareVersion }}
            </span>
            <span
              v-if="loadingVersion"
              class="text-xs text-slate-500"
            >
              (wird geprüft…)
            </span>
            <span
              v-else-if="!versionFromHealthz"
              data-testid="about-version-fallback-note"
              class="rounded-full bg-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700"
            >
              Fallback (/healthz nicht erreichbar)
            </span>
          </dd>
        </div>

        <div class="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <dt class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Aktive Module
          </dt>
          <dd data-testid="about-modules" class="mt-2 flex flex-wrap gap-1.5">
            <template v-if="enabledModules.length > 0">
              <span
                v-for="mod in enabledModules"
                :key="mod"
                data-testid="about-module-badge"
                class="inline-flex items-center rounded-full bg-slate-200 px-2.5 py-0.5 font-mono text-xs font-medium text-slate-800"
              >
                {{ mod }}
              </span>
            </template>
            <span
              v-else
              class="inline-flex items-center rounded-full bg-slate-200 px-2.5 py-0.5 text-xs font-medium text-slate-700"
            >
              Standardumfang
            </span>
          </dd>
        </div>

        <div class="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <dt class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Verantwortliche Stelle (DSGVO)
          </dt>
          <dd
            data-testid="about-gdpr-notice"
            class="mt-1.5 text-sm text-slate-800"
          >
            {{ gdprControllerNotice ?? 'Keine Angabe hinterlegt' }}
          </dd>
        </div>
      </dl>

      <div
        v-if="safeImprintUrl || safePrivacyUrl"
        class="mt-4 flex flex-wrap items-center gap-3 border-t border-slate-200 pt-4 text-sm"
      >
        <a
          v-if="safeImprintUrl"
          data-testid="about-imprint-link"
          :href="safeImprintUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="font-medium text-[var(--brand-primary)] hover:underline"
        >
          Impressum &rarr;
        </a>
        <a
          v-if="safePrivacyUrl"
          data-testid="about-privacy-link"
          :href="safePrivacyUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="font-medium text-[var(--brand-primary)] hover:underline"
        >
          Datenschutzerklärung &rarr;
        </a>
      </div>
    </section>

    <!-- Card 4: Free Software & License -->
    <section
      data-testid="about-license-card"
      class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
    >
      <h2 class="text-lg font-semibold text-slate-900">Freie Software &amp; Lizenz</h2>
      <p class="mt-2 text-sm text-slate-700">
        VereinsDraht ist Freie und quelloffene Software (FOSS), selbsthostbar und lizenziert unter
        der
        <strong class="font-semibold text-slate-900">GNU General Public License v3.0 (GPLv3)</strong>.
      </p>
      <p class="mt-3 text-sm">
        <a
          data-testid="about-repo-link"
          :href="REPOSITORY_URL"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center font-medium text-[var(--brand-primary)] hover:underline"
        >
          Quellcode &amp; Dokumentation auf GitHub (liberavia/VereinsDraht) &rarr;
        </a>
      </p>
    </section>
  </div>
</template>
