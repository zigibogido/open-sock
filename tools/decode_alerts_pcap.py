#!/usr/bin/env python3
"""Print the alert-related writes (cmd 3516/3519) and param dumps (3516/3519) in a
LAN PPCS capture. Usage: env $(cat work/secrets/env) python3 tools/decode_alerts_pcap.py x.pcap
 Never prints account ids or serials."""
import json, os, struct, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import pure_aes

key = os.environ['EUFY_AES_KEY'].encode()
streams = {}  # (src, dst, sport, channel) -> {msgid: (time, data)}
with open(sys.argv[1], 'rb') as fh:
    data = fh.read()
assert data[:4] == b'\xd4\xc3\xb2\xa1', 'expected a little-endian classic pcap'
link, off = struct.unpack_from('<I', data, 20)[0], 24
while off + 16 <= len(data):
    sec, usec, n, _ = struct.unpack_from('<IIII', data, off)
    ip = data[off + 16 + (14 if link == 1 else 0):off + 16 + n]
    off += 16 + n
    if len(ip) < 28 or ip[0] >> 4 != 4 or ip[9] != 17:
        continue
    h = (ip[0] & 15) * 4
    src, dst = ('.'.join(map(str, ip[i:i + 4])) for i in (12, 16))
    p = ip[h + 8:]
    if len(p) > 8 and p[:2] == b'\xf1\xd0' and p[4] == 0xd1:
        k = (src, dst, ip[h:h + 2], p[5])
        streams.setdefault(k, {}).setdefault(int.from_bytes(p[6:8], 'big'), (sec + usec / 1e6, p[8:]))

out = []
for (src, dst, sport, ch), msgs in streams.items():
    buf, marks = bytearray(), []
    for i in sorted(msgs):
        marks.append((len(buf), msgs[i][0]))
        buf += msgs[i][1]
    pos = buf.find(b'XZYH')
    while pos != -1:
        nxt = buf.find(b'XZYH', pos + 4)
        ct = bytes(buf[pos + 16:nxt if nxt != -1 else len(buf)])
        pt = pure_aes.aes128_ecb_decrypt(ct[:len(ct) // 16 * 16], key) if len(ct) >= 16 else b''
        a = pt.find(b'{')
        if a != -1:
            try:
                obj = json.JSONDecoder().raw_decode(pt[a:].decode('utf-8', 'replace'))[0]
                out.append((max(t for o, t in marks if o <= pos), src, ch, obj))
            except ValueError:
                pass
        pos = nxt

last = None
for t, src, ch, o in sorted(out, key=lambda x: x[0]):
    ts = time.strftime('%H:%M:%S', time.gmtime(t))
    if 'params' in o:
        v = ' '.join(f"{p['param_type']}/{p['dev_type']}={p['param_value']}" for p in o['params']
                     if p['param_type'] in (3516, 3519, 3520, 3546, 3547))
        if v != last:
            print(ts, 'DUMP', v)
            last = v
    elif o.get('cmd') in (3516, 3519, 3547):
        print(ts, 'from', src, 'ch%d' % ch, 'cmd', o['cmd'], json.dumps(o.get('payload'), sort_keys=True))
