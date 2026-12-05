#!/usr/bin/env python3
"""The keepalive/hello block must be the capability flag encrypted under the
CURRENT base's AES key (a replayed ciphertext only works for the key it was
captured under). Loopback fake base, no hardware. Run: python3 tools/test_capability_block.py"""
import os, socket, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import eufy_client as ec, pure_aes

OLD = bytes.fromhex('cdb666c3839198050621f9da7eceb80e')
FLAG = bytes.fromhex('ff000000010000000000000000000000')
fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

for key in ('0123456789abcdef', 'testkeynotreal01'):
    ec._ENV_KEY, ec._ENV_ACCOUNT = key, 'acct'
    exp = pure_aes.aes128_ecb_encrypt(FLAG, key.encode())
    ok(ec.capability_block() == exp, f'capability_block() is AES(key, flag) for key {key[:3]}…')
    ok(ec.capability_block() != OLD, 'and differs from the old replayed constant')

    base = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); base.bind(('127.0.0.1', 0)); base.settimeout(2)
    sess = ec.EufyBaseSession(); sess.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sess.sock.bind(('127.0.0.1', 0)); sess.base_addr = base.getsockname()
    sess.collect(duration=0.8)
    pkts = []
    base.settimeout(0.2)
    try:
        while True: pkts.append(base.recvfrom(2048)[0])
    except socket.timeout: pass
    status = [p for p in pkts if p[:2] == b'\xf1\xd0']
    ok(len(status) >= 2, f'keepalive packets sent on the wire ({len(status)})')
    ok(all(p[-16:] == exp for p in status), 'every keepalive carries the flag encrypted under the current key')
    ok(all(p[-16:] != OLD for p in status), 'none carry the old constant')
    sess.sock.close(); base.close()

for f in ('scripts/eufy_client.py', 'scripts/standalone_client.py'):
    src = open(os.path.join(ROOT, f)).read()
    ok('cdb666c3839198050621f9da7eceb80e' not in src, f'old ciphertext constant removed from {f}')
print(f'{fails} FAILED' if fails else 'all capability-block tests passed'); sys.exit(1 if fails else 0)
