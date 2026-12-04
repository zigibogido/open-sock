#!/usr/bin/env python3
"""SKETCH -- HTTPS server for the one-time BLE pairing wizard. Serves the
static setup/web/ page (Web Bluetooth + the JS port of
ble_pairing_client.py's handshake) and a small API for the page to hand off
its result once pairing succeeds.

Deliberately NOT the thing that talks BLE itself -- that happens in the
browser tab via navigator.bluetooth (see docs/self-host-plan.md's note on
why ble_pairing_client.py can't be called directly from a page). This
server's only jobs: serve the page over a secure context, and record the
station_sn this base reported so cloud/registry.py can mint its identity
on the base's first real get_p2p_connectinfo call.
"""
import json
import os
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from setup import certs, tz_posix

WEB_DIR = Path(__file__).parent / 'web'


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
        rel = self.path.lstrip('/') or 'index.html'
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
            return self.send_error(404)
        if not target.is_file():
            target = WEB_DIR / 'index.html'
        data = target.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html' if target.suffix == '.html' else 'application/javascript')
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

    def do_POST(self):
        if self.path != '/api/pair-complete':
            return self.send_error(404)
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length) or b'{}')
        station_sn = body.get('station_sn')
        if not station_sn:
            return self._send_json(400, {'ok': False, 'error': 'missing station_sn'})
        # TODO: nothing else needed here yet -- cloud_server.py mints the
        # base's identity lazily on its first get_p2p_connectinfo call, so
        # this is mostly a confirmation echo for the wizard UI right now.
        return self._send_json(200, {'ok': True})


def build_https_server(host: str, port: int) -> ThreadingHTTPServer:
    cert_path, key_path = certs.ensure_cert()
    httpd = ThreadingHTTPServer((host, port), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    return httpd
