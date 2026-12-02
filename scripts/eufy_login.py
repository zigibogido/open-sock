#!/usr/bin/env python3
"""Standalone cloud login for care-app.eufylife.com, replicating
IAccountNet.t() (@POST passport/login_sec) without the phone app.

Crypto chain decompiled from com.zhixin.zxnetworklib (LoginRequest ->
EcdhKeyUtils/EncryptUtil -> ECDH/ECDHJava -> EcdhKey) -- see
docs/findings.md, "Checked whether login needs the phone" (2026-11-30).
Pure standard crypto: NIST P-256 ECDH (raw X9.63 shared secret, no KDF)
+ AES-CBC/PKCS7 using that shared secret as both key and IV source.

NOTE on scope: this is specifically about passport/login_sec and
app/upload_devs_params, both confirmed (from decompiled Retrofit
interfaces + explicit capture evidence for update_devs_info) to be
plain-JSON-over-TLS, NOT the separate `encrypt-algorithm: algorithm_first`
whole-body ECIES scheme that wraps get_push_servers/get_care_baby_devices/
get_reminder_list (that one really does need libecc-encryption.so's
eccEncrypt/eccDecrypt -- see docs/findings.md's "CORRECTION" note at the
top: that native lib is NOT smartlock-only, a mistake repeated once
already in this project's history). Don't assume login/param-write
success here says anything about that separate, still-uncracked path.

Needs work/venv (python3 -m venv work/venv && work/venv/bin/pip install
cryptography requests) -- not the system interpreter.

For personal use against the user's own account only. Never prints the
raw password; email is only used as a cache key in the real app and
isn't crypto material here either.
"""
import argparse
import base64
import json
import os
import sys
import time
import uuid

import hashlib

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from curl_cffi import requests  # TLS-fingerprint impersonation, not plain urllib3
IMPERSONATE = "chrome131_android"

BASE_URL = "https://care-app.eufylife.com/v3/"

# EcdhKey.DEFAULT_SERVER_KEY, hardcoded fallback baked into the APK --
# uncompressed P-256 point (04 || X || Y). Used when no server public
# key has been fetched/cached yet (fresh login, which is what this is).
DEFAULT_SERVER_KEY_HEX = (
    "04c5c00c4f8d1197cc7c3167c52bf7acb054d722f0ef08dcd7e0883236e0d72"
    "a3868d9750cb47fa4619248f3d83f0f662671dadc6e2d31c2f41db0161651c7"
    "c076"
)


def read_creds(path):
    with open(path) as f:
        lines = [l.strip() for l in f if l.strip()]
    if len(lines) != 2:
        raise SystemExit(f"{path}: expected 2 lines (email, password), got {len(lines)}")
    return lines[0], lines[1]


def ecdh_encrypt_password(password: str):
    """Returns (app_public_key_hex, password_ciphertext_b64)."""
    server_pub_bytes = bytes.fromhex(DEFAULT_SERVER_KEY_HEX)
    server_public_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), server_pub_bytes)

    app_private_key = ec.generate_private_key(ec.SECP256R1())
    app_public_key = app_private_key.public_key()
    app_public_key_hex = app_public_key.public_bytes(
        encoding=__import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.X962,
        format=__import__("cryptography.hazmat.primitives.serialization", fromlist=["PublicFormat"]).PublicFormat.UncompressedPoint,
    ).hex()

    # Raw ECDH shared secret -- matches Java's KeyAgreement.generateSecret("AES"),
    # the X-coordinate only, big-endian, fixed-width (32 bytes for P-256). No KDF.
    shared_secret = app_private_key.exchange(ec.ECDH(), server_public_key)

    key = shared_secret            # full length -> AES-256
    iv = shared_secret[:16]

    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(password.encode("utf-8")) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()

    return app_public_key_hex, base64.b64encode(ciphertext).decode("ascii")


def build_headers():
    # Authoritative header set. Field names/structure from decompiling
    # com.zhixin.zxnetworklib's HeaderBuilder/HeaderBuilderKt + the
    # AuthHeaderRouting Ktor plugin (docs/findings.md, "Found and fixed..."
    # 2026-11-30). Exact-value corrections below came from a real captured
    # request in work/magisk/mitm_capture3.flow (GET /v3/passport/params
    # from the genuine app) -- this is the first time we've had ground
    # truth for the *values*, not just the wire names:
    #   - app_name is the literal string "eufy_care", NOT the package name.
    #   - mnc/mcc are the literal string "null", not empty.
    #   - sn is the literal string "unknown" when the device has none, not empty.
    #   - User-Agent/Accept/Accept-Charset/Accept-Encoding were missing
    #     entirely -- a bare `requests` client never sends these, and a
    #     bot-management layer gating POST (login) more strictly than GET
    #     (which passed even without them) is the likely explanation for
    #     login_sec's persistent empty-body 403 even with a solved captcha.
    #
    # Per the interceptor: when there's no auth token (our case, pre-login),
    # Unique-Sign gets a fresh UUID and X-Auth-Token is NOT sent at all
    # (not even empty) -- those two are mutually exclusive, picked by
    # whether a token exists.
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Charset": "UTF-8",
        "Accept-Encoding": "gzip",
        "User-Agent": "Ktor client",
        "Cache-Control": "no-cache",
        "os_type": "android",
        "os_version": "29",
        "phone_model": "Mi 9T",
        "country": "NZ",
        "uid": "",
        "sn": "unknown",
        "Model_type": "PHONE",
        "app_name": "eufy_care",
        "openudid": uuid.uuid4().hex,
        "timezone": "UTC",
        "language": "en",
        "mnc": "null",
        "mcc": "null",
        "X-Request-Once": uuid.uuid4().hex,
        "X-Request-Ts": str(int(time.time())),
        "Unique-Sign": uuid.uuid4().hex,
        "app_version": "v2.2.5_3347",
        "net_type": "wifi",
        "ab_code": "NZ",
    }


