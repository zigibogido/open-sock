"""Reusable eufy base client, factored out of standalone_client.py so the
same proven protocol logic can be driven from a short HTTP API (server.py)
instead of only as a one-shot CLI script. Same key, same handshake, same
framing -- nothing new reverse-engineered here, just repackaged.

Each call opens a fresh session (discovery -> handshake -> action ->
listen briefly -> close) rather than keeping a long-lived connection open.
That matches how the one-shot script already worked, avoids needing a
background keepalive thread, and costs ~1-3s per API call, which is fine
for a settings/telemetry UI.
"""
import contextlib
import fcntl
import json
import socket
import time

import pure_aes

import os as _os


# Deliberately NOT a hard crash at import time (previously `raise SystemExit`
# here): eufy_client is imported by main.py's lan-api component, which
# starts unconditionally alongside the setup wizard and fake cloud. A fresh,
# never-paired container has no AES key yet -- that's exactly what the
# pairing wizard is for -- so crashing the whole process before the wizard
# ever got a chance to run would make a from-scratch self-host setup
# impossible. Unset credentials now just mean the LAN-API calls that need
# them fail individually (see _require_credentials below), while
# setup/cloud/history keep working.
_ENV_KEY = _os.environ.get("EUFY_AES_KEY") or ''
_ENV_ACCOUNT = _os.environ.get("EUFY_ACCOUNT_ID") or ''
BROADCAST_PORT = 32108
BASE_IP = _os.environ.get('EUFY_BASE_IP') or ''   # empty: find the base on the LAN
# Searched when EUFY_BASE_IP is unset: the isolated rig's reserved address (its AP is
# usually not the interface a broadcast leaves by), then a LAN broadcast, which the
# base answers (checked live 2026-12-11).
DEFAULT_TARGETS = ('10.10.10.10', '255.255.255.255')
# Written by setup/setup_server.py's _handle_pair_complete once a pairing
# finishes -- see registry.py's derive_aes_key(). Shared with it via this
# same path so a container restart isn't needed to pick up a fresh pairing.
CREDENTIALS_PATH = _os.environ.get('EUFY_CREDENTIALS_PATH', '/data/active_base.json')


def _persisted_credentials() -> tuple[str, str]:
    """Read fresh every call rather than cached at import, so a pairing
    that completes while this process is already running (the normal
    case -- main.py runs lan-api and setup-wizard in the same process)
    takes effect immediately, no restart needed."""
    try:
        with open(CREDENTIALS_PATH) as f:
            data = json.load(f)
        return data.get('aes_key') or '', data.get('account_id') or ''
    except (FileNotFoundError, ValueError, OSError):
        return '', ''


def _current_credentials() -> tuple[str, str]:
    """EUFY_AES_KEY/EUFY_ACCOUNT_ID env vars win if both set -- for manual
    extraction (README/findings.md) or pinning a specific base -- otherwise
    whatever the pairing wizard last persisted."""
    if _ENV_KEY and _ENV_ACCOUNT:
        return _ENV_KEY, _ENV_ACCOUNT
    key, account = _persisted_credentials()
    return _ENV_KEY or key, _ENV_ACCOUNT or account


def _require_credentials():
    key, account = _current_credentials()
    if not key or not account:
        raise EufyBaseError(
            'no AES key/account configured -- pair a base first (the setup '
            'wizard, or manual extraction in README/findings.md).')
    if len(key) != 16:
        raise EufyBaseError(f'AES key must be exactly 16 characters, got {len(key)}')

