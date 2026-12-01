#!/usr/bin/env python3
"""Standalone BLE Wi-Fi-provisioning ("sendWifiPwd") client for the eufy
base, bypassing the official app's BLE pairing step entirely.

Implements the "old product" BLE protocol recovered by decompiling
com.eufy.security.blelibaray.protocol.OldProductBleEncryptHelper (+ its
AES helper a6.d and hex/utf8 helper c0.a) -- see docs/findings.md,
"BLE pairing crypto fully recovered" (2026-11-30), for the full writeup
and the exact decompiled sources this is built from.

STATUS (updated 2026-12-01): crypto, message shapes, AND the outer
`ff 09 ...` transport framing (header, trailing XOR checksum, and the
`sendWifiPwd`/account/domain/wifi-scan JSON schemas) are now all
confirmed by successfully decrypting real captures end to end -- see
docs/findings.md's 2026-12-01 entries. The one remaining unknown is
whether the real device will actually *accept* a connection and writes
from this script rather than the official app (untested against a
real base -- GATT connect/notify-subscribe sequencing, MTU
negotiation, and whether the device cares who it's talking to are all
still unverified in practice, only the message content itself is).

Requires `bleak` (pip install bleak; not installed by this script).
For personal use against the user's own device only.

Usage:
    EUFY_DEVICE_SN=<16-char base serial> \\
        python3 ble_pairing_client.py --scan
    EUFY_DEVICE_SN=<16-char base serial> \\
        python3 ble_pairing_client.py --address AA:BB:CC:DD:EE:FF \\
        --ssid "MyHomeWifi" --psk "mypassword" [--encr 4] [--key-mgmt 6]

--scan lists nearby BLE devices (to find --address) and exits.
Without --ssid/--psk, runs the key-exchange handshake only and prints
the derived session key + the device's raw devkey response, without
sending sendWifiPwd -- useful for calibrating this script against a
live device before risking a real credential write.
"""
import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pure_aes

# --- GATT handles, from earlier sessions' live captures (stable across
# idle reconnects and pairing-labeled sessions alike -- see findings) ---
CHAR_WRITE_UUID = None     # filled from handle 0x000d at runtime via bleak's handle lookup
CHAR_NOTIFY_UUID = None    # filled from handle 0x000f
HANDLE_WRITE = 0x000d
HANDLE_NOTIFY = 0x000f
HANDLE_NOTIFY_CCCD = 0x0010

# --- opId catalog, from decompiled BbmBleManager (docs/findings.md) ---
OPID_START = 0
OPID_SEND_SN = 2
OPID_SEND_ACCOUNT = 5
OPID_SEND_TIMEZONE = 7
OPID_SEND_DOMAIN = 10
OPID_REQUEST_WIFI = 12
OPID_WIFI_SCAN_RESULTS = 13       # device -> app
OPID_SEND_WIFI_PWD = 14           # the actual credential write
OPID_WIFI_CONNECT_STATE = 15      # device -> app
OPID_DEVICE_ACTIVATE = 16
OPID_DEVICE_ACTIVATE_ACK = 17
OPID_REBOOT = 21
OPID_DIAGNOSIS_1 = 23
OPID_DIAGNOSIS_2 = 24
OPID_SEND_APP_KEY = 27            # app -> device, its (weak) random key
OPID_DEVICE_KEY_RESPONSE = 28     # device -> app, devkey to XOR in
OPID_QUERY_ENCRYPT = 29
OPID_SWITCH_TO_TEMP_KEY = 30      # device -> app, "use temp key, resend your app key"
OPID_PASSTHROUGH = 1000

# --- transport framing: RECONSTRUCTED FROM CAPTURE STRUCTURE, NOT
# DECOMPILED SOURCE. See module docstring. ---
FRAME_MAGIC = b"\xff\x09"
FRAME_TAIL_MARKER = 0xC0
DIR_BYTE = 0x01          # constant in every capture seen so far
CHANNEL_APP_TO_DEVICE = 0x00
CHANNEL_DEVICE_TO_APP = 0x30


def xor_checksum(data: bytes) -> int:
    """Longitudinal XOR (parity) checksum. Confirmed 2026-12-01 against
    158 real frames across all three captures: the trailing byte on
    every single `ff 09 ...` frame equals XOR of (8-byte header ++
    ciphertext), with zero exceptions. Tried a wide CRC-8 sweep
    (multiple polys/inits/ref directions) first and none matched --
    it's just plain XOR."""
    x = 0
    for b in data:
        x ^= b
    return x


def frame_message(payload: bytes, msg_id: int) -> bytes:
    """Build the full `ff 09 <len:u16-LE> 01 00 <msg_id> c0 <payload>
    <xor_checksum>` frame, matching real captures. `len` is the TOTAL
    frame length including the 8-byte header AND the trailing checksum
    byte (confirmed from real captures: e.g. a 41-byte frame's own `len`
    field is 41, not 40)."""
    total_len = 8 + len(payload) + 1
    header = (
        FRAME_MAGIC
        + total_len.to_bytes(2, "little")
        + bytes([DIR_BYTE, CHANNEL_APP_TO_DEVICE, msg_id & 0xFF, FRAME_TAIL_MARKER])
    )
    return header + payload + bytes([xor_checksum(header + payload)])


