#!/usr/bin/env python3
"""Offline test of tools/isolated/ipecho_responder.py and ntp_responder.py.
Run: python3 tools/test_isolated_responders.py"""
import http.client, os, socket, struct, sys, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'isolated'))
import ipecho_responder as ip, ntp_responder as ntp

fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

# --- IP echo
srv = ip.make_server('127.0.0.1', 0, '203.0.113.99'); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
for host, path in (('icanhazip.com', '/'), ('tnx.nl', '/ip'), ('ipecho.net', '/plain'), ('ident.me', '/')):
    c = http.client.HTTPConnection('127.0.0.1', port); c.request('GET', path, headers={'Host': host}); r = c.getresponse(); body = r.read()
    ok(r.status == 200 and body == b'203.0.113.99\n' and r.getheader('Content-Length') == str(len(body)), f'{host}{path} -> 200 with the configured IP and a Content-Length')
ok(ip.DEFAULT_IP.count('.') == 3 and not ip.DEFAULT_IP.startswith(('10.', '127.', '192.168.', '172.16.')), 'default IP is public-looking (not loopback/private)')

# --- NTP: pure reply builder
client_tx = struct.pack('>II', 1234567890, 4242)
req = bytes([(3 << 3) | 3, 0, 4, 0xfa]) + bytes(36) + client_tx          # v3, mode 3 (client), transmit at offset 40
fixed = 1_800_000_000.25
rep = ntp.build_reply(req, b'\x0a\x0a\x0a\x01', now=fixed)
f = struct.unpack('>BBBbII4sIIIIIIII', rep)
ok(f[0] & 7 == 4 and (f[0] >> 3) & 7 == 3 and f[1] == 2, 'reply is mode 4 (server), echoes version 3, stratum 2')
ok(rep[24:32] == client_tx, "originate timestamp echoes the client's transmit time")
ok(f[11] - ntp.NTP_EPOCH == 1_800_000_000 and f[13] - ntp.NTP_EPOCH == 1_800_000_000, 'receive/transmit times carry this host\'s clock')
ok(rep[12:16] == b'\x0a\x0a\x0a\x01', 'reference id set')
ok(ntp.build_reply(bytes(47), b'xxxx') is None and ntp.build_reply(bytes([(3 << 3) | 4]) + bytes(47), b'xxxx') is None, 'short packets and non-client modes are ignored')
req_v9 = bytes([(7 << 3) | 3]) + bytes(47); ok((ntp.build_reply(req_v9, b'xxxx')[0] >> 3) & 7 == 3, 'unknown version falls back to 3')

# --- NTP: over a real UDP socket, like the base would
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('127.0.0.1', 0)); addr = s.getsockname()
threading.Thread(target=ntp.serve, args=(s, b'\x7f\x00\x00\x01'), daemon=True).start()
c = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); c.settimeout(2)
c.sendto(bytes([(3 << 3) | 3]) + bytes(39) + struct.pack('>II', 76, 5), addr)   # a base with a 1970 clock (transmit ~76 s)
data, _ = c.recvfrom(512)
secs = struct.unpack('>I', data[40:44])[0] - ntp.NTP_EPOCH
ok(len(data) == 48 and abs(secs - time.time()) < 3, f'live exchange: reply is 48 bytes and its clock is within 3 s of now ({secs - int(time.time()):+d} s)')
ok(data[24:32] == struct.pack('>II', 76, 5), 'live exchange: originate echoes the base\'s 1970-era transmit time')
print(f'{fails} FAILED' if fails else 'all isolated-responder tests passed'); sys.exit(1 if fails else 0)
