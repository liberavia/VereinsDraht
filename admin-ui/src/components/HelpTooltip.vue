<script setup lang="ts">
import { computed, ref, useId } from 'vue';

withDefaults(
  defineProps<{
    text: string;
    label?: string;
  }>(),
  {
    label: 'Hilfe anzeigen',
  },
);

const tooltipId = useId();
const hovered = ref(false);
const focused = ref(false);
const pinned = ref(false);

const isOpen = computed(() => hovered.value || focused.value || pinned.value);

function closeAll(): void {
  hovered.value = false;
  focused.value = false;
  pinned.value = false;
}

function handleBlur(): void {
  focused.value = false;
  pinned.value = false;
}

function handleClick(): void {
  if (pinned.value) {
    closeAll();
    return;
  }
  pinned.value = true;
}
</script>

<template>
  <span class="relative inline-flex items-center align-middle" @keydown.escape="closeAll">
    <button
      type="button"
      data-testid="help-tooltip-trigger"
      :aria-label="label"
      :aria-describedby="isOpen ? tooltipId : undefined"
      :aria-expanded="isOpen"
      class="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border border-slate-300 bg-slate-100 text-[10px] font-bold leading-none text-slate-600 transition hover:border-slate-400 hover:bg-slate-200 hover:text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--brand-primary)]/30"
      @mouseenter="hovered = true"
      @mouseleave="hovered = false"
      @focus="focused = true"
      @blur="handleBlur"
      @click="handleClick"
    >
      <span aria-hidden="true">i</span>
    </button>

    <span
      v-if="isOpen"
      :id="tooltipId"
      role="tooltip"
      data-testid="help-tooltip-content"
      class="pointer-events-none absolute bottom-full left-1/2 z-30 mb-2 w-64 max-w-xs -translate-x-1/2 rounded-lg bg-slate-900 px-3 py-2 text-xs font-normal leading-relaxed normal-case text-white shadow-lg"
    >
      {{ text }}
    </span>
  </span>
</template>
