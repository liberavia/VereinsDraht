import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CsvImportModal from '../components/CsvImportModal.vue';
import QrPosterModal from '../components/QrPosterModal.vue';

describe('Modal desktop viewport scroll & QrPosterModal behavior', () => {
  let pinia: Pinia;

  beforeEach(() => {
    pinia = createPinia();
    setActivePinia(pinia);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('uses items-start without sm:items-center/items-center and my-auto on QrPosterModal dialog wrapper', () => {
    const wrapper = mount(QrPosterModal, {
      global: { plugins: [pinia] },
      props: {
        open: true,
        title: 'Abteilung Turnen',
        subtitle: 'Abteilungs-Beitritt per QR-Code',
        joinUrl: 'https://app.vereinsdraht.de/join/turnen-123',
        kind: 'division',
      },
    });

    const backdrop = wrapper.get('[data-testid="qr-poster-modal"]');
    const backdropClasses = backdrop.classes();
    expect(backdropClasses).toContain('overflow-y-auto');
    expect(backdropClasses).toContain('items-start');
    expect(backdropClasses).not.toContain('sm:items-center');
    expect(backdropClasses).not.toContain('items-center');
    expect(backdropClasses).toContain('print:static');
    expect(backdropClasses).toContain('print:overflow-visible');

    const dialogWrapper = backdrop.element.firstElementChild;
    expect(dialogWrapper).not.toBeNull();
    const dialogClasses = Array.from(dialogWrapper!.classList);
    expect(dialogClasses).toContain('my-auto');
    expect(dialogClasses).toContain('print:my-0');

    wrapper.unmount();
  });

  it('uses items-start without sm:items-center/items-center and my-auto on CsvImportModal dialog wrapper', () => {
    const wrapper = mount(CsvImportModal, {
      global: { plugins: [pinia] },
      props: {
        open: true,
      },
    });

    const backdrop = wrapper.get('[data-testid="csv-import-modal"]');
    const backdropClasses = backdrop.classes();
    expect(backdropClasses).toContain('overflow-y-auto');
    expect(backdropClasses).toContain('items-start');
    expect(backdropClasses).not.toContain('sm:items-center');
    expect(backdropClasses).not.toContain('items-center');

    const dialogWrapper = backdrop.element.firstElementChild;
    expect(dialogWrapper).not.toBeNull();
    expect(Array.from(dialogWrapper!.classList)).toContain('my-auto');

    wrapper.unmount();
  });

  it('renders qr-poster-sheet and qr-code-svg, triggers window.print() on print click, and closes on Escape', async () => {
    const printSpy = vi.fn();
    vi.stubGlobal('print', printSpy);

    const wrapper = mount(QrPosterModal, {
      global: { plugins: [pinia] },
      props: {
        open: true,
        title: 'Max Mustermann',
        joinUrl: 'https://app.vereinsdraht.de/invite/token-abc',
        kind: 'personal',
      },
    });

    const sheet = wrapper.get('[data-testid="qr-poster-sheet"]');
    expect(sheet.text()).toContain('Max Mustermann');
    expect(sheet.get('[data-testid="qr-join-url"]').text()).toBe(
      'https://app.vereinsdraht.de/invite/token-abc',
    );

    const svg = wrapper.get('[data-testid="qr-code-svg"]');
    expect(svg.attributes('viewBox')).toBe('0 0 29 29');
    expect(svg.findAll('rect').length).toBeGreaterThan(50);

    await wrapper.get('[data-testid="qr-print-btn"]').trigger('click');
    expect(printSpy).toHaveBeenCalledTimes(1);

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toEqual([[]]);

    wrapper.unmount();
  });
});