# 12-byte "subtype" placed right after the XZYH tag -- specific to each cmd,
# extracted from real captured packets. See docs/protocol-findings.md's
# "Command catalog". Bytes 2-3 are the ciphertext length (little-endian), so
# commands with the same padded length share a subtype (inferred).
COMMAND_SUBTYPES = {
    3515: bytes.fromhex('460590000000010000010000'),  # brightness
    3516: bytes.fromhex('4605a000000001002c010000'),  # move_threshold / tones_pushes
    3519: bytes.fromhex('46057001000001002c010000'),  # HR/SpO2 alert thresholds
    3527: bytes.fromhex('4605a000000001002c010000'),  # alarm stop
    3546: bytes.fromhex('46058000000001002c010000'),  # working mode (0=Standard, 1=Mute)
    # preview tone after a volume change (DiDi.wav). standalone_client.py sends it
    # with its DEFAULT_SUBTYPE (= 3515's); confirmed live 2026-12-03. The padded
    # JSON is 144 bytes for 36-40 char accounts, matching that subtype's length.
    1201: bytes.fromhex('460590000000010000010000'),
    # sock pairing: scan, then bind with a MAC from the scan_list. standalone_client.py
    # sends both with its default (= 3515's) subtype; paired a real sock 2026-12-03.
    3500: bytes.fromhex('460590000000010000010000'),
    3501: bytes.fromhex('460590000000010000010000'),
}

SUPPORTED_WRITE_COMMANDS = set(COMMAND_SUBTYPES)


class EufyBaseError(Exception):
    pass


def aes_ecb_decrypt(ct: bytes) -> bytes:
    if not ct:
        return b''
    key, _ = _current_credentials()
    return pure_aes.aes128_ecb_decrypt(ct, key.encode())


def aes_ecb_encrypt(pt: bytes) -> bytes:
    key, _ = _current_credentials()
    return pure_aes.aes128_ecb_encrypt(pt, key.encode())


def build_legacy_command_packet(cmd: int, value: int, msgid: int, channel: int = 255) -> bytes:
    """Raw-binary "1200-range" command (e.g. 1235 speaker volume). Same layout as
    standalone_client.build_legacy_command_packet (live-verified via set_volume.py):
    the 12 bytes after the XZYH tag are <cmd u16 LE> <len(ct) u16 LE> 0000 0100
    <channel> <encType=1> 0000; plaintext is uint32 LE value + the account string
    zero-padded to 128 bytes, then to a 16-byte boundary. (JSON commands ride in
    commandType 1350 instead.)"""
    import struct
    _, account_id = _current_credentials()
    plain = struct.pack('<I', value) + account_id.encode().ljust(128, b'\x00')
    plain += b'\x00' * ((-len(plain)) % 16)
    ct = aes_ecb_encrypt(plain)
    subtype = (struct.pack('<HH', cmd, len(ct)) + bytes.fromhex('00000100')
               + bytes([channel, 1]) + b'\x00\x00')
    sub = bytes.fromhex('585a5948') + subtype
    body = bytes.fromhex('d100') + msgid.to_bytes(2, 'big') + sub + ct
    return bytes.fromhex('f1d0') + len(body).to_bytes(2, 'big') + body


# The 16-byte "capability/ready" flag the app sends as its first (and then
# periodic) encrypted packet; docs/findings.md (cold-start handshake, step 4)
# decrypts the captured block to exactly this. The old code replayed the
# *ciphertext* from a capture, which is only valid under that one base's AES
# key -- under any other key (e.g. a wizard-derived one) the base decrypts
# garbage, never sees the flag, and falls back to a reduced mode (protocol-
# findings.md, "Encryption": the base doesn't recognise a client's hello).
CAPABILITY_FLAG = bytes.fromhex('ff000000010000000000000000000000')


def capability_block() -> bytes:
    return aes_ecb_encrypt(CAPABILITY_FLAG)


def build_command_packet(cmd_obj: dict, msgid: int) -> bytes:
    """Build a channel-0 f1 d0 write packet. Field order is forced to match
    the real wire format exactly (account_id, cmd, mChannel, mValue3,
    payload) -- verified byte-for-byte against real captures."""
    cmd = cmd_obj['cmd']
    if cmd not in SUPPORTED_WRITE_COMMANDS:
        raise EufyBaseError(
            f'cmd {cmd} has no known subtype -- would be a guess, refusing to send'
        )
    _, account_id = _current_credentials()
    ordered = {
        'account_id': cmd_obj.get('account_id', account_id),
        'cmd': cmd,
        'mChannel': cmd_obj.get('mChannel', 0),
        'mValue3': cmd_obj.get('mValue3', 0),
        'payload': cmd_obj['payload'],
    }
    j = json.dumps(ordered, separators=(',', ':')).encode()
    pad = (-len(j)) % 16
    plain = j + b'\x00' * pad
    ct = aes_ecb_encrypt(plain)
    subtype = COMMAND_SUBTYPES[cmd]
    sub = bytes.fromhex('585a5948') + subtype
    body = bytes.fromhex('d100') + msgid.to_bytes(2, 'big') + sub + ct
    header = bytes.fromhex('f1d0') + len(body).to_bytes(2, 'big')
    return header + body


