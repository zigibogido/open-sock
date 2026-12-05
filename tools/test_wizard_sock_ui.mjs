// Drives the wizard page's inline script against a fake DOM + scripted fetch:
// the sock step must stay locked until the base is online, then scan/bind/
// confirm. No browser needed. Run: node tools/test_wizard_sock_ui.mjs
import fs from 'node:fs'; import vm from 'node:vm';
const html = fs.readFileSync(new URL('../scripts/setup/web/index.html', import.meta.url), 'utf8');
const inline = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join('\n');

const els = new Map();
function el(id) {
  if (!els.has(id)) {
    const e = { id, style: {}, children: [], handlers: {}, textContent: '', innerHTML: '', value: '', disabled: false, className: '', type: 'text',
      addEventListener(t, f) { (this.handlers[t] ||= []).push(f); }, appendChild(c) { this.children.push(c); },
      setAttribute() {}, getAttribute() { return null; }, focus() {} };
    els.set(id, e);
  }
  return els.get(id);
}
const click = async (id) => { for (const f of el(id).handlers.click || []) await f({}); };

let script = [];           // scripted fetch responses by url prefix
const fetched = [];
const fetchFn = async (url, opts) => {
  fetched.push(url);
  const i = script.findIndex((s) => url.startsWith(s.url));
  if (i < 0) throw new Error('unscripted fetch ' + url);
  const s = script[i]; if (!s.keep) script.splice(i, 1);
  return { json: async () => s.body };
};
const ctx = { window: { isSecureContext: true }, navigator: { bluetooth: {}, language: 'en-NZ' }, location: { hostname: 'wiz.example', protocol: 'https:' },
  document: { getElementById: el, createElement: () => ({ style: {}, children: [], handlers: {}, appendChild(c) { this.children.push(c); }, addEventListener(t, f) { (this.handlers[t] ||= []).push(f); }, textContent: '' }) },
  EufyPairing: {}, fetch: fetchFn, console, Promise, Date, Math, JSON, Error, Array, Object, String, setTimeout: (f) => setTimeout(f, 0), clearTimeout, BarcodeDetector: undefined };
ctx.globalThis = ctx; vm.createContext(ctx); vm.runInContext(inline, ctx);

let fails = 0; const ok = (c, m) => { console.log((c ? 'PASS ' : 'FAIL ') + m); if (!c) fails++; };
const sockBtn = el('sock-btn');

// --- the step is locked until the base is online
script = [{ url: '/api/base-status', body: { ok: true, paired: true, reachable: false, dashboard_port: 8420 } },
          { url: '/api/base-status', body: { ok: true, paired: true, reachable: false, dashboard_port: 8420 } },
          { url: '/api/base-status', body: { ok: true, paired: true, reachable: true, dashboard_port: 9000 } }];
const started = ctx.startSockStep();
ok(sockBtn.disabled === true && el('step-sock').style.display === 'block', 'sock step opens locked');
await started;
ok(sockBtn.disabled === false && /online/.test(el('sock-wait').textContent), 'unlocks only after the base answers (3rd poll): ' + fetched.filter((u) => u.includes('base-status')).length + ' polls');

// --- single sock: scan -> bind -> telemetry
fetched.length = 0;
script = [{ url: '/api/sock/scan', body: { ok: true, socks: [{ name: 'eufy Baby Sock AAAA', rssi: -20 }] } },
          { url: '/api/sock/bind', body: { ok: true, sent: true, name: 'eufy Baby Sock AAAA' } },
          { url: '/api/sock/status', body: { ok: true, connected: false } },
          { url: '/api/sock/status', body: { ok: true, connected: true } }];
await click('sock-btn');
ok(fetched.join(',') === '/api/sock/scan,/api/sock/bind,/api/sock/status,/api/sock/status', 'scan, bind, then polls telemetry until connected: ' + fetched.join(' '));
ok(/Sock connected/.test(el('sock-status').innerHTML) && el('sock-status').innerHTML.includes('http://wiz.example:9000/'), 'success message links to the dashboard on the reported port');
ok(sockBtn.disabled === false, 'button re-enabled afterwards');

// --- two socks: shows a picker, bind only after a pick
fetched.length = 0; el('socks').children.length = 0;
const made = [];
ctx.document.createElement = () => { const li = { style: {}, children: [], handlers: {}, appendChild(c) { this.children.push(c); }, addEventListener(t, f) { (this.handlers[t] ||= []).push(f); }, textContent: '' }; made.push(li); return li; };
script = [{ url: '/api/sock/scan', body: { ok: true, socks: [{ name: 'Sock B', rssi: -20 }, { name: 'Sock A', rssi: -70 }] } }];
await click('sock-btn');
ok(!fetched.includes('/api/sock/bind') && made.filter((m) => m.handlers.click).length === 2, 'two socks -> picker shown, nothing bound yet');
script = [{ url: '/api/sock/bind', body: { ok: true, sent: true, name: 'Sock A' } }, { url: '/api/sock/status', body: { ok: true, connected: true } }];
await made.find((m) => m.textContent === 'Sock A').handlers.click[0]();
ok(/Sock connected/.test(el('sock-status').innerHTML), 'picking a sock binds that one');

// --- errors surface in the status line, not as an unhandled rejection
script = [{ url: '/api/sock/scan', body: { ok: true, socks: [] } }]; await click('sock-btn');
ok(/no sock found/.test(el('sock-status').textContent) && el('sock-status').className.includes('err'), 'no sock in range -> clear error');
script = [{ url: '/api/sock/scan', body: { ok: false, error: 'client failed' } }]; await click('sock-btn');
ok(/client failed/.test(el('sock-status').textContent), 'server error shown');
script = [{ url: '/api/sock/scan', body: { ok: true, socks: [{ name: 'S', rssi: 0 }] } }, { url: '/api/sock/bind', body: { ok: true, sent: true, name: 'S' } },
          ...Array(5).fill({ url: '/api/sock/status', body: { ok: true, connected: false } })];
await click('sock-btn');
ok(/didn't connect/.test(el('sock-status').textContent), 'never-connects -> told to re-seat and retry after 5 checks');

// --- password toggle
const psk = el('psk'); psk.type = 'password'; await click('psk-toggle');
ok(psk.type === 'text' && el('psk-toggle').textContent === 'Hide', 'toggle shows the password');
await click('psk-toggle'); ok(psk.type === 'password' && el('psk-toggle').textContent === 'Show', 'toggle hides it again');

console.log(fails ? `${fails} FAILED` : 'all wizard UI tests passed'); process.exit(fails ? 1 : 0);
