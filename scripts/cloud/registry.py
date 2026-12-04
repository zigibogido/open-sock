#!/usr/bin/env python3
"""SKETCH -- per-base {station_sn: p2p identity} registry backing
cloud_server.py's get_p2p_connectinfo handler. One row minted the first
time a given station_sn is ever seen; reused on every later pairing/
reconnect so the base's LAN AES key (derived by the device itself from
station_sn + p2p_did, see docs/findings.md's AES-key entry) stays stable
across restarts instead of changing every time it's re-paired.
"""
import os
import random
import sqlite3
import string
import threading

import crack_license

DB_PATH = os.environ.get('EUFY_REGISTRY_DB', '/data/base_registry.sqlite3')
_lock = threading.Lock()


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS bases (
            station_sn TEXT PRIMARY KEY,
            p2p_did TEXT, p2p_license TEXT, did_id TEXT,
            p2p_conn TEXT, app_conn TEXT, wakeup_key TEXT
        )
    ''')
    return conn


def _random_tail(n: int, alphabet=string.ascii_uppercase) -> str:
    return ''.join(random.choice(alphabet) for _ in range(n))


def get(station_sn: str) -> dict | None:
    with _lock, _conn() as conn:
        row = conn.execute(
            'SELECT p2p_did, p2p_license, did_id, p2p_conn, app_conn, wakeup_key '
            'FROM bases WHERE station_sn = ?', (station_sn,)).fetchone()
    if row is None:
        return None
    keys = ['p2p_did', 'p2p_license', 'did_id', 'p2p_conn', 'app_conn', 'wakeup_key']
    return dict(zip(keys, row))


def derive_aes_key(station_sn: str, p2p_did: str) -> str:
    """The base computes its own LAN AES key from station_sn + p2p_did --
    format `<last 7 chars of station_sn>-<p2p_did's 6-digit middle>-<first
    char of p2p_did's 5-char tail>` (see docs/findings.md, "AES key fully
    derived"). Confirmed against real captured station_sn/p2p_did/key
    triples; this is the same formula, just computed server-side instead
    of read off the device over adb logcat."""
    _, middle, tail = p2p_did.split('-')
    return f'{station_sn[-7:]}-{middle}-{tail[0]}'


def mint(station_sn: str) -> dict:
    """Self-mint a fresh p2p_did + correctly-computed license for a
    station_sn we've never seen before, and persist it so it's stable."""
    prefix = 'SELFHOST'[:7]  # PPCS DID prefixes are 7-8 chars in captured samples
    middle = random.randint(100000, 999999)
    tail = _random_tail(5)
    p2p_did = f'{prefix}-{middle}-{tail}'
    p2p_license = crack_license.license_from_did(p2p_did)
    entry = {
        'p2p_did': p2p_did,
        'p2p_license': p2p_license,
        'did_id': _random_tail(8, string.ascii_uppercase + string.digits),
        # dummy shape only -- confirmed NOT locally validated by hub_daemon.elf
        'p2p_conn': _random_tail(122),
        'app_conn': _random_tail(82),
        'wakeup_key': _random_tail(16),
    }
    with _lock, _conn() as conn:
        conn.execute(
            'INSERT OR REPLACE INTO bases VALUES (?,?,?,?,?,?,?)',
            (station_sn, entry['p2p_did'], entry['p2p_license'], entry['did_id'],
             entry['p2p_conn'], entry['app_conn'], entry['wakeup_key']))
    return entry
