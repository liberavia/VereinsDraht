import { apiFetch } from './client';

export type DivisionRole = 'board' | 'division_head' | 'coach' | 'member';

export interface AuthMeDivision {
  division_id: string;
  slug: string;
  name: string;
  role: DivisionRole;
}

export interface AuthMeResponse {
  id: string;
  display_name: string;
  email: string;
  matrix_user_id: string | null;
  is_system_admin: boolean;
  status: string;
  divisions: AuthMeDivision[];
}

export interface MagicLinkAcceptedResponse {
  detail: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface QrLoginStartResponse {
  challenge_id: string;
  qr_token: string;
  qr_payload: string;
  expires_at: string;
}

export interface QrLoginStatusResponse {
  status: 'pending' | 'approved' | 'expired';
  access_token: string | null;
  token_type: string | null;
  expires_at: string | null;
}

/**
 * Request a single-use Magic-Link login email.
 */
export function requestMagicLink(email: string): Promise<MagicLinkAcceptedResponse> {
  return apiFetch<MagicLinkAcceptedResponse>('/api/v1/auth/magic-link', {
    method: 'POST',
    body: JSON.stringify({ email }),
  });
}

/**
 * Verify a Magic-Link token and exchange it for a Bearer session token.
 */
export function verifyMagicLink(token: string): Promise<TokenResponse> {
  return apiFetch<TokenResponse>('/api/v1/auth/magic-link/verify', {
    method: 'POST',
    body: JSON.stringify({ token }),
  });
}

/**
 * Start a short-lived QR-code login challenge.
 */
export function startQrLogin(): Promise<QrLoginStartResponse> {
  return apiFetch<QrLoginStartResponse>('/api/v1/auth/qr/start', {
    method: 'POST',
  });
}

/**
 * Poll the status of a pending QR-code login challenge.
 */
export function pollQrLoginStatus(qrToken: string): Promise<QrLoginStatusResponse> {
  return apiFetch<QrLoginStatusResponse>(
    `/api/v1/auth/qr/status/${encodeURIComponent(qrToken)}`,
  );
}

/**
 * Fetch the authenticated member profile and division roles.
 */
export function fetchAuthMe(accessToken: string): Promise<AuthMeResponse> {
  return apiFetch<AuthMeResponse>('/api/v1/auth/me', {
    token: accessToken,
  });
}

/**
 * Revoke the current Bearer session token on the backend.
 */
export function logoutSession(accessToken: string): Promise<void> {
  return apiFetch<void>('/api/v1/auth/logout', {
    method: 'POST',
    token: accessToken,
  });
}
