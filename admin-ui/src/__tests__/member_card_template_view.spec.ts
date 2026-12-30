import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ACCESS_TOKEN_STORAGE_KEY } from '../stores/auth';
import MemberCardTemplateView from '../views/MemberCardTemplateView.vue';

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

describe('MemberCardTemplateView (#57)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, 'board-token');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('loads template, updates live preview, and persists validated card_template via PUT', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === '/api/v1/member-card/template' && init?.method === 'GET') {
        return jsonResponse({
          accent_color: '#1e40af',
          subtitle: 'Digitaler Vereinsausweis',
          validity_notice: 'Gültig bei aktiver Mitgliedschaft.',
          show_divisions: true,
          show_member_id: true,
          show_status_badge: true,
        });
      }
      if (url === '/api/v1/member-card/template' && init?.method === 'PUT') {
        const parsed = JSON.parse(String(init.body));
        return jsonResponse(parsed);
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(MemberCardTemplateView);
    await flushPromises();

    expect(wrapper.get('[data-testid="preview-subtitle"]').text()).toBe('Digitaler Vereinsausweis');
    expect(wrapper.find('[data-testid="preview-divisions"]').exists()).toBe(true);

    await wrapper.get('[data-testid="card-accent-input"]').setValue('#0f766e');
    await wrapper.get('[data-testid="card-subtitle-input"]').setValue('TSV Mitgliedsausweis 2027');
    await wrapper.get('[data-testid="toggle-show-divisions"]').setValue(false);
    await wrapper.get('[data-testid="card-template-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.find('[data-testid="preview-divisions"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="preview-subtitle"]').text()).toBe(
      'TSV Mitgliedsausweis 2027',
    );
    expect(wrapper.get('[data-testid="card-template-success"]').text()).toContain('gespeichert');

    const putCall = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT');
    expect(putCall).toBeDefined();
    expect(JSON.parse(String(putCall?.[1]?.body))).toMatchObject({
      accent_color: '#0f766e',
      subtitle: 'TSV Mitgliedsausweis 2027',
      show_divisions: false,
    });
  });

  it('rejects invalid hex colors before sending PUT request', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        accent_color: '#1e40af',
        subtitle: 'Digitaler Vereinsausweis',
        validity_notice: 'Gültig.',
        show_divisions: true,
        show_member_id: true,
        show_status_badge: true,
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const wrapper = mount(MemberCardTemplateView);
    await flushPromises();

    await wrapper.get('[data-testid="card-accent-input"]').setValue('not-a-hex');
    await wrapper.get('[data-testid="card-template-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.get('[data-testid="card-template-error"]').text()).toContain('Hex-Code');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
