#!/usr/bin/env python3
"""SKETCH -- self-signed TLS cert for setup_server.py, generated once on
first boot and persisted under /data so it survives container restarts
(regenerating it every start would re-trigger the browser's trust warning
each time, which is just friction with no security benefit here).

See docs/self-host-plan.md's "Secure-context workaround" section: Web
Bluetooth only checks the URL scheme for window.isSecureContext, not CA
trust, so a self-signed cert the user clicks through is sufficient.
"""
import datetime
import os
from pathlib import Path

CERT_DIR = Path(os.environ.get('EUFY_CERT_DIR', '/data/setup_cert'))
CERT_PATH = CERT_DIR / 'cert.pem'
KEY_PATH = CERT_DIR / 'key.pem'


def ensure_cert() -> tuple[Path, Path]:
    if CERT_PATH.exists() and KEY_PATH.exists():
        return CERT_PATH, KEY_PATH

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, 'eufy-selfhost.local')])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.datetime.utcnow())
        .not_valid_after(datetime.datetime.utcnow() + datetime.timedelta(days=3650))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName('eufy-selfhost.local')]),
            critical=False)
        .sign(key, hashes.SHA256())
    )
    KEY_PATH.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))
    CERT_PATH.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    os.chmod(KEY_PATH, 0o600)
    return CERT_PATH, KEY_PATH
