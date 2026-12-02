#!/usr/bin/env python3
"""Direct BLE pairing driver using this host's own Bluetooth adapter via
bleak -- replaces the Android-relay-app transport in ble_adb_pair.py,
which had become unreliable (GATT connect timeouts/status 147, likely a
short pairing-mode advertising window combined with relay round-trip
latency). Protocol/crypto logic is unchanged, reused from
ble_pairing_client.py (frame_message/unframe_message) and pure_aes.py --
see docs/findings.md, "Switched BLE pairing from the Android-relay-app
to the sandbox's own PC Bluetooth adapter" (2026-12-02).

Scans for the base's advertised name (eufy_XXXX) rather than relying on
a stored MAC, since the address wasn't always reproducible this session.

Usage:
    python3 scripts/ble_pair_direct.py --account random|real
    python3 scripts/ble_pair_direct.py --account random --domain http://<host>:8080 --wifi-env work/secrets/pairing_hotspot.env
"""
import argparse, asyncio, json, os, secrets, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import pure_aes
import ble_pairing_client as bpc

from bleak import BleakClient, BleakScanner

WRITE_UUID = "8c858001-0302-41c5-b46e-cf057c562025"
NOTIFY_UUID = "8c858002-0302-41c5-b46e-cf057c562025"
AS_DOMAIN = "https://care-app.eufylife.com"


def load_env(path):
    d = {}
    for line in open(os.path.join(ROOT, path)):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            d[k] = v
    return d


async def find_base(timeout=10.0):
    print(f"Scanning {timeout}s for a device named eufy_*...")
    devices = await BleakScanner.discover(timeout=timeout)
    for d in devices:
        if d.name and d.name.lower().startswith("eufy_"):
            print(f"  found {d.name} at {d.address}")
            return d.address
    return None


async def main_async():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", choices=["random", "real"], required=True)
    ap.add_argument("--domain", default=AS_DOMAIN)
    ap.add_argument("--wifi-env", default="work/secrets/pairing.env")
    ap.add_argument("--no-wifi", action="store_true")
    ap.add_argument("--address", help="skip scanning, connect directly to this BLE address")
    args = ap.parse_args()

    dev = load_env("work/secrets/device")
    env = load_env("work/secrets/env")
    pair = load_env(args.wifi_env)
    sn = dev["EUFY_SERIAL"]
    account = secrets.token_hex(20) if args.account == "random" else env["EUFY_ACCOUNT_ID"]
    if args.account == "random":
        open(os.path.join(ROOT, "work/secrets/last_random_account"), "w").write(account)

    address = args.address or await find_base()
    if not address:
        sys.exit("no eufy_* device found in scan (is the base in pairing mode?)")

    s = bpc.OldProductBleSession(sn)
    notifications = asyncio.Queue()

    def handle_notify(_sender, data):
        notifications.put_nowait(bytes(data))

    async with BleakClient(address, timeout=20.0) as client:
        await client.start_notify(NOTIFY_UUID, handle_notify)

        # key exchange (msg_id 7): raw 16-byte appKey, no JSON wrapper, temp key
        s.aes_key = s.temp_key
        s.gen_app_key()
        frame = bpc.frame_message(
            pure_aes.aes128_cbc_pkcs5_encrypt(s.app_gen_key, s.iv, s.temp_key), 7
        )
        await client.write_gatt_char(WRITE_UUID, frame, response=False)

        got = None
        deadline = time.time() + 10
        while time.time() < deadline and got is None:
            try:
                raw = await asyncio.wait_for(notifications.get(), timeout=deadline - time.time())
            except asyncio.TimeoutError:
                break
            try:
                _, _, body = bpc.unframe_message(raw)
                pt = pure_aes.aes128_cbc_pkcs5_decrypt(body, s.iv, s.temp_key).rstrip(b"\x00").decode()
                bytes.fromhex(pt)  # bare hex devkey string, not JSON
                got = pt
            except Exception:
                pass
        if not got:
            sys.exit("no devkey response")
        s.aes_key = bytes(a ^ b for a, b in zip(s.app_gen_key, bytes.fromhex(got)))
        print("session key derived")
        open(os.path.join(ROOT, "work/ble-relay/last_session.json"), "w").write(
            json.dumps({"app_key": s.app_gen_key.hex(), "devkey": got, "session_key": s.aes_key.hex()})
        )

        def enc(obj):
            raw = json.dumps(obj, separators=(",", ":")).encode()
            return pure_aes.aes128_cbc_pkcs5_encrypt(raw, s.iv, s.aes_key)

        async def step(name, msg_id, payload):
            frame = bpc.frame_message(payload, msg_id)
            await client.write_gatt_char(WRITE_UUID, frame, response=False)
            acks = []
            deadline = time.time() + 3
            while time.time() < deadline:
                try:
                    raw = await asyncio.wait_for(notifications.get(), timeout=deadline - time.time())
                except asyncio.TimeoutError:
                    break
                try:
                    _, _, body = bpc.unframe_message(raw)
                    acks.append(pure_aes.aes128_cbc_pkcs5_decrypt(body, s.iv, s.aes_key).rstrip(b"\x00"))
                except Exception as e:
                    acks.append(f"undecodable: {e}".encode())
            print(f"{name}: acks={[a.hex() if len(a) < 4 else a.decode(errors='replace') for a in acks]}")

        if not args.no_wifi:
            await step("wifi", 1, enc({
                "bssid": "", "enable": 1, "password": pair["WIFI_PSK"],
                "rssi": -38, "scanlist_num": -1,
                "security": "WPA2PSK/AES", "ssid": pair["WIFI_SSID"],
            }))
            await asyncio.sleep(8)
        await step("serial", 3, pure_aes.aes128_cbc_pkcs5_encrypt(sn.encode(), s.iv, s.aes_key))
        await step("account", 4, enc({"account": account, "sn": sn, "country_code": pair["COUNTRY_CODE"]}))
        await step("domain", 5, enc({"as_domain": args.domain, "time_zone": pair["TIME_ZONE"]}))

    print(f"done (account={args.account}); now verify LAN with work/open-sock/scripts/standalone_client.py")


if __name__ == "__main__":
    asyncio.run(main_async())
