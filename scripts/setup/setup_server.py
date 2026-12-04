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
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from setup import certs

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
