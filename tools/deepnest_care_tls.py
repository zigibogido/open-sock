#!/usr/bin/env python3
"""Fake care-app HTTPS responder for the isolated "Deepnest" test rig.

The base does NOT validate the TLS cert (confirmed 2026-12-05: it completed a
handshake against a throwaway self-signed cert) and calls
POST /v2/hub/unbind_hub_force over HTTPS to care-app.eufylife.com at factory
reset. This answers every request with a success body so we can see whether
the base then proceeds (e.g. to as_domain on :8080).

Usage (on the rig VM, behind the nat REDIRECT 443 -> 9443 for the base only):
  python3 deepnest_care_tls.py CERT KEY [PORT] [LOGFILE]
The log records method/path/Host and the body KEYS only (never values: bodies
carry the serial and sec_code).
"""
import http.server, json, ssl, sys, time

CERT, KEY = sys.argv[1], sys.argv[2]
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 9443
LOG = sys.argv[4] if len(sys.argv) > 4 else "care_tls.log"
GENERIC = {"code": 0, "msg": "Succeed!", "data": {}}
# Per-path replies. The hub daemon logs "remote timezone[%s]" right after
# check_hub (firmware strings), so check_hub carries a time_zone. Key name is a
# best guess from the daemon's string table; adjust after seeing the next call.
# The daemon also has an "account is NULL" failure string right after check_hub,
# so the reply echoes the request's account back (never logged, only returned).
def check_hub_reply(req):
    acct = req.get("account")
    data = {"time_zone": "UTC0"}
    if acct:
        data["account"] = acct
        data["account_id"] = acct
    return {"code": 0, "msg": "Succeed!", "data": data}


PER_PATH = {"/v2/hub/check_hub": check_hub_reply}


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _handle(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        req = {}
        try:
            req = json.loads(raw) if raw else {}
            keys = sorted(req)
        except Exception:
            keys = ["<non-json>"]
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {self.command} {self.path} "
                    f"host={self.headers.get('Host')} bytes={n} keys={keys}\n")
        fn = PER_PATH.get(self.path)
        reply = json.dumps(fn(req) if fn else GENERIC).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Content-Length", str(len(reply)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(reply)

    do_GET = do_POST = do_PUT = _handle

    def log_message(self, *a):
        pass


ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(CERT, KEY)
srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H)
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
srv.serve_forever()