def _try_extract_json(buf: bytearray):
    start = buf.find(b'{')
    if start == -1:
        return None, buf
    depth = 0
    for i in range(start, len(buf)):
        if buf[i:i + 1] == b'{':
            depth += 1
        elif buf[i:i + 1] == b'}':
            depth -= 1
            if depth == 0:
                return bytes(buf[start:i + 1]), buf[i + 1:]
    return None, buf  # incomplete


# One fixed local UDP port (EUFY_LOCAL_PORT) is shared by the dashboard
# sampler and by subprocess tools like sock_pair.py, so they take turns via
# this file lock. In-process callers are already serialised by server.py's
# threading lock; this covers the *other* processes in the container.
CONNECT_ATTEMPTS = 4          # session opens tried when the base sends no pong
CONNECT_RETRY_DELAY = 3.0     # seconds between them
LAN_LOCK_PATH = _os.environ.get('EUFY_LAN_LOCK', '/tmp/eufy_lan.lock')


def _acquire_lan_lock(timeout: float = 120.0):
    fd = open(LAN_LOCK_PATH, 'a')
    deadline = time.time() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.time() >= deadline:
                fd.close()
                raise EufyBaseError('timed out waiting for the LAN lock (another LAN client is running)')
            time.sleep(0.2)


@contextlib.contextmanager
def lan_lock(timeout: float = 120.0):
    fd = _acquire_lan_lock(timeout)
    try:
        yield
    finally:
        fd.close()  # closing releases the flock


def parse_did(announce: bytes) -> str:
    """P2P id from an `f1 41 00 14` announce: 8-byte prefix, u32 BE number,
    8-byte suffix (text fields NUL-padded)."""
    if len(announce) < 24 or announce[:4] != bytes.fromhex('f1410014'):
        raise EufyBaseError('unexpected announce from the base')
    text = lambda b: b.rstrip(b'\0').decode('ascii', 'replace')
    number = int.from_bytes(announce[12:16], 'big')
    return f'{text(announce[4:12])}-{number:06d}-{text(announce[16:24])}'


def _lan_search(s, base_ip: str) -> None:
    """Send the LAN search to base_ip, or to DEFAULT_TARGETS if it is empty."""
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    for target in (base_ip,) if base_ip else DEFAULT_TARGETS:
        try:
            s.sendto(bytes.fromhex('f1300000'), (target, BROADCAST_PORT))
        except OSError:  # no route to one target must not stop the others
            pass


def _not_found(base_ip: str) -> str:
    where = f'at {base_ip} -- check EUFY_BASE_IP and' if base_ip else \
        'on the network -- set EUFY_BASE_IP to its address, or check'
    return f'no reply from a base {where} the firewall'


def _await_reply(s, tag: bytes, send, tries: int, wait: float):
    """Call send(), then wait up to `wait` seconds for a packet starting with `tag`;
    repeat up to `tries` times. Returns (data, addr), or (None, None).

    Other packets are skipped without using up a try: the base keeps sending to our
    fixed port for a moment after a session closes, and counting those as failed
    tries gave up within milliseconds."""
    for _ in range(tries):
        send()
        deadline = time.monotonic() + wait
        while (left := deadline - time.monotonic()) > 0:
            s.settimeout(left)
            try:
                data, addr = s.recvfrom(2048)
            except socket.timeout:
                break
            if data[:2] == tag:
                return data, addr
    return None, None


def read_did(base_ip: str = BASE_IP) -> str:
    """Ask the base for its P2P id. Needs no credentials."""
    with lan_lock(), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(('', int(_os.environ.get('EUFY_LOCAL_PORT', '0'))))
        data, _ = _await_reply(s, b'\xf1\x41', lambda: _lan_search(s, base_ip), 6, 1)
        if data:
            return parse_did(data)
    raise EufyBaseError(_not_found(base_ip))


