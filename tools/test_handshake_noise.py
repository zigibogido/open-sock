#!/usr/bin/env python3
"""Unrelated packets must not use up the handshake's tries."""
import os
import socket
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import eufy_client as c


class Noisy:
    def __init__(self, packets):
        self.packets, self.sends = list(packets), 0

    def settimeout(self, t):
        pass

    def recvfrom(self, n):
        if not self.packets:
            raise socket.timeout
        return self.packets.pop(0), ('192.0.2.5', 1)

    def send(self):
        self.sends += 1


s = Noisy([b'\xf1\xd0junk'] * 50 + [b'\xf1\x41ok'])
assert c._await_reply(s, b'\xf1\x41', s.send, 6, 1)[0] == b'\xf1\x41ok' and s.sends == 1
s = Noisy([b'\xf1\xd0junk'] * 50)
assert c._await_reply(s, b'\xf1\x41', s.send, 3, 0.05) == (None, None) and s.sends == 3
print('handshake noise: all passed')
