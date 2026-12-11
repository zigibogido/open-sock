#!/usr/bin/env python3
"""LAN search targets: a set EUFY_BASE_IP is used alone; unset, the rig address and broadcast."""
import os
import socket
import sys

os.environ.pop('EUFY_BASE_IP', None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import eufy_client as c


class Fake:
    def __init__(self):
        self.sent, self.broadcast = [], False

    def setsockopt(self, level, opt, value):
        self.broadcast = opt == socket.SO_BROADCAST and value == 1

    def sendto(self, data, addr):
        if addr[0] == '10.10.10.10':
            raise OSError('network unreachable')
        self.sent.append((data, addr))


s = Fake()
c._lan_search(s, c.BASE_IP)
assert s.broadcast and s.sent == [(bytes.fromhex('f1300000'), ('255.255.255.255', 32108))]
s = Fake()
c._lan_search(s, '192.0.2.5')
assert [a for _, a in s.sent] == [('192.0.2.5', 32108)]
assert 'EUFY_BASE_IP' in c._not_found('') and '192.0.2.5' in c._not_found('192.0.2.5')
print('discovery: all passed')