class EufyBaseSession:
    """One handshake + a short listen/write window, then close. Use as a
    context manager: `with EufyBaseSession() as sess: sess.collect(...)`."""

    def __init__(self, base_ip: str = BASE_IP):
        self.base_ip = base_ip
        self.sock = None
        self.base_addr = None
        self._lock_fd = None
        # Outgoing msgid counter, kept for the whole session: the base tracks it
        # per channel and silently drops packets too far out of sequence, so a
        # second collect() (e.g. volume write then preview tone) must continue
        # counting, not restart at 0.
        self._msgid = 0

    def __enter__(self):
        # The base keeps the previous session for several seconds: a new one opened
        # 0-3 s after another closes gets no pong, 8 s later it is fine (live gap test,
        # 2026-12-06). A UI write queued behind the history sampler hits exactly that,
        # so retry an unanswered search or ping instead of failing the click.
        for attempt in range(CONNECT_ATTEMPTS):
            try:
                self.connect()
                return self
            except EufyBaseError as e:
                self.close()
                unanswered = 'no pong' in str(e) or 'no reply from a base' in str(e)
                if not unanswered or attempt == CONNECT_ATTEMPTS - 1:
                    raise
                time.sleep(CONNECT_RETRY_DELAY)
            except BaseException:
                self.close()  # __exit__ doesn't run if __enter__ raises
                raise

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        if self._lock_fd is not None:
            self._lock_fd.close()
            self._lock_fd = None

    def connect(self):
        _require_credentials()
        self._lock_fd = _acquire_lan_lock()
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(('', int(_os.environ.get('EUFY_LOCAL_PORT', '0'))))
        self.sock = s

        announce_body, base_addr = _await_reply(
            s, b'\xf1\x41', lambda: _lan_search(s, self.base_ip), 6, 1)
        if base_addr is None:
            self.close()
            raise EufyBaseError(_not_found(self.base_ip))
        self.base_addr = base_addr

        for _ in range(4):
            s.sendto(announce_body, base_addr)
        _await_reply(s, b'\xf1\x42', lambda: None, 10, 2)

        pong, _ = _await_reply(
            s, b'\xf1\xe1', lambda: s.sendto(bytes.fromhex('f1e00000'), base_addr), 10, 0.3)
        if pong is None:
            self.close()
            raise EufyBaseError('no pong -- base did not respond to ping')

        version_hello = bytes.fromhex('f1d00014d1000000585a59487304000000000100ff000000')
        s.settimeout(0.5)
        for _ in range(4):
            s.sendto(version_hello, base_addr)
            try:
                s.recvfrom(2048)
            except socket.timeout:
                pass

    def collect(self, duration: float = 5.0, write_cmd: dict = None, write_after: float = 1.0,
                stop_when=None):
        """Run the keepalive loop for `duration` seconds. If write_cmd is
        given, send it `write_after` seconds in (lets the session warm up
        first, matching the proven script's timing). Returns a dict with
        whatever JSON objects were decoded: {'telemetry': {...} or None,
        'params': {...} or None, 'all': [ {...}, ... ]}. `stop_when(results)`,
        if given, is checked every loop pass and ends the window early once true."""
        s = self.sock
        base_addr = self.base_addr
        status_header = bytes.fromhex('f1d00024d1000000585a59484f0410000000010000010000')
        status_block = capability_block()

        s.settimeout(0.3)
        end = time.time() + duration
        next_status = time.time()
        status_msgid = self._msgid
        # The write is plain UDP with no per-packet ack/retry of its own
        # (unlike every other step in the handshake -- announce echoed 4x,
        # ping sent up to 10x, version hello sent 4x) -- a fire-and-forget
        # single send is indistinguishable from "silently dropped on a
        # lossy Wi-Fi link" from the caller's side. Resend it a few times
        # on the SAME msgid (the base's dedup is per msgid, so repeats are
        # safe/idempotent, not re-applied N times) to match that pattern.
        cmd_pkt = None
        cmd_msgid = None
        write_resends_left = 4
        write_at = time.time() + write_after

        bufs = {}
        seen = {}
        results = {'telemetry': None, 'params': None, 'all': []}

        while time.time() < end:
            if stop_when is not None and stop_when(results):
                break
            if time.time() >= next_status:
                pkt = bytearray(status_header)
                pkt[7] = status_msgid % 256
                pkt += status_block
                s.sendto(bytes(pkt), base_addr)
                status_msgid += 1
                next_status = time.time() + 0.3
            if write_cmd is not None and write_resends_left > 0 and time.time() >= write_at:
                if cmd_pkt is None:
                    cmd_msgid = status_msgid % 65536
                    if 'legacy_value' in write_cmd:
                        cmd_pkt = build_legacy_command_packet(
                            write_cmd['cmd'], write_cmd['legacy_value'], cmd_msgid)
                    else:
                        cmd_pkt = build_command_packet(write_cmd, cmd_msgid)
                    status_msgid += 1
                s.sendto(cmd_pkt, base_addr)
                write_resends_left -= 1
                write_at = time.time() + 0.4

            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            if data[:2] != b'\xf1\xd0':
                continue
            if len(data) >= 8:
                ack = bytes.fromhex('f1d10006d1') + data[5:6] + bytes.fromhex('0001') + data[6:8]
                s.sendto(ack, addr)

            has_tag = data[8:12] == b'XZYH'
            hdr_len = 24 if has_tag else 8
            payload = data[hdr_len:]
            channel = data[5]
            msgid_key = bytes(data[6:8])
            channel_seen = seen.setdefault(channel, set())
            if msgid_key in channel_seen:
                continue
            channel_seen.add(msgid_key)

            raw_buf, dec_buf = bufs.setdefault(channel, (bytearray(), bytearray()))
            raw_buf += payload
            if payload and len(payload) % 16 == 0:
                dec_buf += aes_ecb_decrypt(payload)

            for buf in (raw_buf, dec_buf):
                if len(buf) > 8192:
                    buf[:] = b''
                    continue
                while True:
                    obj_bytes, rest = _try_extract_json(buf)
                    if obj_bytes is None:
                        break
                    buf[:] = rest
                    try:
                        obj = json.loads(obj_bytes)
                    except Exception:
                        continue
                    results['all'].append(obj)
                    if isinstance(obj, dict) and obj.get('cmd') == 3503:
                        results['telemetry'] = obj.get('payload', obj)
                    elif isinstance(obj, dict) and 'params' in obj:
                        # keep the largest dump: later repeats can be partial
                        if (results['params'] is None
                                or len(obj['params']) >= len(results['params']['params'])):
                            results['params'] = obj

        self._msgid = status_msgid
        return results


