import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
  type Router,
  type RouterHistory,
} from 'vue-router';
import AdminLayout from '../layouts/AdminLayout.vue';
import { useAuthStore, type AdminMinRole } from '../stores/auth';
import AboutView from '../views/AboutView.vue';
import AuditLogView from '../views/AuditLogView.vue';
import AuthCallbackView from '../views/AuthCallbackView.vue';
import BrandingSettingsView from '../views/BrandingSettingsView.vue';
import DashboardView from '../views/DashboardView.vue';
import DivisionsView from '../views/DivisionsView.vue';
import FacilitiesView from '../views/FacilitiesView.vue';
import FacilityIssuesView from '../views/FacilityIssuesView.vue';
import LoginView from '../views/LoginView.vue';
import MemberCardTemplateView from '../views/MemberCardTemplateView.vue';
import MembersView from '../views/MembersView.vue';
import SystemStatusView from '../views/SystemStatusView.vue';
import TrainingsView from '../views/TrainingsView.vue';

declare module 'vue-router' {
  interface RouteMeta {
    public?: boolean;
    requiresAuth?: boolean;
    minRole?: AdminMinRole;
    adminShell?: boolean;
    standalone?: boolean;
    title?: string;
    description?: string;
  }
}

export const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: LoginView,
    meta: {
      public: true,
      standalone: true,
      title: 'Anmeldung',
    },
  },
  {
    path: '/auth/callback',
    alias: '/auth/magic-link',
    name: 'auth-callback',
    component: AuthCallbackView,
    meta: {
      public: true,
      standalone: true,
      title: 'Anmeldung wird bestätigt',
    },
  },
  {
    path: '/',
    component: AdminLayout,
    meta: {
      requiresAuth: true,
      adminShell: true,
    },
    children: [
      {
        path: '',
        name: 'dashboard',
        component: DashboardView,
        meta: {
          requiresAuth: true,
          minRole: 'coach',
          title: 'Dashboard',
          description: 'Übersicht über aktive Bereiche, Rollen und nächste Schritte.',
        },
      },
      {
        path: 'members',
        name: 'members',
        component: MembersView,
        meta: {
          requiresAuth: true,
          minRole: 'coach',
          title: 'Mitglieder & Onboarding',
          description: 'Mitgliederprofile, Aufnahmen und Abteilungszuordnungen verwalten.',
        },
      },
      {
        path: 'divisions',
        name: 'divisions',
        component: DivisionsView,
        meta: {
          requiresAuth: true,
          minRole: 'board',
          title: 'Abteilungen',
          description: 'Abteilungen, Leitungsrollen und Matrix-Räume konfigurieren.',
        },
      },
      {
        path: 'facilities',
        name: 'facilities',
        component: FacilitiesView,
        meta: {
          requiresAuth: true,
          minRole: 'coach',
          title: 'Sportstätten',
          description: 'Sportstätten, Trainingsorte und Auslastung im Blick behalten.',
        },
      },
      {
        path: 'facility-issues',
        name: 'facility-issues',
        component: FacilityIssuesView,
        meta: {
          requiresAuth: true,
          minRole: 'coach',
          title: 'Mängelmelder',
          description: 'Schäden und Mängel an Sportstätten erfassen und ans Sportamt melden.',
        },
      },
      {
        path: 'trainings',
        name: 'trainings',
        component: TrainingsView,
        meta: {
          requiresAuth: true,
          minRole: 'coach',
          title: 'Trainings & Zu-/Absagen',
          description: 'Trainingszeiten planen und Zu-/Absagen der Teilnehmenden überblicken.',
        },
      },
      {
        path: 'audit-logs',
        name: 'audit-logs',
        component: AuditLogView,
        meta: {
          requiresAuth: true,
          minRole: 'board',
          title: 'Audit-Log',
          description:
            'Nachvollziehbare Protokollierung sicherheits- und datenrelevanter Aktionen.',
        },
      },
      {
        path: 'branding',
        name: 'branding',
        component: BrandingSettingsView,
        meta: {
          requiresAuth: true,
          minRole: 'board',
          title: 'Branding & Rechtstexte',
          description:
            'Vereinsname, Farben, Logo sowie Impressum- und Datenschutz-Links pflegen.',
        },
      },
      {
        path: 'member-card-template',
        name: 'member-card-template',
        component: MemberCardTemplateView,
        meta: {
          requiresAuth: true,
          minRole: 'board',
          title: 'Vereinsausweis',
          description: 'Layout und Felder des digitalen SD-JWT-Vereinsausweises konfigurieren.',
        },
      },
      {
        path: 'system',
        name: 'system',
        component: SystemStatusView,
        meta: {
          requiresAuth: true,
          minRole: 'admin',
          title: 'System-Status',
          description: 'Systemdiagnose, Schnittstellenstatus und administrative Konfiguration.',
        },
      },
      {
        path: 'about',
        name: 'about',
        component: AboutView,
        meta: {
          requiresAuth: true,
          minRole: 'coach',
          title: 'Über VereinsDraht',
          description: 'Einsatzzweck, Funktionsumfang, Abgrenzung, Lizenz und Vereinsinfos.',
        },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: { name: 'dashboard' },
  },
];

/**
 * Create the Admin-UI router with RBAC navigation guards.
 */
export function createAdminRouter(history: RouterHistory = createWebHistory('/admin/')): Router {
  const router = createRouter({
    history,
    routes,
  });

  router.beforeEach(async (to) => {
    const authStore = useAuthStore();

    if (authStore.accessToken && !authStore.hydrated) {
      await authStore.hydrateSession();
    }

    const requiresAuth = to.matched.some((record) => record.meta.requiresAuth);
    if (requiresAuth && !authStore.isAuthenticated) {
      return {
        name: 'login',
        query: { redirect: to.fullPath },
      };
    }

    if (to.name === 'login' && authStore.isAuthenticated) {
      return { name: 'dashboard' };
    }

    const requiredRoles = to.matched
      .map((record) => record.meta.minRole)
      .filter((role): role is AdminMinRole => Boolean(role));

    for (const minRole of requiredRoles) {
      if (!authStore.hasMinRole(minRole)) {
        if (to.name === 'dashboard') {
          return true;
        }
        return {
          name: 'dashboard',
          query: { denied: '1' },
        };
      }
    }

    return true;
  });

  return router;
}

const router = createAdminRouter();

export default router;
