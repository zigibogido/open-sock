#!/usr/bin/env python3
"""cmd 3519 (HR/SpO2 alerts) goes out as the real app's full 11-field payload, in its order.
Checks the server fill-in, that the packet has the app's captured size (368 bytes), and the
dashboard page's setAlerts(). (Shape parity with the app, not a proven requirement: the base
does not enforce the subtype length field for JSON commands.)
Run: python3 tools/test_alerts_payload.py"""
import http.client, json, os, re, shutil, subprocess, sys, threading
from http.server import ThreadingHTTPServer
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
os.environ['EUFY_AES_KEY'], os.environ['EUFY_ACCOUNT_ID'] = '0123456789abcdef', 'a' * 40
import eufy_client as ec
ec._ENV_KEY, ec._ENV_ACCOUNT = '0123456789abcdef', 'a' * 40
import server

fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

sent = []
ec.write_setting = lambda cmd, payload, duration=8.0: (sent.append((cmd, payload)) or {'sent': {'cmd': cmd}, 'telemetry': None, 'params': []})
srv = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
def post(body):
    c = http.client.HTTPConnection('127.0.0.1', port); c.request('POST', '/api/settings/alerts', json.dumps(body), {'Content-Type': 'application/json'})
    r = c.getresponse(); return r.status, r.read()

eight = {"hr_advance_enable": 1, "oxy_advance_enable": 1, "hr_warning_down": 100, "hr_warning_up": 250,
         "hr_dangerous_down": 40, "hr_dangerous_up": 240, "o2_warning_down": 90, "o2_dangerous_down": 90}
st, _ = post(eight)
cmd, payload = sent[-1]
ok(st == 200 and cmd == 3519 and len(payload) == 11, 'the old 8-field body is completed to 11 fields')
ok(payload['hr_warning_down_real'] == 100 and payload['hr_warning_up_real'] == 250 and payload['o2_warning_down_real'] == 90, '_real fields mirror the matching warning values')
ok(list(payload) == sorted(payload), 'payload keys are in the app\'s alphabetical order')

# an explicit _real value from the caller is kept
post(dict(eight, hr_warning_up_real=251)); ok(sent[-1][1]['hr_warning_up_real'] == 251, 'caller-supplied _real value is not overwritten')
st, body = post({k: v for k, v in eight.items() if k != 'hr_warning_up'}); ok(st == 400 and b'missing' in body, 'missing required fields still rejected (400)')

# the packet has the same size as the app's captured one (the subtype's length field, 368)
pkt = ec.build_command_packet({'cmd': 3519, 'payload': payload}, 1)
ct_len = len(pkt) - 24
claimed = int.from_bytes(ec.COMMAND_SUBTYPES[3519][2:4], 'little')
ok(ct_len == claimed == 368, f'ciphertext {ct_len} bytes == the app\'s captured size {claimed}')
short = ec.build_command_packet({'cmd': 3519, 'payload': eight}, 1)
ok(len(short) - 24 != claimed, f'(the old 8-field payload was {len(short) - 24} bytes)')

# the dashboard page's real setAlerts() sends the _real fields
if shutil.which('node'):
    html = open(os.path.join(ROOT, 'scripts/web/index.html')).read()
    fn = re.search(r'async function setAlerts\(\) \{.*?\n\}\n', html, re.S).group(0)
    js = """
    const vals = {hr_warning_down: '100', hr_warning_up: '250', hr_dangerous_down: '40', hr_dangerous_up: '240', o2_warning_down: '90', o2_dangerous_down: '90'};
    const document = { getElementById: (id) => ({ value: vals[id], checked: true }) };
    let body = null; const setStatus = () => {}; const api = async (u, o) => { body = JSON.parse(o.body); return { params: [] }; };
    %s
    setAlerts().then(() => console.log(JSON.stringify(body)));""" % fn
    out = subprocess.run(['node', '-e', js], capture_output=True, text=True).stdout.strip()
    b = json.loads(out)
    ok(b.get('hr_warning_down_real') == 100 and b.get('hr_warning_up_real') == 250 and b.get('o2_warning_down_real') == 90, 'dashboard setAlerts() sends the three _real fields')
else:
    print('SKIP page check (node not available)')
print(f'{fails} FAILED' if fails else 'all alert-payload tests passed'); sys.exit(1 if fails else 0)
