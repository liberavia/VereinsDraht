<script setup lang="ts">
import { computed, ref } from 'vue';
import type { RsvpStatus, SessionRsvpSummary, TrainingSession } from '../api/trainings';

const props = withDefaults(
  defineProps<{
    session: TrainingSession;
    facilityName?: string | null;
    divisionName?: string | null;
    rsvpSummary?: SessionRsvpSummary | null;
    loadingDetails?: boolean;
    detailsError?: string | null;
  }>(),
  {
    facilityName: null,
    divisionName: null,
    rsvpSummary: null,
    loadingDetails: false,
    detailsError: null,
  },
);

const emit = defineEmits<{
  'toggle-details': [sessionId: string];
}>();

const expanded = ref(false);

const STATUS_META: Record<RsvpStatus, { label: string; badgeClass: string }> = {
  YES: {
    label: 'Ja',
    badgeClass: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  },
  NO: {
    label: 'Nein',
    badgeClass: 'bg-rose-100 text-rose-800 border-rose-200',
  },
  MAYBE: {
    label: 'Offen',
    badgeClass: 'bg-amber-100 text-amber-800 border-amber-200',
  },
};

const yesCount = computed(() => props.rsvpSummary?.yes_count ?? props.session.yes_count);
const noCount = computed(() => props.rsvpSummary?.no_count ?? props.session.no_count);
const maybeCount = computed(() => props.rsvpSummary?.maybe_count ?? props.session.maybe_count);

const formattedTimeRange = computed(() => {
  const start = new Date(props.session.starts_at);
  const end = new Date(props.session.ends_at);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return `${props.session.starts_at} – ${props.session.ends_at}`;
  }
  const datePart = new Intl.DateTimeFormat('de-DE', {
    weekday: 'short',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).format(start);
  const timeFmt = new Intl.DateTimeFormat('de-DE', {
    hour: '2-digit',
    minute: '2-digit',
  });
  return `${datePart}, ${timeFmt.format(start)} – ${timeFmt.format(end)} Uhr`;
});

function handleToggleDetails(): void {
  expanded.value = !expanded.value;
  emit('toggle-details', props.session.id);
}
</script>

<template>
  <article
    data-testid="rsvp-summary-card"
    :data-session-id="session.id"
    class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
  >
    <div class="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
      <div class="space-y-2">
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="text-base font-semibold text-slate-900">
            {{ session.title }}
          </h3>
          <span
            v-if="session.cancelled"
            data-testid="rsvp-cancelled-badge"
            class="inline-flex items-center rounded-full border border-rose-200 bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700"
          >
            Abgesagt
          </span>
          <span
            v-if="divisionName"
            data-testid="rsvp-division-badge"
            class="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
          >
            {{ divisionName }}
          </span>
          <span
            v-if="facilityName"
            data-testid="rsvp-facility-badge"
            class="inline-flex items-center rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 text-xs font-medium text-sky-800"
          >
            {{ facilityName }}
          </span>
        </div>

        <p data-testid="rsvp-session-time" class="text-sm text-slate-600">
          {{ formattedTimeRange }}
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <div
          data-testid="rsvp-count-yes"
          class="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800"
        >
          <span>Ja:</span>
          <span class="text-sm">{{ yesCount }}</span>
        </div>
        <div
          data-testid="rsvp-count-no"
          class="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-800"
        >
          <span>Nein:</span>
          <span class="text-sm">{{ noCount }}</span>
        </div>
        <div
          data-testid="rsvp-count-maybe"
          class="inline-flex items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-800"
        >
          <span>Offen:</span>
          <span class="text-sm">{{ maybeCount }}</span>
        </div>

        <button
          type="button"
          data-testid="rsvp-toggle-details-btn"
          class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
          @click="handleToggleDetails"
        >
          {{ expanded ? 'Rückmeldungen ausblenden' : 'Rückmeldungen anzeigen' }}
        </button>
      </div>
    </div>

    <div v-if="expanded" data-testid="rsvp-details-panel" class="mt-4 border-t border-slate-100 pt-4">
      <p v-if="loadingDetails" data-testid="rsvp-details-loading" class="text-xs text-slate-500">
        Rückmeldungen werden geladen…
      </p>

      <div
        v-else-if="detailsError"
        role="alert"
        data-testid="rsvp-details-error"
        class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
      >
        {{ detailsError }}
      </div>

      <p
        v-else-if="!rsvpSummary || rsvpSummary.entries.length === 0"
        data-testid="rsvp-details-empty"
        class="text-xs text-slate-500"
      >
        Bisher liegen noch keine Rückmeldungen vor.
      </p>

      <ul v-else data-testid="rsvp-attendee-list" class="divide-y divide-slate-100">
        <li
          v-for="entry in rsvpSummary.entries"
          :key="entry.member_id"
          data-testid="rsvp-attendee-entry"
          class="flex flex-col gap-1 py-2 text-sm sm:flex-row sm:items-center sm:justify-between"
        >
          <div class="min-w-0">
            <span class="font-medium text-slate-900">{{ entry.display_name }}</span>
            <p v-if="entry.note" class="mt-0.5 text-xs text-slate-600">
              Notiz: {{ entry.note }}
            </p>
          </div>
          <span
            class="inline-flex w-fit items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold"
            :class="STATUS_META[entry.status].badgeClass"
          >
            {{ STATUS_META[entry.status].label }}
          </span>
        </li>
      </ul>
    </div>
  </article>
</template>