def read_telemetry(duration: float = 25.0) -> dict:
    # The base pushes cmd 3503 about every 20 s; return as soon as one arrives
    # instead of always waiting out the window.
    with EufyBaseSession() as sess:
        res = sess.collect(duration=duration, stop_when=lambda r: r['telemetry'] is not None)
    if res['telemetry'] is None:
        raise EufyBaseError('no telemetry (cmd 3503) seen in the window -- try again')
    return res['telemetry']


EXPECTED_PARAMS = 77


def read_params(duration: float = 10.0, attempts: int = 4) -> dict:
    """Read a full params dump; partial dumps are rejected and retried.
    Retrying is safe: nothing is written."""
    last = 'no params dump seen in the window'
    for _ in range(attempts):
        try:
            with EufyBaseSession() as sess:
                res = sess.collect(duration=duration)
        except EufyBaseError as e:
            last = str(e)
            time.sleep(1)
            continue
        d = res['params']
        if d and len(d['params']) >= EXPECTED_PARAMS \
                and all('param_type' in p for p in d['params']):
            return d
        last = f"partial dump ({len(d['params']) if d else 0} params)"
        time.sleep(1)
    raise EufyBaseError(last)


def _write_verified(sess, write_cmd: dict, expect: dict, attempts: int = 3, duration: float = 6.0) -> dict:
    """Send `write_cmd` in an open session and check the base's own readback.

    `expect` maps param_type -> wanted value. The base acks the packet, not the applied
    value, and a write sent right after another session can be ignored, so the (absolute,
    hence idempotent) write is repeated, with fresh msgids, until every expected param
    reads back or `attempts` windows have passed. Returns the last collect() result."""
    want = {int(k): str(v) for k, v in expect.items()}
    seen = {}
    for _ in range(attempts):
        res = sess.collect(duration=duration, write_cmd=write_cmd)
        d = res['params']
        m = _param_map(d) if d and all('param_type' in p for p in d['params']) else {}
        if not all(k in m for k in want):   # partial dump in that window: ask again, same session
            try:
                m = _session_dump(sess, attempts=1, need=tuple(want))
            except EufyBaseError:
                continue
        seen = {k: str(m[k]) for k in want}
        if seen == want:
            return res
    raise EufyBaseError(
        f"the base did not apply cmd {write_cmd['cmd']} after {attempts} tries "
        f"(wanted {want}, base reports {seen or 'nothing'})")


