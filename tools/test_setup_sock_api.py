#!/usr/bin/env python3
"""Offline test of the wizard's sock-step endpoints (scripts/setup/setup_server.py)
against fake eufy_client / sock_pair / server modules -- no base needed.
Run: python3 tools/test_setup_sock_api.py"""
import contextlib, http.client, json, os, sys, tempfile, threading, types
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

calls, state = [], {'held': 0, 'reachable': True, 'telemetry': True, 'scan': []}

class EufyBaseError(Exception): pass
fake_ec = types.ModuleType('eufy_client'); fake_ec.EufyBaseError = EufyBaseError
@contextlib.contextmanager
def lan_lock(timeout=0):
    state['held'] += 1; calls.append('lock+')
    try: yield
    finally: state['held'] -= 1; calls.append('lock-')
class Sess:
    def __enter__(self):
        if not state['reachable']: raise EufyBaseError('no announce (f1 41)')
        return self
    def __exit__(self, *a): pass
def read_telemetry():
    if not state['telemetry']: raise EufyBaseError('no telemetry')
    return {}
fake_ec.lan_lock, fake_ec.EufyBaseSession, fake_ec.read_telemetry = lan_lock, Sess, read_telemetry

fake_srv = types.ModuleType('server'); fake_srv._lock = threading.Lock()

fake_sp = types.ModuleType('sock_pair')
def run_client(cmd, timeout):
    assert state['held'] >= 1, 'client run outside the LAN lock'
    calls.append(cmd['cmd']); 
    if cmd['cmd'] == 3501: calls.append(('mac', cmd['payload']['mac']))
    if state.get('fail'): raise SystemExit('client failed (rc=1): boom')
    return 'out'
fake_sp.run_client = run_client
fake_sp.find_socks = lambda out: list(state['scan'])
sys.modules.update(eufy_client=fake_ec, server=fake_srv, sock_pair=fake_sp)

from setup import setup_server
tmp = tempfile.mkdtemp(); creds = os.path.join(tmp, 'c.json'); setup_server.CREDENTIALS_PATH = creds
srv = ThreadingHTTPServer(('127.0.0.1', 0), setup_server.Handler); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def call(method, path, body=None):
    c = http.client.HTTPConnection('127.0.0.1', port); c.request(method, path, json.dumps(body) if body is not None else None)
    r = c.getresponse(); return r.status, json.loads(r.read())

fails = 0
def ok(cond, msg):
    global fails; print(('PASS ' if cond else 'FAIL ') + msg); fails += (not cond)

st, d = call('GET', '/api/base-status')
ok(d['paired'] is False and d['reachable'] is False, 'not paired -> not reachable, no LAN attempt')
json.dump({'aes_key': '0123456789abcdef', 'account_id': 'a'}, open(creds, 'w'))
st, d = call('GET', '/api/base-status'); ok(d['paired'] and d['reachable'] and d['dashboard_port'] == 8420, 'paired + answering -> reachable')
state['reachable'] = False
st, d = call('GET', '/api/base-status'); ok(d['paired'] and not d['reachable'] and 'announce' in d['error'], 'paired but silent -> reachable False with the reason')

state['scan'] = [{'dev_name': 'eufy Baby Sock AAAA', 'mac': 'mac-token-aaaa', 'rssi': -70},
                 {'dev_name': 'eufy Baby Sock BBBB', 'mac': 'mac-token-bbbb', 'rssi': -20}]
st, d = call('POST', '/api/sock/scan')
ok(d['ok'] and [x['name'] for x in d['socks']] == ['eufy Baby Sock BBBB', 'eufy Baby Sock AAAA'], 'scan lists socks strongest first')
ok('mac' not in json.dumps(d).lower() and 'mac-token' not in json.dumps(d), 'scan response never exposes a MAC')

calls.clear()
st, d = call('POST', '/api/sock/bind', {'name': 'eufy Baby Sock AAAA'})
ok(d['ok'] and d['sent'] and d['name'] == 'eufy Baby Sock AAAA', 'bind picks the sock the person chose')
ok(calls == ['lock+', 3500, 3501, ('mac', 'mac-token-aaaa'), 'lock-'], f'fresh scan, then bind with that sock\'s MAC, one lock span: {calls}')

calls.clear(); st, d = call('POST', '/api/sock/bind', {'name': 'gone'}); ok(d['ok'] and ('mac', 'mac-token-bbbb') in calls, 'unknown name falls back to the strongest sock')
state['scan'] = []; st, d = call('POST', '/api/sock/bind', {}); ok(not d['ok'] and 'no sock found' in d['error'], 'no sock in range -> clear error, no bind sent')
state['scan'] = [{'dev_name': 'x Sock', 'mac': 'mac-token-cccc', 'rssi': 0}]; state['fail'] = True
st, d = call('POST', '/api/sock/scan'); ok(not d['ok'] and 'boom' in d['error'], 'client failure -> error JSON, server keeps running')
st, d = call('POST', '/api/sock/bind', {}); ok(not d['ok'] and 'boom' in d['error'], 'bind client failure -> error JSON')
state['fail'] = False
st, d = call('GET', '/api/sock/status'); ok(d['connected'] is True, 'telemetry seen -> connected')
state['telemetry'] = False; st, d = call('GET', '/api/sock/status'); ok(d['connected'] is False and 'detail' in d, 'no telemetry -> connected False')
ok(fake_srv._lock.acquire(blocking=False), 'in-process lock released after every request'); fake_srv._lock.release()
ok(state['held'] == 0, 'LAN lock released after every request')
print(f'{fails} FAILED' if fails else 'all sock-api tests passed'); sys.exit(1 if fails else 0)
