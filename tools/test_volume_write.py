#!/usr/bin/env python3
"""Dashboard volume write: eufy_client must build the same legacy cmd 1235 packet as
standalone_client (proven live via set_volume.py), support the 1201 preview tone, and
keep msgids increasing across the two collect() calls of one session.
Loopback fake base, no hardware. Run: python3 tools/test_volume_write.py"""
import os, socket, struct, sys, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
KEY, ACCT = '0123456789abcdef', 'a' * 40
os.environ['EUFY_AES_KEY'], os.environ['EUFY_ACCOUNT_ID'] = KEY, ACCT
sys.argv = sys.argv[:1]
import standalone_client as sc
import eufy_client as ec, pure_aes
ec._ENV_KEY, ec._ENV_ACCOUNT = KEY, ACCT

fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

for cmd, val, mid in ((1235, 15, 7), (1235, 1, 300), (1235, 26, 0)):
    ok(ec.build_legacy_command_packet(cmd, val, mid) == sc.build_legacy_command_packet(cmd, val, mid),
       f'legacy packet byte-identical to standalone_client (cmd {cmd}, value {val}, msgid {mid})')

# 1201 tone packet == what standalone_client builds (it falls back to the default subtype)
tone = {'cmd': 1201, 'payload': {'time_out': 2, 'user_name': ''}}
ok(ec.build_command_packet(dict(tone), 9) == sc.build_command_packet(dict(tone), 9), '1201 preview-tone packet identical to standalone_client')

# full write_volume against a loopback base
base = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); base.bind(('127.0.0.1', 0))
got = []
def listen():
    base.settimeout(0.2); end = time.time() + 8
    while time.time() < end:
        try: got.append(base.recvfrom(4096)[0])
        except socket.timeout: pass
t = threading.Thread(target=listen, daemon=True); t.start()
def fake_connect(self):
    self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.sock.bind(('127.0.0.1', 0)); self.base_addr = base.getsockname()
ec.EufyBaseSession.connect = fake_connect
# this loopback base never replies with a dump, so skip the readback check here (it is covered
# in tools/test_write_retry.py); this test is about the packets on the wire
ec._write_verified = lambda sess, wc, expect, **k: sess.collect(duration=2.5, write_cmd=wc)
res = ec.write_volume(15, play_tone=True, duration=2.5)
time.sleep(0.5)
ok(res['sent'] == {'cmd': 1235, 'legacy_value': 15}, 'write_volume returns instead of raising "no known subtype"')

d0 = [p for p in got if p[:2] == b'\xf1\xd0']
def sub(p): return p[12:24] if p[8:12] == b'XZYH' else b''
vol = [p for p in d0 if sub(p)[:2] == struct.pack('<H', 1235)]
tn = [p for p in d0 if p[8:12] == b'XZYH' and sub(p) == ec.COMMAND_SUBTYPES[1201] and len(p) > 40]
ok(len(vol) >= 1, f'a cmd 1235 packet reached the base ({len(vol)} copies, resent like other writes)')
ok(len(tn) >= 1, f'the 1201 preview-tone packet reached the base ({len(tn)})')
if vol:
    ct = vol[0][24:]; plain = pure_aes.aes128_ecb_decrypt(ct, KEY.encode())
    ok(struct.unpack('<I', plain[:4])[0] == 15 and plain[4:4+40] == ACCT.encode(), 'volume plaintext = uint32 15 + account (decrypts under the current key)')
mid = lambda p: int.from_bytes(p[6:8], 'big')
ok(vol and tn and mid(tn[0]) > mid(vol[0]), f'msgids keep increasing across the two collect() calls (volume {mid(vol[0]) if vol else None} -> tone {mid(tn[0]) if tn else None})')

for bad in (0, 27):
    try: ec.write_volume(bad); ok(False, f'volume {bad} rejected')
    except ValueError: ok(True, f'volume {bad} rejected')
print(f'{fails} FAILED' if fails else 'all volume-write tests passed'); sys.exit(1 if fails else 0)
