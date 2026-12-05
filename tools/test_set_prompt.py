#!/usr/bin/env python3
"""Voice-prompt toggle (cmd 3516 read-modify-write): one session, verified, retried, honest errors.
Fake base that can ignore writes, hide the sock rows or return a partial dump. No hardware.
Run: python3 tools/test_set_prompt.py"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import eufy_client as ec

class Base:
    tones, thr, sock_rows, ignore, partial_after_write = 0, 30, True, 0, False
    sessions, writes = 0, []
def reset(**kw):
    Base.tones, Base.thr, Base.sock_rows, Base.ignore, Base.partial_after_write = 8960, 30, True, 0, False
    Base.sessions, Base.writes = 0, []
    for k, v in kw.items(): setattr(Base, k, v)

class Fake:
    def __init__(self): Base.sessions += 1
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def collect(self, duration=0, write_cmd=None, write_after=1.0):
        wrote = False
        if write_cmd:
            wrote = True
            Base.writes.append(dict(write_cmd['payload']))
            if Base.ignore > 0: Base.ignore -= 1
            else: Base.tones = write_cmd['payload']['tones_pushes']
        rows = [{'dev_type': 255, 'param_type': 1000 + i, 'param_value': '0'} for i in range(35)]
        if Base.sock_rows and not (wrote and Base.partial_after_write):
            rows += [{'dev_type': 44, 'param_type': 3516, 'param_value': str(Base.tones)},
                     {'dev_type': 44, 'param_type': 3520, 'param_value': str(Base.thr)}]
        return {'telemetry': None, 'params': {'params': rows}, 'all': []}
ec.EufyBaseSession = Fake

fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

reset(); r = ec.set_prompt('worn', True)
ok(Base.sessions == 1, 'one session for read + write + verify (was three)')
ok(Base.tones == 8960 | 0x04 and r['after'] == 8964 and len(Base.writes) == 1, 'bit set, other bits (the unmapped upper ones) untouched, one write')
ok(Base.writes[0] == {'move_threshold': 30, 'tones_pushes': 8964}, "the write carries the base's current move_threshold, so it isn't changed")

reset(tones=8964); r = ec.set_prompt('worn', False)
ok(Base.tones == 8960 and r['after'] == 8960, 'turning a prompt off clears only its bit')
reset(tones=8964); r = ec.set_prompt('worn', True)
ok(Base.writes == [] and r['after'] == 8964, 'already in the requested state: no write at all')

reset(ignore=1); r = ec.set_prompt('battery', True)
ok(len(Base.writes) == 2 and Base.tones & 0x10 and Base.sessions == 1, 'a write the base ignored is retried in the same session and then lands')

reset(ignore=99)
try: ec.set_prompt('sock', True); ok(False, 'a write that never lands must raise')
except ec.EufyBaseError as e: ok('did not apply' in str(e) and 'tones_pushes=8960' in str(e) and len(Base.writes) == 3, f'never applied -> clear error after 3 tries ("{str(e)[:70]}...")')

reset(partial_after_write=True); r = ec.set_prompt('hr', True)
ok(r['after'] & 0x03 == 0x03 and Base.sessions == 1, 'a partial dump in the write window is re-read in the same session, not trusted')

reset(sock_rows=False)
try: ec.set_prompt('hr', True); ok(False, 'missing sock rows must raise')
except ec.EufyBaseError as e: ok('not reporting the sock' in str(e) and Base.writes == [], 'no sock rows -> clear error (not a KeyError) and nothing is written')
print(f'{fails} FAILED' if fails else 'all set_prompt tests passed'); sys.exit(1 if fails else 0)
