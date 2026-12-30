import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ACCESS_TOKEN_STORAGE_KEY, useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';
import AuditLogView from '../views/AuditLogView.vue';
import BrandingSettingsView from '../views/BrandingSettingsView.vue';
import SystemStatusView from '../views/SystemStatusView.vue';

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response;
}

function textResponse(
  body: string,
  contentType: string,
  contentDisposition: string,
  status = 200,
): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({
      'content-type': contentType,
      'content-disposition': contentDisposition,
    }),
    text: async () => body,
    json: async () => JSON.parse(body),
  } as Response;
}

describe('Admin-UI AuditLog, BrandingSettings & SystemStatus Views', () => {
  let pinia: Pinia;

  beforeEach(() => {
    pinia = createPinia();
    setActivePinia(pinia);
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  function seedSessionToken(token = 'board-session-token'): void {
    window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, token);
    const authStore = useAuthStore();
    authStore.accessToken = token;
  }

  it('AuditLogView renders rows, filters, verifies intact & tampered chains, and exports JSON/CSV with Bearer token', async () => {
    seedSessionToken('audit-jwt-token');

    const initialItems = [
      {
        id: 11,
        timestamp: '2026-12-29T04:30:00Z',
        actor_id: 'admin-1',
        actor_type: 'admin',
        action: 'settings.branding.updated',
        target_resource: 'club_settings:1',
        metadata_diff: { club_name: { before: 'Alt', after: 'TSV Beispiel' } },
        prev_hash: '0000000000000000',
        entry_hash: 'abcdef1234567890abcdef1234567890',
      },
      {
        id: 10,
        timestamp: '2026-12-29T04:00:00Z',
        actor_id: 'system',
        actor_type: 'system',
        action: 'member.created',
        target_resource: 'member:42',
        metadata_diff: { status: { before: null, after: 'ACTIVE' } },
        prev_hash: '0000000000000000',
        entry_hash: '11112222333344445555666677778888',
      },
    ];

    let verifyCall = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);

      if (url.startsWith('/api/v1/audit-logs?')) {
        expect(headers.get('Authorization')).toBe('Bearer audit-jwt-token');
        const query = new URLSearchParams(url.split('?')[1]);
        if (query.get('action') === 'member.created' && query.get('actor_type') === 'system') {
          return jsonResponse({
            items: [initialItems[1]],
            total: 1,
            limit: 50,
            offset: 0,
          });
        }
        return jsonResponse({
          items: initialItems,
          total: 2,
          limit: 50,
          offset: 0,
        });
      }

      if (url === '/api/v1/audit-logs/verify') {
        expect(headers.get('Authorization')).toBe('Bearer audit-jwt-token');
        verifyCall += 1;
        if (verifyCall === 1) {
          return jsonResponse({
            valid: true,
            checked_entries: 2,
            broken_entry_id: null,
            reason: null,
          });
        }
        return jsonResponse({
          valid: false,
          checked_entries: 2,
          broken_entry_id: 11,
          reason: 'entry_hash mismatch',
        });
      }

      if (url.startsWith('/api/v1/audit-logs/export?')) {
        expect(headers.get('Authorization')).toBe('Bearer audit-jwt-token');
        const query = new URLSearchParams(url.split('?')[1]);
        if (query.get('format') === 'csv') {
          return textResponse(
            'id,action\n10,member.created\n',
            'text/csv; charset=utf-8',
            'attachment; filename="audit-logs.csv"',
          );
        }
        return textResponse(
          JSON.stringify([initialItems[1]]),
          'application/json',
          'attachment; filename="audit-logs.json"',
        );
      }

      throw new Error(`Unexpected fetch URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const createObjectUrlSpy = vi
      .spyOn(URL, 'createObjectURL')
      .mockReturnValue('blob:mock-url');
    const revokeObjectUrlSpy = vi
      .spyOn(URL, 'revokeObjectURL')
      .mockImplementation(() => undefined);
    const anchorClickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);

    const wrapper = mount(AuditLogView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Renders initial rows and metadata diff toggle
    const rows = wrapper.findAll('[data-testid="audit-row"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].text()).toContain('settings.branding.updated');
    expect(wrapper.find('[data-testid="audit-total"]').text()).toContain('2');

    await wrapper.find('[data-testid="toggle-diff-11"]').trigger('click');
    expect(wrapper.find('[data-testid="metadata-diff-11"]').text()).toContain('TSV Beispiel');

    // Apply action & actor_type filter
    await wrapper.find('#audit-filter-action').setValue('member.created');
    await wrapper.find('#audit-filter-actor-type').setValue('system');
    await wrapper.find('[data-testid="audit-filter-form"]').trigger('submit.prevent');
    await flushPromises();

    const filteredRows = wrapper.findAll('[data-testid="audit-row"]');
    expect(filteredRows).toHaveLength(1);
    expect(filteredRows[0].text()).toContain('member.created');

    // Verify intact hash-chain
    await wrapper.find('[data-testid="verify-chain-btn"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="verify-success-badge"]').text()).toContain(
      'Hash-Kette intakt (2 Einträge geprüft)',
    );

    // Verify tampered hash-chain
    await wrapper.find('[data-testid="verify-chain-btn"]').trigger('click');
    await flushPromises();
    const tamperAlert = wrapper.find('[data-testid="verify-tamper-alert"]');
    expect(tamperAlert.exists()).toBe(true);
    expect(tamperAlert.text()).toContain('Manipulation erkannt');
    expect(tamperAlert.text()).toContain('#11');
    expect(tamperAlert.text()).toContain('entry_hash mismatch');

    // Export JSON and CSV with Bearer header
    await wrapper.find('[data-testid="export-json-btn"]').trigger('click');
    await flushPromises();
    await wrapper.find('[data-testid="export-csv-btn"]').trigger('click');
    await flushPromises();

    expect(createObjectUrlSpy).toHaveBeenCalledTimes(2);
    expect(anchorClickSpy).toHaveBeenCalledTimes(2);
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(2);

    const exportUrls = fetchMock.mock.calls
      .map((call) => String(call[0]))
      .filter((u) => u.startsWith('/api/v1/audit-logs/export'));
    expect(exportUrls).toHaveLength(2);
    expect(exportUrls[0]).toContain('format=json');
    expect(exportUrls[1]).toContain('format=csv');
  });

  it('BrandingSettingsView loads initial settings, updates live preview, submits PUT, and refreshes branding store', async () => {
    seedSessionToken('branding-jwt-token');

    const initialBranding = {
      club_name: 'SV VereinsDraht',
      logo_url: 'https://verein.de/logo-old.svg',
      primary_color: '#1e40af',
      secondary_color: '#0f172a',
      matrix_homeserver_url: 'https://matrix.verein.de',
      companion_api_url: 'https://api.verein.de',
      imprint_url: 'https://verein.de/impressum',
      privacy_url: 'https://verein.de/datenschutz',
      gdpr_controller_notice: 'Alter DSGVO-Hinweis',
      enabled_modules: ['members', 'trainings'],
    };

    const updatedBranding = {
      ...initialBranding,
      club_name: 'TSV Neue Kraft e.V.',
      primary_color: '#dc2626',
      secondary_color: '#111827',
      gdpr_controller_notice: 'Verantwortlicher: TSV Neue Kraft Vorstand',
      enabled_modules: ['members', 'divisions', 'facilities'],
    };

    let putPayload: unknown = null;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);

      if (url === '/api/v1/settings/branding' && (!init?.method || init.method === 'GET')) {
        expect(headers.get('Authorization')).toBe('Bearer branding-jwt-token');
        return jsonResponse(initialBranding);
      }

      if (url === '/api/v1/settings/branding' && init?.method === 'PUT') {
        expect(headers.get('Authorization')).toBe('Bearer branding-jwt-token');
        putPayload = JSON.parse(String(init.body));
        return jsonResponse(updatedBranding);
      }

      if (url === '/.well-known/vereinsdraht.json') {
        return jsonResponse(updatedBranding);
      }

      throw new Error(`Unexpected fetch URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(BrandingSettingsView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    expect((wrapper.find('#branding-club-name').element as HTMLInputElement).value).toBe(
      'SV VereinsDraht',
    );
    expect(wrapper.find('[data-testid="branding-preview-name"]').text()).toBe('SV VereinsDraht');

    // Edit form fields and verify live preview updates immediately
    await wrapper.find('#branding-club-name').setValue('TSV Neue Kraft e.V.');
    await wrapper.find('#branding-primary-color').setValue('#dc2626');
    await wrapper.find('#branding-secondary-color').setValue('#111827');
    await wrapper
      .find('#branding-gdpr-notice')
      .setValue('Verantwortlicher: TSV Neue Kraft Vorstand');
    await wrapper
      .find('#branding-enabled-modules')
      .setValue('members, divisions, facilities');

    expect(wrapper.find('[data-testid="branding-preview-name"]').text()).toBe(
      'TSV Neue Kraft e.V.',
    );
    expect(wrapper.find('[data-testid="branding-preview-gdpr"]').text()).toBe(
      'Verantwortlicher: TSV Neue Kraft Vorstand',
    );
    const headerStyle =
      wrapper.find('[data-testid="branding-preview-header"]').attributes('style') ?? '';
    expect(headerStyle.includes('#dc2626') || headerStyle.includes('rgb(220, 38, 38)')).toBe(
      true,
    );
    const headingStyle =
      wrapper.find('[data-testid="branding-preview-heading"]').attributes('style') ?? '';
    expect(headingStyle.includes('#111827') || headingStyle.includes('rgb(17, 24, 39)')).toBe(
      true,
    );

    // Submit PUT and check branding store refresh
    await wrapper.find('[data-testid="branding-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(putPayload).toEqual({
      club_name: 'TSV Neue Kraft e.V.',
      logo_url: 'https://verein.de/logo-old.svg',
      primary_color: '#dc2626',
      secondary_color: '#111827',
      matrix_homeserver_url: 'https://matrix.verein.de',
      companion_api_url: 'https://api.verein.de',
      imprint_url: 'https://verein.de/impressum',
      privacy_url: 'https://verein.de/datenschutz',
      gdpr_controller_notice: 'Verantwortlicher: TSV Neue Kraft Vorstand',
      enabled_modules: ['members', 'divisions', 'facilities'],
    });
    expect(wrapper.find('[data-testid="branding-save-success"]').exists()).toBe(true);

    const brandingStore = useBrandingStore();
    expect(brandingStore.branding.club_name).toBe('TSV Neue Kraft e.V.');
    expect(brandingStore.branding.primary_color).toBe('#dc2626');
  });

  it('SystemStatusView renders healthy 200 status and degraded 503 status cleanly', async () => {
    let callCount = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      expect(String(input)).toBe('/healthz');
      callCount += 1;
      if (callCount === 1) {
        return jsonResponse(
          {
            status: 'ok',
            version: '0.1.0',
            database: 'ok',
          },
          200,
        );
      }
      return jsonResponse(
        {
          status: 'degraded',
          version: '0.1.0',
          database: 'error',
        },
        503,
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(SystemStatusView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    expect(wrapper.find('[data-testid="system-version"]').text()).toBe('0.1.0');
    expect(wrapper.find('[data-testid="system-overall-badge"]').text()).toBe('Betriebsbereit');
    expect(wrapper.find('[data-testid="system-db-badge"]').text()).toBe('Verbunden');
    expect(wrapper.find('[data-testid="system-update-card"]').text()).toContain(
      './scripts/update.sh --dry-run',
    );
    expect(wrapper.find('[data-testid="system-update-card"]').text()).toContain(
      './scripts/update.sh --rollback <backup.sql>',
    );

    // Refresh -> degraded 503 payload still renders version & error badges without throwing
    await wrapper.find('[data-testid="system-refresh-btn"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-testid="system-health-error"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="system-version"]').text()).toBe('0.1.0');
    expect(wrapper.find('[data-testid="system-overall-badge"]').text()).toBe('Eingeschränkt');
    expect(wrapper.find('[data-testid="system-db-badge"]').text()).toBe('Fehler');
  });
});
