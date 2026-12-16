#!/usr/bin/env python3
"""SKETCH -- fake-cloud HTTP endpoints for scripts/main.py's self-host
stack. Not wired up yet; mirrors server.py's existing BaseHTTPRequestHandler
style for consistency rather than pulling in a framework.

Promotes the ad-hoc behaviour already proven live (see docs/findings.md,
2026-12-01/02 entries) into something `main.py` can run permanently:
- every endpoint except get_p2p_connectinfo only ever needs a generic
  {"code":0,"msg":"Succeed!","data":{}} -- proven sufficient to let a real
  base complete binding and LAN control.
- get_p2p_connectinfo is the one endpoint the base actually needs real,
  per-station data from -- it's what the device's own AES key and PPCS
  identity end up derived from (see the AES-key-derivation finding), so
  this is where cloud/registry.py's mint-or-reuse logic lives.
"""
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import crack_license
from cloud import registry

GENERIC_OK = {'code': 0, 'msg': 'Succeed!', 'data': {}}

# Endpoints that need nothing but the generic ack -- confirmed live, every
# base call in this set was answered with a bare success body and LAN still
# came up once get_p2p_connectinfo carried real data.
STUB_PATHS = {
    '/v2/hub/bind_hub',
    '/v2/hub/unbind_hub_force',
    '/v2/hub/update_hub_info',
    '/v2/hub/cipher/generate',
    '/v2/hub/upload_hub_params',
    '/v2/hub/check_hub',
    # Sock add (cmd 3501): the base POSTs bind_devs and treats anything but
    # code 0 as failure, then rolls back with unbind_devs (a 404 here was the
    # live "ready to add, then unable to add" -- 2026-12-05). zx_hub_bind_devs
    # only needs HTTP 200 + a JSON `code`; it parses no `data`.
    '/v2/hub/bind_devs',
    '/v2/hub/unbind_devs',
    # Upload-only device calls that follow a successful add; the base parses
    # no data from these. (get_* device calls are NOT stubbed: they need real
    # data -- add them from observed 404s once their replies are decompiled.)
    '/v2/hub/update_devs_info',
    '/v2/hub/upload_devs_params',
    '/v2/hub/upload_batch_devs_params',
    '/v2/event/hub/upload_sensor_record',  # event upload, seen as a 404 after a sock add
    '/v2/hub/care/upload_sleep_detail_data',  # upload-only; seen as a 404 on the live base (2026-12-16)
}


def handle_get_p2p_connectinfo(body: dict) -> dict:
    station_sn = body.get('station_sn')
    if not station_sn:
        return {'code': 1, 'msg': 'missing station_sn'}
    entry = registry.get(station_sn)
    if entry is None:
        entry = registry.mint(station_sn)  # self-minted DID + computed license
    return {
        'code': 0,
        'msg': 'Succeed.',
        'data': {
            'did_id': entry['did_id'],
            'station_sn': station_sn,
            'p2p_did': entry['p2p_did'],
            'push_did': entry['p2p_did'],
            'p2p_license': entry['p2p_license'],
            'push_license': '',
            'ndt_did': entry['p2p_did'],
            'ndt_license': '',
            'wakeup_flag': 0,
            'server_id': 1,
            'create_time': int(time.time()),
            'update_time': int(time.time()),
            'status': 1,
            # dummy connection strings: confirmed NOT validated locally by
            # hub_daemon.elf (variant-2 result) -- real-looking shape only
            # matters if some other consumer ever parses these fields.
            'p2p_conn': entry['p2p_conn'],
            'app_conn': entry['app_conn'],
            'wipn_enc_dec_key': '',
            'wipn_ndt_aes128key': '',
            'query_server_did': '',
            'prefix': entry['p2p_did'].split('-')[0],
            'wakeup_key': entry['wakeup_key'],
            'query_servers': [],
            'country': 'US',
        },
    }


class Handler(BaseHTTPRequestHandler):
    server_version = 'eufy-fakecloud/1'

    def log_message(self, fmt, *args):
        sys.stderr.write(f'[{time.strftime("%H:%M:%S")}] {fmt % args}\n')

    def _send_json(self, status: int, obj: dict):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json;charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length) if length else b'{}'
        bad_json = None
        try:
            body = json.loads(raw) if raw else {}
        except Exception as e:
            body, bad_json = {}, e
            # Path/length/error only -- bodies carry serials and credentials.
            sys.stderr.write(f'[{time.strftime("%H:%M:%S")}] non-JSON body on {self.path}: '
                             f'{len(raw)} bytes, {type(e).__name__}: {e}\n')

        # Stub paths only need an ack: the base's update_devs_info body is not
        # valid JSON (live 2026-12-05, a 400 here left the sock's params out of
        # the dump), so never reject those on a parse failure.
        if self.path in STUB_PATHS:
            return self._send_json(200, GENERIC_OK)
        if bad_json is not None:
            return self._send_json(400, {'code': 1, 'msg': 'invalid JSON'})
        if self.path == '/v2/hub/get_p2p_connectinfo':
            return self._send_json(200, handle_get_p2p_connectinfo(body))
        return self._send_json(404, {'code': 404, 'msg': 'unknown endpoint'})


def serve(host: str = '0.0.0.0', port: int = 8080):
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f'[*] fake-cloud listening on http://{host}:{port}')
    httpd.serve_forever()


if __name__ == '__main__':
    serve()