def unframe_message(raw: bytes):
    """Parse one `ff 09 ...` frame, verifying and stripping the trailing
    XOR checksum byte. Returns (msg_id, channel, payload) or raises
    ValueError. Does NOT handle the multi-fragment chunking seen for
    large device->app messages (e.g. the wifi-scan-list burst) -- not
    needed there either: each chunk in that burst is its own complete,
    independently-framed message (confirmed 2026-12-01), so just call
    this once per notify, not once per logical multi-chunk transfer."""
    if len(raw) < 9 or raw[0:2] != FRAME_MAGIC:
        raise ValueError(f"not a recognized frame: {raw[:8].hex()}")
    total_len = int.from_bytes(raw[2:4], "little")
    channel = raw[5]
    msg_id = raw[6]
    if raw[7] != FRAME_TAIL_MARKER:
        raise ValueError(f"unexpected tail marker byte: {raw[7]:#x}")
    if total_len != len(raw):
        raise ValueError(
            f"frame claims total_len={total_len} but got {len(raw)} bytes"
        )
    body, trailer = raw[8:-1], raw[-1]
    expected = xor_checksum(raw[:-1])
    if trailer != expected:
        raise ValueError(f"checksum mismatch: got {trailer:#x}, expected {expected:#x}")
    return msg_id, channel, body


class BleProtocolError(RuntimeError):
    pass


class OldProductBleSession:
    """Re-implementation of OldProductBleEncryptHelper + the opId
    handshake, against a real device over bleak."""

    def __init__(self, device_sn: str):
        if len(device_sn.encode("utf-8")) != 16:
            raise ValueError(
                f"device serial must be exactly 16 UTF-8 bytes for the IV "
                f"(IvParameterSpec requirement) -- got {len(device_sn.encode('utf-8'))} "
                f"bytes for {device_sn!r}"
            )
        self.device_sn = device_sn
        self.iv = device_sn.encode("utf-8")
        self.temp_key = __import__("hashlib").sha256(self.iv).digest()[:16]
        self.aes_key = None  # set to temp_key, then to the final derived key
        self.app_gen_key = None
        self._msg_id = 0

    def _next_msg_id(self) -> int:
        self._msg_id = (self._msg_id + 1) & 0xFF
        return self._msg_id

    # --- crypto, matching OldProductBleEncryptHelper.getEncryptBytes/getDecryptBytes ---

    def _align16(self, data: bytes) -> bytes:
        if len(data) % 16 == 0:
            return data
        pad = 16 - (len(data) % 16)
        return data + b"\x00" * pad

    def encrypt_json(self, obj: dict) -> bytes:
        if self.aes_key is None:
            raise BleProtocolError("no AES key set yet")
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        # getAlignData() zero-pads to 16 bytes first, THEN a6.d.k() adds
        # its own PKCS5 padding on top -- see docs/findings.md.
        aligned = self._align16(raw)
        return pure_aes.aes128_cbc_pkcs5_encrypt(aligned, self.iv, self.aes_key)

    def decrypt_json(self, ct: bytes) -> dict:
        if self.aes_key is None:
            raise BleProtocolError("no AES key set yet")
        pt = pure_aes.aes128_cbc_pkcs5_decrypt(ct, self.iv, self.aes_key)
        # trailing zero padding from getAlignData survives PKCS5-unpad
        # of the real plaintext only if the real plaintext wasn't
        # already a 16-byte multiple; strip stray trailing NULs either way.
        pt = pt.rstrip(b"\x00")
        return json.loads(pt.decode("utf-8"))

    # --- the handshake ---

    def gen_app_key(self) -> bytes:
        """Our own version: full 16 random bytes, NOT the real app's
        getAppGenAesKey() bug (each byte Random.nextInt(0,10), ~53 bits
        total -- see findings). No reason to replicate that weakness
        here; using it wouldn't make us more compatible, it would just
        make our own session key easier to brute force."""
        self.app_gen_key = os.urandom(16)
        return self.app_gen_key

    def build_send_app_key_frame(self) -> bytes:
        if self.app_gen_key is None:
            self.gen_app_key()
        self.aes_key = self.temp_key  # device just told us (opId=30) to use the temp key
        payload = self.encrypt_json({"opId": OPID_SEND_APP_KEY, "appKey": self.app_gen_key.hex()})
        return frame_message(payload, self._next_msg_id())

    def consume_device_key_response(self, msg: dict) -> bytes:
        """Given the decrypted JSON for opId=28, derive and switch to
        the final session key. Returns the final key."""
        dev_key_hex = msg.get("devkey") or msg.get("devKey") or ""
        dev_key_hex = dev_key_hex if len(dev_key_hex) % 2 == 0 else "0" + dev_key_hex
        dev_key = bytes.fromhex(dev_key_hex) if dev_key_hex else b""
        if len(dev_key) != len(self.app_gen_key):
            raise BleProtocolError(
                f"devkey length {len(dev_key)} != appGenAesKey length {len(self.app_gen_key)}; "
                "updateAesKey()'s XOR assumes equal length -- check the real device response shape"
            )
        self.aes_key = bytes(a ^ b for a, b in zip(self.app_gen_key, dev_key))
        return self.aes_key

    def build_send_wifi_pwd_frame(self, ssid: str, psk: str, security: str = "WPA2PSK/AES") -> bytes:
        """Schema confirmed 2026-12-01 by decrypting a real capture: the
        real message has no `opId` envelope at all, just these bare
        fields (`enable`/`scanlist_num`/`bssid`/`rssi` are present in the
        real capture too but appear to just be scan-result passthrough
        fields the app echoes back, not required for a fresh send --
        untested whether the device accepts them omitted/defaulted)."""
        payload = self.encrypt_json(
            {"bssid": "", "enable": 1, "password": psk, "rssi": -38,
             "scanlist_num": -1, "security": security, "ssid": ssid}
        )
        return frame_message(payload, self._next_msg_id())