def write_setting(cmd: int, payload: dict, duration: float = 8.0, expect: dict = None) -> dict:
    """Send a write command and listen for a bit afterward so the caller
    can read back the new state (bulk dump / telemetry) to confirm it
    actually took effect, per the project's own stated best practice:
    the base acks the packet, not necessarily the applied value. With `expect`
    ({param_type: value}) the readback is checked and the write retried in the
    same session (see _write_verified). Returns a trimmed summary, not the raw
    capture window (which repeats the same few objects many times)."""
    with EufyBaseSession() as sess:
        if expect:
            res = _write_verified(sess, {'cmd': cmd, 'payload': payload}, expect)
        else:
            res = sess.collect(duration=duration, write_cmd={'cmd': cmd, 'payload': payload})
    return {
        'sent': {'cmd': cmd, 'payload': payload},
        'telemetry': res['telemetry'],
        'params': res['params']['params'] if res['params'] else None,
    }


# cmd 3516 tones_pushes bitmask (set bit = prompt ON).
# Confirmed by live toggle test (2026-11-27, poller on 3516 while each app
# "base alert" toggle was flipped on then off): the app's four base-alert
# toggles (heart rate out of range, sock disconnected, sock not worn
# correctly, sock low battery) move exactly these same low bits -- hr=0x03,
# sock=0x20, worn=0x04, battery=0x10 -- not the separate 0x300/0x400/0x1000/
# 0x2000 upper bits previously guessed from toggle order. That earlier
# upper-bit mapping is now disproven: none of those bits moved across any of
# the 8 toggles. What (if anything) the upper bits do is still unknown.
PROMPT_MASKS = {
    'hr': 0x03, 'worn': 0x04, 'battery': 0x10, 'sock': 0x20,
}


def _param_map(dump):
    return {int(p['param_type']): p['param_value'] for p in dump['params']}


def _session_dump(sess, duration: float = 8.0, attempts: int = 3, need=(3516, 3520)) -> dict:
    """param_type -> value from a dump read inside an open session (no reconnect).
    Requires the sock-scoped rows named in `need`; a base that is not reporting them
    gets a clear error instead of a KeyError."""
    last = 'no params dump seen in the window'
    for _ in range(attempts):
        d = sess.collect(duration=duration)['params']
        if d and all('param_type' in p for p in d['params']):
            m = _param_map(d)
            if all(k in m for k in need):
                return m
            last = (f"the base is not reporting the sock's settings "
                    f"({len(d['params'])} params, missing rows {[k for k in need if k not in m]})")
    raise EufyBaseError(last)


