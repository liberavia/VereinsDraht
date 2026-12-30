import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import {
  fetchAuthMe,
  logoutSession,
  verifyMagicLink,
  type AuthMeResponse,
} from '../api/auth';

export const ACCESS_TOKEN_STORAGE_KEY = 'vereinsdraht_access_token';

export type AdminMinRole = 'coach' | 'division_head' | 'board' | 'admin';
export type HighestRole = 'admin' | 'board' | 'division_head' | 'coach' | 'member';

export const ROLE_LABELS: Record<HighestRole, string> = {
  admin: 'System-Admin',
  board: 'Vorstand',
  division_head: 'Abteilungsleiter',
  coach: 'Trainer',
  member: 'Mitglied',
};

export interface AdminNavItem {
  to: string;
  label: string;
  minRole: AdminMinRole;
  description: string;
}

export const ADMIN_NAV_ITEMS: readonly AdminNavItem[] = [
  {
    to: '/',
    label: 'Dashboard',
    minRole: 'coach',
    description: 'Übersicht über aktive Bereiche, Rollen und nächste Schritte.',
  },
  {
    to: '/members',
    label: 'Mitglieder & Onboarding',
    minRole: 'coach',
    description: 'Mitgliederprofile, Aufnahmen und Abteilungszuordnungen verwalten.',
  },
  {
    to: '/divisions',
    label: 'Abteilungen',
    minRole: 'board',
    description: 'Abteilungen, Leitungsrollen und Matrix-Räume konfigurieren.',
  },
  {
    to: '/facilities',
    label: 'Sportstätten',
    minRole: 'coach',
    description: 'Sportstätten, Trainingsorte und Auslastung im Blick behalten.',
  },
  {
    to: '/facility-issues',
    label: 'Mängelmelder',
    minRole: 'coach',
    description: 'Schäden und Mängel an Sportstätten erfassen und ans Sportamt melden.',
  },
  {
    to: '/trainings',
    label: 'Trainings & Zu-/Absagen',
    minRole: 'coach',
    description: 'Trainingszeiten planen und Zu-/Absagen der Teilnehmenden überblicken.',
  },
  {
    to: '/audit-logs',
    label: 'Audit-Log',
    minRole: 'board',
    description: 'Nachvollziehbare Protokollierung sicherheits- und datenrelevanter Aktionen.',
  },
  {
    to: '/branding',
    label: 'Branding & Rechtstexte',
    minRole: 'board',
    description: 'Vereinsname, Farben, Logo sowie Impressum- und Datenschutz-Links pflegen.',
  },
  {
    to: '/member-card-template',
    label: 'Vereinsausweis',
    minRole: 'board',
    description: 'Layout und Felder des digitalen SD-JWT-Vereinsausweises konfigurieren.',
  },
  {
    to: '/system',
    label: 'System-Status',
    minRole: 'admin',
    description: 'Systemdiagnose, Schnittstellenstatus und administrative Konfiguration.',
  },
  {
    to: '/about',
    label: 'Über VereinsDraht',
    minRole: 'coach',
    description: 'Einsatzzweck, Funktionsumfang, Abgrenzung, Lizenz und Vereinsinfos.',
  },
];

function readStoredToken(): string | null {
  if (typeof window === 'undefined') {
    return null;
  }
  try {
    return window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredToken(token: string | null): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    if (token) {
      window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(ACCESS_TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage unavailability in restricted environments
  }
}

export const useAuthStore = defineStore('auth', () => {
  const accessToken = ref<string | null>(readStoredToken());
  const user = ref<AuthMeResponse | null>(null);
  const hydrated = ref(false);
  const loading = ref(false);
  const error = ref<string | null>(null);

  const isAuthenticated = computed(() => Boolean(accessToken.value && user.value));
  const isSystemAdmin = computed(() => Boolean(user.value?.is_system_admin));
  const isBoard = computed(
    () =>
      isSystemAdmin.value ||
      Boolean(user.value?.divisions.some((division) => division.role === 'board')),
  );
  const isDivisionHead = computed(
    () =>
      isBoard.value ||
      Boolean(user.value?.divisions.some((division) => division.role === 'division_head')),
  );
  const isCoach = computed(
    () =>
      isDivisionHead.value ||
      Boolean(user.value?.divisions.some((division) => division.role === 'coach')),
  );

  const highestRole = computed<HighestRole | null>(() => {
    if (!user.value) {
      return null;
    }
    if (isSystemAdmin.value) {
      return 'admin';
    }
    if (isBoard.value) {
      return 'board';
    }
    if (isDivisionHead.value) {
      return 'division_head';
    }
    if (isCoach.value) {
      return 'coach';
    }
    return 'member';
  });

  function hasMinRole(minRole: AdminMinRole): boolean {
    switch (minRole) {
      case 'admin':
        return isSystemAdmin.value;
      case 'board':
        return isBoard.value;
      case 'division_head':
        return isDivisionHead.value;
      case 'coach':
        return isCoach.value;
    }
  }

  function clearSessionState(markHydrated = true): void {
    accessToken.value = null;
    user.value = null;
    hydrated.value = markHydrated;
    writeStoredToken(null);
  }

  async function hydrateSession(): Promise<boolean> {
    if (!accessToken.value) {
      user.value = null;
      hydrated.value = true;
      return false;
    }

    loading.value = true;
    error.value = null;

    try {
      const me = await fetchAuthMe(accessToken.value);
      user.value = me;
      hydrated.value = true;
      return true;
    } catch (err) {
      clearSessionState(true);
      error.value = err instanceof Error ? err.message : 'Sitzung konnte nicht geladen werden.';
      return false;
    } finally {
      loading.value = false;
    }
  }

  async function setSessionToken(token: string): Promise<boolean> {
    accessToken.value = token;
    hydrated.value = false;
    writeStoredToken(token);
    return hydrateSession();
  }

  async function verifyMagicLinkToken(token: string): Promise<boolean> {
    loading.value = true;
    error.value = null;

    try {
      const tokenResponse = await verifyMagicLink(token);
      return await setSessionToken(tokenResponse.access_token);
    } catch (err) {
      clearSessionState(true);
      error.value =
        err instanceof Error ? err.message : 'Der Magic-Link ist ungültig oder abgelaufen.';
      return false;
    } finally {
      loading.value = false;
    }
  }

  async function logout(): Promise<void> {
    const activeToken = accessToken.value;
    clearSessionState(true);
    error.value = null;

    if (activeToken) {
      try {
        await logoutSession(activeToken);
      } catch {
        // Best-effort revocation; local session is already cleared
      }
    }
  }

  return {
    accessToken,
    user,
    hydrated,
    loading,
    error,
    isAuthenticated,
    isSystemAdmin,
    isBoard,
    isDivisionHead,
    isCoach,
    highestRole,
    hasMinRole,
    setSessionToken,
    hydrateSession,
    verifyMagicLinkToken,
    logout,
  };
});
