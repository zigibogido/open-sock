#!/usr/bin/env python3
"""Raw HTTP listener for the base's as_domain calls (run on the rooted phone via Termux python).
Logs every request. Answers locally with REPLY, except paths in RELAY_PATHS, which are forwarded
over HTTPS to RELAY_HOST and the real response is logged and returned to the base.
usage: tcp_logger.py <logfile> <port> [<port> ...]
env:   REPLAY_FILE=<json> (serve cached reply for REPLAY_PATH, takes precedence over relay)
       RELAY_HOST=care-app.eufylife.com RELAY_PATHS=/v2/hub/get_p2p_connectinfo (comma separated; empty = no relay)"""
import http.client, os, socket, ssl, sys, threading, time

REPLY = b'{"code":0,"msg":"Succeed!","data":{}}'
RELAY_HOST = os.environ.get("RELAY_HOST", "")
REPLAY_FILE = os.environ.get("REPLAY_FILE", "")  # JSON body served for REPLAY_PATH (no contact with the real server)
REPLAY_PATH = os.environ.get("REPLAY_PATH", "/v2/hub/get_p2p_connectinfo")
RELAY_PATHS = [p for p in os.environ.get("RELAY_PATHS", "").split(",") if p]

def serve(port, log):
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port)); s.listen(8)
    while True:
        c, a = s.accept()
        threading.Thread(target=handle, args=(c, a, port, log), daemon=True).start()

def read_request(c):
    c.settimeout(8); data = b""
    try:
        while b"\r\n\r\n" not in data and len(data) < 65536:
            d = c.recv(4096)
            if not d: break
            data += d
        head, _, body = data.partition(b"\r\n\r\n")
        n = 0
        for line in head.split(b"\r\n")[1:]:
            if line.lower().startswith(b"content-length:"): n = int(line.split(b":", 1)[1])
        while len(body) < n:
            d = c.recv(4096)
            if not d: break
            body += d
        return data, head, body
    except Exception:
        return data, data, b""

def handle(c, a, port, log):
    data, head, body = read_request(c)
    first = head.split(b"\r\n", 1)[0].decode("latin1")
    parts = first.split(" ")
    path = parts[1] if len(parts) > 1 else ""
    out, note = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(REPLY)) + REPLY, "local"
    if REPLAY_FILE and path == REPLAY_PATH:
        rb = open(REPLAY_FILE, "rb").read()
        out, note = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(rb)) + rb, f"replayed resp_len={len(rb)}"
    elif RELAY_HOST and path in RELAY_PATHS:
        try:
            h = http.client.HTTPSConnection(RELAY_HOST, 443, timeout=15, context=ssl.create_default_context())
            h.request("POST", path, body, {"Content-Type": "application/json;charset=utf-8"})
            r = h.getresponse(); rb = r.read()
            out = b"HTTP/1.1 %d OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % (r.status, len(rb)) + rb
            note = f"relayed status={r.status} resp_len={len(rb)} resp={rb[:3000]!r}"
        except Exception as e:
            note = f"relay-error {e!r}"
    with open(log, "a") as f:
        f.write(f"{time.time():.1f} port={port} peer={a[0]} len={len(data)} reply={note}\nASC {data[:1500].decode('latin1')!r}\n\n")
    try: c.sendall(out)
    except Exception: pass
    c.close()

if __name__ == "__main__":
    log = sys.argv[1]
    for p in sys.argv[2:]: threading.Thread(target=serve, args=(int(p), log), daemon=True).start()
    while True: time.sleep(60)
