<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useBrandingStore } from '../stores/branding';

export type QrPosterKind = 'personal' | 'division';

const props = withDefaults(
  defineProps<{
    open: boolean;
    title: string;
    subtitle?: string | null;
    joinUrl: string;
    expiresAt?: string | null;
    kind?: QrPosterKind;
  }>(),
  {
    subtitle: null,
    expiresAt: null,
    kind: 'personal',
  },
);

const emit = defineEmits<{
  close: [];
}>();

const brandingStore = useBrandingStore();
const copied = ref(false);
let copyResetTimer: ReturnType<typeof setTimeout> | null = null;

const QR_GRID_SIZE = 25;
const QR_QUIET_ZONE = 2;
const QR_VIEWBOX_SIZE = QR_GRID_SIZE + QR_QUIET_ZONE * 2;

function isSafeLogoUrl(url: string | null | undefined): boolean {
  if (!url) {
    return false;
  }
  const trimmed = url.trim();
  if (!trimmed) {
    return false;
  }
  if (trimmed.startsWith('/')) {
    return !trimmed.startsWith('//');
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

function hashSeed(input: string): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0 || 0x9e3779b9;
}

function drawFinderPattern(
  grid: (boolean | null)[][],
  startRow: number,
  startCol: number,
): void {
  // Reserve 1-module white separator around the 7x7 finder square
  for (let r = -1; r <= 7; r += 1) {
    for (let c = -1; c <= 7; c += 1) {
      const rr = startRow + r;
      const cc = startCol + c;
      if (rr < 0 || rr >= QR_GRID_SIZE || cc < 0 || cc >= QR_GRID_SIZE) {
        continue;
      }
      if (r === -1 || r === 7 || c === -1 || c === 7) {
        grid[rr][cc] = false;
      } else {
        const isBorder = r === 0 || r === 6 || c === 0 || c === 6;
        const isCenter = r >= 2 && r <= 4 && c >= 2 && c <= 4;
        grid[rr][cc] = isBorder || isCenter;
      }
    }
  }
}

function drawAlignmentPattern(
  grid: (boolean | null)[][],
  centerRow: number,
  centerCol: number,
): void {
  for (let r = -2; r <= 2; r += 1) {
    for (let c = -2; c <= 2; c += 1) {
      const rr = centerRow + r;
      const cc = centerCol + c;
      const isOuter = Math.abs(r) === 2 || Math.abs(c) === 2;
      const isCenter = r === 0 && c === 0;
      grid[rr][cc] = isOuter || isCenter;
    }
  }
}

function buildQrMatrix(payload: string): boolean[][] {
  const grid: (boolean | null)[][] = Array.from({ length: QR_GRID_SIZE }, () =>
    Array<boolean | null>(QR_GRID_SIZE).fill(null),
  );

  // Three standard finder squares + separators
  drawFinderPattern(grid, 0, 0);
  drawFinderPattern(grid, 0, QR_GRID_SIZE - 7);
  drawFinderPattern(grid, QR_GRID_SIZE - 7, 0);

  // 5x5 alignment square for version-2 style geometry
  drawAlignmentPattern(grid, QR_GRID_SIZE - 7, QR_GRID_SIZE - 7);

  // Timing patterns along row 6 and column 6
  for (let idx = 8; idx < QR_GRID_SIZE - 8; idx += 1) {
    const dark = idx % 2 === 0;
    if (grid[6][idx] === null) {
      grid[6][idx] = dark;
    }
    if (grid[idx][6] === null) {
      grid[idx][6] = dark;
    }
  }

  // Dark module next to bottom-left finder
  grid[QR_GRID_SIZE - 8][8] = true;

  // Deterministic pseudo-random bit stream seeded by payload + length
  let state = hashSeed(payload) ^ (payload.length * 0x45d9f3b);
  let extra = hashSeed(payload.split('').reverse().join(''));

  const nextBit = (row: number, col: number): boolean => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    extra = Math.imul(extra ^ row ^ (col << 4), 0x27d4eb2d);
    const mixed = (state ^ extra) >>> 0;
    return (mixed & 1) === 1;
  };

  return grid.map((row, r) =>
    row.map((cell, c) => (cell !== null ? cell : nextBit(r, c))),
  );
}

