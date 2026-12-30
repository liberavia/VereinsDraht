import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthMeResponse } from '../api/auth';
import type { FacilityIssueItem } from '../api/facilityIssues';
import { ACCESS_TOKEN_STORAGE_KEY, useAuthStore } from '../stores/auth';
import FacilityIssuesView from '../views/FacilityIssuesView.vue';

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function makeIssue(overrides: Partial<FacilityIssueItem> = {}): FacilityIssueItem {
  return {
    id: 'iss-1',
    facility_id: 'fac-1',
    facility_name: 'Sporthalle Nord',
    facility_hall_section: 'Feld A',
    reported_by_member_id: 'mem-1',
    reported_by_name: 'Lukas Trainer',
    category: 'SAFETY',
    title: 'Defekte Hallenbeleuchtung',
    description: 'Zwei Lampen über Feld A ausgefallen.',
    status: 'OPEN',
    municipality_reference: null,
    resolution_note: null,
    has_photo: false,
    photo_mime_type: null,
    photo_base64: null,
    matrix_event_id: '$evt1',
    created_at: '2026-12-30T10:00:00Z',
    updated_at: '2026-12-30T10:00:00Z',
    resolved_at: null,
    ...overrides,
  };
}

describe('FacilityIssuesView (#52)', () => {
  let pinia: ReturnType<typeof createPinia>;

  beforeEach(() => {
    window.localStorage.clear();
    pinia = createPinia();
    setActivePinia(pinia);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  function seedUser(user: AuthMeResponse, token = 'tok-1'): void {
    window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, token);
    const authStore = useAuthStore();
    authStore.accessToken = token;
    authStore.user = user;
    authStore.hydrated = true;
  }

  it('allows division_head to create, transition status to Sportamt/Resolved, and export CSV', async () => {
    seedUser({
      id: 'mem-head',
      display_name: 'Karin Leitung',
      email: 'leitung@verein.de',
      matrix_user_id: null,
      is_system_admin: false,
      status: 'ACTIVE',
      divisions: [
        { division_id: 'div-1', slug: 'basketball', name: 'Basketball', role: 'division_head' },
      ],
    });

    const issuesState: FacilityIssueItem[] = [makeIssue()];
    let exportedCsv = false;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? 'GET').toUpperCase();
        if (url === '/api/v1/facilities') {
          return jsonResponse([
            {
              id: 'fac-1',
              name: 'Sporthalle Nord',
              address: 'Musterstraße 1',
              hall_section: 'Feld A',
              geo_lat: null,
              geo_lng: null,
              maps_url: null,
              notes: null,
              created_at: '2026-12-01T00:00:00Z',
              updated_at: '2026-12-01T00:00:00Z',
            },
          ]);
        }
        if (url.startsWith('/api/v1/facility-issues/export')) {
          exportedCsv = true;
          return new Response('Mängel-ID,Titel\r\niss-1,Defekte Hallenbeleuchtung\r\n', {
            status: 200,
            headers: { 'Content-Type': 'text/csv; charset=utf-8' },
          });
        }
        if (url === '/api/v1/facility-issues' && method === 'POST') {
          const body = JSON.parse(String(init?.body)) as {
            facility_id: string;
            category: FacilityIssueItem['category'];
            title: string;
            description: string;
          };
          const created = makeIssue({
            id: 'iss-2',
            title: body.title,
            description: body.description,
            category: body.category,
          });
          issuesState.unshift(created);
          return jsonResponse(created, 201);
        }
        if (url === '/api/v1/facility-issues/iss-1' && method === 'PATCH') {
          const body = JSON.parse(String(init?.body)) as {
            status: FacilityIssueItem['status'];
            municipality_reference?: string | null;
          };
          const updated = makeIssue({
            status: body.status,
            municipality_reference: body.municipality_reference ?? null,
          });
          return jsonResponse(updated);
        }
        if (url.startsWith('/api/v1/facility-issues')) {
          return jsonResponse(issuesState);
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`);
      }),
    );

    const wrapper = mount(FacilityIssuesView, { global: { plugins: [pinia] } });
    await flushPromises();

    expect(wrapper.find('[data-testid="issue-card-iss-1"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="export-issues-csv-btn"]').exists()).toBe(true);

    // Create a new issue
    await wrapper.find('[data-testid="toggle-create-issue-btn"]').trigger('click');
    await wrapper.find('[data-testid="issue-title-input"]').setValue('Korbnetz gerissen');
    await wrapper
      .find('[data-testid="issue-description-input"]')
      .setValue('Am Nordkorb ist das Netz abgerissen.');
    await wrapper.find('[data-testid="create-issue-form"]').trigger('submit');
    await flushPromises();
    expect(wrapper.text()).toContain('Korbnetz gerissen');

    // Report iss-1 to Sportamt with reference
    await wrapper.find('[data-testid="issue-ref-input-iss-1"]').setValue('SA-2026-99');
    await wrapper.find('[data-testid="issue-report-btn-iss-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="issue-status-badge-iss-1"]').text()).toBe(
      'An Sportamt gemeldet',
    );

    // Trigger Sportamt CSV export
    await wrapper.find('[data-testid="export-issues-csv-btn"]').trigger('click');
    await flushPromises();
    expect(exportedCsv).toBe(true);
  });

  it('hides status-transition and Sportamt export buttons for plain coach role', async () => {
    seedUser({
      id: 'mem-coach',
      display_name: 'Lukas Trainer',
      email: 'coach@verein.de',
      matrix_user_id: null,
      is_system_admin: false,
      status: 'ACTIVE',
      divisions: [{ division_id: 'div-1', slug: 'basketball', name: 'Basketball', role: 'coach' }],
    });

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === '/api/v1/facilities') {
          return jsonResponse([]);
        }
        return jsonResponse([makeIssue()]);
      }),
    );

    const wrapper = mount(FacilityIssuesView, { global: { plugins: [pinia] } });
    await flushPromises();

    expect(wrapper.find('[data-testid="toggle-create-issue-btn"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="export-issues-csv-btn"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="issue-report-btn-iss-1"]').exists()).toBe(false);
  });
});
