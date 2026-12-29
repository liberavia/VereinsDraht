import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createMemoryHistory, createRouter } from 'vue-router';
import type { ClubBranding } from '../api/client';
import App from '../App.vue';
import {
  DEFAULT_BRANDING,
  DEFAULT_FAVICON_URL,
  isSafeFaviconUrl,
  useBrandingStore,
} from '../stores/branding';

describe('useBrandingStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    document.documentElement.style.removeProperty('--brand-primary');
    document.documentElement.style.removeProperty('--brand-secondary');
    document.title = 'Initial Title';
    document.head.querySelectorAll('link[rel="icon"]').forEach((el) => el.remove());
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('loads /.well-known/vereinsdraht.json, applies CSS vars, and updates document.title', async () => {
    const mockBranding: ClubBranding = {
      club_name: 'TSV Musterstadt 1920',
      logo_url: 'https://example.org/logo.svg',
      primary_color: '#0d9488',
      secondary_color: '#134e4a',
      imprint_url: 'https://example.org/impressum',
      privacy_url: 'https://example.org/datenschutz',
      gdpr_controller_notice: 'Verantwortlicher: TSV Musterstadt 1920 e.V.',
      enabled_modules: ['members', 'trainings', 'audit'],
    };

    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockBranding,
    });
    vi.stubGlobal('fetch', fetchMock);

    const store = useBrandingStore();
    await store.loadBranding();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/.well-known/vereinsdraht.json');

    expect(store.branding).toEqual(mockBranding);
    expect(store.loaded).toBe(true);
    expect(store.loading).toBe(false);
    expect(store.error).toBeNull();

    expect(document.documentElement.style.getPropertyValue('--brand-primary')).toBe('#0d9488');
    expect(document.documentElement.style.getPropertyValue('--brand-secondary')).toBe('#134e4a');
    expect(document.title).toBe('TSV Musterstadt 1920 – Admin');

    const iconLink = document.head.querySelector<HTMLLinkElement>('link[rel="icon"]');
    expect(iconLink).not.toBeNull();
    expect(iconLink?.getAttribute('href')).toBe('https://example.org/logo.svg');
    expect(iconLink?.getAttribute('type')).toBe('image/svg+xml');
  });

  it('sets <link rel="icon"> to a .png logo_url and strips image/svg+xml type', async () => {
    const existingIcon = document.createElement('link');
    existingIcon.rel = 'icon';
    existingIcon.type = 'image/svg+xml';
    existingIcon.href = DEFAULT_FAVICON_URL;
    document.head.appendChild(existingIcon);

    const mockBranding: ClubBranding = {
      ...DEFAULT_BRANDING,
      logo_url: 'https://example.org/club-logo.png?v=2',
    };

    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockBranding,
    });
    vi.stubGlobal('fetch', fetchMock);

    const store = useBrandingStore();
    await store.loadBranding();

    const iconLinks = document.head.querySelectorAll<HTMLLinkElement>('link[rel="icon"]');
    expect(iconLinks).toHaveLength(1);
    expect(iconLinks[0]?.getAttribute('href')).toBe('https://example.org/club-logo.png?v=2');
    expect(iconLinks[0]?.hasAttribute('type')).toBe(false);
  });

  it('falls back to default favicon.svg when logo_url is null or unsafe', async () => {
    const cases: Array<string | null> = [
      null,
      'javascript:alert(1)',
      'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"></svg>',
      '//evil.example.org/favicon.ico',
    ];

    for (const unsafeOrNullUrl of cases) {
      const fetchMock = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          ...DEFAULT_BRANDING,
          logo_url: unsafeOrNullUrl,
        }),
      });
      vi.stubGlobal('fetch', fetchMock);

      const store = useBrandingStore();
      await store.loadBranding();

      const iconLink = document.head.querySelector<HTMLLinkElement>('link[rel="icon"]');
      expect(iconLink?.getAttribute('href')).toBe(DEFAULT_FAVICON_URL);
      expect(iconLink?.getAttribute('type')).toBe('image/svg+xml');
    }
  });

  it('validates favicon URLs safely with isSafeFaviconUrl', () => {
    expect(isSafeFaviconUrl('https://verein.de/logo.png')).toBe(true);
    expect(isSafeFaviconUrl('http://localhost:8000/logo.svg')).toBe(true);
    expect(isSafeFaviconUrl('/admin/custom-logo.png')).toBe(true);

    expect(isSafeFaviconUrl(null)).toBe(false);
    expect(isSafeFaviconUrl('')).toBe(false);
    expect(isSafeFaviconUrl('   ')).toBe(false);
    expect(isSafeFaviconUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeFaviconUrl('data:text/html,<script>alert(1)</script>')).toBe(false);
    expect(isSafeFaviconUrl('//evil.example/logo.svg')).toBe(false);
    expect(isSafeFaviconUrl('/\\evil.example/logo.svg')).toBe(false);
  });

  it('falls back gracefully to defaults when fetch rejects', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('Network offline'));
    vi.stubGlobal('fetch', fetchMock);

    const store = useBrandingStore();
    await store.loadBranding();

    expect(store.branding).toEqual(DEFAULT_BRANDING);
    expect(store.loaded).toBe(true);
    expect(store.loading).toBe(false);
    expect(store.error).toBe('Network offline');

    expect(document.documentElement.style.getPropertyValue('--brand-primary')).toBe(
      DEFAULT_BRANDING.primary_color,
    );
    expect(document.documentElement.style.getPropertyValue('--brand-secondary')).toBe(
      DEFAULT_BRANDING.secondary_color,
    );
    expect(document.title).toBe('VereinsDraht – Admin');
  });

  it('falls back gracefully to defaults on non-OK HTTP status', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 503,
    });
    vi.stubGlobal('fetch', fetchMock);

    const store = useBrandingStore();
    await store.loadBranding();

    expect(store.branding).toEqual(DEFAULT_BRANDING);
    expect(store.loaded).toBe(true);
    expect(store.loading).toBe(false);
    expect(store.error).toContain('503');
    expect(document.title).toBe('VereinsDraht – Admin');
  });

  it('loads branding when App mounts and renders club name', async () => {
    const mockBranding: ClubBranding = {
      ...DEFAULT_BRANDING,
      club_name: 'SV Beispiel',
      primary_color: '#b91c1c',
      secondary_color: '#450a0a',
    };

    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockBranding,
    });
    vi.stubGlobal('fetch', fetchMock);

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          path: '/',
          component: { template: '<div data-testid="home-slot">Home</div>' },
        },
      ],
    });
    await router.push('/');
    await router.isReady();

    const wrapper = mount(App, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('SV Beispiel');
    });
    expect(wrapper.find('[data-testid="home-slot"]').exists()).toBe(true);
    expect(document.documentElement.style.getPropertyValue('--brand-primary')).toBe('#b91c1c');
  });
});
