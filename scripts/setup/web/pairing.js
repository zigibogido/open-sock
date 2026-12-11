// JS port of scripts/ble_pairing_client.py + scripts/ble_adb_pair.py's
// handshake sequence, for setup/web/index.html's pairing wizard.
//
// SAME STATUS CAVEATS AS THE PYTHON ORIGINAL (see ble_pairing_client.py's
// docstring): the outer `ff 09 ...` transport framing and the XOR
// checksum were reconstructed from capture structure, not decompiled
// source, and confirmed only against logged captures / a Node-side
// relay run over adb -- never yet run as the literal GATT client talking
// to a real device from inside a browser tab. Treat a live-device run of
// this file as the next real calibration step, same as the Python
// version needed.
//
// Crypto: AES-CBC/PKCS7 (== PKCS5 for a 16-byte block) via the browser's
// native SubtleCrypto, instead of hand-rolling AES -- no need to port
// scripts/pure_aes.py line for line, SubtleCrypto's built-in CBC padding
// is byte-identical to pkcs5_pad/_unpad for this block size.

const WRITE_UUID = '8c858001-0302-41c5-b46e-cf057c562025';
const NOTIFY_UUID = '8c858002-0302-41c5-b46e-cf057c562025';


const FRAME_MAGIC = [0xff, 0x09];
const FRAME_TAIL_MARKER = 0xc0;
const DIR_BYTE = 0x01;
const CHANNEL_APP_TO_DEVICE = 0x00;

function xorChecksum(bytes) {
  let x = 0;
  for (const b of bytes) x ^= b;
  return x;
}

// Transport msg_ids are fixed message TYPES the device dispatches on, not a
// counter. Same values as ble_pair_direct.py (proven live) -- a counter sent
// serial/account/domain as 2/3/4, so ble_hub_bind never saw a valid msg 5.
const MSG_WIFI_SCAN = 0;
const MSG_WIFI = 1;
const MSG_SERIAL = 3;
const MSG_ACCOUNT = 4;
const MSG_DOMAIN = 5;
const MSG_APPKEY = 7;

function frameMessage(payload, msgId) {
  const totalLen = 8 + payload.length + 1;
  const header = new Uint8Array([
    ...FRAME_MAGIC,
    totalLen & 0xff, (totalLen >> 8) & 0xff, // u16 little-endian
    DIR_BYTE, CHANNEL_APP_TO_DEVICE, msgId & 0xff, FRAME_TAIL_MARKER,
  ]);
  const headerAndPayload = new Uint8Array([...header, ...payload]);
  const checksum = xorChecksum(headerAndPayload);
  return new Uint8Array([...headerAndPayload, checksum]);
}

function unframeMessage(raw) {
  if (raw.length < 9 || raw[0] !== FRAME_MAGIC[0] || raw[1] !== FRAME_MAGIC[1]) {
    throw new Error(`not a recognized frame: ${hex(raw.slice(0, 8))}`);
  }
  const totalLen = raw[2] | (raw[3] << 8);
  const channel = raw[5];
  const msgId = raw[6];
  if (raw[7] !== FRAME_TAIL_MARKER) throw new Error(`unexpected tail marker: 0x${raw[7].toString(16)}`);
  if (totalLen !== raw.length) throw new Error(`frame claims total_len=${totalLen} but got ${raw.length} bytes`);
  const body = raw.slice(8, -1);
  const trailer = raw[raw.length - 1];
  const expected = xorChecksum(raw.slice(0, -1));
  if (trailer !== expected) throw new Error(`checksum mismatch: got 0x${trailer.toString(16)}, expected 0x${expected.toString(16)}`);
  return { msgId, channel, body };
}

function hex(bytes) {
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('');
}

function utf8(str) {
  return new TextEncoder().encode(str);
}

async function sha256First16(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return new Uint8Array(digest).slice(0, 16);
}

