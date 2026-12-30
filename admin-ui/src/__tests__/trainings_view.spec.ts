import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthMeResponse } from '../api/auth';
import type {
  Division,
  Facility,
  SessionRsvpSummary,
  TrainingSeries,
  TrainingSession,
} from '../api/trainings';
import RsvpSummaryCard from '../components/RsvpSummaryCard.vue';
import { ACCESS_TOKEN_STORAGE_KEY, useAuthStore } from '../stores/auth';
import FacilitiesView from '../views/FacilitiesView.vue';
import TrainingsView from '../views/TrainingsView.vue';

function jsonResponse(body: unknown, status = 200): Response {
  const serialized = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => JSON.parse(serialized),
    text: async () => serialized,
  } as Response;
}

function noContentResponse(): Response {
  return {
    ok: true,
    status: 204,
    headers: new Headers(),
    json: async () => undefined,
    text: async () => '',
  } as unknown as Response;
}

function makeUser(overrides: Partial<AuthMeResponse> = {}): AuthMeResponse {
  return {
    id: 'user-1',
    display_name: 'Trainer Tom',
    email: 'tom@verein.de',
    matrix_user_id: '@tom:verein.de',
    is_system_admin: false,
    status: 'ACTIVE',
    divisions: [],
    ...overrides,
  };
}

