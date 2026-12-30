<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  pollQrLoginStatus,
  requestMagicLink,
  startQrLogin,
  type QrLoginStartResponse,
} from '../api/auth';
import { useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';

type LoginTab = 'magic-link' | 'qr-login';
type QrChallengeStatus = 'idle' | 'pending' | 'approved' | 'expired';

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const brandingStore = useBrandingStore();

const activeTab = ref<LoginTab>('magic-link');

// Magic-Link state
const email = ref('');
const magicLinkSubmitting = ref(false);
const magicLinkSuccess = ref<string | null>(null);
const magicLinkError = ref<string | null>(null);

// QR-Login state
const qrLoading = ref(false);
const qrError = ref<string | null>(null);
const qrChallenge = ref<QrLoginStartResponse | null>(null);
const qrStatus = ref<QrChallengeStatus>('idle');
const qrCopied = ref(false);

let qrPollTimer: ReturnType<typeof setInterval> | null = null;
let qrPollInFlight = false;

const postLoginTarget = computed(() => {
  const redirectParam = route.query.redirect;
  if (
    typeof redirectParam === 'string' &&
    redirectParam.startsWith('/') &&
    !redirectParam.startsWith('//')
  ) {
    return redirectParam;
  }
  return '/';
});

const formattedExpiry = computed(() => {
  if (!qrChallenge.value?.expires_at) {
    return '';
  }
  const date = new Date(qrChallenge.value.expires_at);
  if (Number.isNaN(date.getTime())) {
    return qrChallenge.value.expires_at;
  }
  return date.toLocaleTimeString('de-DE', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
});

function stopQrPolling(): void {
  if (qrPollTimer !== null) {
    clearInterval(qrPollTimer);
    qrPollTimer = null;
  }
  qrPollInFlight = false;
}

async function pollOnce(): Promise<void> {
  if (!qrChallenge.value || qrPollInFlight || qrStatus.value !== 'pending') {
    return;
  }

  qrPollInFlight = true;
  try {
    const statusResponse = await pollQrLoginStatus(qrChallenge.value.qr_token);
    if (statusResponse.status === 'approved' && statusResponse.access_token) {
      stopQrPolling();
      qrStatus.value = 'approved';
      const hydrated = await authStore.setSessionToken(statusResponse.access_token);
      if (hydrated) {
        await router.replace(postLoginTarget.value);
      } else {
        qrError.value =
          authStore.error ?? 'Sitzung konnte nach QR-Bestätigung nicht geladen werden.';
      }
      return;
    }

    if (statusResponse.status === 'expired') {
      stopQrPolling();
      qrStatus.value = 'expired';
    }
  } catch (err) {
    qrError.value =
      err instanceof Error ? err.message : 'QR-Status konnte nicht abgefragt werden.';
  } finally {
    qrPollInFlight = false;
  }
}

async function beginQrChallenge(): Promise<void> {
  stopQrPolling();
  qrLoading.value = true;
  qrError.value = null;
  qrCopied.value = false;
  qrStatus.value = 'idle';

  try {
    const challenge = await startQrLogin();
    qrChallenge.value = challenge;
    qrStatus.value = 'pending';
    qrPollTimer = setInterval(() => {
      void pollOnce();
    }, 2000);
  } catch (err) {
    qrChallenge.value = null;
    qrError.value =
      err instanceof Error ? err.message : 'QR-Login konnte nicht gestartet werden.';
  } finally {
    qrLoading.value = false;
  }
}

function selectTab(tab: LoginTab): void {
  if (activeTab.value === tab) {
    return;
  }
  activeTab.value = tab;
  if (tab === 'qr-login') {
    void beginQrChallenge();
  } else {
    stopQrPolling();
  }
}

async function handleMagicLinkSubmit(): Promise<void> {
  const normalizedEmail = email.value.trim();
  if (!normalizedEmail) {
    magicLinkError.value = 'Bitte geben Sie eine gültige E-Mail-Adresse ein.';
    return;
  }

  magicLinkSubmitting.value = true;
  magicLinkError.value = null;
  magicLinkSuccess.value = null;

  try {
    await requestMagicLink(normalizedEmail);
    magicLinkSuccess.value =
      'Falls ein aktives Konto für diese E-Mail-Adresse existiert, wurde ein Magic-Link versendet. Bitte prüfen Sie Ihr Postfach.';
  } catch (err) {
    magicLinkError.value =
      err instanceof Error ? err.message : 'Magic-Link konnte nicht angefordert werden.';
  } finally {
    magicLinkSubmitting.value = false;
  }
}

async function copyQrPayload(): Promise<void> {
  if (!qrChallenge.value?.qr_payload) {
    return;
  }
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(qrChallenge.value.qr_payload);
      qrCopied.value = true;
    }
  } catch {
    qrCopied.value = false;
  }
}

onUnmounted(() => {
  stopQrPolling();
});
</script>

