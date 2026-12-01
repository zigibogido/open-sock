#!/usr/bin/env python3
"""Drive a full standalone BLE pairing of the T8351 base through the
com.blerelay.app relay on an adb-connected rooted phone (see
tools/ble-relay/). All protocol/crypto logic is in scripts/ble_pairing_client.py
+ scripts/pure_aes.py; the phone is only a dumb GATT pipe.

Inputs (never printed, never tracked): work/secrets/device (EUFY_SERIAL,
EUFY_BASE_BLE_ADDR), work/secrets/env (EUFY_ACCOUNT_ID), and
work/secrets/pairing.env (WIFI_SSID, WIFI_PSK, COUNTRY_CODE, TIME_ZONE).

  python3 scripts/ble_adb_pair.py --account random   # open question 1 test
  python3 scripts/ble_adb_pair.py --account real     # restore normal state

Transport msg_ids (findings.md): 7=appKey, 1=wifi, 3=serial, 4=account, 5=domain/tz.
Base must be in pairing mode (button held ~2s, beeps) before running.
"""
import argparse, json, os, secrets, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import pure_aes
import ble_pairing_client as bpc

WRITE_UUID = "8c858001-0302-41c5-b46e-cf057c562025"
NOTIFY_UUID = "8c858002-0302-41c5-b46e-cf057c562025"
LOG = "/data/data/com.blerelay.app/files/blerelay.log"
AS_DOMAIN = "https://care-app.eufylife.com"


def load_env(path):
    d = {}
    for line in open(os.path.join(ROOT, path)):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            d[k] = v
    return d


def adb(*a):
    return subprocess.run(["adb", *a], capture_output=True, text=True).stdout


def bcast(**extras):
    cmd = ["shell", "am", "broadcast", "-a", "com.blerelay.app.CMD"]
    for k, v in extras.items():
        cmd += ["--es", k, str(v)]
    adb(*cmd)


def log_lines():
    return adb("shell", f"su -c 'cat {LOG}'").splitlines()


def wait_log(pattern, since, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        for l in log_lines()[since:]:
            if pattern in l:
                return l
        time.sleep(0.5)
    return None


def notifies_since(n):
    out = []
    for l in log_lines()[n:]:
        if " NOTIFY " in l:
            out.append(bytes.fromhex(l.split("value=")[1].strip()))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", choices=["random", "real"], required=True)
    ap.add_argument("--domain", default=AS_DOMAIN, help="as_domain sent in msg_id 5 (default: the real Eufy host)")
    ap.add_argument("--wifi-env", default="work/secrets/pairing.env", help="env-style file with WIFI_SSID/WIFI_PSK/COUNTRY_CODE/TIME_ZONE")
    ap.add_argument("--no-wifi", action="store_true", help="skip msg_id 1 (device already has Wi-Fi)")
    args = ap.parse_args()

    dev = load_env("work/secrets/device")
    env = load_env("work/secrets/env")
    pair = load_env(args.wifi_env)
    sn, addr = dev["EUFY_SERIAL"], dev["EUFY_BASE_BLE_ADDR"]
    account = secrets.token_hex(20) if args.account == "random" else env["EUFY_ACCOUNT_ID"]
    if args.account == "random":  # keep for later comparison, in the gitignored dir only
        open(os.path.join(ROOT, "work/secrets/last_random_account"), "w").write(account)

    s = bpc.OldProductBleSession(sn)

    def send(msg_id, payload):
        adb("shell","am","broadcast","-a","com.blerelay.app.CMD","--es","op","write","--es","uuid",WRITE_UUID,"--es","hex",bpc.frame_message(payload, msg_id).hex(),"--ez","noresponse","true")

    # fresh app process = single receiver registration
    adb("shell", "am", "force-stop", "com.blerelay.app")
    adb("shell", "am", "start", "-n", "com.blerelay.app/.MainActivity")
    time.sleep(2)
    n = len(log_lines())
    bcast(op="connect", addr=addr.upper())
    if not wait_log("SERVICES", n, 25) and not wait_log("CONN_STATE status=0 newState=2", n, 5):
        sys.exit("connect failed (is the base in pairing mode?)")
    time.sleep(2)
    bcast(op="enable_notify", uuid=NOTIFY_UUID)
    time.sleep(2)

    # key exchange (msg_id 7)
    n = len(log_lines())
    s.aes_key = s.temp_key
    s.gen_app_key()
    send(7, pure_aes.aes128_cbc_pkcs5_encrypt(s.app_gen_key, s.iv, s.temp_key))  # raw 16 bytes, no JSON (matches the working 2026-12-01 run)
    time.sleep(4)
    got = None
    for raw in notifies_since(n):
        try:
            _, _, body = bpc.unframe_message(raw)
            pt = pure_aes.aes128_cbc_pkcs5_decrypt(body, s.iv, s.temp_key).rstrip(b"\x00").decode()
            # reply is a bare hex devkey string (not JSON), confirmed live 2026-12-01
            bytes.fromhex(pt)
            got = pt
        except Exception:
            pass
    if not got:
        sys.exit("no devkey response")
    s.aes_key = bytes(a ^ b for a, b in zip(s.app_gen_key, bytes.fromhex(got)))
    print("session key derived")
    open(os.path.join(ROOT, "work/ble-relay/last_session.json"), "w").write(
        json.dumps({"app_key": s.app_gen_key.hex(), "devkey": got, "session_key": s.aes_key.hex()}))

    def enc(obj):
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return pure_aes.aes128_cbc_pkcs5_encrypt(raw, s.iv, s.aes_key)

    def step(name, msg_id, payload):
        n = len(log_lines())
        send(msg_id, payload)
        time.sleep(3)
        acks = []
        for raw in notifies_since(n):
            try:
                _, _, body = bpc.unframe_message(raw)
                acks.append(pure_aes.aes128_cbc_pkcs5_decrypt(body, s.iv, s.aes_key).rstrip(b"\x00"))
            except Exception as e:
                acks.append(f"undecodable: {e}".encode())
        print(f"{name}: acks={[a.hex() if len(a) < 4 else a.decode(errors='replace') for a in acks]}")

    if not args.no_wifi:
        step("wifi", 1, enc({"bssid": "", "enable": 1, "password": pair["WIFI_PSK"],
                                        "rssi": -38, "scanlist_num": -1,
                                        "security": "WPA2PSK/AES", "ssid": pair["WIFI_SSID"]}))
        time.sleep(8)
    sn_raw = sn.encode()
    step("serial", 3, pure_aes.aes128_cbc_pkcs5_encrypt(sn_raw, s.iv, s.aes_key))
    step("account", 4, enc({"account": account, "sn": sn, "country_code": pair["COUNTRY_CODE"]}))
    step("domain", 5, enc({"as_domain": args.domain, "time_zone": pair["TIME_ZONE"]}))
    bcast(op="disconnect")
    print(f"done (account={args.account}); now verify LAN with work/open-sock/scripts/standalone_client.py")


if __name__ == "__main__":
    main()
