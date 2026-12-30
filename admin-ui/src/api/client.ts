export interface ClubBranding {
  club_name: string;
  logo_url: string | null;
  primary_color: string;
  secondary_color: string;
  imprint_url: string | null;
  privacy_url: string | null;
  gdpr_controller_notice: string | null;
  enabled_modules: string[];
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export interface ApiFetchOptions extends RequestInit {
  token?: string | null;
}

/**
 * Typed fetch wrapper for backend API and well-known endpoints.
 */
export async function apiFetch<T>(url: string, options: ApiFetchOptions = {}): Promise<T> {
  const { token, ...fetchOptions } = options;
  const headers = new Headers(fetchOptions.headers);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (
    fetchOptions.body !== undefined &&
    !(fetchOptions.body instanceof FormData) &&
    !headers.has('Content-Type')
  ) {
    headers.set('Content-Type', 'application/json');
  }
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const response = await fetch(url, {
    ...fetchOptions,
    headers,
  });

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

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

/**
 * Fetch runtime club branding and legal metadata from /.well-known/vereinsdraht.json.
 */
export function fetchWellKnownBranding(): Promise<ClubBranding> {
  return apiFetch<ClubBranding>('/.well-known/vereinsdraht.json');
}
