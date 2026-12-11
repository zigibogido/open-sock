#!/usr/bin/env python3
"""Does a base answer a LAN broadcast? Sends the 4-byte LAN search (no credentials, writes
nothing) and prints the address of each responder. Stdlib only.
Usage: python3 tools/find_base.py [broadcast-address ...]   (default 255.255.255.255)"""
import os
import socket
import sys

targets = sys.argv[1:] or ['255.255.255.255']
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(('', int(os.environ.get('EUFY_LOCAL_PORT', '32109'))))
    s.settimeout(1)
    found = set()
    for _ in range(6):
        for t in targets:
            try:
                s.sendto(bytes.fromhex('f1300000'), (t, 32108))
            except OSError as e:
                print(f'{t}: send failed: {e}')
        try:
            while True:
                data, addr = s.recvfrom(2048)
                if data[:2] == b'\xf1\x41':
                    found.add(addr[0])
        except socket.timeout:
            pass
print('replied:', ', '.join(sorted(found)) or 'nothing')