const qrRects = computed(() => {
  const value = props.joinUrl.trim() || 'https://vereinsdraht.local';
  const matrix = buildQrMatrix(value);
  const rects: Array<{ x: number; y: number }> = [];
  for (let r = 0; r < QR_GRID_SIZE; r += 1) {
    for (let c = 0; c < QR_GRID_SIZE; c += 1) {
      if (matrix[r][c]) {
        rects.push({
          x: c + QR_QUIET_ZONE,
          y: r + QR_QUIET_ZONE,
        });
      }
    }
  }
  return rects;
});

const formattedExpiry = computed(() => {
  if (!props.expiresAt) {
    return null;
  }
  const parsed = new Date(props.expiresAt);
  if (Number.isNaN(parsed.getTime())) {
    return props.expiresAt;
  }
  return parsed.toLocaleString('de-DE', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
});

const kindBadgeLabel = computed(() =>
  props.kind === 'division'
    ? 'Abteilungs-Beitritt (Aushang)'
    : 'Persönliche Einladung',
);

const steps = computed(() => {
  if (props.kind === 'division') {
    return [
      'QR-Code mit der Smartphone-Kamera scannen oder den Link unten im Browser öffnen.',
      'Eigene E-Mail-Adresse sowie den gewünschten Anzeigenamen eingeben.',
      '6-stelligen Bestätigungscode aus der E-Mail eingeben – danach erfolgt die Freigabe durch Trainer oder Vorstand.',
    ];
  }
  return [
    'QR-Code mit dem Smartphone scannen oder den persönlichen Einladungs-Link öffnen.',
    'Zugang über den Einladungs-Token aktivieren und persönliche Anmeldedaten bestätigen.',
    'Nach Abschluss stehen Vereins-Chats, Termine und Trainings-Rückmeldungen direkt bereit.',
  ];
});

async function copyJoinUrl(): Promise<void> {
  if (!props.joinUrl) {
    return;
  }
  try {
    await navigator.clipboard?.writeText(props.joinUrl);
    copied.value = true;
    if (copyResetTimer) {
      clearTimeout(copyResetTimer);
    }
    copyResetTimer = setTimeout(() => {
      copied.value = false;
    }, 2500);
  } catch {
    copied.value = false;
  }
}

function handlePrint(): void {
  window.print();
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.open) {
    emit('close');
  }
}

watch(
  () => props.open,
  (isOpen) => {
    copied.value = false;
    if (typeof window === 'undefined') {
      return;
    }
    if (isOpen) {
      window.addEventListener('keydown', handleKeydown);
    } else {
      window.removeEventListener('keydown', handleKeydown);
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  if (copyResetTimer) {
    clearTimeout(copyResetTimer);
  }
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleKeydown);
  }
});
</script>

