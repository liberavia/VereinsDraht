import { apiFetch } from './client';
import type { Division } from './trainings';

export type { Division };

export type DivisionRole = 'board' | 'division_head' | 'coach' | 'member';
export type MemberStatus = 'ACTIVE' | 'PENDING_APPROVAL' | 'SUSPENDED' | 'LEFT';

export interface DivisionCreatePayload {
  slug: string;
  name: string;
  matrix_space_id?: string | null;
  announcements_room_id?: string | null;
  team_chat_room_id?: string | null;
}

export interface DivisionUpdatePayload {
  name?: string;
  matrix_space_id?: string | null;
  announcements_room_id?: string | null;
  team_chat_room_id?: string | null;
}

export interface DivisionJoinQrPayload {
  ttl_hours?: number;
  label?: string | null;
}

export interface DivisionJoinQrResponse {
  division_id: string;
  join_code: string;
  join_url: string;
  expires_at: string;
  label: string | null;
}

export interface MemberDivisionDetail {
  division_id: string;
  slug: string;
  name: string;
  role: DivisionRole;
}

export interface MemberDetail {
  id: string;
  external_id: string | null;
  display_name: string;
  email: string;
  matrix_user_id: string | null;
  is_system_admin: boolean;
  status: MemberStatus;
  divisions: MemberDivisionDetail[];
  created_at: string;
  updated_at: string;
}

export interface MemberDivisionAssignment {
  division_id: string;
  role: DivisionRole;
}

export interface MemberCreatePayload {
  display_name: string;
  email: string;
  external_id?: string | null;
  status?: MemberStatus;
  divisions: MemberDivisionAssignment[];
}

export interface MemberUpdatePayload {
  display_name?: string;
  email?: string;
  external_id?: string | null;
  status?: MemberStatus;
  divisions?: MemberDivisionAssignment[];
}

export interface MemberListParams {
  division_id?: string | null;
  status?: MemberStatus | '' | null;
  search?: string | null;
}

export interface MemberInvitePayload {
  send_email: boolean;
}

export interface MemberInviteResponse {
  member_id: string;
  invite_token: string;
  join_url: string;
  expires_at: string;
  email_sent: boolean;
}

export interface MemberDeactivatePayload {
  status: 'SUSPENDED' | 'LEFT';
  reason?: string | null;
}

export interface MemberDeactivateResponse {
  member: MemberDetail;
  revoked_tokens_count: number;
}

export interface MemberReactivatePayload {
  reason?: string | null;
}

export interface MemberReactivateResponse {
  member: MemberDetail;
  matrix_synced: boolean;
  matrix_sync_warning: string | null;
}

export interface MemberApprovePayload {
  send_email?: boolean;
}

export interface MemberApproveResponse {
  member: MemberDetail;
  invite_token: string;
  join_url: string;
  invite_expires_at: string;
  email_sent: boolean;
}

export interface MemberRejectPayload {
  reason?: string | null;
}

export interface CsvImportRowError {
  row_number: number;
  field: string | null;
  message: string;
}

export interface CsvImportSummary {
  dry_run: boolean;
  delimiter: string;
  total_rows: number;
  created_count: number;
  updated_count: number;
  skipped_count: number;
  errors: CsvImportRowError[];
}

/**
 * Fetch divisions visible to the authenticated member.
 */
export function fetchDivisions(token: string): Promise<Division[]> {
  return apiFetch<Division[]>('/api/v1/divisions', { token });
}

/**
 * Create a new club division (Board/Admin only).
 */
