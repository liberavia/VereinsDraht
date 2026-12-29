import { ApiError, apiFetch, type ClubBranding } from './client';

export type AuditActorType = 'user' | 'admin' | 'mcp_token' | 'webhook' | 'system';

export interface AuditLogEntry {
  id: number;
  timestamp: string;
  actor_id: string;
  actor_type: AuditActorType;
  action: string;
  target_resource: string;
  metadata_diff: Record<string, unknown>;
  prev_hash: string;
  entry_hash: string;
}

export interface AuditLogListResponse {
  items: AuditLogEntry[];
  total: number;
  limit: number;
  offset: number;
}

export interface AuditVerificationResponse {
  valid: boolean;
  checked_entries: number;
  broken_entry_id: number | null;
  reason: string | null;
}

export interface AuditLogFilterParams {
  action?: string;
  actor_type?: AuditActorType | '';
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}

export interface AuditExportResult {
  content: string;
  filename: string;
  mimeType: string;
}

export interface BrandingSettingsResponse extends ClubBranding {
  matrix_homeserver_url: string;
  companion_api_url: string;
}

export interface BrandingUpdatePayload {
  club_name: string;
  logo_url: string | null;
  primary_color: string;
  secondary_color: string;
  matrix_homeserver_url?: string | null;
  companion_api_url?: string | null;
  imprint_url: string | null;
  privacy_url: string | null;
  gdpr_controller_notice: string | null;
  enabled_modules: string[];
}

export interface SystemHealthResponse {
  status: 'ok' | 'degraded';
  version: string;
  database: 'ok' | 'error';
}

function buildAuditQueryParams(
  filters: AuditLogFilterParams,
  includePagination: boolean,
): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.action?.trim()) {
    params.set('action', filters.action.trim());
  }
  if (filters.actor_type) {
    params.set('actor_type', filters.actor_type);
  }
  if (filters.from?.trim()) {
    params.set('from', filters.from.trim());
  }
  if (filters.to?.trim()) {
    params.set('to', filters.to.trim());
  }
  if (includePagination) {
    if (filters.limit !== undefined) {
      params.set('limit', String(filters.limit));
    }
    if (filters.offset !== undefined) {
      params.set('offset', String(filters.offset));
    }
  }
  return params;
}

function extractFilename(contentDisposition: string | null | undefined, fallback: string): string {
  if (!contentDisposition) {
    return fallback;
  }
  const match = /filename="?([^";]+)"?/i.exec(contentDisposition);
  return match?.[1]?.trim() || fallback;
}

/**
 * Fetch paginated audit log entries with optional filter parameters.
 */
export function fetchAuditLogs(
  token: string,
  filters: AuditLogFilterParams = {},
): Promise<AuditLogListResponse> {
  const params = buildAuditQueryParams(filters, true);
  const query = params.toString();
  const url = query ? `/api/v1/audit-logs?${query}` : '/api/v1/audit-logs';
  return apiFetch<AuditLogListResponse>(url, { token });
}

/**
 * Verify cryptographic hash-chain integrity across all audit log entries.
 */
export function verifyAuditChain(token: string): Promise<AuditVerificationResponse> {
  return apiFetch<AuditVerificationResponse>('/api/v1/audit-logs/verify', { token });
}

/**
 * Export filtered audit log entries as JSON or CSV using authenticated fetch.
 */
export async function exportAuditLogs(
  token: string,
  format: 'json' | 'csv',
  filters: Omit<AuditLogFilterParams, 'limit' | 'offset'> = {},
): Promise<AuditExportResult> {
  const params = buildAuditQueryParams(filters, false);
  params.set('format', format);

  const headers = new Headers();
  headers.set('Authorization', `Bearer ${token}`);
  headers.set('Accept', format === 'csv' ? 'text/csv' : 'application/json');

  const url = `/api/v1/audit-logs/export?${params.toString()}`;
  const response = await fetch(url, { headers });

  if (!response.ok) {
    let message = `Request to ${url} failed with status ${response.status}`;
    try {
      const errorBody = (await response.json()) as { detail?: unknown };
      if (typeof errorBody?.detail === 'string' && errorBody.detail.trim()) {
        message = errorBody.detail;
      }
    } catch {
      // Ignore non-JSON error responses
    }
    throw new ApiError(message, response.status);
  }

  const defaultMime = format === 'csv' ? 'text/csv; charset=utf-8' : 'application/json';
  const mimeType = response.headers?.get('content-type') || defaultMime;
  const filename = extractFilename(
    response.headers?.get('content-disposition'),
    `audit-logs.${format}`,
  );
  const content =
    typeof response.text === 'function'
      ? await response.text()
      : JSON.stringify(await response.json(), null, 2);

  return { content, filename, mimeType };
}

/**
 * Fetch current club branding and legal settings.
 */
export function fetchBrandingSettings(token: string): Promise<BrandingSettingsResponse> {
  return apiFetch<BrandingSettingsResponse>('/api/v1/settings/branding', { token });
}

/**
 * Update singleton club branding and legal settings.
 */
export function updateBrandingSettings(
  token: string,
  payload: BrandingUpdatePayload,
): Promise<BrandingSettingsResponse> {
  return apiFetch<BrandingSettingsResponse>('/api/v1/settings/branding', {
    method: 'PUT',
    token,
    body: JSON.stringify(payload),
  });
}

/**
 * Fetch backend liveness and PostgreSQL database readiness from /healthz.
 * Handles both HTTP 200 (ok) and HTTP 503 (degraded) JSON payloads.
 */
export async function fetchSystemHealth(): Promise<SystemHealthResponse> {
  const response = await fetch('/healthz', {
    headers: { Accept: 'application/json' },
  });

  if (response.status === 200 || response.status === 503) {
    try {
      const payload = (await response.json()) as Partial<SystemHealthResponse>;
      if (
        (payload.status === 'ok' || payload.status === 'degraded') &&
        typeof payload.version === 'string' &&
        (payload.database === 'ok' || payload.database === 'error')
      ) {
        return {
          status: payload.status,
          version: payload.version,
          database: payload.database,
        };
      }
    } catch {
      // Fall through to ApiError if payload is not valid JSON
    }
  }

  throw new ApiError(
    `Systemstatus konnte nicht geladen werden (HTTP ${response.status}).`,
    response.status,
  );
}