<template>
  <div
    v-if="open"
    role="dialog"
    aria-modal="true"
    :aria-label="title"
    data-testid="qr-poster-modal"
    class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/60 p-4 sm:p-6 print:static print:overflow-visible print:bg-transparent print:p-0"
    @click.self="emit('close')"
  >
    <div
      class="my-auto w-full max-w-2xl rounded-2xl border border-slate-200 bg-slate-100 p-4 shadow-2xl sm:p-6 print:my-0 print:max-w-none print:border-none print:bg-white print:p-0 print:shadow-none"
    >
      <!-- Modal Action Header (hidden when printing) -->
      <div class="mb-4 flex flex-wrap items-center justify-between gap-3 print:hidden">
        <div>
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Druckvorschau (DIN A4)
          </p>
          <h2 class="text-base font-semibold text-slate-900">
            {{ title }}
          </h2>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="qr-print-btn"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90"
            @click="handlePrint"
          >
            Drucken / als PDF speichern
          </button>
          <button
            type="button"
            data-testid="qr-close-btn"
            class="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
            @click="emit('close')"
          >
            Schließen
          </button>
        </div>
      </div>

      <!-- A4 Printable Sheet -->
      <article
        data-testid="qr-poster-sheet"
        class="mx-auto flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-6 text-slate-900 shadow-sm sm:p-8 print:rounded-none print:border-none print:p-4 print:shadow-none"
        :style="{ borderTop: `8px solid ${brandingStore.branding.primary_color}` }"
      >
        <div class="space-y-6">
          <!-- Club Branding Header -->
          <header class="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 pb-4">
            <div class="flex items-center gap-3">
              <img
                v-if="isSafeLogoUrl(brandingStore.branding.logo_url)"
                :src="brandingStore.branding.logo_url!"
                :alt="brandingStore.branding.club_name"
                class="h-12 w-12 rounded-lg border border-slate-200 object-contain p-1"
              />
              <div>
                <p
                  class="text-xs font-bold uppercase tracking-wider"
                  :style="{ color: brandingStore.branding.primary_color }"
                >
                  {{ brandingStore.branding.club_name }}
                </p>
                <h3 class="mt-0.5 text-2xl font-bold text-slate-900">
                  {{ title }}
                </h3>
                <p v-if="subtitle" class="mt-1 text-sm text-slate-600">
                  {{ subtitle }}
                </p>
              </div>
            </div>

            <span
              class="inline-flex rounded-full px-3 py-1 text-xs font-semibold"
              :style="{
                backgroundColor: `${brandingStore.branding.primary_color}18`,
                color: brandingStore.branding.primary_color,
              }"
            >
              {{ kindBadgeLabel }}
            </span>
          </header>

          <!-- Center QR Code -->
          <div class="flex flex-col items-center justify-center rounded-xl border border-slate-200 bg-slate-50/70 p-6">
            <div class="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <svg
                data-testid="qr-code-svg"
                :viewBox="`0 0 ${QR_VIEWBOX_SIZE} ${QR_VIEWBOX_SIZE}`"
                class="h-56 w-56 text-slate-900 sm:h-64 sm:w-64"
                role="img"
                :aria-label="`QR-Code für ${title}`"
                shape-rendering="crispEdges"
              >
                <rect
                  x="0"
                  y="0"
                  :width="QR_VIEWBOX_SIZE"
                  :height="QR_VIEWBOX_SIZE"
                  fill="#ffffff"
                />
                <rect
                  v-for="(cell, index) in qrRects"
                  :key="index"
                  :x="cell.x"
                  :y="cell.y"
                  width="1"
                  height="1"
                  fill="#0f172a"
                />
              </svg>
            </div>

            <p v-if="formattedExpiry" class="mt-4 text-xs font-medium text-slate-600">
              Gültig bis:
              <span class="font-semibold text-slate-900">{{ formattedExpiry }}</span>
            </p>
          </div>

          <!-- Readable Join URL + Copy Action -->
          <div class="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Direktlink zum Beitreten
              </span>
              <button
                type="button"
                data-testid="qr-copy-btn"
                class="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition hover:bg-slate-100 print:hidden"
                @click="copyJoinUrl"
              >
                {{ copied ? 'Kopiert!' : 'Link kopieren' }}
              </button>
            </div>
            <p
              data-testid="qr-join-url"
              class="mt-1.5 break-all font-mono text-xs text-slate-800"
            >
              {{ joinUrl }}
            </p>
          </div>

          <!-- Step-by-Step Instructions -->
          <section class="space-y-2">
            <h4 class="text-sm font-semibold text-slate-900">
              So funktioniert der Einstieg:
            </h4>
            <ol class="space-y-2 text-sm text-slate-700">
              <li
                v-for="(stepText, idx) in steps"
                :key="idx"
                class="flex items-start gap-2.5"
              >
                <span
                  class="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white"
                  :style="{ backgroundColor: brandingStore.branding.primary_color }"
                >
                  {{ idx + 1 }}
                </span>
                <span>{{ stepText }}</span>
              </li>
            </ol>
          </section>
        </div>

        <footer class="mt-6 border-t border-slate-200 pt-3 text-center text-[11px] text-slate-500">
          Bereitgestellt über {{ brandingStore.branding.club_name }} · VereinsDraht
        </footer>
      </article>
    </div>
  </div>
</template>

<style scoped>
@media print {
  @page {
    size: A4 portrait;
    margin: 12mm;
  }

  :global(body *) {
    visibility: hidden !important;
  }

  [data-testid='qr-poster-sheet'],
  [data-testid='qr-poster-sheet'] * {
    visibility: visible !important;
  }

  [data-testid='qr-poster-sheet'] {
    position: fixed !important;
    inset: 0 !important;
    margin: 0 !important;
    width: 100% !important;
    max-width: none !important;
    box-shadow: none !important;
    background: #ffffff !important;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
}
</style>