async function importAesCbcKey(rawKey) {
  return crypto.subtle.importKey('raw', rawKey, { name: 'AES-CBC' }, false, ['encrypt', 'decrypt']);
}

async function aesCbcEncrypt(plaintext, iv, rawKey) {
  const key = await importAesCbcKey(rawKey);
  const ct = await crypto.subtle.encrypt({ name: 'AES-CBC', iv }, key, plaintext);
  return new Uint8Array(ct);
}

async function aesCbcDecrypt(ciphertext, iv, rawKey) {
  const key = await importAesCbcKey(rawKey);
  const pt = await crypto.subtle.decrypt({ name: 'AES-CBC', iv }, key, ciphertext);
  return new Uint8Array(pt);
}

class OldProductBleSession {
  constructor(deviceSn) {
    const ivBytes = utf8(deviceSn);
    if (ivBytes.length !== 16) {
      throw new Error(`device serial must be exactly 16 UTF-8 bytes for the IV, got ${ivBytes.length} for ${JSON.stringify(deviceSn)}`);
    }
    this.deviceSn = deviceSn;
    this.iv = ivBytes;
    this.aesKey = null; // set to tempKey, then the final derived key
    this.appGenKey = null;
    this._tempKeyReady = sha256First16(this.iv).then((k) => { this.tempKey = k; });
  }

  // Plain PKCS5 over compact JSON, NO zero-align first -- confirmed live
  // (docs/findings.md, "Session-key mismatch RESOLVED", 2026-12-01: this
  // exact zero-align-then-PKCS5 double-padding was the bug that entry
  // fixed for msg_id 1/4/5, which is every call site of this method).
  // The decompiled app code's own getEncryptBytes/getDecryptBytes DOES
  // zero-pad before its cipher's padding -- but real captured traffic for
  // these three message types doesn't show that extra layer, so either a
  // different code path builds them, or the zero-pad is specific to some
  // other message class. Trust the captures, not the decompile, here.
  async encryptJson(obj) {
    const raw = utf8(JSON.stringify(obj));
    return aesCbcEncrypt(raw, this.iv, this.aesKey);
  }

  async decrypt(ciphertext) {
    return aesCbcDecrypt(ciphertext, this.iv, this.aesKey);
  }

  async decryptJson(ciphertext) {
    const pt = await aesCbcDecrypt(ciphertext, this.iv, this.aesKey);
    let end = pt.length;
    while (end > 0 && pt[end - 1] === 0) end -= 1; // strip stray trailing zero padding
    return JSON.parse(new TextDecoder().decode(pt.slice(0, end)));
  }

  genAppKey() {
    this.appGenKey = crypto.getRandomValues(new Uint8Array(16));
    return this.appGenKey;
  }

  // msg_id=7 payload is the RAW 16-byte appKey, AES-CBC/PKCS5 under the
  // temp key -- NOT a JSON {opId:27,appKey} envelope, and NOT sent in
  // response to any opId=30 prompt from the device (there isn't one to
  // wait for -- see connect()'s comment). This exact shape is the one
  // confirmed live against a real base, ble_pair_direct.py (2026-12-02);
  // the JSON-envelope version this used to send was reconstructed from
  // decompiled app code and never actually verified against a device --
  // see ble_pairing_client.py's own "untested in practice" status note,
  // which is exactly what this was silently inheriting.
  async buildSendAppKeyFrame() {
    await this._tempKeyReady;
    if (!this.appGenKey) this.genAppKey();
    const ct = await aesCbcEncrypt(this.appGenKey, this.iv, this.tempKey);
    return frameMessage(ct, MSG_APPKEY);
  }

