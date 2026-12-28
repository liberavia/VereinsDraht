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

/**
 * Typed fetch wrapper for backend API and well-known endpoints.
 */
export async function apiFetch<T>(url: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (
    options.body !== undefined &&
    !(options.body instanceof FormData) &&
    !headers.has('Content-Type')
  ) {
    headers.set('Content-Type', 'application/json');
  }

  const response = await fetch(url, {
    ...options,
    headers,
  });

  if (!response.ok) {
    throw new ApiError(
      `Request to ${url} failed with status ${response.status}`,
      response.status,
    );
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
