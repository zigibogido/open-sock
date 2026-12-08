#!/usr/bin/env python3
"""Offline tests for scripts/eufy_account.py (no network)."""
import base64
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import eufy_account as ea

# The password must decrypt with the server's side of the key exchange.
server = ec.generate_private_key(ec.SECP256R1())
ea.SERVER_PUBLIC_KEY = server.public_key().public_bytes(
    serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
public, blob = ea.encrypt_password('not-a-real-password')
client = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(public))
secret = server.exchange(ec.ECDH(), client)
dec = Cipher(algorithms.AES(secret), modes.CBC(secret[:16])).decryptor()
plain = dec.update(base64.b64decode(blob)) + dec.finalize()
assert plain[:-plain[-1]] == b'not-a-real-password'


def run(reply, **kw):
    calls = []

    def fake(url, headers, body=None):
        calls.append(url)
        if url.startswith(ea.DOMAIN_LOOKUP):
            return {'code': 0, 'data': {'domain': 'example.invalid'}}
        return reply
    ea._request = fake
    try:
        return ea.fetch_account_id('someone', 'pw', 'nz', **kw), calls
    except ea.LoginError as e:
        return e, calls


assert run({'code': 0, 'data': {'user_id': 'testid'}})[0] == 'testid'
err, _ = run({'code': 100032, 'data': {'captcha_id': 'c1', 'item': 'data:x'}})
assert isinstance(err, ea.CaptchaRequired) and err.captcha_id == 'c1'
err, calls = run({'code': 26052, 'data': {'auth_token': 't'}})
assert isinstance(err, ea.VerifyCodeRequired) and calls[-1].endswith('send/verify_code')
assert type(run({'code': 26006, 'msg': 'bad password'})[0]) is ea.LoginError
print('eufy_account: all passed')