  // Reply plaintext is a bare ASCII hex string (the device's devkey), not
  // JSON -- also confirmed live, same source as above. `rawBody` is the
  // still-encrypted frame body; decrypted here under the temp key, which
  // the device keeps using for this one reply.
  async consumeDeviceKeyResponse(rawBody) {
    const pt = await aesCbcDecrypt(rawBody, this.iv, this.tempKey);
    let end = pt.length;
    while (end > 0 && pt[end - 1] === 0) end -= 1;
    const hexStr = new TextDecoder().decode(pt.slice(0, end));
    const devKey = Uint8Array.from((hexStr.match(/../g) || []).map((b) => parseInt(b, 16)));
    if (devKey.length !== this.appGenKey.length) {
      throw new Error(`devkey length ${devKey.length} != appGenKey length ${this.appGenKey.length}`);
    }
    this.aesKey = Uint8Array.from(this.appGenKey.map((b, i) => b ^ devKey[i]));
    return this.aesKey;
  }

  async buildWifiFrame(ssid, psk, security = 'WPA2PSK/AES') {
    const payload = await this.encryptJson({
      bssid: '', enable: 1, password: psk, rssi: -38,
      scanlist_num: -1, security, ssid,
    });
    return frameMessage(payload, MSG_WIFI);
  }

  // Same "no zero-align" finding as encryptJson() -- msg_id 3 is PKCS5
  // over the raw serial string directly. A no-op in practice since the
  // serial is always exactly 16 bytes, but matching the confirmed format
  // exactly rather than relying on that coincidence.
  async buildSerialFrame() {
    const raw = utf8(this.deviceSn);
    const ct = await aesCbcEncrypt(raw, this.iv, this.aesKey);
    return frameMessage(ct, MSG_SERIAL);
  }

  async buildAccountFrame(account, countryCode) {
    const payload = await this.encryptJson({ account, sn: this.deviceSn, country_code: countryCode });
    return frameMessage(payload, MSG_ACCOUNT);
  }

  async buildDomainFrame(asDomain, timeZone) {
    const payload = await this.encryptJson({ as_domain: asDomain, time_zone: timeZone });
    return frameMessage(payload, MSG_DOMAIN);
  }
}

// --- GATT transport ---

class NotifyQueue {
  constructor() {
    this._items = [];
    this._waiters = [];
  }
  push(item) {
    const waiter = this._waiters.shift();
    if (waiter) waiter(item);
    else this._items.push(item);
  }
  async pop(timeoutMs) {
    if (this._items.length) return this._items.shift();
    return new Promise((resolve, reject) => {
      const waiter = (item) => { clearTimeout(timer); resolve(item); };
      const timer = setTimeout(() => {
        // Remove ourselves: a stale waiter would otherwise swallow the next
        // push() (resolving an already-rejected promise) and lose that item.
        const i = this._waiters.indexOf(waiter);
        if (i >= 0) this._waiters.splice(i, 1);
        reject(new Error('notify timeout'));
      }, Math.max(0, timeoutMs));
      this._waiters.push(waiter);
    });
  }
  clear() { this._items.length = 0; }
}

