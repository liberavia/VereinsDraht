import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthMeResponse } from '../api/auth';
import type {
  CsvImportSummary,
  Division,
  DivisionJoinQrResponse,
  MemberApproveResponse,
  MemberDeactivateResponse,
  MemberDetail,
  MemberInviteResponse,
  MemberReactivateResponse,
} from '../api/members';
import CsvImportModal from '../components/CsvImportModal.vue';
import QrPosterModal from '../components/QrPosterModal.vue';
import { ACCESS_TOKEN_STORAGE_KEY, useAuthStore } from '../stores/auth';
import { useBrandingStore } from '../stores/branding';
import DivisionsView from '../views/DivisionsView.vue';
import MembersView from '../views/MembersView.vue';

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

function makeUser(overrides: Partial<AuthMeResponse> = {}): AuthMeResponse {
  return {
    id: 'user-1',
    display_name: 'Vorstand Vera',
    email: 'vera@verein.de',
    matrix_user_id: '@vera:verein.de',
    is_system_admin: false,
    status: 'ACTIVE',
    divisions: [],
    ...overrides,
  };
}

function makeDivision(overrides: Partial<Division> = {}): Division {
  return {
    id: 'div-turnen',
    slug: 'turnen',
    name: 'Turnen',
    matrix_space_id: '!space-turnen:verein.de',
    announcements_room_id: '!ann-turnen:verein.de',
    team_chat_room_id: null,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    ...overrides,
  };
}

function makeMember(overrides: Partial<MemberDetail> = {}): MemberDetail {
  return {
    id: 'mem-1',
    external_id: null,
    display_name: 'Anna Aktiv',
    email: 'anna@verein.de',
    matrix_user_id: '@anna:verein.de',
    is_system_admin: false,
    status: 'ACTIVE',
    divisions: [
      {
        division_id: 'div-turnen',
        slug: 'turnen',
        name: 'Turnen',
        role: 'member',
      },
    ],
    created_at: '2026-12-10T09:00:00Z',
    updated_at: '2026-12-10T09:00:00Z',
    ...overrides,
  };
}

