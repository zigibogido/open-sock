#!/usr/bin/env python3
"""Set the base speaker volume locally, then play the preview tone like the app does.

  cmd 1235 (legacy, raw int)            -> stores the volume (base_param+0x5a3)
  cmd 1201 {"time_out":2,"user_name":""} -> plays DiDi.wav at that volume

See docs/findings.md (2026-12-03). Each step runs scripts/standalone_client.py;
the base keeps the previous client's session for a while, so a step is retried
until the client actually sent the command.

  env $(cat work/secrets/env) EUFY_BASE_IP=<base ip> python3 scripts/set_volume.py 15 [--no-tone]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

CLIENT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "standalone_client.py")


def send(cmd_obj: dict, marker: str, tries: int = 12) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(cmd_obj, f)
        path = f.name
    try:
        for _ in range(tries):
            out = subprocess.run([sys.executable, CLIENT, path], capture_output=True,
                                 text=True, timeout=120).stdout
            if marker in out:
                return out
            time.sleep(10)
    finally:
        os.unlink(path)
    sys.exit("could not establish a session with the base (is it on the LAN? EUFY_BASE_IP set?)")


def readback(out: str):
    needle = '"dev_type": 255, "param_type": 1235, "param_value": "'
    vals = []
    for part in out.split(needle)[1:]:
        v = part.split('"')[0]
        if not vals or vals[-1] != v:
            vals.append(v)
    return vals


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("volume", type=int, help="1-26 (app range)")
    ap.add_argument("--no-tone", action="store_true", help="skip the preview tone")
    args = ap.parse_args()
    if not 1 <= args.volume <= 26:
        sys.exit("volume must be 1-26")
    out = send({"cmd": 1235, "legacy_value": args.volume}, "sent LEGACY WRITE")
    print(f"volume write sent; telemetry readback: {' -> '.join(readback(out))}")
    if not args.no_tone:
        send({"cmd": 1201, "payload": {"time_out": 2, "user_name": ""}}, "sent WRITE")
        print("preview tone sent")


if __name__ == "__main__":
    main()