// Phase 1: scan + GATT connect + the key-exchange handshake. Returns a
// handle the UI holds onto between "connect" and whatever the person does
// next (scan Wi-Fi, or type an SSID manually) -- the BLE link and session
// key stay live across that gap, nothing about the handshake needs redoing.
async function connect({ deviceSn, onStep }) {
  onStep('Requesting device (filter: name starts with "eufy_")...');
  const device = await navigator.bluetooth.requestDevice({
    filters: [{ namePrefix: 'eufy_' }],
    optionalServices: ['8c858000-0302-41c5-b46e-cf057c562025'],
  });

  onStep('Connecting GATT...');
  const server = await device.gatt.connect();
  const service = await server.getPrimaryService('8c858000-0302-41c5-b46e-cf057c562025');
  // Notify subscribed first, write characteristic resolved after: the
  // Notify subscribed before the write characteristic is even resolved,
  // so nothing from the device can be missed between connecting and
  // sending the next step below.
  const notifyChar = await service.getCharacteristic(NOTIFY_UUID);
  const queue = new NotifyQueue();
  notifyChar.addEventListener('characteristicvaluechanged', (ev) => {
    queue.push(new Uint8Array(ev.target.value.buffer));
  });
  await notifyChar.startNotifications();
  const writeChar = await service.getCharacteristic(WRITE_UUID);

  const session = new OldProductBleSession(deviceSn);
  const write = (frame) => writeChar.writeValueWithoutResponse(frame);

  // No opId=30 "switch to temp key" prompt is awaited here -- that gate
  // came from ble_pairing_client.py's reconstruction of the decompiled
  // app logic, which that file's own docstring flags as "unverified in
  // practice." The actually-proven-live sequence (ble_pair_direct.py,
  // 2026-12-02) just sends the appKey immediately after connecting, with
  // no precondition -- waiting for a push that may not reliably arrive
  // is exactly what was producing this page's "notify timeout" failures.
  onStep('Sending app key (msg_id=7)...');
  await write(await session.buildSendAppKeyFrame());

  onStep('Waiting for device key response...');
  const raw = await queue.pop(15000);
  const { body } = unframeMessage(raw);
  await session.consumeDeviceKeyResponse(body);
  onStep('Session key derived.');

  return { device, server, session, write, queue };
}

// Phase 2 (optional): ask the device's own radio what it can see. The base
// is MT7628NN hardware, 2.4GHz-only (docs/findings.md) -- it physically
// cannot scan or report a 5GHz AP, so unlike manual SSID entry (where a
// dual-band router broadcasting one SSID on both bands can silently steer
// someone onto 5GHz and then fail to connect), every result here is
// guaranteed compatible. No channel/frequency field exists in the
// decrypted schema to filter on -- the hardware constraint does that job
// instead, so there's nothing to filter.
//
// Protocol: the trigger (transport msg_id=0) is a bare string
// "<serial>,<country_code>", NOT JSON -- confirmed from a real capture
// (docs/findings.md, msg_id=0 entry). Each notify after that decrypts to
// one scan-result object {ssid, bssid, security, rssi} -- one entry per
// chunk, not one big fragmented array (also confirmed from a real
// capture) -- until a final {scanlist_num: N} marks the end of the burst.
async function scanWifi(handle, countryCode, { timeoutMs = 20000, idleMs = 4000, onStep = () => {} } = {}) {
  const { session, write, queue } = handle;
  // No zero-align here either -- not independently confirmed for this
  // specific message the way msg_id 1/3/4/5 are (see encryptJson()'s
  // comment), but every other message type in this protocol turned out
  // not to use it, so dropping it here too rather than keeping the one
  // remaining guess inconsistent with everything else now fixed.
  const trigger = utf8(`${session.deviceSn},${countryCode}`);
  const ct = await aesCbcEncrypt(trigger, session.iv, session.aesKey);

  // Anything the device pushed since the key exchange (unsolicited status
  // notifications) must not be mistaken for scan results.
  queue.clear();
  onStep(`Requesting Wi-Fi scan (country ${countryCode})...`);
  await Promise.race([
    write(frameMessage(ct, MSG_WIFI_SCAN)),
    new Promise((_, reject) => setTimeout(() => reject(new Error('BLE write timed out')), 8000)),
  ]);

  const results = [];
  let received = 0;
  let undecodable = 0;
  const started = Date.now();
  const deadline = started + timeoutMs;
  let lastChunk = started;
  while (Date.now() < deadline) {
    // Before the first chunk wait for the overall deadline; once chunks are
    // flowing, give up after idleMs of silence instead of waiting it all out.
    const wait = results.length || received ? Math.min(idleMs - (Date.now() - lastChunk), deadline - Date.now())
                                             : deadline - Date.now();
    if (wait <= 0) break;
    let raw;
    try {
      raw = await queue.pop(wait);
    } catch {
      break; // timed out waiting for the next chunk -- return what we have
    }
    received += 1;
    lastChunk = Date.now();
    let msg;
    try {
      const { body } = unframeMessage(raw);
      msg = await session.decryptJson(body);
    } catch (e) {
      undecodable += 1;
      onStep(`  (skipped an undecodable notification: ${e.message})`);
      continue;
    }
    if ('scanlist_num' in msg) break; // end-of-burst marker
    if (msg.ssid) results.push(msg);
  }
  onStep(`Scan finished: ${results.length} network(s) from ${received} notification(s)` +
         (undecodable ? `, ${undecodable} undecodable` : '') +
         ` in ${((Date.now() - started) / 1000).toFixed(1)}s.`);
  results.stats = { received, undecodable, ms: Date.now() - started };
  return results;
}

