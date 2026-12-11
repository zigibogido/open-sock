#!/usr/bin/env python3
"""Summarise what a base did in a capture (classic pcap): DNS names asked and answered, TCP
connections with their outcome and HTTP request/status lines, other UDP. Never prints bodies.
Usage: python3 tools/summarize_base_pcap.py x.pcap [base-ip]"""
import collections
import struct
import sys
import time

base = sys.argv[2] if len(sys.argv) > 2 else '10.10.10.10'
data = open(sys.argv[1], 'rb').read()
assert data[:4] == b'\xd4\xc3\xb2\xa1', 'expected a little-endian classic pcap'
link = struct.unpack_from('<I', data, 20)[0]
l2 = {1: 14, 101: 0, 113: 16}[link]
off, conns, udp, events, t0 = 24, {}, collections.Counter(), [], None


def clock(t):
    return time.strftime('%H:%M:%S', time.gmtime(t))


while off + 16 <= len(data):
    sec, usec, n, _ = struct.unpack_from('<IIII', data, off)
    ip = data[off + 16 + l2:off + 16 + n]
    off += 16 + n
    t = sec + usec / 1e6
    if len(ip) < 20 or ip[0] >> 4 != 4:
        continue
    h, total = (ip[0] & 15) * 4, struct.unpack_from('>H', ip, 2)[0]
    src, dst = ('.'.join(map(str, ip[i:i + 4])) for i in (12, 16))
    seg = ip[h:total]
    if ip[9] == 17:
        sport, dport = struct.unpack_from('>HH', seg)
        p = seg[8:]
        if 53 in (sport, dport):
            i, labels = 12, []
            while i < len(p) and p[i]:
                labels.append(p[i + 1:i + 1 + p[i]].decode('ascii', 'replace'))
                i += 1 + p[i]
            qtype = struct.unpack_from('>H', p, i + 1)[0]
            if dport == 53:
                events.append((t, f'DNS? {".".join(labels)} type {qtype}'))
            else:
                events.append((t, f'DNS! {".".join(labels)} type {qtype} rcode {p[3] & 15} '
                                  f'answers {struct.unpack_from(">H", p, 6)[0]}'))
        else:
            udp[(src, dst, dport)] += 1
    elif ip[9] == 6:
        sport, dport, seq = struct.unpack_from('>HHI', seg)
        flags, payload = seg[13], seg[(seg[12] >> 4) * 4:]
        out = src == base
        key = (sport, dst, dport) if out else (dport, src, sport)
        c = conns.setdefault(key, {'t': t, 'flags': collections.Counter(), 'lines': []})
        who = 'base' if out else 'peer'
        for bit, name in ((1, 'FIN'), (2, 'SYN'), (4, 'RST')):
            if flags & bit:
                c['flags'][f'{who}-{name}'] += 1
        first = payload.split(b'\r\n', 1)[0]
        if first.startswith((b'GET ', b'POST ', b'HTTP/')):
            line = f'{who}: {first.decode("ascii", "replace").split("?")[0]}'
            if line not in c['lines']:
                c['lines'].append(line)

for (sport, peer, dport), c in conns.items():
    events.append((c['t'], f'TCP {peer}:{dport} {dict(c["flags"])} {c["lines"]}'))
for t, e in sorted(events):
    print(clock(t), e)
for (src, dst, dport), n in udp.most_common(12):
    print(f'UDP {src} -> {dst}:{dport} x{n}')
