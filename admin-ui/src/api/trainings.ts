import { apiFetch } from './client';

export interface Division {
  id: string;
  slug: string;
  name: string;
  matrix_space_id: string | null;
  announcements_room_id: string | null;
  team_chat_room_id: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface Facility {
  id: string;
  name: string;
  address: string;
  hall_section: string | null;
  geo_lat: number | null;
  geo_lng: number | null;
  maps_url: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface FacilityCreatePayload {
  name: string;
  address: string;
  hall_section?: string | null;
  geo_lat?: number | null;
  geo_lng?: number | null;
  maps_url?: string | null;
  notes?: string | null;
}

export type FacilityUpdatePayload = Partial<FacilityCreatePayload>;

export interface TrainingSeries {
  id: string;
  division_id: string;
  facility_id: string | null;
  title: string;
  weekday: number;
  start_time: string;
  end_time: string;
  lead_time_hours: number;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export interface TrainingSeriesCreatePayload {
  division_id: string;
  facility_id?: string | null;
  title: string;
  weekday: number;
  start_time: string;
  end_time: string;
  lead_time_hours: number;
  active: boolean;
}

export interface TrainingSeriesUpdatePayload {
  facility_id?: string | null;
  title?: string;
  weekday?: number;
  start_time?: string;
  end_time?: string;
  lead_time_hours?: number;
  active?: boolean;
}

export interface TrainingSession {
  id: string;
  series_id: string | null;
  division_id: string;
  facility_id: string | null;
  title: string;
  starts_at: string;
  ends_at: string;
  cancelled: boolean;
  yes_count: number;
  no_count: number;
  maybe_count: number;
  created_at: string;
  updated_at: string;
}

export interface TrainingSessionGeneratePayload {
  horizon_days: number;
  division_id?: string | null;
}

export interface TrainingSessionGenerateResponse {
  created_count: number;
  sessions: TrainingSession[];
}

export type RsvpStatus = 'YES' | 'NO' | 'MAYBE';

export interface RsvpEntry {
  member_id: string;
  display_name: string;
  status: RsvpStatus;
  note: string | null;
  updated_at: string;
}

export interface SessionRsvpSummary {
  session_id: string;
  title: string;
  starts_at: string;
  ends_at: string;
  yes_count: number;
  no_count: number;
  maybe_count: number;
  total_responses: number;
  entries: RsvpEntry[];
}

function withDivisionQuery(baseUrl: string, divisionId?: string | null): string {
  if (!divisionId) {
    return baseUrl;
  }
  const params = new URLSearchParams({ division_id: divisionId });
  return `${baseUrl}?${params.toString()}`;
}

/**
 * Fetch divisions visible to the authenticated user.
 */
export function fetchDivisions(token: string): Promise<Division[]> {
  return apiFetch<Division[]>('/api/v1/divisions', { token });
}

/**
 * Fetch all configured training facilities.
 */
export function fetchFacilities(token: string): Promise<Facility[]> {
  return apiFetch<Facility[]>('/api/v1/facilities', { token });
}

/**
 * Create a new training facility.
 */
export function createFacility(
  token: string,
  payload: FacilityCreatePayload,
): Promise<Facility> {
  return apiFetch<Facility>('/api/v1/facilities', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Partially update an existing training facility.
 */
export function updateFacility(
  token: string,
  facilityId: string,
  payload: FacilityUpdatePayload,
): Promise<Facility> {
  return apiFetch<Facility>(`/api/v1/facilities/${encodeURIComponent(facilityId)}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Delete a training facility (returns 204 No Content).
 */
export function deleteFacility(token: string, facilityId: string): Promise<void> {
  return apiFetch<void>(`/api/v1/facilities/${encodeURIComponent(facilityId)}`, {
    method: 'DELETE',
    token,
  });
}

/**
 * Fetch recurring training series, optionally filtered by division ID.
 */
export function fetchTrainingSeries(
  token: string,
  divisionId?: string | null,
): Promise<TrainingSeries[]> {
  return apiFetch<TrainingSeries[]>(withDivisionQuery('/api/v1/trainings/series', divisionId), {
    token,
  });
}

/**
 * Create a recurring weekly training series.
 */
export function createTrainingSeries(
  token: string,
  payload: TrainingSeriesCreatePayload,
): Promise<TrainingSeries> {
  return apiFetch<TrainingSeries>('/api/v1/trainings/series', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Update an existing recurring training series.
 */
export function updateTrainingSeries(
  token: string,
  seriesId: string,
  payload: TrainingSeriesUpdatePayload,
): Promise<TrainingSeries> {
  return apiFetch<TrainingSeries>(`/api/v1/trainings/series/${encodeURIComponent(seriesId)}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Materialize upcoming training sessions idempotently.
 */
export function generateTrainingSessions(
  token: string,
  payload: TrainingSessionGeneratePayload,
): Promise<TrainingSessionGenerateResponse> {
  return apiFetch<TrainingSessionGenerateResponse>('/api/v1/trainings/series/generate', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Fetch upcoming training sessions with live RSVP counts.
 */
export function fetchTrainingSessions(
  token: string,
  divisionId?: string | null,
): Promise<TrainingSession[]> {
  return apiFetch<TrainingSession[]>(withDivisionQuery('/api/v1/trainings/sessions', divisionId), {
    token,
  });
}

/**
 * Fetch detailed RSVP responses for a specific training session.
 */
export function fetchSessionRsvps(token: string, sessionId: string): Promise<SessionRsvpSummary> {
  return apiFetch<SessionRsvpSummary>(
    `/api/v1/trainings/sessions/${encodeURIComponent(sessionId)}/rsvps`,
    { token },
  );
}
