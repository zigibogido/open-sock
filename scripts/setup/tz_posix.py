#!/usr/bin/env python3
"""Convert an IANA zone name (what browsers give you via
`Intl.DateTimeFormat().resolvedOptions().timeZone`) into the POSIX TZ
rule string the base actually wants in BLE msg_id=5's `time_zone` field
(see docs/findings.md's pairing-crypto entries, e.g.
`NZST-12NZDT,M9.5.0,M4.1.0/3`).

Does this by reading the TZif file's own v2/v3 footer rather than
reimplementing DST transition rules: every modern tzdata file ends with
`\n<posix-tz-string>\n` -- this is literally the rule glibc itself falls
back to for any date past the file's explicit transition table, so it's
authoritative, not a guess. Prefers the OS's own /usr/share/zoneinfo (if
present) so results match whatever tzdata version the container is
actually running on; falls back to the pure-Python `tzdata` pip package
otherwise (python:3.13-slim has no system tzdata installed at all, see
requirements.txt).
"""
import importlib.resources
from pathlib import Path

SYSTEM_ZONEINFO = Path('/usr/share/zoneinfo')

# Observed once, on one real device/pairing (a NZ base), appended after
# the POSIX TZ string as `<posix>|1.1452` -- see docs/findings.md,
# "time_zone must keep its suffix" (2026-12-01). What this number means
# (a Eufy city-code? a locale/app-build id?) and whether the device
# actually requires it at all (vs. just ignoring it like several other
# passthrough fields in this protocol) is NOT confirmed. Flagged here
# rather than silently assumed -- recheck against a live device before
# trusting this default for a region other than the one it was observed in.
UNVERIFIED_DEFAULT_SUFFIX = '1.0'


def _read_tzfile(iana_name: str) -> bytes:
    system_path = SYSTEM_ZONEINFO / iana_name
    if system_path.is_file():
        return system_path.read_bytes()
    import tzdata  # noqa: F401 -- ImportError here IS the real "not installed" signal
    ref = importlib.resources.files('tzdata.zoneinfo').joinpath(iana_name)
    if not ref.is_file():
        raise FileNotFoundError(f'unknown IANA zone: {iana_name!r}')
    return ref.read_bytes()


def posix_tz_string(iana_name: str) -> str:
    """e.g. 'Pacific/Auckland' -> 'NZST-12NZDT,M9.5.0,M4.1.0/3'."""
    # reject path traversal before touching the filesystem -- this name
    # comes straight from a browser's Intl API over the network
    if '..' in iana_name or iana_name.startswith('/'):
        raise ValueError(f'not a valid IANA zone name: {iana_name!r}')
    data = _read_tzfile(iana_name)
    if not data.startswith(b'TZif'):
        raise ValueError(f'{iana_name!r}: not a valid TZif file')
    if data[4:5] == b'\x00':
        raise ValueError(f'{iana_name!r}: v1-only tzfile, no POSIX TZ footer available')
    last_nl = data.rfind(b'\n')
    second_last_nl = data.rfind(b'\n', 0, last_nl)
    if last_nl == -1 or second_last_nl == -1 or last_nl == second_last_nl:
        raise ValueError(f'{iana_name!r}: could not locate the POSIX TZ footer')
    footer = data[second_last_nl + 1:last_nl].decode('ascii')
    if not footer:
        raise ValueError(f'{iana_name!r}: empty POSIX TZ footer')
    return footer


def eufy_time_zone_field(iana_name: str, suffix: str = UNVERIFIED_DEFAULT_SUFFIX) -> str:
    return f'{posix_tz_string(iana_name)}|{suffix}'


if __name__ == '__main__':
    import sys
    name = sys.argv[1] if len(sys.argv) > 1 else 'Pacific/Auckland'
    print(eufy_time_zone_field(name))
