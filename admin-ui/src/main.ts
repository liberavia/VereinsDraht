import { createPinia } from 'pinia';
import { createApp, defineComponent, h } from 'vue';
import { createRouter, createWebHistory } from 'vue-router';
import App from './App.vue';
import { useBrandingStore } from './stores/branding';
import './style.css';

const HomePlaceholder = defineComponent({
  name: 'HomePlaceholder',
  setup() {
    const brandingStore = useBrandingStore();

    return () => {
      const { club_name, enabled_modules } = brandingStore.branding;

      return h(
        'section',
        { class: 'rounded-xl border border-slate-200 bg-white p-6 shadow-sm' },
        [
          h(
            'h1',
            { class: 'text-2xl font-bold text-[var(--brand-secondary)]' },
            `${club_name} Admin`,
          ),
          h(
            'p',
            { class: 'mt-2 text-sm text-slate-600' },
            brandingStore.loading
              ? 'Vereins-Branding wird geladen…'
              : 'Grundgerüst bereit. Wählen Sie ein Modul zur Verwaltung.',
          ),
          enabled_modules.length > 0
            ? h(
                'div',
                { class: 'mt-4 flex flex-wrap gap-2' },
                enabled_modules.map((mod) =>
                  h(
                    'span',
                    {
                      key: mod,
                      class:
                        'rounded-md bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700',
                    },
                    mod,
                  ),
                ),
              )
            : null,
        ],
      );
    };
  },
});

const router = createRouter({
  history: createWebHistory('/admin/'),
  routes: [
    {
      path: '/',
      name: 'home',
      component: HomePlaceholder,
    },
  ],
});

const app = createApp(App);
app.use(createPinia());
app.use(router);
app.mount('#app');
