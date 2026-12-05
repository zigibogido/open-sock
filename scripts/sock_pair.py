#!/usr/bin/env python3
"""Pair a sock to the base over LAN, with no app involved.

Sequence (see docs/findings.md, "SOCK PAIRING WORKS FROM OUR OWN CLIENT"):
  1. cmd 3500 {}                  -> base scans, replies with a scan_list
  2. cmd 3501 {"mac": <scan MAC>} -> base's BLE MCU connects to the sock

Step 2 must follow a *fresh* step 1, and must use the MAC exactly as the base
printed it in scan_list (it is the byte-reverse of a phone-side BLE scan MAC).
The bind result is asynchronous (60 s + 30 s windows) and audible on the base:
"ready to add", then the success or fail sound.

Each step runs scripts/standalone_client.py as a subprocess (it owns the PPCS
handshake), so the usual env applies:
  env $(cat work/secrets/env) EUFY_BASE_IP=<base ip> python3 scripts/sock_pair.py

Put the sock on the base first. Only sockets whose name contains "Sock" are
considered; use --index to choose when several are in range.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eufy_client  # noqa: E402  (for lan_lock)

CLIENT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "standalone_client.py")


def run_client(cmd_obj: dict, timeout: int) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(cmd_obj, f)
        path = f.name
    try:
        proc = subprocess.run(
            [sys.executable, CLIENT, path],
            capture_output=True, text=True, timeout=timeout,
        )
    finally:
        os.unlink(path)
    if proc.returncode != 0:
        sys.exit(f"client failed (rc={proc.returncode}): {proc.stderr.strip()[-300:]}")
    return proc.stdout


def mask(mac: str) -> str:
    return ":".join(mac.split(":")[:3]) + ":xx:xx:xx"


def find_socks(out: str) -> list:
    for line in out.splitlines():
        if '"scan_list"' in line:
            start = line.index("{")
            try:
                obj = json.loads(line[start:])
            except ValueError:
                continue
            return [d for d in obj["payload"]["scan_list"] if "sock" in d.get("dev_name", "").lower()]
    return []


def main() -> None:
    # Scan and bind must stay close together, so keep the dashboard sampler
    # off the shared LAN port for the whole run.
    with eufy_client.lan_lock():
        _main()


def _main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", type=int, default=0, help="which sock in the (rssi-sorted) scan list")
    ap.add_argument("--timeout", type=int, default=90, help="seconds allowed per client run")
    ap.add_argument("--scan-only", action="store_true")
    args = ap.parse_args()

    print("[1/2] scanning (cmd 3500)...")
    socks = sorted(find_socks(run_client({"cmd": 3500, "payload": {}}, args.timeout)),
                   key=lambda d: d.get("rssi", -999), reverse=True)
    if not socks:
        sys.exit("no sock in scan_list: is it on/near the base? (re-seat it and retry)")
    for i, d in enumerate(socks):
        print(f"  [{i}] {d['dev_name']}  {mask(d['mac'])}  rssi {d.get('rssi')}")
    if args.scan_only:
        return
    if args.index >= len(socks):
        sys.exit(f"--index {args.index} out of range")
    mac = socks[args.index]["mac"]

    print("[2/2] binding (cmd 3501) right after the scan...")
    run_client({"cmd": 3501, "payload": {"mac": mac}}, args.timeout)
    print("sent. Listen to the base: 'ready to add', then success or fail within ~90 s.")
    print("If it fails, re-seat the sock and run again (a fresh scan is part of every run).")


if __name__ == "__main__":
    main()
