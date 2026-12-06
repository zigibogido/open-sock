#!/usr/bin/env python3
"""Connect retry on 'no pong' and verified/retried settings writes. Fake base, no hardware.
Run: python3 tools/test_write_retry.py"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import eufy_client as ec

fails = 0
def ok(c, m):
    global fails; print(('PASS ' if c else 'FAIL ') + m); fails += (not c)

# --- connect retry (real __enter__, stubbed connect) ---
ec.CONNECT_RETRY_DELAY = 0
class S(ec.EufyBaseSession):
    results = []
    calls = 0
    def __init__(self): self.sock = None; self._lock_fd = None
    def connect(self):
        S.calls += 1
        r = S.results.pop(0)
        if r: raise ec.EufyBaseError(r)
def run(results):
    S.results, S.calls = list(results), 0
    try:
        with S(): return None
    except ec.EufyBaseError as e: return str(e)
ok(run([None]) is None and S.calls == 1, 'healthy base: one connect')
ok(run(['no pong -- x', 'no pong -- x', None]) is None and S.calls == 3, 'two missing pongs are retried, then it connects')
ok('no pong' in run(['no pong -- x'] * 4) and S.calls == 4, 'a base that never answers fails after 4 tries')
ok('no announce' in run(['no announce (f1 41)']) and S.calls == 1, 'an unreachable base is not retried')

# --- verified writes ---
class Base: params = {}; ignore = 0; writes = []; sessions = 0; partial = False
class Fake:
    def __init__(self): Base.sessions += 1
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def collect(self, duration=0, write_cmd=None, write_after=1.0):
        if write_cmd:
            Base.writes.append(write_cmd)
            if Base.ignore > 0: Base.ignore -= 1
            elif 'legacy_value' in write_cmd: Base.params[write_cmd['cmd']] = write_cmd['legacy_value']
            elif write_cmd['cmd'] == 3515: Base.params[3515] = write_cmd['payload']['brightness']
        rows = [{'dev_type': 255, 'param_type': 1000 + i, 'param_value': '0'} for i in range(35)]
        if not (write_cmd and Base.partial):
            rows += [{'dev_type': 255, 'param_type': k, 'param_value': str(v)} for k, v in Base.params.items()]
        return {'telemetry': None, 'params': {'params': rows}, 'all': []}
ec.EufyBaseSession = Fake
def reset(**kw):
    Base.params, Base.ignore, Base.writes, Base.sessions, Base.partial = {3515: 1, 1235: 19}, 0, [], 0, False
    for k, v in kw.items(): setattr(Base, k, v)

reset(); ec.write_setting(3515, {'brightness': 5, 'brightness_auto': 0}, expect={3515: 5})
ok(len(Base.writes) == 1 and Base.sessions == 1, 'applied first time: one write, one session')
reset(ignore=1); ec.write_setting(3515, {'brightness': 5, 'brightness_auto': 0}, expect={3515: 5})
ok(len(Base.writes) == 2 and Base.params[3515] == 5 and Base.sessions == 1, 'ignored write is resent in the same session and lands')
reset(ignore=9)
try: ec.write_setting(3515, {'brightness': 5, 'brightness_auto': 0}, expect={3515: 5}); ok(False, 'must raise')
except ec.EufyBaseError as e: ok('did not apply' in str(e) and len(Base.writes) == 3, 'never applied -> clear error after 3 tries')
reset(partial=True); ec.write_setting(3515, {'brightness': 7, 'brightness_auto': 0}, expect={3515: 7})
ok(Base.params[3515] == 7, 'a partial dump in the write window is re-read, not trusted')
reset(); ec.write_setting(3515, {'brightness': 5, 'brightness_auto': 0})
ok(len(Base.writes) == 1, 'without expect the old single-window behaviour is kept')
reset(ignore=1); ec.write_volume(12, play_tone=False)
ok(Base.params[1235] == 12 and len(Base.writes) == 2, 'volume write is verified and retried too')
print(f'{fails} FAILED' if fails else 'all write-retry tests passed'); sys.exit(1 if fails else 0)
