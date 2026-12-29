import { defineStore } from 'pinia';
import { ref } from 'vue';
import { fetchWellKnownBranding, type ClubBranding } from '../api/client';

export const DEFAULT_BRANDING: ClubBranding = {
  club_name: 'VereinsDraht',
  logo_url: null,
  primary_color: '#1e40af',
  secondary_color: '#0f172a',
  imprint_url: null,
  privacy_url: null,
  gdpr_controller_notice: null,
  enabled_modules: [],
};

const rawBaseUrl = import.meta.env.BASE_URL || '/';
const normalizedBaseUrl = rawBaseUrl.endsWith('/') ? rawBaseUrl : `${rawBaseUrl}/`;

export const DEFAULT_FAVICON_URL = `${normalizedBaseUrl}favicon.svg`;

/**
 * Validates that a favicon URL uses http:, https:, or a safe root-relative path.
 */
export function isSafeFaviconUrl(url: string | null | undefined): boolean {
  if (!url) {
    return false;
  }
  const trimmed = url.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) {
    return false;
  }
  if (trimmed.startsWith('/')) {
    return !trimmed.startsWith('//') && !trimmed.startsWith('/\\');
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

function isSvgUrl(url: string): boolean {
  const pathOnly = url.split(/[?#]/, 1)[0] ?? '';
  return pathOnly.toLowerCase().endsWith('.svg');
}

function applyBrandingToDocument(branding: ClubBranding): void {
  if (typeof document === 'undefined') {
    return;
  }
  document.documentElement.style.setProperty('--brand-primary', branding.primary_color);
  document.documentElement.style.setProperty('--brand-secondary', branding.secondary_color);
  document.title = `${branding.club_name} – Admin`;

  if (!document.head) {
    return;
  }
  let iconLink = document.head.querySelector<HTMLLinkElement>('link[rel="icon"]');
  if (!iconLink) {
    iconLink = document.createElement('link');
    iconLink.rel = 'icon';
    document.head.appendChild(iconLink);
  }

  if (isSafeFaviconUrl(branding.logo_url)) {
    const safeUrl = branding.logo_url!.trim();
    iconLink.href = safeUrl;
    if (isSvgUrl(safeUrl)) {
      iconLink.type = 'image/svg+xml';
    } else {
      iconLink.removeAttribute('type');
    }
  } else {
    iconLink.href = DEFAULT_FAVICON_URL;
    iconLink.type = 'image/svg+xml';
  }
}

function normalizeBranding(payload: Partial<ClubBranding>): ClubBranding {
  return {
    club_name: payload.club_name?.trim() || DEFAULT_BRANDING.club_name,
    logo_url: payload.logo_url ?? DEFAULT_BRANDING.logo_url,
    primary_color: payload.primary_color?.trim() || DEFAULT_BRANDING.primary_color,
    secondary_color: payload.secondary_color?.trim() || DEFAULT_BRANDING.secondary_color,
    imprint_url: payload.imprint_url ?? DEFAULT_BRANDING.imprint_url,
    privacy_url: payload.privacy_url ?? DEFAULT_BRANDING.privacy_url,
    gdpr_controller_notice:
      payload.gdpr_controller_notice ?? DEFAULT_BRANDING.gdpr_controller_notice,
    enabled_modules: Array.isArray(payload.enabled_modules)
      ? payload.enabled_modules
      : [...DEFAULT_BRANDING.enabled_modules],
  };
}

export const useBrandingStore = defineStore('branding', () => {
  const branding = ref<ClubBranding>({ ...DEFAULT_BRANDING });
  const loading = ref(false);
  const loaded = ref(false);
  const error = ref<string | null>(null);

  async function loadBranding(): Promise<void> {
    loading.value = true;
    error.value = null;

    try {
      const fetched = await fetchWellKnownBranding();
      branding.value = normalizeBranding(fetched);
    } catch (err) {
      branding.value = { ...DEFAULT_BRANDING };
      error.value = err instanceof Error ? err.message : 'Failed to load club branding';
    } finally {
      applyBrandingToDocument(branding.value);
      loaded.value = true;
      loading.value = false;
    }
  }

  return {
    branding,
    loading,
    loaded,
    error,
    loadBranding,
  };
});