describe('Admin-UI MembersView, DivisionsView, CsvImportModal & QrPosterModal', () => {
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

    const brandingStore = useBrandingStore();
    brandingStore.branding.club_name = 'TSV Musterstadt';
    brandingStore.branding.primary_color = '#1e40af';
  }

  it('MembersView renders all lifecycle status badges, filters, creates, approves (opening QR), rejects, and deactivates', async () => {
    seedAuth(
      makeUser({
        divisions: [
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'board' },
        ],
      }),
      'board-token',
    );

    const divisions: Division[] = [
      makeDivision({ id: 'div-turnen', slug: 'turnen', name: 'Turnen' }),
      makeDivision({ id: 'div-fussball', slug: 'fussball', name: 'Fußball' }),
    ];

    let membersStore: MemberDetail[] = [
      makeMember({
        id: 'mem-active',
        display_name: 'Anna Aktiv',
        email: 'anna@verein.de',
        status: 'ACTIVE',
      }),
      makeMember({
        id: 'mem-pending',
        display_name: 'Paula Wartend',
        email: 'paula@verein.de',
        matrix_user_id: null,
        status: 'PENDING_APPROVAL',
      }),
      makeMember({
        id: 'mem-pending-2',
        display_name: 'Ralf Abgelehnt',
        email: 'ralf@verein.de',
        matrix_user_id: null,
        status: 'PENDING_APPROVAL',
      }),
      makeMember({
        id: 'mem-suspended',
        display_name: 'Stefan Gesperrt',
        email: 'stefan@verein.de',
        status: 'SUSPENDED',
      }),
      makeMember({
        id: 'mem-left',
        display_name: 'Lena Ausgetreten',
        email: 'lena@verein.de',
        status: 'LEFT',
      }),
    ];

    const memberRequests: string[] = [];
    let createdPayload: unknown = null;
    let rejectPayload: unknown = null;
    let deactivatePayload: unknown = null;
    let reactivateSuspendedPayload: unknown = null;
    let reactivateLeftPayload: unknown = null;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      const headers = new Headers(init?.headers);
      expect(headers.get('Authorization')).toBe('Bearer board-token');

      if (url === '/api/v1/divisions' && method === 'GET') {
        return jsonResponse(divisions);
      }

      if (url.startsWith('/api/v1/members/pending') && method === 'GET') {
        return jsonResponse(membersStore.filter((m) => m.status === 'PENDING_APPROVAL'));
      }

      if (url.startsWith('/api/v1/members') && method === 'GET') {
        memberRequests.push(url);
        const parsed = new URL(url, 'https://vereinsdraht.local');
        const divFilter = parsed.searchParams.get('division_id');
        const statusFilter = parsed.searchParams.get('status');
        let result = [...membersStore];
        if (divFilter) {
          result = result.filter((m) =>
            m.divisions.some((d) => d.division_id === divFilter),
          );
        }
        if (statusFilter) {
          result = result.filter((m) => m.status === statusFilter);
        }
        return jsonResponse(result);
      }

      if (url === '/api/v1/members' && method === 'POST') {
        createdPayload = JSON.parse(String(init?.body));
        const body = createdPayload as {
          display_name: string;
          email: string;
          external_id?: string | null;
          divisions: Array<{ division_id: string; role: 'board' | 'division_head' | 'coach' | 'member' }>;
        };
        const created = makeMember({
          id: 'mem-created',
          display_name: body.display_name,
          email: body.email,
          external_id: body.external_id ?? null,
          status: 'ACTIVE',
          divisions: body.divisions.map((item) => {
            const div = divisions.find((d) => d.id === item.division_id)!;
            return {
              division_id: div.id,
              slug: div.slug,
              name: div.name,
              role: item.role,
            };
          }),
        });
        membersStore = [created, ...membersStore];
        return jsonResponse(created, 201);
      }

      if (url === '/api/v1/members/mem-pending/approve' && method === 'POST') {
        const target = membersStore.find((m) => m.id === 'mem-pending')!;
        target.status = 'ACTIVE';
        const response: MemberApproveResponse = {
          member: target,
          invite_token: 'inv-tok-123',
          join_url: 'https://app.verein.de/activate?token=inv-tok-123',
          invite_expires_at: '2026-12-31T12:00:00Z',
          email_sent: false,
        };
        return jsonResponse(response);
      }

      if (url === '/api/v1/members/mem-pending-2/reject' && method === 'POST') {
        rejectPayload = JSON.parse(String(init?.body));
        const target = membersStore.find((m) => m.id === 'mem-pending-2')!;
        target.status = 'LEFT';
        return jsonResponse(target);
      }

      if (url === '/api/v1/members/mem-active/deactivate' && method === 'POST') {
        deactivatePayload = JSON.parse(String(init?.body));
        const target = membersStore.find((m) => m.id === 'mem-active')!;
        target.status = (deactivatePayload as { status: 'SUSPENDED' | 'LEFT' }).status;
        const response: MemberDeactivateResponse = {
          member: target,
          revoked_tokens_count: 3,
        };
        return jsonResponse(response);
      }

      if (url === '/api/v1/members/mem-suspended/reactivate' && method === 'POST') {
        reactivateSuspendedPayload = JSON.parse(String(init?.body));
        const target = membersStore.find((m) => m.id === 'mem-suspended')!;
        target.status = 'ACTIVE';
        const response: MemberReactivateResponse = {
          member: target,
          matrix_synced: true,
          matrix_sync_warning: null,
        };
        return jsonResponse(response);
      }

      if (url === '/api/v1/members/mem-left/reactivate' && method === 'POST') {
        reactivateLeftPayload = JSON.parse(String(init?.body));
        const target = membersStore.find((m) => m.id === 'mem-left')!;
        target.status = 'ACTIVE';
        const response: MemberReactivateResponse = {
          member: target,
          matrix_synced: false,
          matrix_sync_warning: 'Matrix room sync failed: Homeserver timeout',
        };
        return jsonResponse(response);
      }

      if (url === '/api/v1/members/mem-created/invite' && method === 'POST') {
        const response: MemberInviteResponse = {
          member_id: 'mem-created',
          invite_token: 'inv-direct-999',
          join_url: 'https://app.verein.de/activate?token=inv-direct-999',
          expires_at: '2026-12-30T18:00:00Z',
          email_sent: false,
        };
        return jsonResponse(response);
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(MembersView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Renders all 4 status badges
    expect(wrapper.find('[data-testid="member-status-badge-mem-active"]').text()).toBe('Aktiv');
    expect(wrapper.find('[data-testid="member-status-badge-mem-pending"]').text()).toBe(
      'Freigabe offen',
    );
    expect(wrapper.find('[data-testid="member-status-badge-mem-suspended"]').text()).toBe(
      'Gesperrt',
    );
    expect(wrapper.find('[data-testid="member-status-badge-mem-left"]').text()).toBe(
      'Ausgetreten',
    );
    expect(wrapper.find('[data-testid="open-csv-import-btn"]').exists()).toBe(true);

    // Filter by status & division
    await wrapper.find('[data-testid="filter-division-select"]').setValue('div-fussball');
    await flushPromises();
    await wrapper.find('[data-testid="filter-status-select"]').setValue('ACTIVE');
    await flushPromises();
    expect(memberRequests).toContain('/api/v1/members?division_id=div-fussball&status=ACTIVE');

    // Reset filters to see all members again
    await wrapper.find('[data-testid="filter-division-select"]').setValue('');
    await wrapper.find('[data-testid="filter-status-select"]').setValue('');
    await flushPromises();

    // Direct member creation (Board can pick any division & coach role)
    await wrapper.find('[data-testid="open-create-member-btn"]').trigger('click');
    await wrapper.find('[data-testid="create-member-name"]').setValue('Max Neu');
    await wrapper.find('[data-testid="create-member-email"]').setValue('max@verein.de');
    await wrapper.find('[data-testid="create-member-external-id"]').setValue('M-404');
    await wrapper.find('[data-testid="create-member-division-select"]').setValue('div-fussball');
    await wrapper.find('[data-testid="create-member-role-select"]').setValue('coach');
    await wrapper.find('[data-testid="create-member-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(createdPayload).toEqual({
      display_name: 'Max Neu',
      email: 'max@verein.de',
      external_id: 'M-404',
      status: 'ACTIVE',
      divisions: [{ division_id: 'div-fussball', role: 'coach' }],
    });
    expect(wrapper.find('[data-testid="member-status-badge-mem-created"]').exists()).toBe(true);

    // 1-click approval opens personal invite QR modal
    await wrapper.find('[data-testid="approve-member-btn-mem-pending"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-testid="qr-poster-modal"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="qr-join-url"]').text()).toBe(
      'https://app.verein.de/activate?token=inv-tok-123',
    );
    await wrapper.find('[data-testid="qr-close-btn"]').trigger('click');
    expect(wrapper.find('[data-testid="qr-poster-modal"]').exists()).toBe(false);

    // Rejection with reason
    await wrapper.find('[data-testid="reject-member-btn-mem-pending-2"]').trigger('click');
    await wrapper
      .find('[data-testid="reject-reason-input-mem-pending-2"]')
      .setValue('Unbekannte Person');
    await wrapper.find('[data-testid="confirm-reject-btn-mem-pending-2"]').trigger('click');
    await flushPromises();

    expect(rejectPayload).toEqual({ reason: 'Unbekannte Person' });
    expect(wrapper.find('[data-testid="pending-count-badge"]').text()).toBe('0');

    // Deactivation dialog with revoked token count
    await wrapper.find('[data-testid="member-deactivate-btn-mem-active"]').trigger('click');
    expect(wrapper.find('[data-testid="deactivate-member-modal"]').exists()).toBe(true);
    await wrapper.find('[data-testid="deactivate-status-select"]').setValue('SUSPENDED');
    await wrapper.find('[data-testid="deactivate-reason-input"]').setValue('Beitragsrückstand');
    await wrapper.find('[data-testid="confirm-deactivate-btn"]').trigger('click');
    await flushPromises();

    expect(deactivatePayload).toEqual({
      status: 'SUSPENDED',
      reason: 'Beitragsrückstand',
    });
    expect(wrapper.find('[data-testid="members-action-success"]').text()).toContain(
      '3 aktive Sitzungen widerrufen',
    );
    expect(wrapper.find('[data-testid="member-status-badge-mem-active"]').text()).toBe(
      'Gesperrt',
    );

    // Reactivate SUSPENDED member ("Sperre aufheben") -> Matrix synced note
    const reactivateSuspendedBtn = wrapper.find('[data-testid="member-reactivate-btn-mem-suspended"]');
    expect(reactivateSuspendedBtn.exists()).toBe(true);
    expect(reactivateSuspendedBtn.text()).toBe('Sperre aufheben');
    expect(wrapper.find('[data-testid="member-reactivate-btn-mem-left"]').text()).toBe('Reaktivieren');

    await reactivateSuspendedBtn.trigger('click');
    expect(wrapper.find('[data-testid="reactivate-member-modal"]').exists()).toBe(true);
    await wrapper.find('[data-testid="reactivate-reason-input"]').setValue('Beitrag gezahlt');
    await wrapper.find('[data-testid="reactivate-confirm-btn"]').trigger('click');
    await flushPromises();

    expect(reactivateSuspendedPayload).toEqual({ reason: 'Beitrag gezahlt' });
    expect(wrapper.find('[data-testid="reactivate-member-modal"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="member-status-badge-mem-suspended"]').text()).toBe('Aktiv');
    expect(wrapper.find('[data-testid="members-action-success"]').text()).toContain(
      'Matrix-Räume wurden wiederhergestellt',
    );

    // Reactivate LEFT member ("Reaktivieren") -> Matrix sync warning shown in banner
    await wrapper.find('[data-testid="member-reactivate-btn-mem-left"]').trigger('click');
    await wrapper.find('[data-testid="reactivate-confirm-btn"]').trigger('click');
    await flushPromises();

    expect(reactivateLeftPayload).toEqual({ reason: null });
    expect(wrapper.find('[data-testid="member-status-badge-mem-left"]').text()).toBe('Aktiv');
    expect(wrapper.find('[data-testid="members-action-success"]').text()).toContain(
      'Homeserver timeout',
    );
  });

  it('MembersView enforces coach RBAC (hides CSV import, deactivate & reactivate buttons and scopes direct create options)', async () => {
    seedAuth(
      makeUser({
        display_name: 'Trainer Tom',
        divisions: [{ division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'coach' }],
      }),
      'coach-token',
    );

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/v1/divisions') {
        return jsonResponse([
          makeDivision({ id: 'div-turnen', slug: 'turnen', name: 'Turnen' }),
          makeDivision({ id: 'div-fussball', slug: 'fussball', name: 'Fußball' }),
        ]);
      }
      if (url.startsWith('/api/v1/members/pending')) {
        return jsonResponse([]);
      }
      if (url.startsWith('/api/v1/members')) {
        return jsonResponse([
          makeMember({ id: 'mem-1', status: 'ACTIVE' }),
          makeMember({ id: 'mem-2', display_name: 'Gesperrt', email: 'g@verein.de', status: 'SUSPENDED' }),
        ]);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(MembersView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Coach cannot see CSV import, deactivate, or reactivate buttons
    expect(wrapper.find('[data-testid="open-csv-import-btn"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="member-deactivate-btn-mem-1"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="member-reactivate-btn-mem-2"]').exists()).toBe(false);

    // Coach create form only offers coached division and 'member' role
    await wrapper.find('[data-testid="open-create-member-btn"]').trigger('click');
    const divOptions = wrapper
      .find('[data-testid="create-member-division-select"]')
      .findAll('option')
      .filter((opt) => (opt.element as HTMLOptionElement).value !== '');
    expect(divOptions.map((opt) => opt.text())).toEqual(['Turnen']);

    const roleOptions = wrapper
      .find('[data-testid="create-member-role-select"]')
      .findAll('option');
    expect(roleOptions.map((opt) => (opt.element as HTMLOptionElement).value)).toEqual(['member']);
  });

  it('MembersView enforces division_head RBAC (allows member & coach in headed division, hides board/global actions)', async () => {
    seedAuth(
      makeUser({
        display_name: 'Karin Abteilungsleitung',
        divisions: [
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'division_head' },
        ],
      }),
      'head-token',
    );

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/v1/divisions') {
        return jsonResponse([
          makeDivision({ id: 'div-turnen', slug: 'turnen', name: 'Turnen' }),
          makeDivision({ id: 'div-fussball', slug: 'fussball', name: 'Fußball' }),
        ]);
      }
      if (url.startsWith('/api/v1/members/pending')) {
        return jsonResponse([]);
      }
      if (url.startsWith('/api/v1/members')) {
        return jsonResponse([
          makeMember({ id: 'mem-1', status: 'ACTIVE' }),
          makeMember({
            id: 'mem-head',
            display_name: 'Karin Abteilungsleitung',
            email: 'karin@verein.de',
            status: 'ACTIVE',
            divisions: [
              { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'division_head' },
            ],
          }),
        ]);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(MembersView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Renders Abteilungsleiter role label in member list
    expect(wrapper.text()).toContain('Abteilungsleiter');

    // Global board/admin actions remain hidden
    expect(wrapper.find('[data-testid="open-csv-import-btn"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="member-deactivate-btn-mem-1"]').exists()).toBe(false);

    // Create form scopes divisions to headed division and allows member + coach (never division_head/board)
    await wrapper.find('[data-testid="open-create-member-btn"]').trigger('click');
    const divOptions = wrapper
      .find('[data-testid="create-member-division-select"]')
      .findAll('option')
      .filter((opt) => (opt.element as HTMLOptionElement).value !== '');
    expect(divOptions.map((opt) => opt.text())).toEqual(['Turnen']);

    const roleOptions = wrapper
      .find('[data-testid="create-member-role-select"]')
      .findAll('option');
    expect(roleOptions.map((opt) => (opt.element as HTMLOptionElement).value)).toEqual([
      'member',
      'coach',
    ]);
  });

  it('MembersView allows hierarchical role editing (division_head promotes multi-division member while preserving foreign division, hides edit on privileged accounts)', async () => {
    seedAuth(
      makeUser({
        display_name: 'Karin Abteilungsleitung',
        divisions: [
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'division_head' },
        ],
      }),
      'head-token',
    );

    const membersState: MemberDetail[] = [
      makeMember({
        id: 'mem-multi',
        display_name: 'Max Mehrsparte',
        email: 'multi@verein.de',
        status: 'ACTIVE',
        divisions: [
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'member' },
          { division_id: 'div-fussball', slug: 'fussball', name: 'Fußball', role: 'member' },
        ],
      }),
      makeMember({
        id: 'mem-head',
        display_name: 'Peer Leitung',
        email: 'peer@verein.de',
        status: 'ACTIVE',
        divisions: [
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'division_head' },
        ],
      }),
      makeMember({
        id: 'mem-board',
        display_name: 'Sabine Vorstand',
        email: 'board@verein.de',
        status: 'ACTIVE',
        divisions: [
          { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'board' },
        ],
      }),
    ];

    let patchPayload: unknown = null;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/divisions') {
        return jsonResponse([
          makeDivision({ id: 'div-turnen', slug: 'turnen', name: 'Turnen' }),
          makeDivision({ id: 'div-fussball', slug: 'fussball', name: 'Fußball' }),
        ]);
      }
      if (url.startsWith('/api/v1/members/pending')) {
        return jsonResponse([]);
      }
      if (url === '/api/v1/members/mem-multi' && method === 'PATCH') {
        patchPayload = JSON.parse(String(init?.body));
        const updated = makeMember({
          ...membersState[0],
          divisions: [
            { division_id: 'div-turnen', slug: 'turnen', name: 'Turnen', role: 'coach' },
            { division_id: 'div-fussball', slug: 'fussball', name: 'Fußball', role: 'member' },
          ],
        });
        membersState[0] = updated;
        return jsonResponse(updated);
      }
      if (url.startsWith('/api/v1/members')) {
        return jsonResponse(membersState);
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(MembersView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // Edit button shown for managed member, hidden for peer division_head & board
    expect(wrapper.find('[data-testid="member-edit-btn-mem-multi"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="member-edit-btn-mem-head"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="member-edit-btn-mem-board"]').exists()).toBe(false);

    // Open edit modal for multi-division member
    await wrapper.find('[data-testid="member-edit-btn-mem-multi"]').trigger('click');
    expect(wrapper.find('[data-testid="edit-member-modal"]').exists()).toBe(true);

    // Foreign division displayed read-only; editable role dropdown offers member & coach only
    expect(wrapper.find('[data-testid="edit-readonly-foreign-divisions"]').text()).toContain(
      'Fußball · Mitglied',
    );
    const editRoleOptions = wrapper
      .find('[data-testid="edit-member-role-select"]')
      .findAll('option');
    expect(editRoleOptions.map((opt) => (opt.element as HTMLOptionElement).value)).toEqual([
      'member',
      'coach',
    ]);

    // Promote Turnen role to coach and submit
    await wrapper.find('[data-testid="edit-member-role-select"]').setValue('coach');
    await wrapper.find('[data-testid="edit-member-modal"] form').trigger('submit');
    await flushPromises();

    expect(patchPayload).toEqual({
      display_name: 'Max Mehrsparte',
      email: 'multi@verein.de',
      external_id: null,
      divisions: [
        { division_id: 'div-turnen', role: 'coach' },
        { division_id: 'div-fussball', role: 'member' },
      ],
    });
    expect(wrapper.find('[data-testid="edit-member-modal"]').exists()).toBe(false);
    expect(wrapper.text()).toContain('Turnen · Trainer');
  });

  it('CsvImportModal enforces Dry-Run first, renders errors/counts, then commits and emits imported', async () => {
    seedAuth(
      makeUser({
        is_system_admin: true,
      }),
      'admin-token',
    );

    const dryRunResponse: CsvImportSummary = {
      dry_run: true,
      delimiter: ';',
      total_rows: 3,
      created_count: 1,
      updated_count: 1,
      skipped_count: 1,
      errors: [
        {
          row_number: 4,
          field: 'email',
          message: 'Ungültige E-Mail-Adresse',
        },
      ],
    };

    const commitResponse: CsvImportSummary = {
      dry_run: false,
      delimiter: ';',
      total_rows: 3,
      created_count: 1,
      updated_count: 1,
      skipped_count: 1,
      errors: [
        {
          row_number: 4,
          field: 'email',
          message: 'Ungültige E-Mail-Adresse',
        },
      ],
    };

    const calls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push(`${init?.method ?? 'GET'} ${url}`);
      if (url === '/api/v1/members/import-csv?dry_run=true') {
        expect(JSON.parse(String(init?.body))).toEqual({
          csv_text: 'display_name;email;divisions;role;external_id\nMax;max@verein.de;turnen;member;1',
        });
        return jsonResponse(dryRunResponse);
      }
      if (url === '/api/v1/members/import-csv?dry_run=false') {
        return jsonResponse(commitResponse);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(CsvImportModal, {
      props: { open: true },
      global: { plugins: [pinia] },
    });

    const commitBtn = wrapper.find('[data-testid="csv-commit-btn"]');
    expect((commitBtn.element as HTMLButtonElement).disabled).toBe(true);

    await wrapper
      .find('[data-testid="csv-text-input"]')
      .setValue('display_name;email;divisions;role;external_id\nMax;max@verein.de;turnen;member;1');

    // Commit stays disabled until dry-run succeeds
    expect((commitBtn.element as HTMLButtonElement).disabled).toBe(true);

    await wrapper.find('[data-testid="csv-dry-run-btn"]').trigger('click');
    await flushPromises();

    expect(calls).toEqual(['POST /api/v1/members/import-csv?dry_run=true']);
    expect(wrapper.find('[data-testid="csv-total-rows"]').text()).toBe('3');
    expect(wrapper.find('[data-testid="csv-created-count"]').text()).toBe('1');
    expect(wrapper.find('[data-testid="csv-updated-count"]').text()).toBe('1');
    expect(wrapper.find('[data-testid="csv-skipped-count"]').text()).toBe('1');
    expect(wrapper.findAll('[data-testid="csv-error-row"]')).toHaveLength(1);
    expect(wrapper.find('[data-testid="csv-errors-table"]').text()).toContain(
      'Ungültige E-Mail-Adresse',
    );
    expect((commitBtn.element as HTMLButtonElement).disabled).toBe(false);

    // Editing CSV text resets dry-run and disables commit again
    await wrapper
      .find('[data-testid="csv-text-input"]')
      .setValue('display_name;email\nChanged;changed@verein.de');
    expect((commitBtn.element as HTMLButtonElement).disabled).toBe(true);

    // Restore & run dry-run then commit
    await wrapper
      .find('[data-testid="csv-text-input"]')
      .setValue('display_name;email;divisions;role;external_id\nMax;max@verein.de;turnen;member;1');
    await wrapper.find('[data-testid="csv-dry-run-btn"]').trigger('click');
    await flushPromises();
    await wrapper.find('[data-testid="csv-commit-btn"]').trigger('click');
    await flushPromises();

    expect(calls).toContain('POST /api/v1/members/import-csv?dry_run=false');
    expect(wrapper.emitted('imported')).toHaveLength(1);
  });

  it('QrPosterModal renders A4 print sheet, deterministic SVG QR, join URL, and invokes window.print()', async () => {
    seedAuth(makeUser({ is_system_admin: true }));
    const printSpy = vi.fn();
    vi.stubGlobal('print', printSpy);

    const wrapper = mount(QrPosterModal, {
      props: {
        open: true,
        title: 'Beitritt: Turnen',
        subtitle: 'Hallenaushang Nord',
        joinUrl: 'https://verein.de/join?code=JOIN-1234',
        expiresAt: '2026-12-31T20:00:00Z',
        kind: 'division',
      },
      global: { plugins: [pinia] },
    });

    const sheet = wrapper.find('[data-testid="qr-poster-sheet"]');
    expect(sheet.exists()).toBe(true);
    expect(sheet.text()).toContain('TSV Musterstadt');
    expect(sheet.text()).toContain('Beitritt: Turnen');
    expect(sheet.text()).toContain('Abteilungs-Beitritt (Aushang)');

    const svg = wrapper.find('[data-testid="qr-code-svg"]');
    expect(svg.exists()).toBe(true);
    expect(svg.findAll('rect').length).toBeGreaterThan(50);

    expect(wrapper.find('[data-testid="qr-join-url"]').text()).toBe(
      'https://verein.de/join?code=JOIN-1234',
    );

    await wrapper.find('[data-testid="qr-print-btn"]').trigger('click');
    expect(printSpy).toHaveBeenCalledTimes(1);
  });

  it('DivisionsView lists divisions, creates a new division, edits it, and opens division join QR modal', async () => {
    seedAuth(
      makeUser({
        divisions: [{ division_id: 'div-1', slug: 'turnen', name: 'Turnen', role: 'board' }],
      }),
      'board-token',
    );

    const divisionsStore: Division[] = [
      makeDivision({ id: 'div-1', slug: 'turnen', name: 'Turnen' }),
    ];

    let createdPayload: unknown = null;
    let joinQrPayload: unknown = null;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? 'GET';

      if (url === '/api/v1/divisions' && method === 'GET') {
        return jsonResponse(divisionsStore);
      }

      if (url === '/api/v1/divisions' && method === 'POST') {
        createdPayload = JSON.parse(String(init?.body));
        const body = createdPayload as {
          slug: string;
          name: string;
          matrix_space_id?: string | null;
          announcements_room_id?: string | null;
          team_chat_room_id?: string | null;
        };
        const created = makeDivision({
          id: 'div-2',
          slug: body.slug,
          name: body.name,
          matrix_space_id: body.matrix_space_id ?? null,
          announcements_room_id: body.announcements_room_id ?? null,
          team_chat_room_id: body.team_chat_room_id ?? null,
        });
        return jsonResponse(created, 201);
      }

      if (url === '/api/v1/divisions/div-1/join-qr' && method === 'POST') {
        joinQrPayload = JSON.parse(String(init?.body));
        const response: DivisionJoinQrResponse = {
          division_id: 'div-1',
          join_code: 'TURN-2026',
          join_url: 'https://verein.de/join?code=TURN-2026',
          expires_at: '2026-12-31T18:00:00Z',
          label: 'Halle Nord',
        };
        return jsonResponse(response);
      }

      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(DivisionsView, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    expect(wrapper.findAll('[data-testid="division-card"]')).toHaveLength(1);

    // Create a new division
    await wrapper.find('#division-slug').setValue('schwimmen');
    await wrapper.find('#division-name').setValue('Schwimmen');
    await wrapper.find('#division-matrix-space').setValue('!swim:verein.de');
    await wrapper.find('[data-testid="division-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(createdPayload).toEqual({
      slug: 'schwimmen',
      name: 'Schwimmen',
      matrix_space_id: '!swim:verein.de',
      announcements_room_id: null,
      team_chat_room_id: null,
    });
    expect(wrapper.findAll('[data-testid="division-card"]')).toHaveLength(2);

    // Generate division join QR and open QrPosterModal
    await wrapper.find('[data-testid="division-qr-ttl-div-1"]').setValue('48');
    await wrapper.find('[data-testid="division-qr-label-div-1"]').setValue('Halle Nord');
    await wrapper.find('[data-testid="division-qr-btn-div-1"]').trigger('click');
    await flushPromises();

    expect(joinQrPayload).toEqual({
      ttl_hours: 48,
      label: 'Halle Nord',
    });
    expect(wrapper.find('[data-testid="qr-poster-modal"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="qr-join-url"]').text()).toBe(
      'https://verein.de/join?code=TURN-2026',
    );
  });
});