def set_prompt(name: str, on: bool, attempts: int = 3) -> dict:
    """Read-modify-write one voice-prompt bit and verify it, all in ONE session.

    The old version opened three sessions back to back (read, write, read) and
    reported success without comparing the result. Here the bit is checked after
    every write window and the (absolute, so idempotent) write is repeated up to
    `attempts` times; if the base still doesn't show the change we raise, and the
    dashboard reverts the toggle and shows why."""
    mask = PROMPT_MASKS[name]
    with EufyBaseSession() as sess:
        cur_map = _session_dump(sess)
        cur, thr = int(cur_map[3516]), int(cur_map[3520])
        new = (cur | mask) if on else (cur & ~mask)
        if new == cur:
            return {'before': cur, 'written': new, 'after': cur}
        after = cur
        for _ in range(attempts):
            res = sess.collect(duration=6.0,
                               write_cmd={'cmd': 3516, 'payload': {'move_threshold': thr, 'tones_pushes': new}})
            d = res['params']
            m = _param_map(d) if d and all('param_type' in p for p in d['params']) else {}
            if 3516 not in m:   # that window's dump was partial: read it back explicitly
                try:
                    m = _session_dump(sess, attempts=1)
                except EufyBaseError:
                    continue
            after = int(m[3516])
            if (after & mask) == (new & mask):
                return {'before': cur, 'written': new, 'after': after}
        raise EufyBaseError(
            f"the base did not apply the change after {attempts} tries "
            f"(prompt '{name}' wanted {'on' if on else 'off'}, base reports tones_pushes={after}, was {cur})")


def stop_alarm(duration: float = 8.0) -> dict:
    """Send the alarm-stop write (cmd 3527). Effect on a live alert unproven."""
    payload = {'alarm_on': 0, 'hr_alarm': 0, 'oxy_alarm': 0, 'stop': 1}
    with EufyBaseSession() as sess:
        res = sess.collect(duration=duration,
                           write_cmd={'cmd': 3527, 'payload': payload})
    pushes = [o['payload'] for o in res['all']
              if isinstance(o, dict) and o.get('cmd') == 3527]
    return {'sent': payload, 'pushes': pushes}


def read_volume() -> int:
    """Speaker volume (param 1235, 1-26)."""
    return int(_param_map(read_params())[1235])


def write_volume(volume: int, play_tone: bool = True, duration: float = 8.0) -> dict:
    """Set speaker volume via the legacy cmd 1235 write (raw int, not a JSON
    payload -- see scripts/set_volume.py, confirmed 2026-12-03), then
    optionally play the preview tone (cmd 1201) like the app does."""
    if not 1 <= volume <= 26:
        raise ValueError('volume must be 1-26')
    with EufyBaseSession() as sess:
        res = _write_verified(sess, {'cmd': 1235, 'legacy_value': volume}, {1235: volume})
        if play_tone:
            sess.collect(duration=2.0,
                         write_cmd={'cmd': 1201, 'payload': {'time_out': 2, 'user_name': ''}})
    return {
        'sent': {'cmd': 1235, 'legacy_value': volume},
        'telemetry': res['telemetry'],
        'params': res['params']['params'] if res['params'] else None,
    }


def _scan_list(results: dict):
    """The newest scan_list from a collect() result, or None if none arrived."""
    found = None
    for o in results['all']:
        pl = o.get('payload') if isinstance(o, dict) else None
        if isinstance(pl, dict) and 'scan_list' in pl:
            found = pl['scan_list']
    return found


def scan_socks(sess, duration: float = 25.0) -> list:
    """cmd 3500 in an open session. Returns the scan_list entries whose name contains
    "Sock", strongest signal first, as soon as a non-empty list arrives (or [] at the
    deadline). The old path ran a subprocess that always listened 30 s."""
    res = sess.collect(duration=duration, write_cmd={'cmd': 3500, 'payload': {}}, write_after=0.3,
                       stop_when=lambda r: bool(_scan_list(r)))
    socks = [d for d in (_scan_list(res) or []) if 'sock' in d.get('dev_name', '').lower()]
    return sorted(socks, key=lambda d: d.get('rssi', -999), reverse=True)


def bind_sock(sess, mac: str, settle: float = 2.5) -> None:
    """cmd 3501 with a MAC exactly as the base printed it in scan_list; must follow a fresh
    scan_socks() (the base's BLE MCU needs a recent scan result). The base's bind thread
    runs on its own (60 s + 30 s timers, audible), so the session can close right after
    the write has been sent and resent."""
    sess.collect(duration=settle, write_cmd={'cmd': 3501, 'payload': {'mac': mac}}, write_after=0.2)
