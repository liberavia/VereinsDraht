<script setup lang="ts">
import { computed, onMounted } from 'vue';
import { RouterView, useRoute } from 'vue-router';
import { useBrandingStore } from './stores/branding';

const route = useRoute();
const brandingStore = useBrandingStore();

const showDefaultShell = computed(
  () => !route.matched.some((record) => record.meta.adminShell || record.meta.standalone),
);

onMounted(() => {
  void brandingStore.loadBranding();
});
</script>

<template>
  <div v-if="showDefaultShell" class="flex min-h-screen flex-col bg-slate-50 text-slate-900">
    <header class="bg-[var(--brand-primary)] text-white shadow-sm">
      <div class="mx-auto flex max-w-6xl items-center justify-between px-4 py-3 sm:px-6">
        <div class="flex items-center gap-3">
          <img
            v-if="brandingStore.branding.logo_url"
            :src="brandingStore.branding.logo_url"
            :alt="brandingStore.branding.club_name"
            class="h-8 w-8 rounded bg-white/10 object-contain p-0.5"
          />
          <span class="text-lg font-semibold tracking-tight">
            {{ brandingStore.branding.club_name }}
          </span>
          <span
            class="rounded-full bg-white/20 px-2.5 py-0.5 text-xs font-medium uppercase tracking-wider"
          >
            Admin
          </span>
        </div>
      </div>
    </header>

    <main class="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
      <RouterView />
    </main>

    <footer
      v-if="
        brandingStore.branding.imprint_url ||
        brandingStore.branding.privacy_url ||
        brandingStore.branding.gdpr_controller_notice
      "
      class="border-t border-slate-200 bg-white py-4 text-xs text-slate-600"
    >
      <div
        class="mx-auto flex max-w-6xl flex-col gap-2 px-4 sm:flex-row sm:items-center sm:justify-between sm:px-6"
      >
        <p v-if="brandingStore.branding.gdpr_controller_notice">
          {{ brandingStore.branding.gdpr_controller_notice }}
        </p>
        <div class="flex items-center gap-4">
          <a
            v-if="brandingStore.branding.imprint_url"
            :href="brandingStore.branding.imprint_url"
            target="_blank"
            rel="noopener noreferrer"
            class="underline hover:text-slate-900"
          >
            Impressum
          </a>
          <a
            v-if="brandingStore.branding.privacy_url"
            :href="brandingStore.branding.privacy_url"
            target="_blank"
            rel="noopener noreferrer"
            class="underline hover:text-slate-900"
          >
            Datenschutz
          </a>
        </div>
      </div>
    </footer>
  </div>
  <RouterView v-else />
</template>
