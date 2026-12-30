<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink, useRoute } from 'vue-router';

const route = useRoute();

const title = computed(() => route.meta.title ?? 'Bereich');
const description = computed(
  () =>
    route.meta.description ??
    'Dieser Verwaltungsbereich wird in den nächsten Ausbaustufen freigeschaltet.',
);
</script>

<template>
  <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
    <span
      class="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600"
    >
      Modul-Platzhalter
    </span>
    <h1 class="mt-3 text-2xl font-bold text-[var(--brand-secondary)]">
      {{ title }}
    </h1>
    <p class="mt-2 max-w-2xl text-sm text-slate-600">
      {{ description }}
    </p>
    <div class="mt-6">
      <RouterLink
        :to="{ name: 'dashboard' }"
        class="inline-flex items-center rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
      >
        Zurück zum Dashboard
      </RouterLink>
    </div>
  </section>
</template>
