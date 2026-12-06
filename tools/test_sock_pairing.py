#!/usr/bin/env python3
"""scan_socks / bind_sock in one session, and stop_when early exit. Fake session, no hardware.
Run: python3 tools/test_sock_pairing.py"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import eufy_client as ec

fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

class F:
    has = True
    def __init__(s): s.calls = []
    def collect(s, duration=0, write_cmd=None, write_after=1.0, stop_when=None):
        s.calls.append((write_cmd['cmd'] if write_cmd else None, stop_when))
        res = {'telemetry': None, 'params': None, 'all': [{'cmd': 1}, {'payload': {'scan_list': []}}]}
        if write_cmd and write_cmd['cmd'] == 3500 and F.has:
            res['all'].append({'payload': {'scan_list': [
                {'dev_name': 'eufy Sock A', 'mac': 'm1', 'rssi': -70}, {'dev_name': 'Other', 'mac': 'x', 'rssi': -1},
                {'dev_name': 'eufy Sock B', 'mac': 'm2', 'rssi': -20}]}})
        return res

F.has = True; f = F(); r = ec.scan_socks(f)
ok([d['mac'] for d in r] == ['m2', 'm1'], 'only "Sock" devices, strongest first, from the newest scan_list')
sw = f.calls[0][1]
ok(sw({'all': []}) is False and sw({'all': [{'payload': {'scan_list': []}}]}) is False, 'keeps waiting while there is no list or an empty one')
ok(sw({'all': [{'payload': {'scan_list': [{'a': 1}]}}]}) is True, 'stops as soon as a non-empty scan_list arrives')
F.has = False; ok(ec.scan_socks(F()) == [], 'nothing found -> empty list (the wizard shows "no sock found")')
f = F(); ec.bind_sock(f, 'm2'); ok([c[0] for c in f.calls] == [3501], 'bind sends exactly one cmd 3501 write')
ok(3500 in ec.COMMAND_SUBTYPES and 3501 in ec.COMMAND_SUBTYPES and ec.COMMAND_SUBTYPES[3500] == ec.COMMAND_SUBTYPES[3515],
   '3500/3501 use the 3515 subtype, like standalone_client.py')

# collect(stop_when) really ends the window early (no network: stub the socket)
class Sock:
    def __init__(s): s.sent = 0
    def settimeout(s, t): pass
    def sendto(s, *a): s.sent += 1
    def recvfrom(s, n):
        import socket, time; time.sleep(0.05); raise socket.timeout()
import time
sess = ec.EufyBaseSession.__new__(ec.EufyBaseSession)
sess.sock, sess.base_addr, sess._msgid = Sock(), ('127.0.0.1', 1), 0
t0 = time.time(); res = sess.collect(duration=30.0, stop_when=lambda r: time.time() - t0 > 0.3)
ok(time.time() - t0 < 2.0, 'collect(duration=30, stop_when) returned early')
print(f'{fails} FAILED' if fails else 'all sock-pairing tests passed'); sys.exit(1 if fails else 0)
