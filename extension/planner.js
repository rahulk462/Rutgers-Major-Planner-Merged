// Runs on Rutgers Major Planner pages. Hands a Degree Navigator page captured by the popup to the
// planner page (window.postMessage to this same tab only), and remembers which planner site you use.
'use strict';
(function () {
  const api = globalThis.browser || globalThis.chrome;
  const ORIGIN = location.origin;
  const MAX_AGE = 10 * 60 * 1000;                 // a capture older than 10 minutes is dropped
  if (!document.getElementById('record')) return; // only the home page's "Your classes" panel imports

  async function deliver() {
    const { rmpPending } = await api.storage.local.get('rmpPending');
    if (!rmpPending) return;
    if (Date.now() - (rmpPending.at || 0) > MAX_AGE) { await api.storage.local.remove('rmpPending'); return; }
    window.postMessage({ type: 'rmp-dn-import', via: 'extension', id: rmpPending.id,
      pages: rmpPending.pages, replace: !!rmpPending.replace }, ORIGIN);
  }

  window.addEventListener('message', async (ev) => {
    if (ev.source !== window || ev.origin !== ORIGIN || !ev.data) return;
    const d = ev.data;
    if (d.type === 'rmp-dn-ready') {
      if (typeof d.site === 'string' && d.site.startsWith(ORIGIN + '/')) await api.storage.local.set({ rmpSite: d.site });
      window.postMessage({ type: 'rmp-extension', version: api.runtime.getManifest().version }, ORIGIN);
      deliver();
    } else if (d.type === 'rmp-dn-received') {
      const { rmpPending } = await api.storage.local.get('rmpPending');
      if (rmpPending && rmpPending.id === d.id) await api.storage.local.remove('rmpPending');
    }
  });
  // In case the page said it was ready before this script loaded.
  window.postMessage({ type: 'rmp-extension', version: api.runtime.getManifest().version }, ORIGIN);
  deliver();
})();
