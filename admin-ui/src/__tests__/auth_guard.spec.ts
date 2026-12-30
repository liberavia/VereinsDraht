import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createMemoryHistory, type Router } from 'vue-router';
import type { AuthMeResponse } from '../api/auth';
import App from '../App.vue';
import { createAdminRouter } from '../router';
import { ACCESS_TOKEN_STORAGE_KEY, ADMIN_NAV_ITEMS, useAuthStore } from '../stores/auth';
import { DEFAULT_BRANDING } from '../stores/branding';

function makeUser(overrides: Partial<AuthMeResponse> = {}): AuthMeResponse {
  return {
    id: '00000000-0000-0000-0000-000000000001',
    display_name: 'Erika Muster',
    email: 'erika@verein.de',
    matrix_user_id: '@erika:verein.de',
    is_system_admin: false,
    status: 'ACTIVE',
    divisions: [],
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

describe('Admin-UI Auth & RBAC Navigation', () => {
  let pinia: Pinia;

  beforeEach(() => {
    pinia = createPinia();
    setActivePinia(pinia);
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  async function setupAuthenticatedRouter(
    user: AuthMeResponse,
    initialPath = '/',
  ): Promise<{ router: Router; fetchMock: ReturnType<typeof vi.fn> }> {
    window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, 'valid-session-token');

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/.well-known/vereinsdraht.json') {
        return jsonResponse(DEFAULT_BRANDING);
      }
      if (url === '/api/v1/auth/me') {
        return jsonResponse(user);
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const router = createAdminRouter(createMemoryHistory());
    await router.push(initialPath);
    await router.isReady();
    return { router, fetchMock };
  }

  it('redirects unauthenticated visit to /members to /login?redirect=%2Fmembers', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/.well-known/vereinsdraht.json') {
        return jsonResponse(DEFAULT_BRANDING);
      }
      throw new Error(`Unexpected fetch URL: ${String(input)}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const router = createAdminRouter(createMemoryHistory());
    await router.push('/members');
    await router.isReady();

    expect(router.currentRoute.value.name).toBe('login');
    expect(router.currentRoute.value.path).toBe('/login');
    expect(router.currentRoute.value.query.redirect).toBe('/members');
  });

  it('enforces coach role route permissions and renders only coach-allowed sidebar items', async () => {
    const coachUser = makeUser({
      display_name: 'Trainer Tom',
      divisions: [
        {
          division_id: 'div-1',
          slug: 'fussball',
          name: 'Fußball',
          role: 'coach',
        },
      ],
    });

    const { router } = await setupAuthenticatedRouter(coachUser, '/');
    const wrapper = mount(App, {
      global: {
        plugins: [pinia, router],
      },
    });
    await flushPromises();

    // Allowed routes
    for (const path of ['/', '/members', '/facilities', '/facility-issues', '/trainings']) {
      await router.push(path);
      expect(router.currentRoute.value.path).toBe(path);
    }

    // Blocked routes for coach
    for (const blockedPath of ['/divisions', '/audit-logs', '/branding', '/system']) {
      await router.push(blockedPath);
      expect(router.currentRoute.value.path).toBe('/');
      expect(router.currentRoute.value.query.denied).toBe('1');
    }

    // Sidebar renders only coach-allowed items (6 items incl. Mängelmelder & About)
    const navLinks = wrapper.findAll('[data-testid="admin-nav-link"]');
    expect(navLinks.map((node) => node.text())).toEqual([
      'Dashboard',
      'Mitglieder & Onboarding',
      'Sportstätten',
      'Mängelmelder',
      'Trainings & Zu-/Absagen',
      'Über VereinsDraht',
    ]);
    expect(wrapper.find('[data-testid="user-role-badge"]').text()).toBe('Trainer');
  });

  it('enforces division_head role route permissions and displays Abteilungsleiter badge', async () => {
    const headUser = makeUser({
      display_name: 'Karin Abteilungsleitung',
      divisions: [
        {
          division_id: 'div-1',
          slug: 'basketball',
          name: 'Basketball',
          role: 'division_head',
        },
      ],
    });

    const { router } = await setupAuthenticatedRouter(headUser, '/');
    const wrapper = mount(App, {
      global: {
        plugins: [pinia, router],
      },
    });
    await flushPromises();

    // Allowed division-scoped routes
    for (const path of ['/', '/members', '/facilities', '/facility-issues', '/trainings', '/about']) {
      await router.push(path);
      expect(router.currentRoute.value.path).toBe(path);
    }

    // Blocked club-wide board/admin routes
    for (const blockedPath of ['/divisions', '/audit-logs', '/branding', '/system']) {
      await router.push(blockedPath);
      expect(router.currentRoute.value.path).toBe('/');
      expect(router.currentRoute.value.query.denied).toBe('1');
    }

    const authStore = useAuthStore();
    expect(authStore.highestRole).toBe('division_head');
    expect(authStore.isDivisionHead).toBe(true);
    expect(authStore.isCoach).toBe(true);
    expect(authStore.isBoard).toBe(false);
    expect(wrapper.find('[data-testid="user-role-badge"]').text()).toBe('Abteilungsleiter');
  });

  it('enforces board role route permissions and blocks /system', async () => {
    const boardUser = makeUser({
      display_name: 'Vorstand Vera',
      divisions: [
        {
          division_id: 'div-2',
          slug: 'turnen',
          name: 'Turnen',
          role: 'board',
        },
      ],
    });

    const { router } = await setupAuthenticatedRouter(boardUser, '/');

    for (const allowedPath of ['/', '/members', '/divisions', '/facilities', '/facility-issues', '/trainings', '/audit-logs', '/branding', '/member-card-template', '/about']) {
      await router.push(allowedPath);
      expect(router.currentRoute.value.path).toBe(allowedPath);
    }

    await router.push('/system');
    expect(router.currentRoute.value.path).toBe('/');
    expect(router.currentRoute.value.query.denied).toBe('1');
  });

  it('grants system admin access to /system and all routes and renders all nav items', async () => {
    const adminUser = makeUser({
      display_name: 'Admin Alex',
      is_system_admin: true,
    });

    const { router } = await setupAuthenticatedRouter(adminUser, '/system');
    const wrapper = mount(App, {
      global: {
        plugins: [pinia, router],
      },
    });
    await flushPromises();

    expect(router.currentRoute.value.path).toBe('/system');

    const navLinks = wrapper.findAll('[data-testid="admin-nav-link"]');
    expect(navLinks).toHaveLength(ADMIN_NAV_ITEMS.length);
    expect(navLinks.map((node) => node.text())).toEqual(
      ADMIN_NAV_ITEMS.map((item) => item.label),
    );
    expect(wrapper.find('[data-testid="user-role-badge"]').text()).toBe('System-Admin');
  });

  it('verifies magic-link token in AuthCallbackView, hydrates /auth/me, and navigates to /', async () => {
    const coachUser = makeUser({
      display_name: 'Callback Chris',
      divisions: [
        {
          division_id: 'div-1',
          slug: 'handball',
          name: 'Handball',
          role: 'coach',
        },
      ],
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === '/.well-known/vereinsdraht.json') {
        return jsonResponse(DEFAULT_BRANDING);
      }
      if (url === '/api/v1/auth/magic-link/verify') {
        expect(init?.method).toBe('POST');
        expect(init?.body).toBe(JSON.stringify({ token: 'magic-token-1234567890' }));
        return jsonResponse({
          access_token: 'session-jwt-abc',
          token_type: 'bearer',
          expires_in: 86400,
        });
      }
      if (url === '/api/v1/auth/me') {
        const headers = new Headers(init?.headers);
        expect(headers.get('Authorization')).toBe('Bearer session-jwt-abc');
        return jsonResponse(coachUser);
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const router = createAdminRouter(createMemoryHistory());
    await router.push('/auth/callback?token=magic-token-1234567890');
    await router.isReady();

    mount(App, {
      global: {
        plugins: [pinia, router],
      },
    });
    await flushPromises();

    const authStore = useAuthStore();
    expect(authStore.isAuthenticated).toBe(true);
    expect(authStore.accessToken).toBe('session-jwt-abc');
    expect(window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY)).toBe('session-jwt-abc');
    expect(router.currentRoute.value.path).toBe('/');

    const aliasResolved = router.resolve('/auth/magic-link?token=legacy-alias-token');
    expect(aliasResolved.name).toBe('auth-callback');
    expect(aliasResolved.query.token).toBe('legacy-alias-token');
  });

  it('supports LoginView Magic-Link submission and QR-Login start + polling approval', async () => {
    vi.useFakeTimers();

    const boardUser = makeUser({
      display_name: 'QR Paula',
      divisions: [
        {
          division_id: 'div-3',
          slug: 'tennis',
          name: 'Tennis',
          role: 'board',
        },
      ],
    });

    let qrPollCount = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === '/.well-known/vereinsdraht.json') {
        return jsonResponse(DEFAULT_BRANDING);
      }
      if (url === '/api/v1/auth/magic-link') {
        expect(init?.method).toBe('POST');
        expect(init?.body).toBe(JSON.stringify({ email: 'paula@verein.de' }));
        return jsonResponse(
          {
            detail:
              'If an active account exists for this email address, a magic login link has been sent.',
          },
          202,
        );
      }
      if (url === '/api/v1/auth/qr/start') {
        expect(init?.method).toBe('POST');
        return jsonResponse(
          {
            challenge_id: 'chal-001',
            qr_token: 'qr-tok-secret-1234',
            qr_payload: 'vereinsdraht://qr-login?token=qr-tok-secret-1234',
            expires_at: '2026-12-29T10:00:00Z',
          },
          201,
        );
      }
      if (url === '/api/v1/auth/qr/status/qr-tok-secret-1234') {
        qrPollCount += 1;
        if (qrPollCount === 1) {
          return jsonResponse({
            status: 'pending',
            access_token: null,
            token_type: null,
            expires_at: null,
          });
        }
        return jsonResponse({
          status: 'approved',
          access_token: 'qr-session-token-xyz',
          token_type: 'bearer',
          expires_at: '2026-12-30T10:00:00Z',
        });
      }
      if (url === '/api/v1/auth/me') {
        const headers = new Headers(init?.headers);
        expect(headers.get('Authorization')).toBe('Bearer qr-session-token-xyz');
        return jsonResponse(boardUser);
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const router = createAdminRouter(createMemoryHistory());
    await router.push('/login');
    await router.isReady();

    const wrapper = mount(App, {
      global: {
        plugins: [pinia, router],
      },
    });
    await flushPromises();

    // 1. Magic-Link form submit
    await wrapper.find('#login-email').setValue('paula@verein.de');
    await wrapper.find('[data-testid="magic-link-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.find('[data-testid="magic-link-success"]').exists()).toBe(true);

    // 2. Switch to QR-Login tab -> starts QR challenge
    await wrapper.find('[data-testid="tab-qr-login"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-testid="qr-payload-box"]').text()).toContain(
      'vereinsdraht://qr-login?token=qr-tok-secret-1234',
    );

    // First poll at 2s -> pending
    await vi.advanceTimersByTimeAsync(2000);
    await flushPromises();
    expect(qrPollCount).toBe(1);
    expect(router.currentRoute.value.path).toBe('/login');

    // Second poll at 4s -> approved -> sets token, hydrates /auth/me, navigates to /
    await vi.advanceTimersByTimeAsync(2000);
    await flushPromises();
    expect(qrPollCount).toBe(2);

    const authStore = useAuthStore();
    expect(authStore.isAuthenticated).toBe(true);
    expect(authStore.accessToken).toBe('qr-session-token-xyz');
    expect(router.currentRoute.value.path).toBe('/');
  });
});
