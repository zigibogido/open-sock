#!/usr/bin/env python3
"""Minimal SNTP server for an isolated network: answers with this host's clock.

The base boots with its clock at 1970 and asks one NTP server once per boot (it
rotates time.windows.com, pool.ntp.org, time4.google.com, ...). Point DNS for
those names at this host and let UDP 123 from the base reach it
(docs/isolated-network.md). Replies as stratum 2 so a client treats it as
usable; mirrors the request's version and originate timestamp.

  sudo python3 ntp_responder.py --bind 10.10.10.1     # port 123 needs root/CAP_NET_BIND_SERVICE
"""
import argparse
import socket
import struct
import time

NTP_EPOCH = 2208988800  # seconds between 1900-01-01 and 1970-01-01


def _ts(t: float):
    sec = int(t)
    return sec + NTP_EPOCH, int((t - sec) * 2**32)


def build_reply(request: bytes, refid: bytes, now: float = None):
    """The reply for a client (mode 3) request, or None for anything else."""
    if len(request) < 48 or (request[0] & 7) != 3:
        return None
    rx = time.time() if now is None else now
    vn = (request[0] >> 3) & 7
    if vn not in (1, 2, 3, 4):
        vn = 3
    rs, rf = _ts(rx)
    ts_s, ts_f = _ts(rx if now is not None else time.time())
    return struct.pack('>BBBbII4sII8sIIII',
                       (vn << 3) | 4, 2, request[2], -20,   # LI=0, version, mode 4 (server), stratum 2
                       0, 0x100, refid,                     # root delay, root dispersion, reference id
                       rs, rf, request[40:48],              # reference time, originate = client's transmit
                       rs, rf, ts_s, ts_f)                  # receive time, transmit time


def serve(sock: socket.socket, refid: bytes) -> None:
    while True:
        data, addr = sock.recvfrom(512)
        reply = build_reply(data, refid)
        if reply:
            sock.sendto(reply, addr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--bind', required=True, help="the isolated network's address, e.g. 10.10.10.1")
    ap.add_argument('--port', type=int, default=123)
    a = ap.parse_args()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((a.bind, a.port))
    serve(sock, socket.inet_aton(a.bind))


if __name__ == '__main__':
    main()
