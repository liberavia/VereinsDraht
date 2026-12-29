<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { RouterLink, useRoute, useRouter } from 'vue-router';
import { useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const brandingStore = useBrandingStore();

const verifying = ref(true);
const errorMessage = ref<string | null>(null);

onMounted(async () => {
  const rawToken = route.query.token;
  const token = typeof rawToken === 'string' ? rawToken.trim() : '';

  if (!token) {
    verifying.value = false;
    errorMessage.value = 'Kein gültiger Magic-Link-Token in der URL gefunden.';
    return;
  }

  const ok = await authStore.verifyMagicLinkToken(token);
  verifying.value = false;

  if (ok) {
    await router.replace({ name: 'dashboard' });
  } else {
    errorMessage.value =
      authStore.error ?? 'Der Magic-Link ist ungültig, bereits verwendet oder abgelaufen.';
  }
});
</script>

<template>
  <div class="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-10">
    <div class="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <p class="text-xs font-semibold uppercase tracking-wider text-[var(--brand-primary)]">
        {{ brandingStore.branding.club_name }}
      </p>
      <h1 class="mt-1 text-xl font-semibold text-slate-900">
        Magic-Link Anmeldung
      </h1>

      <div v-if="verifying" class="mt-4 text-sm text-slate-600" data-testid="callback-loading">
        Anmeldelink wird überprüft und Sitzung wird geladen…
      </div>

      <div v-else-if="errorMessage" class="mt-4 space-y-4" data-testid="callback-error">
        <div
          role="alert"
          class="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
        >
          {{ errorMessage }}
        </div>
        <RouterLink
          :to="{ name: 'login' }"
          class="inline-flex w-full items-center justify-center rounded-lg bg-[var(--brand-primary)] px-4 py-2.5 text-sm font-semibold text-white transition hover:opacity-95"
        >
          Zurück zur Anmeldung
        </RouterLink>
      </div>
    </div>
  </div>
</template>