async def run(args):
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError:
        raise SystemExit("bleak is required: pip install bleak")

    if args.scan:
        print("Scanning for 5s...")
        devices = await BleakScanner.discover(timeout=5.0)
        for d in devices:
            print(f"  {d.address}  {d.name}")
        return

    if not args.address:
        raise SystemExit("--address is required (use --scan to find it)")

    session = OldProductBleSession(args.device_sn)
    notifications = asyncio.Queue()

    def handle_notify(_sender, data: bytearray):
        notifications.put_nowait(bytes(data))

    async with BleakClient(args.address) as client:
        await client.start_notify(HANDLE_NOTIFY, handle_notify)

        print("Waiting for device's opId=30 (switch-to-temp-key prompt)...")
        raw = await asyncio.wait_for(notifications.get(), timeout=15.0)
        msg_id, channel, payload = unframe_message(raw)
        session.aes_key = session.temp_key
        msg = session.decrypt_json(payload)
        if msg.get("opId") != OPID_SWITCH_TO_TEMP_KEY:
            print(f"WARNING: expected opId=30, got {msg}")

        print("Sending sendAppKey (opId=27)...")
        frame = session.build_send_app_key_frame()
        await client.write_gatt_char(HANDLE_WRITE, frame, response=True)

        print("Waiting for device's opId=28 (devkey response)...")
        raw = await asyncio.wait_for(notifications.get(), timeout=15.0)
        msg_id, channel, payload = unframe_message(raw)
        session.aes_key = session.temp_key  # still temp key for this one message
        msg = session.decrypt_json(payload)
        print(f"  decrypted: {msg}")
        final_key = session.consume_device_key_response(msg)
        print(f"  derived final session key: {final_key.hex()}")

        if not args.ssid:
            print("No --ssid given; stopping after handshake (calibration mode).")
            return

        print(f"Sending sendWifiPwd (opId=14) for ssid={args.ssid!r}...")
        frame = session.build_send_wifi_pwd_frame(args.ssid, args.psk, args.encr, args.key_mgmt)
        await client.write_gatt_char(HANDLE_WRITE, frame, response=True)

        print("Waiting for opId=15 (wifi connect state)...")
        try:
            raw = await asyncio.wait_for(notifications.get(), timeout=30.0)
            msg_id, channel, payload = unframe_message(raw)
            msg = session.decrypt_json(payload)
            print(f"  connect state: {msg}")
        except asyncio.TimeoutError:
            print("  (no response within 30s)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scan", action="store_true", help="scan for nearby BLE devices and exit")
    parser.add_argument("--address", help="BLE MAC/UUID address of the base (from --scan)")
    parser.add_argument(
        "--device-sn",
        default=os.environ.get("EUFY_DEVICE_SN"),
        help="base's 16-character serial number (also settable via EUFY_DEVICE_SN); "
        "used as both the AES IV and the temp-key material",
    )
    parser.add_argument("--ssid", help="Wi-Fi SSID to send; omit to only run the key exchange")
    parser.add_argument("--psk", default="", help="Wi-Fi password")
    parser.add_argument("--encr", type=int, default=4, help="WifiMessage.encr (default 4 = WPA2-ish; see WifiMessage.java)")
    parser.add_argument("--key-mgmt", type=int, default=6, help="WifiMessage.key_mgmt (default 6 = AUTH_WPA2_PSK)")
    args = parser.parse_args()

    if not args.scan and not args.device_sn:
        raise SystemExit("--device-sn (or EUFY_DEVICE_SN) is required")

    asyncio.run(run(args))


if __name__ == "__main__":
    main()
