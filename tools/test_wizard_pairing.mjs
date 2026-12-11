// finishPairing: stays connected after the last write, logs the base's replies without values.
import { readFileSync } from 'node:fs';
import assert from 'node:assert';

const code = readFileSync(new URL('../scripts/setup/web/pairing.js', import.meta.url), 'utf8');
const window = {};
let now = 0;
const { api, frameMessage } = new Function('window', 'setTimeout', 'clearTimeout', 'Date',
  code + '\nreturn { api: window.EufyPairing, frameMessage };')(
  window, (fn, ms) => { now += ms; queueMicrotask(fn); }, () => {}, { now: () => now });
const finish = api.finishPairing;
const events = [], logs = [];
const status = (v, msgId) => frameMessage(new Uint8Array([v]), msgId);
const replies = [frameMessage(new Uint8Array([1, 2]), 2), status(0, 4), status(254, 5), status(255, 5), status(0, 6)];
const session = { deviceSn: 'X', decrypt: async (body) => (body.length === 1 ? new Uint8Array([body[0]])
  : new TextEncoder().encode(JSON.stringify({ code: 7, account: 'secret' }))) };
for (const f of ['buildWifiFrame', 'buildSerialFrame', 'buildAccountFrame', 'buildDomainFrame']) session[f] = async () => f;
const queue = { clear() {}, pop: async () => { const r = replies.shift(); if (r) return r; now += 120000; throw new Error('timeout'); } };
await finish({ session, queue, write: async (f) => events.push(f), server: { disconnect: () => events.push('disconnect') } },
             { onStep: (m) => logs.push(m) });
assert.deepEqual(events, ['buildWifiFrame', 'buildSerialFrame', 'buildAccountFrame', 'buildDomainFrame', 'disconnect']);
assert.ok(logs.includes('  base replied: msg_id=2 (code=7, account)'), logs.join('\n'));
assert.ok(logs.includes('  base replied: msg_id=4 (status 0)'), logs.join('\n'));
assert.ok(logs.includes('  base replied: msg_id=5 (status 254: received, registering)'), logs.join('\n'));
assert.ok(logs.includes('  base replied: msg_id=5 (status 255: FAILED)'), logs.join('\n'));
assert.equal(replies.length, 1, 'stops after the bind result, not after the receipt');
assert.ok(!logs.join().includes('secret'));
console.log('wizard pairing: all passed');