<template>
  <div class="flex min-h-screen flex-col items-center justify-center bg-slate-50 px-4 py-10">
    <div class="w-full max-w-md overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div class="bg-[var(--brand-primary)] px-6 py-5 text-white">
        <div class="flex items-center gap-3">
          <img
            v-if="brandingStore.branding.logo_url"
            :src="brandingStore.branding.logo_url"
            :alt="brandingStore.branding.club_name"
            class="h-10 w-10 rounded-lg bg-white/15 object-contain p-1"
          />
          <div>
            <p class="text-xs font-medium uppercase tracking-wider text-white/80">
              VereinsDraht Admin
            </p>
            <h1 class="text-xl font-semibold tracking-tight">
              {{ brandingStore.branding.club_name }}
            </h1>
          </div>
        </div>
      </div>

      <div class="p-6">
        <p class="text-sm text-slate-600">
          Passwortlose Anmeldung für Trainer, Vorstand und System-Admins.
        </p>

        <div
          role="tablist"
          aria-label="Anmeldemethode"
          class="mt-5 grid grid-cols-2 rounded-lg bg-slate-100 p-1"
        >
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'magic-link'"
            data-testid="tab-magic-link"
            class="rounded-md px-3 py-2 text-sm font-medium transition"
            :class="
              activeTab === 'magic-link'
                ? 'bg-white text-slate-900 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            "
            @click="selectTab('magic-link')"
          >
            Magic-Link
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'qr-login'"
            data-testid="tab-qr-login"
            class="rounded-md px-3 py-2 text-sm font-medium transition"
            :class="
              activeTab === 'qr-login'
                ? 'bg-white text-slate-900 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            "
            @click="selectTab('qr-login')"
          >
            QR-Login
          </button>
        </div>

        <form
          v-if="activeTab === 'magic-link'"
          class="mt-5 space-y-4"
          data-testid="magic-link-form"
          @submit.prevent="handleMagicLinkSubmit"
        >
          <div>
            <label for="login-email" class="block text-sm font-medium text-slate-700">
              E-Mail-Adresse
            </label>
            <input
              id="login-email"
              v-model="email"
              type="email"
              required
              autocomplete="email"
              placeholder="name@verein.de"
              class="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 shadow-2xs focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div
            v-if="magicLinkSuccess"
            role="status"
            data-testid="magic-link-success"
            class="rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800"
          >
            {{ magicLinkSuccess }}
          </div>

          <div
            v-if="magicLinkError"
            role="alert"
            class="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
          >
            {{ magicLinkError }}
          </div>

          <button
            type="submit"
            :disabled="magicLinkSubmitting"
            class="w-full rounded-lg bg-[var(--brand-primary)] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {{ magicLinkSubmitting ? 'Wird gesendet…' : 'Magic-Link anfordern' }}
          </button>
        </form>

        <div v-else class="mt-5 space-y-4" data-testid="qr-login-panel">
          <div
            v-if="qrLoading"
            class="rounded-lg border border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-600"
          >
            QR-Login wird vorbereitet…
          </div>

          <div
            v-if="qrError"
            role="alert"
            class="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
          >
            {{ qrError }}
          </div>

          <template v-if="qrChallenge && !qrLoading">
            <div class="rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div class="flex items-center justify-between text-xs text-slate-500">
                <span>Challenge-ID: <strong class="font-mono text-slate-700">{{ qrChallenge.challenge_id }}</strong></span>
                <span v-if="formattedExpiry">Gültig bis {{ formattedExpiry }}</span>
              </div>

              <div class="mt-3">
                <p class="text-xs font-medium text-slate-600">
                  QR-Payload (mit angemeldetem Gerät scannen oder kopieren):
                </p>
                <pre
                  data-testid="qr-payload-box"
                  class="mt-1.5 overflow-x-auto rounded-lg border border-slate-200 bg-white p-3 font-mono text-xs break-all whitespace-pre-wrap text-slate-800 select-all"
                >{{ qrChallenge.qr_payload }}</pre>
              </div>

              <div class="mt-3 flex items-center justify-between gap-2">
                <span
                  v-if="qrStatus === 'pending'"
                  class="inline-flex items-center gap-2 text-xs font-medium text-slate-600"
                >
                  <span class="h-2 w-2 animate-pulse rounded-full bg-amber-500" />
                  Warte auf Bestätigung…
                </span>
                <span
                  v-else-if="qrStatus === 'expired'"
                  class="text-xs font-medium text-red-700"
                >
                  QR-Challenge abgelaufen
                </span>
                <span
                  v-else-if="qrStatus === 'approved'"
                  class="text-xs font-medium text-emerald-700"
                >
                  Bestätigt! Anmeldung läuft…
                </span>

                <button
                  type="button"
                  class="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                  @click="copyQrPayload"
                >
                  {{ qrCopied ? 'Kopiert' : 'Payload kopieren' }}
                </button>
              </div>
            </div>

            <button
              v-if="qrStatus === 'expired'"
              type="button"
              data-testid="qr-regenerate-btn"
              class="w-full rounded-lg bg-[var(--brand-primary)] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-95"
              @click="beginQrChallenge"
            >
              Neuen QR-Code erzeugen
            </button>
          </template>

          <button
            v-if="qrError && !qrChallenge && !qrLoading"
            type="button"
            class="w-full rounded-lg bg-[var(--brand-primary)] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-95"
            @click="beginQrChallenge"
          >
            Erneut versuchen
          </button>
        </div>
      </div>
    </div>

    <div
      v-if="
        brandingStore.branding.imprint_url ||
        brandingStore.branding.privacy_url ||
        brandingStore.branding.gdpr_controller_notice
      "
      class="mt-6 flex flex-wrap items-center justify-center gap-4 text-xs text-slate-500"
    >
      <span v-if="brandingStore.branding.gdpr_controller_notice">
        {{ brandingStore.branding.gdpr_controller_notice }}
      </span>
      <a
        v-if="brandingStore.branding.imprint_url"
        :href="brandingStore.branding.imprint_url"
        target="_blank"
        rel="noopener noreferrer"
        class="underline hover:text-slate-800"
      >
        Impressum
      </a>
      <a
        v-if="brandingStore.branding.privacy_url"
        :href="brandingStore.branding.privacy_url"
        target="_blank"
        rel="noopener noreferrer"
        class="underline hover:text-slate-800"
      >
        Datenschutz
      </a>
    </div>
  </div>
</template>
