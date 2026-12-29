import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_BRANDING, useBrandingStore } from '../stores/branding';
import AboutView from '../views/AboutView.vue';

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response;
}

describe('AboutView', () => {
  let pinia: Pinia;

  beforeEach(() => {
    pinia = createPinia();
    setActivePinia(pinia);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders purpose, explicit boundaries, active branding, live /healthz version, and GPLv3 license', async () => {
    const brandingStore = useBrandingStore();
    brandingStore.branding = {
      ...DEFAULT_BRANDING,
      club_name: 'TSV Musterstadt 1920 e.V.',
      imprint_url: 'https://tsv-musterstadt.de/impressum',
      privacy_url: 'https://tsv-musterstadt.de/datenschutz',
      gdpr_controller_notice: 'Verantwortlicher: TSV Musterstadt 1920 e.V., Sportplatzweg 1',
      enabled_modules: ['members', 'trainings', 'audit'],
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      expect(String(input)).toBe('/healthz');
      return jsonResponse({
        status: 'ok',
        version: '0.4.2',
        database: 'ok',
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(AboutView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Header & club name
    const headerText = wrapper.find('[data-testid="about-header"]').text();
    expect(headerText).toContain('Über VereinsDraht');
    expect(headerText).toContain('TSV Musterstadt 1920 e.V.');
    expect(wrapper.find('[data-testid="about-club-name"]').text()).toBe(
      'TSV Musterstadt 1920 e.V.',
    );

    // Card 1: Purpose / Phase 1 scope
    const scopeText = wrapper.find('[data-testid="about-scope-card"]').text();
    expect(scopeText).toContain('Wofür diese Software gedacht ist');
    expect(scopeText).toContain('Mitglieder- & Abteilungsverwaltung');
    expect(scopeText).toContain('Passwortloses Onboarding');
    expect(scopeText).toContain('Sportstätten-Stammdaten');
    expect(scopeText).toContain('Matrix (Continuwuity)');
    expect(scopeText).toContain('SHA-256-Audit-Log');

    // Card 2: Explicit "Was VereinsDraht bewusst NICHT ist" boundaries
    const boundariesText = wrapper.find('[data-testid="about-boundaries-card"]').text();
    expect(boundariesText).toContain('Was VereinsDraht bewusst NICHT ist');
    expect(boundariesText).toContain('Keine Buchhaltungs-, Kassen- oder Beitragsabrechnungssoftware');
    expect(boundariesText).toContain('Kein öffentliches soziales Netzwerk');
    expect(boundariesText).toContain('Keine zentrale Überwachung privater Team-Chats');
    expect(boundariesText).toContain('Kein Ersatz für Notruf- oder Sicherheitsmeldeketten');

    // Card 3: Instance & club details
    const moduleBadges = wrapper
      .findAll('[data-testid="about-module-badge"]')
      .map((node) => node.text());
    expect(moduleBadges).toEqual(['members', 'trainings', 'audit']);

    expect(wrapper.find('[data-testid="about-version"]').text()).toBe('0.4.2');
    expect(wrapper.find('[data-testid="about-version-fallback-note"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="about-gdpr-notice"]').text()).toBe(
      'Verantwortlicher: TSV Musterstadt 1920 e.V., Sportplatzweg 1',
    );

    const imprintLink = wrapper.find('[data-testid="about-imprint-link"]');
    expect(imprintLink.exists()).toBe(true);
    expect(imprintLink.attributes('href')).toBe('https://tsv-musterstadt.de/impressum');
    expect(imprintLink.attributes('rel')).toBe('noopener noreferrer');

    const privacyLink = wrapper.find('[data-testid="about-privacy-link"]');
    expect(privacyLink.exists()).toBe(true);
    expect(privacyLink.attributes('href')).toBe('https://tsv-musterstadt.de/datenschutz');
    expect(privacyLink.attributes('rel')).toBe('noopener noreferrer');

    // Card 4: GPLv3 license & repository link
    const licenseText = wrapper.find('[data-testid="about-license-card"]').text();
    expect(licenseText).toContain('GNU General Public License v3.0 (GPLv3)');
    const repoLink = wrapper.find('[data-testid="about-repo-link"]');
    expect(repoLink.exists()).toBe(true);
    expect(repoLink.attributes('href')).toBe('https://github.com/liberavia/VereinsDraht');
    expect(repoLink.attributes('rel')).toBe('noopener noreferrer');
  });

  it('rejects unsafe javascript: URLs and falls back cleanly when /healthz fails', async () => {
    const brandingStore = useBrandingStore();
    brandingStore.branding = {
      ...DEFAULT_BRANDING,
      club_name: 'SV Testverein',
      imprint_url: 'javascript:alert(1)',
      privacy_url: 'data:text/html,<script>alert(1)</script>',
      gdpr_controller_notice: null,
      enabled_modules: [],
    };

    const fetchMock = vi.fn().mockRejectedValue(new Error('Connection refused'));
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(AboutView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Unsafe URLs must not be rendered as links
    expect(wrapper.find('[data-testid="about-imprint-link"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="about-privacy-link"]').exists()).toBe(false);
    expect(wrapper.html()).not.toContain('javascript:');

    // Empty enabled_modules falls back to Standardumfang; null GDPR notice shows clean fallback
    expect(wrapper.find('[data-testid="about-modules"]').text()).toContain('Standardumfang');
    expect(wrapper.find('[data-testid="about-gdpr-notice"]').text()).toContain(
      'Keine Angabe hinterlegt',
    );

    // /healthz failure falls back gracefully to 0.1.0
    expect(wrapper.find('[data-testid="about-version"]').text()).toBe('0.1.0');
    expect(wrapper.find('[data-testid="about-version-fallback-note"]').exists()).toBe(true);
  });

  it('falls back to 0.1.0 when /healthz returns non-JSON HTTP 500 error', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ detail: 'Internal error' }, 500));
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(AboutView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    expect(wrapper.find('[data-testid="about-version"]').text()).toBe('0.1.0');
    expect(wrapper.find('[data-testid="about-version-fallback-note"]').exists()).toBe(true);
  });
});
