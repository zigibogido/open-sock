#!/usr/bin/env python3
"""Fetch the Eufy account id that an app-paired base expects in LAN writes.

Python port of the login in eufy-security-client 4.1.1 (MIT,
github.com/bropat/eufy-security-client, src/http/api.ts). Only the account id
is returned; the password and auth token are never stored.
"""
import base64
import json
import time
import urllib.request

from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

DOMAIN_LOOKUP = 'https://extend.eufylife.com/domain/'
SERVER_PUBLIC_KEY = bytes.fromhex(
    '04c5c00c4f8d1197cc7c3167c52bf7acb054d722f0ef08dcd7e0883236e0d72a'
    '3868d9750cb47fa4619248f3d83f0f662671dadc6e2d31c2f41db0161651c7c076')

CODE_OK = 0
CODE_NEED_VERIFY_CODE = 26052
CODES_NEED_CAPTCHA = (100032, 100033)

HEADERS = {
    'Content-Type': 'application/json',
    'App_version': 'v4.6.0_1630',
    'Os_type': 'android',
    'Os_version': '31',
    'Phone_model': 'ONEPLUS A3003',
    'Language': 'en',
    'Openudid': '5e4621b0152c0d00',
    'Net_type': 'wifi',
    'Mnc': '02',
    'Mcc': '262',
    'Sn': '75814221ee75',
    'Model_type': 'PHONE',
    'Timezone': 'GMT+00:00',
    'Cache-Control': 'no-cache',
}


class LoginError(Exception):
    pass


class CaptchaRequired(LoginError):
    """Call again with captcha=(captcha_id, answer). `image` is a data: URL."""

    def __init__(self, captcha_id: str, image: str):
        super().__init__('captcha required')
        self.captcha_id, self.image = captcha_id, image


class VerifyCodeRequired(LoginError):
    """A code was emailed. Call again with verify_code=..."""

    def __init__(self):
        super().__init__('verification code required')


def _request(url: str, headers: dict, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except (OSError, ValueError) as e:  # HTTPError/URLError are OSErrors
        raise LoginError(f'Eufy request failed: {e}') from None


def encrypt_password(password: str) -> tuple[str, str]:
    """(our public key as hex, base64 AES-256-CBC of the password under the
    raw P-256 ECDH secret, IV = its first 16 bytes)."""
    private = ec.generate_private_key(ec.SECP256R1())
    server = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), SERVER_PUBLIC_KEY)
    secret = private.exchange(ec.ECDH(), server)
    padder = padding.PKCS7(128).padder()
    plain = padder.update(password.encode()) + padder.finalize()
    enc = Cipher(algorithms.AES(secret), modes.CBC(secret[:16])).encryptor()
    public = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return public.hex(), base64.b64encode(enc.update(plain) + enc.finalize()).decode()


def fetch_account_id(email: str, password: str, country: str,
                     captcha: tuple[str, str] | None = None,
                     verify_code: str | None = None) -> str:
    """Log in once and return the account's user_id. For the owner of the base
    this is the id it accepts; a shared family member's id is not."""
    country = country.upper()
    if len(country) != 2 or not country.isalpha():
        raise LoginError('country must be a two-letter code')
    headers = dict(HEADERS, Country=country)

    found = _request(DOMAIN_LOOKUP + country, headers)
    domain = (found.get('data') or {}).get('domain')
    if found.get('code') != CODE_OK or not domain:
        raise LoginError(f'no Eufy server for country {country}')
    base = f'https://{domain}/'

    public_key, encrypted = encrypt_password(password)
    body = {
        'ab': country,
        'client_secret_info': {'public_key': public_key},
        'enc': 0,
        'email': email,
        'password': encrypted,
        'time_zone': 0,
        'transaction': str(int(time.time() * 1000)),
    }
    if verify_code:
        body['verify_code'] = verify_code
    elif captcha:
        body['captcha_id'], body['answer'] = captcha

    reply = _request(base + 'v2/passport/login_sec', headers, body)
    code, data = reply.get('code'), reply.get('data') or {}
    if code == CODE_OK and data.get('user_id'):
        return data['user_id']
    if code in CODES_NEED_CAPTCHA:
        raise CaptchaRequired(data.get('captcha_id', ''), data.get('item', ''))
    if code == CODE_NEED_VERIFY_CODE:
        _request(base + 'v1/sms/send/verify_code',
                 dict(headers, **{'X-Auth-Token': data.get('auth_token', '')}),
                 {'message_type': 2, 'transaction': str(int(time.time() * 1000))})
        raise VerifyCodeRequired()
    raise LoginError(f'login refused (code {code}: {reply.get("msg")})')