// Phase 3: everything after the person has picked (or typed) an SSID and
// entered its password.
// Replies are one status byte. For msg 5 the base first answers 0xfe at once ("received", then it
// registers in the background) and sends the result when done: 0 or 1 success, 0xff failure
// (including a wrong serial or a missing field). From ble_app_rcv / ble_hub_bind in the firmware.
const STATUS_RECEIVED = 254;
const BIND_STATUS = { 0: 'registered', 1: 'registered, server address changed',
                      254: 'received, registering', 255: 'FAILED' };

// Log whatever the base says back, without values that could identify anyone: the message id, and
// for JSON bodies the key names and any numbers.
// Stops early once the bind result arrives.
async function logReplies(session, queue, onStep, listenMs) {
  const deadline = Date.now() + listenMs;
  let count = 0;
  while (Date.now() < deadline) {
    let raw;
    try { raw = await queue.pop(deadline - Date.now()); } catch { break; }
    count += 1;
    try {
      const { msgId, body } = unframeMessage(raw);
      let detail = `${body.length} bytes`;
      let done = false;
      try {
        const plain = await session.decrypt(body);
        if (plain.length === 1) {
          detail = `status ${plain[0]}`;
          if (msgId === MSG_DOMAIN) {
            detail += `: ${BIND_STATUS[plain[0]] || 'unknown'}`;
            done = plain[0] !== STATUS_RECEIVED;
          }
        } else {
          detail = Object.entries(JSON.parse(new TextDecoder().decode(plain)))
            .map(([k, v]) => (typeof v === 'number' ? `${k}=${v}` : k)).join(', ');
        }
      } catch { /* undecryptable or not JSON: the size is all we show */ }
      onStep(`  base replied: msg_id=${msgId} (${detail})`);
      if (done) break;
    } catch (e) {
      onStep(`  base sent an unrecognised notification (${raw.length} bytes)`);
    }
  }
  onStep(`  ${count} message(s) from the base.`);
}

async function finishPairing(handle, { ssid, psk, account, countryCode, asDomain, timeZone, onStep }) {
  const { session, write, server, device, queue } = handle;
  const pause = (ms) => new Promise((r) => setTimeout(r, ms));
  queue.clear();

  onStep(`Sending Wi-Fi credentials for "${ssid}"...`);
  await write(await session.buildWifiFrame(ssid, psk));
  await pause(8000); // mirrors ble_adb_pair.py's settle delay

  onStep('Sending serial confirmation...');
  await write(await session.buildSerialFrame());
  await pause(1000);

  onStep('Sending account binding...');
  await write(await session.buildAccountFrame(account, countryCode));
  await pause(1000);

  onStep('Sending domain + time zone...');
  await write(await session.buildDomainFrame(asDomain, timeZone));

  // Stay connected: these writes are unacknowledged, so disconnecting at once can drop the last one
  // (and the base only registers if it gets all of them).
  onStep('Waiting up to 2 minutes for the base to answer...');
  await logReplies(session, queue, onStep, 120000);

  onStep('Done -- disconnecting.');
  (server || device.gatt).disconnect();

  return { stationSn: session.deviceSn, account };
}

window.EufyPairing = { connect, scanWifi, finishPairing };
