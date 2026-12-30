export interface CardTemplateConfig {
  accent_color: string;
  subtitle: string;
  validity_notice: string;
  show_divisions: boolean;
  show_member_id: boolean;
  show_status_badge: boolean;
}

export const DEFAULT_CARD_TEMPLATE: CardTemplateConfig = {
  accent_color: '#1e40af',
  subtitle: 'Digitaler Vereinsausweis',
  validity_notice: 'Offline prüfbar via Ed25519 / did:web · Nur gültig bei aktiver Mitgliedschaft.',
  show_divisions: true,
  show_member_id: true,
  show_status_badge: true,
};

async function parseJsonOrThrow<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = `Anfrage fehlgeschlagen (HTTP ${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (typeof body.detail === 'string' && body.detail.trim()) {
        detail = body.detail;
      }
    } catch {
      // Keep fallback message
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export async function fetchCardTemplate(accessToken: string): Promise<CardTemplateConfig> {
  const response = await fetch('/api/v1/member-card/template', {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${accessToken}`,
      Accept: 'application/json',
    },
  });
  return parseJsonOrThrow<CardTemplateConfig>(response);
}

export async function updateCardTemplate(
  accessToken: string,
  payload: CardTemplateConfig,
): Promise<CardTemplateConfig> {
  const response = await fetch('/api/v1/member-card/template', {
    method: 'PUT',
    headers: {
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<CardTemplateConfig>(response);
}
