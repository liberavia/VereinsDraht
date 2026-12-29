<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink, useRoute } from 'vue-router';
import { ADMIN_NAV_ITEMS, ROLE_LABELS, useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';

const route = useRoute();
const authStore = useAuthStore();
const brandingStore = useBrandingStore();

const accessDenied = computed(() => route.query.denied === '1');
const insufficientAdminRole = computed(() => !authStore.hasMinRole('coach'));

const currentRoleLabel = computed(() =>
  authStore.highestRole ? ROLE_LABELS[authStore.highestRole] : 'Unbekannt',
);

const permittedSections = computed(() =>
  ADMIN_NAV_ITEMS.filter((item) => item.to !== '/' && authStore.hasMinRole(item.minRole)),
);
</script>

<template>
  <div class="space-y-6">
    <div
      v-if="accessDenied"
      role="alert"
      data-testid="access-denied-banner"
      class="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900"
    >
      Sie haben keine ausreichende Berechtigung für den angeforderten Bereich.
    </div>

    <div
      v-if="insufficientAdminRole"
      role="alert"
      data-testid="insufficient-role-banner"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      Ihr Konto verfügt aktuell nur über die Mitgliederrolle und hat keinen Zugriff auf
      Trainings- oder Verwaltungsbereiche.
    </div>

    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            {{ brandingStore.branding.club_name }}
          </p>
          <h1 class="mt-1 text-2xl font-bold text-[var(--brand-secondary)]">
            Willkommen, {{ authStore.user?.display_name ?? 'Admin' }}
          </h1>
          <p class="mt-1 text-sm text-slate-600">
            Wählen Sie einen der freigegebenen Verwaltungsbereiche aus.
          </p>
        </div>

        <span
          class="inline-flex w-fit items-center rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700"
        >
          Rolle: {{ currentRoleLabel }}
        </span>
      </div>

      <div
        v-if="authStore.user?.divisions.length"
        class="mt-5 border-t border-slate-100 pt-4"
      >
        <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">
          Zugeordnete Abteilungen
        </h2>
        <div class="mt-2 flex flex-wrap gap-2">
          <span
            v-for="division in authStore.user.divisions"
            :key="division.division_id"
            class="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1 text-xs text-slate-700"
          >
            <span class="font-medium">{{ division.name }}</span>
            <span class="text-slate-400">·</span>
            <span>{{ ROLE_LABELS[division.role] }}</span>
          </span>
        </div>
      </div>
    </section>

    <section v-if="permittedSections.length > 0">
      <h2 class="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-500">
        Verfügbare Bereiche
      </h2>
      <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <RouterLink
          v-for="item in permittedSections"
          :key="item.to"
          :to="item.to"
          class="group rounded-xl border border-slate-200 bg-white p-5 shadow-2xs transition hover:border-[var(--brand-primary)]"
        >
          <h3 class="text-base font-semibold text-slate-900 group-hover:text-[var(--brand-primary)]">
            {{ item.label }}
          </h3>
          <p class="mt-1.5 text-sm text-slate-600">
            {{ item.description }}
          </p>
        </RouterLink>
      </div>
    </section>
  </div>
</template>
