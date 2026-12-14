"""Background telemetry sampler + SQLite history store, so the web UI can
show stats over time like the official app's dashboard -- without any
cloud involved, just periodic local reads via eufy_client.

Kept deliberately simple (stdlib sqlite3, one table) since this is a
single-user personal tool. The only migration is adding missing columns.
"""
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

import eufy_client

DB_PATH = Path(os.environ.get('EUFY_DB_PATH', Path(__file__).parent / 'eufy_history.sqlite3'))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts REAL NOT NULL,
    hr INTEGER,
    oxy INTEGER,
    move INTEGER,
    move_val INTEGER,
    wear INTEGER,
    battery_vol INTEGER,
    rssi INTEGER
);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);
CREATE TABLE IF NOT EXISTS daily_stats (
    day TEXT PRIMARY KEY,        -- UTC date, YYYY-MM-DD
    samples INTEGER,
    worn_s INTEGER,              -- seconds with wear 0 or 2 (gaps capped at 300 s)
    hr_avg REAL, hr_min INTEGER, hr_max INTEGER,
    oxy_avg REAL, oxy_min INTEGER,
    charge_s INTEGER,            -- seconds with charge=1 (NULL-charge rows count as 0)
    battery_min INTEGER, battery_max INTEGER
);
"""

# cmd 3503 fields stored per sample, in column order after ts. The ones after
# 'rssi' were added later: _connect adds them to older databases (rows from
# before read back as NULL).
FIELDS = ('hr', 'oxy', 'move', 'move_val', 'wear', 'battery_vol', 'rssi',
          'charge', 'wear_val', 'wear_threshold', 'signal_quality',
          'cur_sleep_start', 'cur_sleep_end', 'cur_sleep_duration')


def _connect():
    con = sqlite3.connect(DB_PATH)
    con.execute('PRAGMA journal_mode=WAL')
    con.executescript(_SCHEMA)
    have = {row[1] for row in con.execute('PRAGMA table_info(samples)')}
    for name in FIELDS:
        if name not in have:
            try:
                con.execute(f'ALTER TABLE samples ADD COLUMN {name} INTEGER')
            except sqlite3.OperationalError as e:  # another thread added it first
                if 'duplicate column' not in str(e):
                    raise
    return con


_listeners = []


def add_listener(fn):
    """Register fn(telemetry_dict), called from the sampler thread after each
    successful read. Lets other consumers (the MQTT bridge) share the one
    read_telemetry() loop instead of polling the base a second time."""
    _listeners.append(fn)


def record_sample(telemetry: dict):
    con = _connect()
    try:
        con.execute(
            f"INSERT INTO samples (ts, {', '.join(FIELDS)}) VALUES (?{', ?' * len(FIELDS)})",
            [time.time()] + [telemetry.get(name) for name in FIELDS],
        )
        con.commit()
    finally:
        con.close()


def query_history(minutes: float) -> list:
    """Returns samples from the last `minutes`, oldest first."""
    con = _connect()
    try:
        cutoff = time.time() - minutes * 60
        rows = con.execute(
            f"SELECT ts, {', '.join(FIELDS)} FROM samples WHERE ts >= ? ORDER BY ts ASC",
            (cutoff,),
        ).fetchall()
    finally:
        con.close()
    return [dict(zip(('ts',) + FIELDS, r)) for r in rows]


def summarize_days(con=None):
    """Writes/refreshes one daily_stats row per UTC day present in samples.
    Run before pruning; prune_older_than cuts on a UTC midnight so a day is
    never summarised from partial data."""
    own = con is None
    con = con or _connect()
    try:
        con.execute("""
            INSERT OR REPLACE INTO daily_stats
            SELECT date(ts,'unixepoch'), COUNT(*),
                   CAST(SUM(CASE WHEN wear IN (0,2) THEN dt ELSE 0 END) AS INTEGER),
                   AVG(CASE WHEN hr>0 THEN hr END), MIN(CASE WHEN hr>0 THEN hr END), MAX(CASE WHEN hr>0 THEN hr END),
                   AVG(CASE WHEN oxy>0 THEN oxy END), MIN(CASE WHEN oxy>0 THEN oxy END),
                   CAST(SUM(CASE WHEN charge=1 THEN dt ELSE 0 END) AS INTEGER),
                   MIN(battery_vol), MAX(battery_vol)
            FROM (SELECT *, MIN(300, COALESCE(LEAD(ts) OVER (ORDER BY ts) - ts, 0)) AS dt FROM samples)
            GROUP BY 1""")
        con.commit()
    finally:
        if own:
            con.close()


def query_daily(days: int = 60) -> list:
    con = _connect()
    try:
        cur = con.execute('SELECT * FROM daily_stats ORDER BY day DESC LIMIT ?', (days,))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()][::-1]
    finally:
        con.close()


def prune_older_than(days: float = 30):
    con = _connect()
    try:
        summarize_days(con)
        cutoff = (time.time() - days * 86400) // 86400 * 86400  # UTC midnight
        con.execute('DELETE FROM samples WHERE ts < ?', (cutoff,))
        con.commit()
    finally:
        con.close()


def start_sampler(interval_seconds: float, lock: threading.Lock, stop_event: threading.Event = None):
    """Runs forever in a background thread: every `interval_seconds`, take
    one telemetry reading and store it. Uses the same lock the HTTP API
    uses, so this never races a user-triggered API call against the base
    -- it just waits its turn, same as any other caller would."""

    def _loop():
        last_prune = 0
        while not (stop_event and stop_event.is_set()):
            try:
                with lock:
                    telemetry = eufy_client.read_telemetry()  # default duration, same as the API endpoint uses
                record_sample(telemetry)
                for fn in list(_listeners):
                    try:
                        fn(telemetry)
                    except Exception as e:
                        sys.stderr.write(f'[history] listener failed: {e}\n')
            except eufy_client.EufyBaseError as e:
                sys.stderr.write(f'[history] sample failed: {e}\n')
            except Exception as e:
                sys.stderr.write(f'[history] unexpected error: {e}\n')
            if time.time() - last_prune > 86400:
                prune_older_than()
                last_prune = time.time()
            time.sleep(interval_seconds)

    t = threading.Thread(target=_loop, daemon=True)
    t.start()
    return t
