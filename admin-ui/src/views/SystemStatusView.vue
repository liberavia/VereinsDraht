<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { fetchSystemHealth, type SystemHealthResponse } from '../api/admin';

const health = ref<SystemHealthResponse | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);

const isHealthy = computed(() => health.value?.status === 'ok');
const isDbConnected = computed(() => health.value?.database === 'ok');

async function loadHealth(): Promise<void> {
  loading.value = true;
  error.value = null;

  try {
    health.value = await fetchSystemHealth();
  } catch (err) {
    health.value = null;
    error.value =
      err instanceof Error ? err.message : 'Systemstatus konnte nicht abgerufen werden.';
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  void loadHealth();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Header -->
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <div class="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">System-Status</h1>
          <p class="mt-1 text-sm text-slate-600">
            Aktueller Betriebszustand von Companion-Backend, Datenbankverbindung sowie Hinweise für
            sichere Updates und Rollbacks.
          </p>
        </div>

        <button
          type="button"
          data-testid="system-refresh-btn"
          :disabled="loading"
          class="w-fit rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-medium text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          @click="loadHealth"
        >
          {{ loading ? 'Aktualisiere…' : 'Aktualisieren' }}
        </button>
      </div>
    </section>

    <div
      v-if="error"
      role="alert"
      data-testid="system-health-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ error }}
    </div>

    <!-- Health Cards -->
    <section v-if="health" class="grid gap-4 sm:grid-cols-3">
      <div class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
        <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">Gesamtstatus</p>
        <div class="mt-3">
          <span
            data-testid="system-overall-badge"
            class="inline-flex items-center rounded-full px-3 py-1 text-sm font-semibold"
            :class="
              isHealthy
                ? 'bg-emerald-100 text-emerald-800'
                : 'bg-amber-100 text-amber-900'
            "
          >
            {{ isHealthy ? 'Betriebsbereit' : 'Eingeschränkt' }}
          </span>
        </div>
      </div>

      <div class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
        <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">
          PostgreSQL-Datenbank
        </p>
        <div class="mt-3">
          <span
            data-testid="system-db-badge"
            class="inline-flex items-center rounded-full px-3 py-1 text-sm font-semibold"
            :class="
              isDbConnected
                ? 'bg-emerald-100 text-emerald-800'
                : 'bg-red-100 text-red-800'
            "
          >
            {{ isDbConnected ? 'Verbunden' : 'Fehler' }}
          </span>
        </div>
      </div>

      <div class="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
        <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">Backend-Version</p>
        <p
          data-testid="system-version"
          class="mt-3 font-mono text-xl font-bold text-slate-900"
        >
          {{ health.version }}
        </p>
      </div>
    </section>

    <section
      v-else-if="loading"
      class="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500 shadow-2xs"
    >
      Systemstatus wird geladen…
    </section>

    <!-- Update / Rollback Info Card -->
    <section
      data-testid="system-update-card"
      class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
    >
      <h2 class="text-lg font-semibold text-slate-900">Update & Rollback</h2>
      <p class="mt-1 text-sm text-slate-600">
        Vor jeder Schema-Migration wird automatisch ein Datenbank-Dump unter
        <code class="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
          backups/pre-migrate-*.sql
        </code>
        erzeugt. Führen Sie Wartungsbefehle direkt auf dem Host im Projektverzeichnis aus:
      </p>

      <div class="mt-4 space-y-3">
        <div class="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
          <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            1. Trockenlauf (Änderungen vorab prüfen)
          </p>
          <pre class="mt-1.5 overflow-x-auto font-mono text-xs text-slate-900">./scripts/update.sh --dry-run</pre>
        </div>

        <div class="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
          <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            2. Reguläres Update durchführen
          </p>
          <pre class="mt-1.5 overflow-x-auto font-mono text-xs text-slate-900">./scripts/update.sh</pre>
        </div>

        <div class="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
          <p class="text-xs font-semibold uppercase tracking-wider text-slate-500">
            3. Rollback auf eine gesicherte Datenbank-Sicherung
          </p>
          <pre class="mt-1.5 overflow-x-auto font-mono text-xs text-slate-900">./scripts/update.sh --rollback &lt;backup.sql&gt;</pre>
          <p class="mt-1.5 text-xs text-slate-500">
            Beispiel:
            <code class="font-mono text-slate-700">
              ./scripts/update.sh --rollback backups/pre-migrate-20261229-050000.sql
            </code>
          </p>
        </div>
      </div>
    </section>
  </div>
</template>
