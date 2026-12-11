#!/usr/bin/env python3
"""history.py: an old database gains the new columns and keeps its rows."""
import os
import sqlite3
import sys
import tempfile
import time

path = os.path.join(tempfile.mkdtemp(), 'h.sqlite3')
os.environ['EUFY_DB_PATH'] = path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

con = sqlite3.connect(path)
con.execute('CREATE TABLE samples (ts REAL NOT NULL, hr INTEGER, oxy INTEGER, move INTEGER, '
            'move_val INTEGER, wear INTEGER, battery_vol INTEGER, rssi INTEGER)')
con.execute('INSERT INTO samples VALUES (?, 140, 98, 0, 0, 0, 90, -60)', (time.time() - 10,))
con.commit()
con.close()

import history

history.record_sample({'hr': 0, 'wear': 1, 'charge': 1, 'wear_val': 0, 'signal_quality': 3, 'sn': 'x'})
old, new = history.query_history(5)
assert old['hr'] == 140 and old['charge'] is None
assert new['charge'] == 1 and new['signal_quality'] == 3 and new['cur_sleep_start'] is None
assert set(new) == {'ts', *history.FIELDS}
print('history: all passed')
