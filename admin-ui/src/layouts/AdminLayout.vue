<script setup lang="ts">
import { computed, ref } from 'vue';
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router';
import { ADMIN_NAV_ITEMS, ROLE_LABELS, useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const brandingStore = useBrandingStore();

const mobileMenuOpen = ref(false);

const visibleNavItems = computed(() =>
  ADMIN_NAV_ITEMS.filter((item) => authStore.hasMinRole(item.minRole)),
);

const roleBadgeLabel = computed(() =>
  authStore.highestRole ? ROLE_LABELS[authStore.highestRole] : 'Mitglied',
);

const pageTitle = computed(() => route.meta.title ?? 'Admin');

function isActiveRoute(targetPath: string): boolean {
  return route.path === targetPath;
}

function closeMobileMenu(): void {
  mobileMenuOpen.value = false;
}

async function handleLogout(): Promise<void> {
  closeMobileMenu();
  await authStore.logout();
  await router.replace({ name: 'login' });
}
</script>

<template>
  <div class="flex min-h-screen bg-slate-50 text-slate-900">
    <!-- Mobile backdrop -->
    <div
      v-if="mobileMenuOpen"
      class="fixed inset-0 z-30 bg-slate-900/40 lg:hidden"
      @click="closeMobileMenu"
    />

    <!-- Responsive sidebar -->
    <aside
      data-testid="admin-sidebar"
      class="fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-slate-200 bg-white transition-transform duration-200 lg:static lg:translate-x-0"
      :class="mobileMenuOpen ? 'translate-x-0' : '-translate-x-full'"
    >
      <div class="flex items-center gap-3 bg-[var(--brand-primary)] px-4 py-4 text-white">
        <img
          v-if="brandingStore.branding.logo_url"
          :src="brandingStore.branding.logo_url"
          :alt="brandingStore.branding.club_name"
          class="h-8 w-8 rounded bg-white/15 object-contain p-0.5"
        />
        <div class="min-w-0">
          <p class="truncate text-sm font-semibold tracking-tight">
            {{ brandingStore.branding.club_name }}
          </p>
          <p class="text-[11px] uppercase tracking-wider text-white/80">
            Admin-Portal
          </p>
        </div>
      </div>

      <nav aria-label="Admin-Navigation" class="flex-1 space-y-1 overflow-y-auto p-3">
        <RouterLink
          v-for="item in visibleNavItems"
          :key="item.to"
          :to="item.to"
          data-testid="admin-nav-link"
          class="block rounded-lg px-3 py-2 text-sm font-medium transition"
          :class="
            isActiveRoute(item.to)
              ? 'bg-[var(--brand-primary)] text-white shadow-2xs'
              : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900'
          "
          @click="closeMobileMenu"
        >
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="border-t border-slate-200 p-3">
        <div class="rounded-lg bg-slate-50 px-3 py-2.5">
          <p class="truncate text-sm font-medium text-slate-900">
            {{ authStore.user?.display_name ?? '' }}
          </p>
          <p class="mt-0.5 truncate text-xs text-slate-500">
            {{ authStore.user?.email ?? '' }}
          </p>
        </div>
        <button
          type="button"
          data-testid="logout-button"
          class="mt-2 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-100"
          @click="handleLogout"
        >
          Abmelden
        </button>
      </div>
    </aside>

    <!-- Main shell -->
    <div class="flex min-w-0 flex-1 flex-col">
      <header class="border-b border-slate-200 bg-white">
        <div class="flex items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <div class="flex items-center gap-3">
            <button
              type="button"
              data-testid="mobile-menu-toggle"
              aria-label="Navigation umschalten"
              :aria-expanded="mobileMenuOpen"
              class="rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 lg:hidden"
              @click="mobileMenuOpen = !mobileMenuOpen"
            >
              Menü
            </button>
            <h2 class="text-base font-semibold text-slate-900 sm:text-lg">
              {{ pageTitle }}
            </h2>
          </div>

          <div class="flex items-center gap-3">
            <span
              data-testid="user-display-name"
              class="hidden text-sm font-medium text-slate-700 sm:inline"
            >
              {{ authStore.user?.display_name }}
            </span>
            <span
              data-testid="user-role-badge"
              class="rounded-full bg-[var(--brand-primary)]/10 px-2.5 py-1 text-xs font-semibold text-[var(--brand-primary)]"
            >
              {{ roleBadgeLabel }}
            </span>
            <button
              type="button"
              class="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 sm:text-sm"
              @click="handleLogout"
            >
              Logout
            </button>
          </div>
        </div>
      </header>

      <main class="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">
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
  </div>
</template>
