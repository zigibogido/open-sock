#!/usr/bin/env python3
"""Diagnostics for the unreliable base-alert (voice prompt) toggles. Read-only, writes nothing.
Run inside the container, from a checkout:
    docker exec -i open-sock python3 - < tools/diag_prompts.py
Prints (1) the sock's settings rows with the dev_type they carry (44 vs 45 matters: a cmd 3516 write
targets channel 44) and the working mode, and (2) a session gap test: how soon after one session
closes the next one connects ("no pong" at short gaps = the base is still holding the old session)."""
import collections, sys, time
sys.path.insert(0, '/app')
import eufy_client as ec

print('--- sock settings rows (values are settings, not secrets)')
d = None
try:
    with ec.EufyBaseSession() as s:
        for _ in range(3):
            d = s.collect(duration=10)['params']
            if d and any(p['param_type'] == 3516 for p in d['params']):
                break
except ec.EufyBaseError as e:
    print('could not read the dump:', e)
rows = (d or {}).get('params', [])
for p in rows:
    if p['param_type'] in (3516, 3520, 3546, 1101):
        print(f"  dev_type={p['dev_type']:<3} param_type={p['param_type']:<5} value={p['param_value']}")
print('  rows in dump:', len(rows), ' by dev_type:', dict(collections.Counter(p['dev_type'] for p in rows)))
print('  (3546 = working mode: 0 standard, 1 mute; 3516 = tones_pushes; 3520 = move_threshold)')

print('--- session gap test')
def attempt():
    try:
        with ec.EufyBaseSession() as s:
            s.collect(duration=1)
        return 'ok'
    except ec.EufyBaseError as e:
        return str(e)[:50]
print('  first      :', attempt())
for gap in (0, 3, 8, 15):
    time.sleep(gap)
    print(f'  after {gap:>2}s gap:', attempt())
