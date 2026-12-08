#!/usr/bin/env python3
"""Log the sock's charge flag and battery level, to match against the base's charge chime. Writes nothing
to the base. It holds one LAN session, so stop open-sock first (that also rules out its polling):
    docker compose stop open-sock
    docker compose run --rm -T --no-deps open-sock python3 -u - < tools/charge_logger.py | tee charge.log
    docker compose start open-sock      # afterwards
Ctrl-C to finish. One line per report; "<-- CHANGED" marks a new charge value. Reports arrive about
every 20 s, so a very short drop can fall between two of them. Serials are not printed."""
import sys, time
sys.path.insert(0, '/app')
import eufy_client as ec

last = None


def log(text):
    print(time.strftime('%H:%M:%S'), text, flush=True)


def report(obj):
    global last
    if not isinstance(obj, dict):
        return
    p = obj.get('payload', obj)
    if not isinstance(p, dict) or 'charge' not in p:
        return
    mark = '  <-- CHANGED' if last is not None and p['charge'] != last else ''
    last = p['charge']
    log(f"cmd={obj.get('cmd')} charge={p['charge']} battery={p.get('battery_vol')} wear={p.get('wear')}{mark}")


def watch(sess):
    quiet_since = time.time()
    while True:
        done = 0

        def each_pass(results):
            nonlocal done, quiet_since
            for obj in results['all'][done:]:
                if isinstance(obj, dict) and 'charge' in str(obj):
                    quiet_since = time.time()
                report(obj)
            done = len(results['all'])
            return False

        each_pass(sess.collect(duration=60, stop_when=each_pass))
        if time.time() - quiet_since > 90:
            raise ec.EufyBaseError('no sock reports for 90 s')


def main():
    log('started')
    while True:
        try:
            with ec.EufyBaseSession() as sess:
                log('connected')
                watch(sess)
        except (ec.EufyBaseError, OSError) as e:
            log(f'session lost ({e}); retrying in 10 s')
            time.sleep(10)


try:
    main()
except KeyboardInterrupt:
    log('stopped')