export function createDivision(
  token: string,
  payload: DivisionCreatePayload,
): Promise<Division> {
  return apiFetch<Division>('/api/v1/divisions', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Update an existing club division (Board/Admin only).
 */
export function updateDivision(
  token: string,
  divisionId: string,
  payload: DivisionUpdatePayload,
): Promise<Division> {
  return apiFetch<Division>(`/api/v1/divisions/${encodeURIComponent(divisionId)}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Generate a reusable division self-join QR code URL.
 */
export function createDivisionJoinQr(
  token: string,
  divisionId: string,
  payload: DivisionJoinQrPayload = {},
): Promise<DivisionJoinQrResponse> {
  return apiFetch<DivisionJoinQrResponse>(
    `/api/v1/divisions/${encodeURIComponent(divisionId)}/join-qr`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

/**
 * Fetch club members filtered by division, lifecycle status, and search query.
 */
export function fetchMembers(
  token: string,
  params: MemberListParams = {},
): Promise<MemberDetail[]> {
  const query = new URLSearchParams();
  if (params.division_id && params.division_id.trim()) {
    query.set('division_id', params.division_id.trim());
  }
  if (params.status) {
    query.set('status', params.status);
  }
  if (params.search && params.search.trim()) {
    query.set('search', params.search.trim());
  }
  const qs = query.toString();
  const url = qs ? `/api/v1/members?${qs}` : '/api/v1/members';
  return apiFetch<MemberDetail[]>(url, { token });
}

/**
 * Directly create a new club member with division assignments.
 */
export function createMember(
  token: string,
  payload: MemberCreatePayload,
): Promise<MemberDetail> {
  return apiFetch<MemberDetail>('/api/v1/members', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Update an existing club member's profile or division assignments.
 */
export function updateMember(
  token: string,
  memberId: string,
  payload: MemberUpdatePayload,
): Promise<MemberDetail> {
  return apiFetch<MemberDetail>(`/api/v1/members/${encodeURIComponent(memberId)}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Generate a personal onboarding invite QR token and join URL for a member.
 */
export function createMemberInvite(
  token: string,
  memberId: string,
  payload: MemberInvitePayload = { send_email: false },
): Promise<MemberInviteResponse> {
  return apiFetch<MemberInviteResponse>(
    `/api/v1/members/${encodeURIComponent(memberId)}/invite`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

/**
 * Deactivate (suspend or mark as left) an active member (Board/Admin only).
 */
export function deactivateMember(
  token: string,
  memberId: string,
  payload: MemberDeactivatePayload,
): Promise<MemberDeactivateResponse> {
  return apiFetch<MemberDeactivateResponse>(
    `/api/v1/members/${encodeURIComponent(memberId)}/deactivate`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

/**
 * Reactivate a suspended or offboarded member and re-sync Matrix rooms (Board/Admin only).
 */
export function reactivateMember(
  token: string,
  memberId: string,
  payload: MemberReactivatePayload = {},
): Promise<MemberReactivateResponse> {
  return apiFetch<MemberReactivateResponse>(
    `/api/v1/members/${encodeURIComponent(memberId)}/reactivate`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

/**
 * Fetch members currently awaiting approval (PENDING_APPROVAL).
 */
export function fetchPendingMembers(
  token: string,
  divisionId?: string | null,
): Promise<MemberDetail[]> {
  const query = new URLSearchParams();
  if (divisionId && divisionId.trim()) {
    query.set('division_id', divisionId.trim());
  }
  const qs = query.toString();
  const url = qs ? `/api/v1/members/pending?${qs}` : '/api/v1/members/pending';
  return apiFetch<MemberDetail[]>(url, { token });
}

/**
 * Approve a pending self-join member, activate them, and issue a personal invite QR.
 */
export function approvePendingMember(
  token: string,
  memberId: string,
  payload: MemberApprovePayload = { send_email: false },
): Promise<MemberApproveResponse> {
  return apiFetch<MemberApproveResponse>(
    `/api/v1/members/${encodeURIComponent(memberId)}/approve`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

/**
 * Reject a pending self-join member and mark them as LEFT.
 */
export function rejectPendingMember(
  token: string,
  memberId: string,
  payload: MemberRejectPayload = {},
): Promise<MemberDetail> {
  return apiFetch<MemberDetail>(
    `/api/v1/members/${encodeURIComponent(memberId)}/reject`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(payload),
    },
  );
}

/**
 * Bulk-import members from CSV text with dry-run preview or final commit (Board/Admin only).
 */
export function importMembersCsv(
  token: string,
  csvText: string,
  dryRun: boolean,
): Promise<CsvImportSummary> {
  const params = new URLSearchParams({ dry_run: dryRun ? 'true' : 'false' });
  return apiFetch<CsvImportSummary>(`/api/v1/members/import-csv?${params.toString()}`, {
    method: 'POST',
    token,
    body: JSON.stringify({ csv_text: csvText }),
  });
}
