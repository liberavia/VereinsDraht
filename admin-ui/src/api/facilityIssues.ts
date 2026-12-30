import { apiFetch } from './client';

export type FacilityIssueStatus = 'OPEN' | 'REPORTED_TO_MUNICIPALITY' | 'RESOLVED';

export type FacilityIssueCategory =
  | 'EQUIPMENT'
  | 'CLEANLINESS'
  | 'SAFETY'
  | 'LIGHTING_HEATING'
  | 'ACCESS'
  | 'OTHER';

export interface FacilityIssueItem {
  id: string;
  facility_id: string;
  facility_name: string;
  facility_hall_section: string | null;
  reported_by_member_id: string | null;
  reported_by_name: string | null;
  category: FacilityIssueCategory;
  title: string;
  description: string;
  status: FacilityIssueStatus;
  municipality_reference: string | null;
  resolution_note: string | null;
  has_photo: boolean;
  photo_mime_type: string | null;
  photo_base64: string | null;
  matrix_event_id: string | null;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface FacilityIssueCreatePayload {
  facility_id: string;
  category: FacilityIssueCategory;
  title: string;
  description: string;
  photo_mime_type?: string | null;
  photo_base64?: string | null;
}

export interface FacilityIssueUpdatePayload {
  status?: FacilityIssueStatus;
  category?: FacilityIssueCategory;
  title?: string;
  description?: string;
  municipality_reference?: string | null;
  resolution_note?: string | null;
}

export interface FacilityIssueFilters {
  facility_id?: string;
  status?: FacilityIssueStatus | '';
  category?: FacilityIssueCategory | '';
}

export const ISSUE_CATEGORY_LABELS: Record<FacilityIssueCategory, string> = {
  EQUIPMENT: 'Geräte / Ausstattung',
  CLEANLINESS: 'Sauberkeit',
  SAFETY: 'Sicherheit',
  LIGHTING_HEATING: 'Licht / Heizung',
  ACCESS: 'Zugang / Schlüssel',
  OTHER: 'Sonstiges',
};

export const ISSUE_STATUS_LABELS: Record<FacilityIssueStatus, string> = {
  OPEN: 'Offen',
  REPORTED_TO_MUNICIPALITY: 'An Sportamt gemeldet',
  RESOLVED: 'Behoben',
};

function buildQuery(filters?: FacilityIssueFilters): string {
  const params = new URLSearchParams();
  if (filters?.facility_id) {
    params.set('facility_id', filters.facility_id);
  }
  if (filters?.status) {
    params.set('status', filters.status);
  }
  if (filters?.category) {
    params.set('category', filters.category);
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

export function fetchFacilityIssues(
  token: string,
  filters?: FacilityIssueFilters,
): Promise<FacilityIssueItem[]> {
  return apiFetch<FacilityIssueItem[]>(`/api/v1/facility-issues${buildQuery(filters)}`, {
    method: 'GET',
    token,
  });
}

export function createFacilityIssue(
  token: string,
  payload: FacilityIssueCreatePayload,
): Promise<FacilityIssueItem> {
  return apiFetch<FacilityIssueItem>('/api/v1/facility-issues', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

export function updateFacilityIssue(
  token: string,
  issueId: string,
  payload: FacilityIssueUpdatePayload,
): Promise<FacilityIssueItem> {
  return apiFetch<FacilityIssueItem>(`/api/v1/facility-issues/${encodeURIComponent(issueId)}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(payload),
  });
}

export async function downloadFacilityIssuesCsv(
  token: string,
  filters?: FacilityIssueFilters,
): Promise<string> {
  const params = new URLSearchParams();
  params.set('format', 'csv');
  if (filters?.facility_id) {
    params.set('facility_id', filters.facility_id);
  }
  if (filters?.status) {
    params.set('status', filters.status);
  }

  const response = await fetch(`/api/v1/facility-issues/export?${params.toString()}`, {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'text/csv',
    },
  });
  if (!response.ok) {
    throw new Error(`Sportamt-Export fehlgeschlagen (HTTP ${response.status}).`);
  }
  return response.text();
}