describe('Admin-UI FacilitiesView, TrainingsView & RsvpSummaryCard', () => {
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

  function seedAuth(user: AuthMeResponse, token = 'test-jwt-token'): void {
    window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, token);
    const authStore = useAuthStore();
    authStore.accessToken = token;
    authStore.user = user;
    authStore.hydrated = true;
  }

  it('FacilitiesView renders facilities, rejects unsafe maps_url links, creates, edits, and deletes with 204', async () => {
    seedAuth(
      makeUser({
        divisions: [{ division_id: 'div-1', slug: 'turnen', name: 'Turnen', role: 'coach' }],
      }),
      'facility-token',
    );

    const facilitiesStore: Facility[] = [
      {
        id: 'fac-1',
        name: 'Sporthalle Nord',
        address: 'Jahnstraße 12, 12345 Musterstadt',
        hall_section: 'Feld A',
        geo_lat: null,
        geo_lng: null,
        maps_url: 'https://maps.example.org/nord',
        notes: 'Seiteneingang nutzen',
        created_at: '2026-12-01T10:00:00Z',
        updated_at: '2026-12-01T10:00:00Z',
      },
      {
        id: 'fac-2',
        name: 'Alte Halle',
        address: 'Ringweg 3',
        hall_section: null,
        geo_lat: null,
        geo_lng: null,
        maps_url: 'javascript:alert(1)',
        notes: null,
        created_at: '2026-12-01T10:00:00Z',
        updated_at: '2026-12-01T10:00:00Z',
      },
    ];

    let createdPayload: unknown = null;
    let patchedPayload: unknown = null;
    let deletedId: string | null = null;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      const headers = new Headers(init?.headers);
      expect(headers.get('Authorization')).toBe('Bearer facility-token');

      if (url === '/api/v1/facilities' && method === 'GET') {
        return jsonResponse(facilitiesStore);
      }

      if (url === '/api/v1/facilities' && method === 'POST') {
        createdPayload = JSON.parse(String(init?.body));
        const created: Facility = {
          id: 'fac-3',
          name: (createdPayload as { name: string }).name,
          address: (createdPayload as { address: string }).address,
          hall_section: (createdPayload as { hall_section?: string | null }).hall_section ?? null,
          geo_lat: null,
          geo_lng: null,
          maps_url: (createdPayload as { maps_url?: string | null }).maps_url ?? null,
          notes: (createdPayload as { notes?: string | null }).notes ?? null,
          created_at: '2026-12-29T05:00:00Z',
          updated_at: '2026-12-29T05:00:00Z',
        };
        return jsonResponse(created, 201);
      }

      if (url === '/api/v1/facilities/fac-1' && method === 'PATCH') {
        patchedPayload = JSON.parse(String(init?.body));
        return jsonResponse({
          ...facilitiesStore[0],
          ...(patchedPayload as Partial<Facility>),
          updated_at: '2026-12-29T05:10:00Z',
        });
      }

      if (url === '/api/v1/facilities/fac-2' && method === 'DELETE') {
        deletedId = 'fac-2';
        return noContentResponse();
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(FacilitiesView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Renders initial facilities and only allows http/https maps_url
    const cards = wrapper.findAll('[data-testid="facility-card"]');
    expect(cards).toHaveLength(2);
    expect(cards[0].text()).toContain('Sporthalle Nord');
    expect(cards[0].text()).toContain('Feld A');
    expect(cards[0].text()).toContain('Seiteneingang nutzen');
    expect(cards[0].find('[data-testid="facility-maps-link"]').attributes('href')).toBe(
      'https://maps.example.org/nord',
    );
    expect(cards[1].find('[data-testid="facility-maps-link"]').exists()).toBe(false);

    // Create a new facility
    await wrapper.find('#facility-name').setValue('Dreifeldhalle Süd');
    await wrapper.find('#facility-address').setValue('Sportplatzweg 5');
    await wrapper.find('#facility-hall-section').setValue('Halle 2');
    await wrapper.find('#facility-maps-url').setValue('https://maps.example.org/sued');
    await wrapper.find('#facility-notes').setValue('Parkplatz hinter dem Gebäude');
    await wrapper.find('[data-testid="facility-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(createdPayload).toEqual({
      name: 'Dreifeldhalle Süd',
      address: 'Sportplatzweg 5',
      hall_section: 'Halle 2',
      maps_url: 'https://maps.example.org/sued',
      notes: 'Parkplatz hinter dem Gebäude',
    });
    expect(wrapper.findAll('[data-testid="facility-card"]')).toHaveLength(3);
    expect(wrapper.find('[data-testid="facility-status-success"]').text()).toContain(
      'Dreifeldhalle Süd',
    );

    // Edit fac-1
    await wrapper.find('[data-testid="facility-edit-btn-fac-1"]').trigger('click');
    expect(wrapper.find('[data-testid="facility-form-title"]').text()).toBe('Sportstätte bearbeiten');
    await wrapper.find('#facility-hall-section').setValue('Feld B');
    await wrapper.find('[data-testid="facility-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(patchedPayload).toEqual({
      name: 'Sporthalle Nord',
      address: 'Jahnstraße 12, 12345 Musterstadt',
      hall_section: 'Feld B',
      maps_url: 'https://maps.example.org/nord',
      notes: 'Seiteneingang nutzen',
    });
    expect(wrapper.text()).toContain('Feld B');

    // Delete fac-2 using inline confirm (no window.confirm)
    await wrapper.find('[data-testid="facility-delete-btn-fac-2"]').trigger('click');
    await wrapper.find('[data-testid="facility-confirm-delete-btn-fac-2"]').trigger('click');
    await flushPromises();

    expect(deletedId).toBe('fac-2');
    const remainingCards = wrapper.findAll('[data-testid="facility-card"]');
    expect(remainingCards).toHaveLength(2);
    expect(remainingCards.map((card) => card.text()).join(' ')).not.toContain('Alte Halle');
    expect(wrapper.find('[data-testid="facility-status-success"]').text()).toContain(
      'Alte Halle',
    );
  });

  it('TrainingsView restricts coach users strictly to coached divisions while board sees all divisions', async () => {
    const divisions: Division[] = [
      {
        id: 'div-handball',
        slug: 'handball',
        name: 'Handball',
        matrix_space_id: null,
        announcements_room_id: null,
        team_chat_room_id: null,
      },
      {
        id: 'div-turnen',
        slug: 'turnen',
        name: 'Turnen',
        matrix_space_id: null,
        announcements_room_id: null,
        team_chat_room_id: null,
      },
    ];

    const seriesAll: TrainingSeries[] = [
      {
        id: 'ser-1',
        division_id: 'div-handball',
        facility_id: null,
        title: 'Handball A-Jugend',
        weekday: 1,
        start_time: '18:00:00',
        end_time: '19:30:00',
        lead_time_hours: 24,
        active: true,
        created_at: '2026-12-01T10:00:00Z',
        updated_at: '2026-12-01T10:00:00Z',
      },
      {
        id: 'ser-2',
        division_id: 'div-turnen',
        facility_id: null,
        title: 'Gerätturnen',
        weekday: 3,
        start_time: '17:00:00',
        end_time: '18:30:00',
        lead_time_hours: 12,
        active: true,
        created_at: '2026-12-01T10:00:00Z',
        updated_at: '2026-12-01T10:00:00Z',
      },
    ];

    // 1. Coach only coaches div-handball (and is merely member in div-turnen)
    seedAuth(
      makeUser({
        divisions: [
          { division_id: 'div-handball', slug: 'handball', name: 'Handball', role: 'coach' },
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'member' },
        ],
      }),
      'coach-token',
    );

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/v1/divisions') {
        return jsonResponse(divisions);
      }
      if (url === '/api/v1/facilities') {
        return jsonResponse([]);
      }
      if (url.startsWith('/api/v1/trainings/series')) {
        return jsonResponse(
          url.includes('division_id=div-handball') ? [seriesAll[0]] : seriesAll,
        );
      }
      if (url.startsWith('/api/v1/trainings/sessions')) {
        return jsonResponse([]);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const coachWrapper = mount(TrainingsView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    const coachFilterOptions = coachWrapper
      .findAll('[data-testid="division-filter"] option')
      .map((opt) => ({ value: opt.attributes('value'), text: opt.text() }));
    expect(coachFilterOptions).toEqual([{ value: 'div-handball', text: 'Handball' }]);

    const coachFormDivOptions = coachWrapper
      .findAll('[data-testid="series-division-select"] option')
      .map((opt) => ({ value: opt.attributes('value'), text: opt.text() }));
    expect(coachFormDivOptions).toEqual([{ value: 'div-handball', text: 'Handball' }]);

    expect(coachWrapper.findAll('[data-testid="series-card"]')).toHaveLength(1);
    expect(coachWrapper.text()).toContain('Handball A-Jugend');
    expect(coachWrapper.text()).not.toContain('Gerätturnen');

    // 2. Board user sees all divisions including "Alle Abteilungen"
    const boardPinia = createPinia();
    setActivePinia(boardPinia);
    seedAuth(
      makeUser({
        display_name: 'Vorstand Vera',
        divisions: [{ division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'board' }],
      }),
      'board-token',
    );

    const boardWrapper = mount(TrainingsView, {
      global: { plugins: [boardPinia] },
    });
    await flushPromises();

    const boardFilterOptions = boardWrapper
      .findAll('[data-testid="division-filter"] option')
      .map((opt) => ({ value: opt.attributes('value'), text: opt.text() }));
    expect(boardFilterOptions).toEqual([
      { value: '', text: 'Alle Abteilungen' },
      { value: 'div-handball', text: 'Handball' },
      { value: 'div-turnen', text: 'Turnen' },
    ]);
    expect(boardWrapper.findAll('[data-testid="series-card"]')).toHaveLength(2);
  });

  it('TrainingsView creates series, generates sessions, renders live RSVP counters, and expands attendee list', async () => {
    seedAuth(
      makeUser({
        is_system_admin: true,
      }),
      'admin-token',
    );

    const divisions: Division[] = [
      {
        id: 'div-1',
        slug: 'volleyball',
        name: 'Volleyball',
        matrix_space_id: null,
        announcements_room_id: null,
        team_chat_room_id: null,
      },
    ];
    const facilities: Facility[] = [
      {
        id: 'fac-1',
        name: 'Sporthalle Mitte',
        address: 'Hauptstraße 1',
        hall_section: 'Feld 1',
        geo_lat: null,
        geo_lng: null,
        maps_url: null,
        notes: null,
        created_at: '2026-12-01T10:00:00Z',
        updated_at: '2026-12-01T10:00:00Z',
      },
    ];
    const seriesList: TrainingSeries[] = [];
    const sessionsList: TrainingSession[] = [];

    const generatedSession: TrainingSession = {
      id: 'sess-1',
      series_id: 'ser-1',
      division_id: 'div-1',
      facility_id: 'fac-1',
      title: 'Damen Training',
      starts_at: '2026-12-30T18:30:00Z',
      ends_at: '2026-12-30T20:00:00Z',
      cancelled: false,
      yes_count: 8,
      no_count: 2,
      maybe_count: 1,
      created_at: '2026-12-29T05:00:00Z',
      updated_at: '2026-12-29T05:00:00Z',
    };

    const rsvpSummary: SessionRsvpSummary = {
      session_id: 'sess-1',
      title: 'Damen Training',
      starts_at: '2026-12-30T18:30:00Z',
      ends_at: '2026-12-30T20:00:00Z',
      yes_count: 8,
      no_count: 2,
      maybe_count: 1,
      total_responses: 3,
      entries: [
        {
          member_id: 'm-1',
          display_name: 'Anna Beispiel',
          status: 'YES',
          note: 'Bringe Bälle mit',
          updated_at: '2026-12-29T04:00:00Z',
        },
        {
          member_id: 'm-2',
          display_name: 'Berta Muster',
          status: 'NO',
          note: 'Arbeit',
          updated_at: '2026-12-29T04:05:00Z',
        },
        {
          member_id: 'm-3',
          display_name: 'Clara Test',
          status: 'MAYBE',
          note: null,
          updated_at: '2026-12-29T04:10:00Z',
        },
      ],
    };

    let createSeriesPayload: unknown = null;
    let generatePayload: unknown = null;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? 'GET';

      if (url === '/api/v1/divisions' && method === 'GET') {
        return jsonResponse(divisions);
      }
      if (url === '/api/v1/facilities' && method === 'GET') {
        return jsonResponse(facilities);
      }
      if (url === '/api/v1/trainings/series' && method === 'GET') {
        return jsonResponse(seriesList);
      }
      if (url === '/api/v1/trainings/sessions' && method === 'GET') {
        return jsonResponse(sessionsList);
      }
      if (url === '/api/v1/trainings/series' && method === 'POST') {
        createSeriesPayload = JSON.parse(String(init?.body));
        const created: TrainingSeries = {
          id: 'ser-1',
          division_id: 'div-1',
          facility_id: 'fac-1',
          title: 'Damen Training',
          weekday: 2,
          start_time: '18:30:00',
          end_time: '20:00:00',
          lead_time_hours: 24,
          active: true,
          created_at: '2026-12-29T05:00:00Z',
          updated_at: '2026-12-29T05:00:00Z',
        };
        seriesList.push(created);
        return jsonResponse(created, 201);
      }
      if (url === '/api/v1/trainings/series/ser-1' && method === 'PATCH') {
        const patch = JSON.parse(String(init?.body)) as { active: boolean };
        seriesList[0] = { ...seriesList[0], active: patch.active };
        return jsonResponse(seriesList[0]);
      }
      if (url === '/api/v1/trainings/series/generate' && method === 'POST') {
        generatePayload = JSON.parse(String(init?.body));
        sessionsList.splice(0, sessionsList.length, generatedSession);
        return jsonResponse({
          created_count: 1,
          sessions: [generatedSession],
        });
      }
      if (url === '/api/v1/trainings/sessions/sess-1/rsvps' && method === 'GET') {
        return jsonResponse(rsvpSummary);
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(TrainingsView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Validation: end_time <= start_time blocks submit
    await wrapper.find('#series-division').setValue('div-1');
    await wrapper.find('#series-title').setValue('Damen Training');
    await wrapper.find('#series-start-time').setValue('20:00');
    await wrapper.find('#series-end-time').setValue('19:00');
    await wrapper.find('[data-testid="series-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.find('[data-testid="series-form-error"]').text()).toContain(
      'Endzeit muss nach der Startzeit liegen',
    );
    expect(createSeriesPayload).toBeNull();

    // Valid series creation
    await wrapper.find('#series-facility').setValue('fac-1');
    await wrapper.find('#series-weekday').setValue('2');
    await wrapper.find('#series-start-time').setValue('18:30');
    await wrapper.find('#series-end-time').setValue('20:00');
    await wrapper.find('#series-lead-time').setValue('24');
    await wrapper.find('[data-testid="series-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(createSeriesPayload).toEqual({
      division_id: 'div-1',
      facility_id: 'fac-1',
      title: 'Damen Training',
      weekday: 2,
      start_time: '18:30:00',
      end_time: '20:00:00',
      lead_time_hours: 24,
      active: true,
    });
    expect(wrapper.findAll('[data-testid="series-card"]')).toHaveLength(1);
    expect(wrapper.text()).toContain('Mittwoch, 18:30 – 20:00 Uhr');

    // Toggle series active status
    await wrapper.find('[data-testid="series-toggle-active-btn-ser-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="series-card"]').text()).toContain('Inaktiv');

    // Generate upcoming sessions (14 days)
    await wrapper.find('[data-testid="generate-sessions-btn"]').trigger('click');
    await flushPromises();

    expect(generatePayload).toEqual({
      horizon_days: 14,
      division_id: null,
    });
    expect(wrapper.find('[data-testid="generate-success"]').text()).toContain(
      '1 neuer Trainingstermin wurde für die nächsten 14 Tage generiert',
    );

    // Live RSVP counters on RsvpSummaryCard
    const rsvpCard = wrapper.find('[data-testid="rsvp-summary-card"]');
    expect(rsvpCard.exists()).toBe(true);
    expect(rsvpCard.find('[data-testid="rsvp-count-yes"]').text()).toContain('8');
    expect(rsvpCard.find('[data-testid="rsvp-count-no"]').text()).toContain('2');
    expect(rsvpCard.find('[data-testid="rsvp-count-maybe"]').text()).toContain('1');
    expect(rsvpCard.find('[data-testid="rsvp-facility-badge"]').text()).toContain(
      'Sporthalle Mitte (Feld 1)',
    );

    // Expand attendee list on demand via GET /api/v1/trainings/sessions/{id}/rsvps
    expect(rsvpCard.find('[data-testid="rsvp-attendee-list"]').exists()).toBe(false);
    await rsvpCard.find('[data-testid="rsvp-toggle-details-btn"]').trigger('click');
    await flushPromises();

    const entries = rsvpCard.findAll('[data-testid="rsvp-attendee-entry"]');
    expect(entries).toHaveLength(3);
    expect(entries[0].text()).toContain('Anna Beispiel');
    expect(entries[0].text()).toContain('Bringe Bälle mit');
    expect(entries[0].text()).toContain('Ja');
    expect(entries[1].text()).toContain('Berta Muster');
    expect(entries[1].text()).toContain('Nein');
    expect(entries[2].text()).toContain('Clara Test');
    expect(entries[2].text()).toContain('Offen');

    // Collapse attendee list
    await rsvpCard.find('[data-testid="rsvp-toggle-details-btn"]').trigger('click');
    expect(rsvpCard.find('[data-testid="rsvp-attendee-list"]').exists()).toBe(false);

    // Visible text must not contain confusing "RSVP" wording
    expect(wrapper.text().toLowerCase()).not.toContain('rsvp');
    expect(wrapper.text()).toContain('Trainingszeiten & Zu-/Absagen');
    expect(wrapper.text()).toContain('Kommende Trainingstermine & Rückmeldungen');
  });

  it('TrainingsView renders interactive HelpTooltip with aria-describedby and keyboard Escape support', async () => {
    seedAuth(
      makeUser({
        is_system_admin: true,
      }),
      'admin-token',
    );

    const divisions: Division[] = [
      {
        id: 'div-1',
        slug: 'turnen',
        name: 'Turnen',
        matrix_space_id: null,
        announcements_room_id: null,
        team_chat_room_id: null,
      },
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/v1/divisions') {
        return jsonResponse(divisions);
      }
      if (url === '/api/v1/facilities') {
        return jsonResponse([]);
      }
      if (url.startsWith('/api/v1/trainings/series')) {
        return jsonResponse([]);
      }
      if (url.startsWith('/api/v1/trainings/sessions')) {
        return jsonResponse([]);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(TrainingsView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    const trigger = wrapper.find('[data-testid="help-tooltip-trigger"][aria-label="Hilfe zur Vorlaufzeit"]');
    expect(trigger.exists()).toBe(true);
    expect(trigger.attributes('aria-expanded')).toBe('false');
    expect(trigger.attributes('aria-describedby')).toBeUndefined();
    expect(wrapper.find('[data-testid="help-tooltip-content"]').exists()).toBe(false);

    // Hover opens tooltip and sets aria-describedby
    await trigger.trigger('mouseenter');
    const tooltip = wrapper.find('[data-testid="help-tooltip-content"]');
    expect(tooltip.exists()).toBe(true);
    expect(tooltip.text()).toContain('Zu- und Absagen');
    expect(trigger.attributes('aria-expanded')).toBe('true');
    expect(trigger.attributes('aria-describedby')).toBe(tooltip.attributes('id'));

    await trigger.trigger('mouseleave');
    expect(wrapper.find('[data-testid="help-tooltip-content"]').exists()).toBe(false);
    expect(trigger.attributes('aria-describedby')).toBeUndefined();

    // Focus opens and Escape closes
    await trigger.trigger('focus');
    expect(wrapper.find('[data-testid="help-tooltip-content"]').exists()).toBe(true);
    await trigger.trigger('keydown.escape');
    expect(wrapper.find('[data-testid="help-tooltip-content"]').exists()).toBe(false);

    // Click toggles open and closed (mobile/touch support)
    await trigger.trigger('click');
    expect(wrapper.find('[data-testid="help-tooltip-content"]').exists()).toBe(true);
    await trigger.trigger('click');
    expect(wrapper.find('[data-testid="help-tooltip-content"]').exists()).toBe(false);
  });

  it('RsvpSummaryCard renders cancelled badge and empty attendee state standalone without RSVP wording', async () => {
    const wrapper = mount(RsvpSummaryCard, {
      props: {
        session: {
          id: 'sess-cancelled',
          series_id: null,
          division_id: 'div-1',
          facility_id: null,
          title: 'Sondertraining',
          starts_at: '2026-12-31T10:00:00Z',
          ends_at: '2026-12-31T12:00:00Z',
          cancelled: true,
          yes_count: 0,
          no_count: 0,
          maybe_count: 0,
          created_at: '2026-12-29T05:00:00Z',
          updated_at: '2026-12-29T05:00:00Z',
        },
        divisionName: 'Leichtathletik',
        rsvpSummary: {
          session_id: 'sess-cancelled',
          title: 'Sondertraining',
          starts_at: '2026-12-31T10:00:00Z',
          ends_at: '2026-12-31T12:00:00Z',
          yes_count: 0,
          no_count: 0,
          maybe_count: 0,
          total_responses: 0,
          entries: [],
        },
      },
    });

    expect(wrapper.find('[data-testid="rsvp-cancelled-badge"]').text()).toBe('Abgesagt');
    expect(wrapper.find('[data-testid="rsvp-division-badge"]').text()).toBe('Leichtathletik');
    expect(wrapper.find('[data-testid="rsvp-toggle-details-btn"]').text()).toBe('Rückmeldungen anzeigen');
    expect(wrapper.text().toLowerCase()).not.toContain('rsvp');

    await wrapper.find('[data-testid="rsvp-toggle-details-btn"]').trigger('click');
    expect(wrapper.emitted('toggle-details')).toEqual([['sess-cancelled']]);
    expect(wrapper.find('[data-testid="rsvp-toggle-details-btn"]').text()).toBe('Rückmeldungen ausblenden');
    expect(wrapper.find('[data-testid="rsvp-details-empty"]').text()).toContain(
      'noch keine Rückmeldungen',
    );
    expect(wrapper.text().toLowerCase()).not.toContain('rsvp');
  });
});