def key_by_unique_sign(unique_sign: str) -> bytes:
    """com.zhixin.zxnetworklib.utils.EncryptUtil.getKeyByUniqueSign -- decompiled
    from dexdump1_1.dex. unique_sign must encode to exactly 32 UTF-8 bytes
    (a uuid4().hex always does)."""
    b = unique_sign.encode("utf-8")
    if len(b) != 32:
        raise ValueError(f"unique_sign must be 32 UTF-8 bytes, got {len(b)}")
    p1, p2, p3, p4 = b[0:13], b[13:21], b[21:24], b[24:32]
    return hashlib.md5(p2 + p3 + p1 + p4).hexdigest().encode("utf-8")  # 32 bytes


def decrypt_by_unique_sign(cipher_b64: str, unique_sign: str) -> bytes:
    """EncryptUtil.decryptByUniqueSign: AES-256-CFB (full block, no padding),
    IV = first 16 bytes of the decoded blob, ciphertext = the rest.
    This is what `Encrypt-Algorithm: algorithm_second` response bodies use
    (confirmed against a live passport/generate/captcha response -- see
    docs/findings.md, 2026-11-30)."""
    raw = base64.b64decode(cipher_b64)
    iv, ct = raw[:16], raw[16:]
    key = key_by_unique_sign(unique_sign)
    decryptor = Cipher(algorithms.AES(key), modes.CFB(iv)).decryptor()
    return decryptor.update(ct) + decryptor.finalize()


def fetch_captcha(headers: dict):
    """GET passport/generate/captcha, decrypt it with the same Unique-Sign
    header this call sent, and return (captcha_id, png_bytes)."""
    resp = requests.get(BASE_URL + "passport/generate/captcha", headers=headers, timeout=15, impersonate=IMPERSONATE)
    resp.raise_for_status()
    pt = decrypt_by_unique_sign(resp.json()["data"], headers["Unique-Sign"])
    data = json.loads(pt)
    data_url = data["item"]  # "data:image/png;base64,...."
    png_b64 = data_url.split(",", 1)[1]
    return data["captcha_id"], base64.b64decode(png_b64)


def login(email: str, password: str, login_id: str = None, captcha_id: str = None, answer: str = None):
    app_public_key_hex, password_ct = ecdh_encrypt_password(password)
    body = {
        "transaction": str(int(time.time() * 1000)),
        "email": email,
        "password": password_ct,
        "ab": "NZ",
        "login_id": login_id or email,
        "time_zone": 0,
        "client_secret_info": {"public_key": app_public_key_hex},
        "enc": 0,
    }
    if captcha_id:
        body["captcha_id"] = captcha_id
    if answer:
        body["answer"] = answer
    resp = requests.post(BASE_URL + "passport/login_sec", json=body, headers=build_headers(), timeout=15, impersonate=IMPERSONATE)
    return resp


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--creds", default=os.path.join(os.path.dirname(__file__), "..", "work", "secrets", "eufy_creds.txt"))
    parser.add_argument("--login-id", help="login_id field, if different from email (unconfirmed what the real app sends here)")
    parser.add_argument("--save-token-to", help="path to write a gitignored env-style file with the resulting gtoken/x-auth-token")
    parser.add_argument("--fetch-captcha-to", help="just fetch+decrypt a captcha PNG to this path and exit (no login attempt) -- a human needs to look at it and solve it")
    parser.add_argument("--captcha-id", help="captcha_id from a prior --fetch-captcha-to run")
    parser.add_argument("--answer", help="the solved captcha text, paired with --captcha-id")
    args = parser.parse_args()

    if args.fetch_captcha_to:
        captcha_id, png = fetch_captcha(build_headers())
        with open(args.fetch_captcha_to, "wb") as f:
            f.write(png)
        print(f"captcha_id: {captcha_id}")
        print(f"Saved PNG to {args.fetch_captcha_to} -- a human needs to solve it, then re-run with --captcha-id and --answer.")
        return

    email, password = read_creds(args.creds)
    print(f"Logging in as {email[:2]}***@{email.split('@')[-1] if '@' in email else '***'} ...")
    resp = login(email, password, args.login_id, args.captcha_id, args.answer)
    print(f"HTTP {resp.status_code}")
    # Never print the raw body if it might echo back password/token material in full;
    # print structure only.
    try:
        data = resp.json()
        safe = {k: (v if k not in ("password",) else "<redacted>") for k, v in data.items()} if isinstance(data, dict) else data
        print(json.dumps(safe, indent=2)[:4000])
    except Exception:
        print(resp.text[:2000])

    gtoken = resp.headers.get("gtoken") or resp.headers.get("x-gtoken")
    auth_token = resp.headers.get("x-auth-token")
    if not (gtoken or auth_token):
        try:
            d = resp.json().get("data", {})
            gtoken = gtoken or d.get("gtoken")
            auth_token = auth_token or d.get("access_token") or d.get("auth_token")
        except Exception:
            pass

    if args.save_token_to and (gtoken or auth_token):
        with open(args.save_token_to, "w") as f:
            if gtoken:
                f.write(f"EUFY_GTOKEN={gtoken}\n")
            if auth_token:
                f.write(f"EUFY_AUTH_TOKEN={auth_token}\n")
        os.chmod(args.save_token_to, 0o600)
        print(f"Saved token(s) to {args.save_token_to} (not printed here)")
    elif gtoken or auth_token:
        print("Got a token but --save-token-to wasn't given; not printing it. Re-run with --save-token-to <path under work/secrets/>.")
    else:
        print("No token found in response headers or body.")


if __name__ == "__main__":
    main()
