#!/usr/bin/env python3
"""Offline tests for the "already in the Eufy app" branch (no base, no network)."""
import contextlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import eufy_client as ec
from setup import connect as c

announce = bytes.fromhex('f1410014') + b'TESTPFX\0' + (1234).to_bytes(4, 'big') + b'ABCDE\0\0\0'
assert ec.parse_did(announce) == 'TESTPFX-001234-ABCDE'

os.environ.pop('EUFY_AES_KEY', None)
os.environ.pop('EUFY_ACCOUNT_ID', None)
path = os.path.join(tempfile.mkdtemp(), 'active_base.json')
state = {'volume': 10, 'accept': True, 'readable': True}


def read_params():
    if not state['readable']:
        raise ec.EufyBaseError('no params dump')


def write_volume(v, play_tone=True):
    assert play_tone is False
    if not state['accept']:
        raise ec.EufyBaseError(state.get('error', 'the base did not apply cmd 1235 after 3 tries'))
    state['volume'] = v


ec.read_did = lambda: 'TESTPFX-001234-ABCDE'
ec.read_params, ec.write_volume = read_params, write_volume
ec.read_volume = lambda: state['volume']
c.eufy_account.fetch_account_id = lambda *a: 'testaccount'


def run(serial='testserial000000'):
    try:
        c.connect(serial, 'someone', 'secretpw', 'NZ', path, contextlib.nullcontext())
    except c.ConnectError as e:
        return str(e)


assert '16' in run('short') and not os.path.exists(path)
state['readable'] = False
assert 'serial' in run() and not os.path.exists(path)
state['readable'], state['accept'] = True, False
assert 'ignored' in run() and not os.path.exists(path)
state['error'] = 'no reply from a base on the network'
assert 'lost contact' in run() and not os.path.exists(path)
del state['error']
state['accept'] = True
assert run() is None and state['volume'] == 10
saved = open(path).read()
assert 'secretpw' not in saved and os.stat(path).st_mode & 0o777 == 0o600
assert json.loads(saved) == {'station_sn': 'TESTSERIAL000000', 'account_id': 'testaccount',
                             'aes_key': 'L000000-001234-A'}
state['accept'] = False   # a failed attempt keeps the working credentials
assert run('OTHERSERIAL00000') and open(path).read() == saved

# The HTTP endpoint, with the LAN and login still faked.
import http.client
import threading
import types
from http.server import ThreadingHTTPServer

sys.modules['server'] = types.SimpleNamespace(_lock=contextlib.nullcontext())
from setup import setup_server

setup_server.CREDENTIALS_PATH = path
setup_server.Handler.log_message = lambda *a: None
httpd = ThreadingHTTPServer(('127.0.0.1', 0), setup_server.Handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()


def post(body):
    h = http.client.HTTPConnection('127.0.0.1', httpd.server_address[1], timeout=10)
    h.request('POST', '/api/connect', json.dumps(body))
    return json.load(h.getresponse())


form = {'serial': 'TESTSERIAL000000', 'email': 'someone', 'password': 'secretpw', 'country': 'NZ'}
state['accept'] = True
assert post(form)['ok'] is True
h = http.client.HTTPConnection('127.0.0.1', httpd.server_address[1], timeout=10)
h.request('GET', '/api/connect/progress')
steps = json.load(h.getresponse())['steps']
assert len(steps) == 7 and steps[0].startswith('Looking') and steps[-1].startswith('Test write applied')
assert not any(s in ' '.join(steps) for s in ('secretpw', 'testaccount', 'TESTSERIAL', 'L000000'))
assert post({**form, 'password': ''})['ok'] is False


def captcha(*a):
    raise c.eufy_account.CaptchaRequired('c1', 'data:image/png;base64,AA==')


c.eufy_account.fetch_account_id = captcha
assert post(form)['need'] == 'captcha'
httpd.shutdown()
print('connect_existing: all passed')
