#!/usr/bin/env python3
"""Fake "what is my public IP" responder for an isolated (no-internet) network.

After joining Wi-Fi the base asks public IP-echo services (icanhazip.com,
ident.me, ipecho.net/plain, whatismyip.akamai.com, tnx.nl/ip,
myip.dnsomatic.com) over plain HTTP on port 80 and will not start its cloud
registration until one answers with something that looks like a public IP. Point
DNS for those names at this host and redirect port 80 from the base to this
responder (docs/isolated-network.md). Any path and Host gets the same answer.

The IP only has to look public: the firmware rejects loopback/private-looking
answers (127.*, 192.168.*, 172.16.*). The default below is an arbitrary
public-looking address that worked live; documentation ranges (RFC 5737) were
never tested, so avoid them.

  python3 ipecho_responder.py --bind 10.10.10.1 --port 8099 [--ip 82.45.113.27]
"""
import argparse
import http.server

DEFAULT_IP = '82.45.113.27'


def make_handler(ip: str):
    body = (ip + '\n').encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def make_server(bind: str, port: int, ip: str = DEFAULT_IP) -> http.server.HTTPServer:
    return http.server.HTTPServer((bind, port), make_handler(ip))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--bind', required=True, help="the isolated network's address, e.g. 10.10.10.1")
    ap.add_argument('--port', type=int, default=8099)
    ap.add_argument('--ip', default=DEFAULT_IP, help='the public-looking IP to report')
    a = ap.parse_args()
    make_server(a.bind, a.port, a.ip).serve_forever()


if __name__ == '__main__':
    main()
