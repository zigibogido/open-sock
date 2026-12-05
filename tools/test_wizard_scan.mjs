import fs from 'node:fs'; import vm from 'node:vm';
const src = fs.readFileSync(new URL('../scripts/setup/web/pairing.js', import.meta.url).pathname + '', 'utf8');
const ctx = { window: {}, crypto: globalThis.crypto, TextEncoder, TextDecoder, setTimeout, clearTimeout, Date, console, Uint8Array, Promise, Math, Error, Object, Array, JSON, parseInt, navigator: {} };
vm.createContext(ctx); vm.runInContext(src + '\n;globalThis.__x = { NotifyQueue, scanWifi, frameMessage };', ctx);
const { NotifyQueue, scanWifi, frameMessage } = ctx.__x;
let fails = 0; const ok = (c, m) => { console.log((c ? 'PASS ' : 'FAIL ') + m); if (!c) fails++; };

// 1) stale waiter must not swallow the next item
{ const q = new NotifyQueue(); try { await q.pop(20); } catch {} q.push('A'); ok(await q.pop(50) === 'A', 'timed-out waiter does not eat the next notification'); }

// helper: fake handle whose "device" answers a scan with the given scripted notifications
function handle(script, { sendDelay = 10 } = {}) {
  const q = new NotifyQueue(); const iv = new Uint8Array(16); const key = new Uint8Array(16);
  const session = { deviceSn: 'TESTSERIAL000000', iv, aesKey: key, decryptJson: async (b) => { if (b.length === 0) throw new Error('bad'); return JSON.parse(new TextDecoder().decode(b)); } };
  const write = async () => { let t = sendDelay; for (const item of script) { setTimeout(() => q.push(item), t); t += 15; } };
  return { session, write, queue: q };
}
const chunk = (obj) => frameMessage(new TextEncoder().encode(JSON.stringify(obj)), 0);
const logs = [];

{ const h = handle([chunk({ ssid: 'netA', security: 'WPA2', rssi: -40 }), chunk({ ssid: 'netB', security: 'WPA2', rssi: -60 }), chunk({ scanlist_num: 2 })]);
  const r = await scanWifi(h, 'NZ', { onStep: (m) => logs.push(m) }); ok(r.length === 2 && r[0].ssid === 'netA', 'returns networks and stops at the end marker'); }

{ const h = handle([chunk({ ssid: 'only', security: 'x', rssi: -1 })]); const t = Date.now();
  const r = await scanWifi(h, 'NZ', { idleMs: 300, timeoutMs: 5000, onStep: () => {} });
  ok(r.length === 1 && Date.now() - t < 1500, 'stops after the idle gap when there is no end marker (' + (Date.now() - t) + 'ms)'); }

{ const h = handle([]); const t = Date.now();
  const r = await scanWifi(h, 'NZ', { timeoutMs: 400, onStep: () => {} });
  ok(r.length === 0 && r.stats.received === 0 && Date.now() - t < 1200, 'silent device -> empty result at the deadline, not a hang'); }

{ const bad = new Uint8Array(12); const h = handle([chunk({ ssid: 'x', security: 's', rssi: 0 }), bad, chunk({ scanlist_num: 1 })]);
  const r = await scanWifi(h, 'NZ', { onStep: (m) => logs.push(m) }); ok(r.length === 1, 'an undecodable chunk is skipped, scan continues (' + r.stats.undecodable + ' skipped)'); }

{ const h = handle([chunk({ ssid: 'late', security: 's', rssi: 0 })], { sendDelay: 10 }); h.queue.push(chunk({ ssid: 'STALE', security: 's', rssi: 0 }));
  const r = await scanWifi(h, 'NZ', { idleMs: 200, timeoutMs: 2000, onStep: () => {} }); ok(r.length === 1 && r[0].ssid === 'late', 'stale pre-scan notifications are drained'); }

{ const q = new NotifyQueue(); const session = { deviceSn: 'TESTSERIAL000000', iv: new Uint8Array(16), aesKey: new Uint8Array(16), decryptJson: async () => ({}) };
  const t = Date.now(); let err = null;
  try { await scanWifi({ session, queue: q, write: () => new Promise(() => {}) }, 'NZ', { onStep: () => {} }); } catch (e) { err = e; }
  ok(err && /timed out/.test(err.message) && Date.now() - t < 10000, 'a BLE write that never resolves fails with a clear error (' + (err && err.message) + ')'); }

console.log(fails ? `${fails} FAILED` : 'all scan tests passed'); process.exit(fails ? 1 : 0);
