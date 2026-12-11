#!/usr/bin/env python3
"""SKETCH -- HTTPS server for the one-time BLE pairing wizard. Serves the
static setup/web/ page (Web Bluetooth + the JS port of
ble_pairing_client.py's handshake) and a small API for the page to hand off
its result once pairing succeeds.

Deliberately NOT the thing that talks BLE itself -- that happens in the
browser tab via navigator.bluetooth (see docs/self-host-plan.md's note on
why ble_pairing_client.py can't be called directly from a page). This
server's only jobs: serve the page over a secure context, and -- once the
wizard reports success -- mint/reuse this base's fake-cloud identity via
cloud/registry.py and persist the derived LAN AES key + account id so
eufy_client.py has working credentials without a manual extraction step.
"""
import json
import os
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from cloud import registry
from setup import certs, tz_posix

WEB_DIR = Path(__file__).parent / 'web'
CREDENTIALS_PATH = os.environ.get('EUFY_CREDENTIALS_PATH', '/data/active_base.json')


class Handler(BaseHTTPRequestHandler):
    server_version = 'eufy-setup/1'

    def _send_json(self, status: int, obj: dict):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/api/timezone'):
            return self._handle_timezone()
        if self.path == '/api/cloud-domain':
            return self._handle_cloud_domain()
        if self.path == '/api/base-status':
            return self._handle_base_status()
        if self.path == '/api/sock/status':
            return self._handle_sock_status()
        if self.path == '/api/connect/progress':
            return self._send_json(200, {'steps': self.connect_progress})
        rel = self.path.lstrip('/') or 'index.html'
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
            return self.send_error(404)
        if not target.is_file():
            target = WEB_DIR / 'index.html'
        data = target.read_bytes()
        self.send_response(200)
        ctype = {'.html': 'text/html', '.css': 'text/css'}.get(target.suffix, 'application/javascript')
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_timezone(self):
        qs = parse_qs(urlsplit(self.path).query)
        iana = (qs.get('iana') or [''])[0]
        if not iana:
            return self._send_json(400, {'ok': False, 'error': 'missing ?iana='})
        try:
            posix = tz_posix.posix_tz_string(iana)
        except (ValueError, FileNotFoundError) as e:
            return self._send_json(404, {'ok': False, 'error': str(e)})
        return self._send_json(200, {
            'ok': True,
            'posix': posix,
            # see tz_posix.py's UNVERIFIED_DEFAULT_SUFFIX docstring note --
            # included separately so the page can show it's a guess, not
            # bundled silently into `posix`.
            'field': tz_posix.eufy_time_zone_field(iana),
            'suffix_confirmed': False,
        })

    def _handle_cloud_domain(self):
        # The base speaks plain HTTP (no TLS) to whatever scheme/host/port
        # msg_id 5's as_domain gives it -- confirmed live, see
        # docs/findings.md's "Open question 3 RESULT" (2026-12-01). It must
        # be cloud_server.py's port (EUFY_CLOUD_PORT, default 8080), NOT
        # this HTTPS setup server's own port -- those are two different
        # components in main.py.
        #
        # EUFY_CLOUD_DOMAIN overrides the derived value entirely -- needed
        # whenever the cloud listener is bound to a *different* address
        # than the one the wizard page itself was loaded from (e.g. a
        # multi-homed host where the wizard is reached on the main LAN but
        # cloud_server.py is deliberately bound only to the base's own
        # isolated-network interface, so deriving from this request's own
        # Host header would point at an address nothing is listening on).
        # Without it, host comes from the request itself, which is correct
        # whenever setup and cloud share the same bind scope (the common
        # single-NIC case).
        override = os.environ.get('EUFY_CLOUD_DOMAIN')
        if override:
            return self._send_json(200, {'ok': True, 'as_domain': override})
        host = (self.headers.get('Host') or 'localhost').split(':')[0]
        cloud_port = os.environ.get('EUFY_CLOUD_PORT', '8080')
        return self._send_json(200, {'ok': True, 'as_domain': f'http://{host}:{cloud_port}'})

    # --- sock step (after the base is paired) ---------------------------
    # All of these talk to the base over the LAN, so they take the same
    # in-process lock the dashboard API and sampler use (lan_server._lock),
    # then eufy_client's cross-process LAN lock for the shared UDP port.

    def _lan(self):
        import eufy_client
        import server as lan_server
        return eufy_client, lan_server

    def _handle_base_status(self):
        """Is the base paired (credentials saved) and answering on the LAN?
        The wizard polls this after pair-complete, and only offers the sock
        step once it says reachable."""
        paired = False
        try:
            data = json.loads(Path(CREDENTIALS_PATH).read_text())
            paired = bool(data.get('aes_key') and data.get('account_id'))
        except (OSError, ValueError):
            pass
        dash_port = int(os.environ.get('EUFY_PORT', '8420'))
        if not paired:
            return self._send_json(200, {'ok': True, 'paired': False, 'reachable': False,
                                         'dashboard_port': dash_port})
        eufy_client, lan_server = self._lan()
        try:
            with lan_server._lock:
                with eufy_client.EufyBaseSession():
                    pass
            return self._send_json(200, {'ok': True, 'paired': True, 'reachable': True,
                                         'dashboard_port': dash_port})
        except eufy_client.EufyBaseError as e:
            return self._send_json(200, {'ok': True, 'paired': True, 'reachable': False,
                                         'error': str(e), 'dashboard_port': dash_port})

    def _handle_sock_scan(self):
        eufy_client, lan_server = self._lan()
        try:
            # The session takes the shared LAN file lock itself; one in-process session
            # (not a subprocess that always listens 30 s) -- see docs/findings.md.
            with lan_server._lock, eufy_client.EufyBaseSession() as sess:
                socks = eufy_client.scan_socks(sess)
        except eufy_client.EufyBaseError as e:
            return self._send_json(200, {'ok': False, 'error': str(e)})
        # Names and signal only -- the MAC stays on the server.
        return self._send_json(200, {'ok': True, 'socks': [
            {'name': d.get('dev_name', ''), 'rssi': d.get('rssi')} for d in socks]})

    def _handle_sock_bind(self):
        """Fresh scan, then cmd 3501 for the chosen sock, back to back in ONE session:
        the bind only works right after a scan (findings, "SOCK PAIRING WORKS FROM OUR
        OWN CLIENT"). The outcome is async (60 s + 30 s windows on the base) -- the page
        confirms via /api/sock/status."""
        length = int(self.headers.get('Content-Length', 0))
        try:
            body = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            return self._send_json(400, {'ok': False, 'error': 'invalid JSON'})
        want = body.get('name')
        eufy_client, lan_server = self._lan()
        try:
            with lan_server._lock, eufy_client.EufyBaseSession() as sess:
                socks = eufy_client.scan_socks(sess)
                if not socks:
                    return self._send_json(200, {'ok': False, 'error':
                        'no sock found -- is it on or next to the base? Re-seat it and try again.'})
                pick = next((d for d in socks if d.get('dev_name') == want), None) or socks[0]
                eufy_client.bind_sock(sess, pick['mac'])
        except eufy_client.EufyBaseError as e:
            return self._send_json(200, {'ok': False, 'error': str(e)})
        return self._send_json(200, {'ok': True, 'sent': True, 'name': pick.get('dev_name', '')})

    def _handle_sock_status(self):
        """Is the base receiving live sock telemetry (cmd 3503)? A long poll
        (~25 s) because the base pushes it about every 20 s."""
        eufy_client, lan_server = self._lan()
        try:
            with lan_server._lock:
                eufy_client.read_telemetry()
            return self._send_json(200, {'ok': True, 'connected': True})
        except eufy_client.EufyBaseError as e:
            return self._send_json(200, {'ok': True, 'connected': False, 'detail': str(e)})

    connect_progress = []  # stages of the latest connect attempt, no secrets

    def _handle_connect(self):
        """Adopt a base already set up in the Eufy app (setup/connect.py).
        The password is used for one login and never stored or logged."""
        import eufy_account
        from setup import connect
        eufy_client, lan_server = self._lan()
        try:
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
            fields = {k: str(body.get(k) or '') for k in ('serial', 'email', 'password', 'country')}
        except (ValueError, AttributeError):
            return self._send_json(400, {'ok': False, 'error': 'invalid JSON'})
        if not all(fields.values()):
            return self._send_json(400, {'ok': False, 'error': 'fill in every field'})
        captcha = None
        if body.get('captcha_id') and body.get('captcha_answer'):
            captcha = (str(body['captcha_id']), str(body['captcha_answer']))
        steps = Handler.connect_progress = []
        try:
            connect.connect(progress=steps.append, path=CREDENTIALS_PATH, lan_lock=lan_server._lock, captcha=captcha,
                            verify_code=str(body.get('verify_code') or '') or None, **fields)
        except eufy_account.CaptchaRequired as e:
            return self._send_json(200, {'ok': False, 'need': 'captcha',
                                         'captcha_id': e.captcha_id, 'image': e.image})
        except eufy_account.VerifyCodeRequired:
            return self._send_json(200, {'ok': False, 'need': 'verify_code'})
        except (eufy_account.LoginError, connect.ConnectError, eufy_client.EufyBaseError) as e:
            return self._send_json(200, {'ok': False, 'error': str(e)})
        return self._send_json(200, {'ok': True,
                                     'dashboard_port': int(os.environ.get('EUFY_PORT', '8420'))})

    def do_POST(self):
        if self.path == '/api/sock/scan':
            return self._handle_sock_scan()
        if self.path == '/api/sock/bind':
            return self._handle_sock_bind()
        if self.path == '/api/connect':
            return self._handle_connect()
        if self.path != '/api/pair-complete':
            return self.send_error(404)
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length) or b'{}')
        station_sn = body.get('station_sn')
        account = body.get('account')
        if not station_sn or not account:
            return self._send_json(400, {'ok': False, 'error': 'missing station_sn/account'})

        # Mint now rather than waiting for the base's own first
        # get_p2p_connectinfo call (~60-70s away) -- lets eufy_client.py
        # pick up working credentials as soon as this request returns,
        # instead of racing the base's own HTTP call to the fake cloud.
        # get() first so a re-pairing of an already-known station_sn keeps
        # its existing p2p_did/AES key rather than rotating it needlessly.
        entry = registry.get(station_sn) or registry.mint(station_sn)
        aes_key = registry.derive_aes_key(station_sn, entry['p2p_did'])

        credentials = {'station_sn': station_sn, 'account_id': account, 'aes_key': aes_key}
        Path(CREDENTIALS_PATH).write_text(json.dumps(credentials))

        return self._send_json(200, {'ok': True, **credentials})


def build_https_server(host: str, port: int) -> ThreadingHTTPServer:
    cert_path, key_path = certs.ensure_cert()
    httpd = ThreadingHTTPServer((host, port), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    return httpd
