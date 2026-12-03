// Popup: copy the Degree Navigator page in the current tab (what you see, after you logged in yourself)
// and hand it to the Rutgers Major Planner tab. The copy goes into this extension's storage, the
// planner tab opens, and planner.js passes it to that page, which parses it in your browser.
'use strict';

const DEFAULT_SITE = 'https://rutgers-major-planner-merged.onrender.com/';
const $ = (id) => document.getElementById(id);
const api = globalThis.browser || globalThis.chrome;

// Runs inside the Degree Navigator tab (every frame). Keeps the rendered page, minus scripts,
// styles and hidden form fields, which the planner doesn't need.
function capturePage() {
  const c = document.documentElement.cloneNode(true);
  c.querySelectorAll('script,style,noscript,link,input[type=hidden]').forEach((e) => e.remove());
  return { url: location.href, title: document.title, html: c.outerHTML };
}

function isRutgers(url) {
  try { const u = new URL(url); return u.protocol === 'https:' && /(^|\.)rutgers\.edu$/.test(u.hostname); }
  catch { return false; }
}

function say(text, cls = '') { $('status').textContent = text; $('status').className = cls; }

async function init() {
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  const { rmpSite } = await api.storage.local.get('rmpSite');
  const site = rmpSite || DEFAULT_SITE;
  if (!tab || !isRutgers(tab.url || '')) {
    $('where').innerHTML = '';
    $('where').append('Open your audit in ',
      Object.assign(document.createElement('a'), { href: 'https://dn.rutgers.edu/', target: '_blank', textContent: 'Degree Navigator' }),
      ' and log in there, then click this button again.');
    return;
  }
  $('where').textContent = `This tab: ${tab.title || tab.url}. It will be sent to ${new URL(site).host}.`;
  $('send').disabled = false;
  $('send').addEventListener('click', () => send(tab, site));
}

async function send(tab, site) {
  $('send').disabled = true;
  say('Copying the page…');
  try {
    const results = await api.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, func: capturePage });
    const pages = results.map((r) => r.result).filter((p) => p && p.html && isRutgers(p.url));
    if (!pages.length) throw new Error('Nothing to copy on this page.');
    if (/^(cas|idp|login)\./.test(new URL(pages[0].url).hostname)) {
      throw new Error('This is the Rutgers login page. Finish logging in, open your audit, then send it.');
    }
    const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    await api.storage.local.set({ rmpPending: { id, pages, replace: $('fresh').checked, at: Date.now() } });
    const url = new URL(site);
    url.searchParams.set('dn-import', 'extension');
    url.hash = 'record';
    await api.tabs.create({ url: url.href });
    say('Sent. Your classes load in the planner tab.', 'good');
  } catch (e) {
    say(e.message || String(e), 'bad');
    $('send').disabled = false;
  }
}

init();
