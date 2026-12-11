#!/usr/bin/env python3
"""Adopt a base that is already set up in the Eufy app: no Bluetooth, no
reset, no fake cloud. The LAN key is derived from the serial plus the P2P id
the base announces; the account id comes from one Eufy login. Credentials are
kept only if a real write is applied by the base."""
import json
import os
import re
from pathlib import Path

import eufy_account
import eufy_client
from cloud import registry


class ConnectError(Exception):
    pass


def _save(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + '.tmp')
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
        f.write(text)
    os.replace(tmp, path)


def _check_write(progress) -> None:
    """Move the volume one step and put it back (silent). An account id the
    base does not accept is ignored, so only a changed readback proves it."""
    progress('Settings read. Reading the current volume')
    volume = eufy_client.read_volume()
    probe = volume - 1 if volume > 1 else volume + 1
    progress(f'Test write: moving the volume from {volume} to {probe}')
    try:
        eufy_client.write_volume(probe, play_tone=False)
    except eufy_client.EufyBaseError as e:
        if 'did not apply' not in str(e):
            raise ConnectError(f'lost contact with the base before the test write was '
                               f'confirmed. Press Connect again. Detail: {e}') from None
        raise ConnectError(
            'the base answers but ignored a test write. Log in with the account that '
            f'owns the base (not a shared family member). Detail: {e}') from None
    progress(f'Test write applied. Restoring volume {volume}')
    try:
        eufy_client.write_volume(volume, play_tone=False)
    except eufy_client.EufyBaseError:
        raise ConnectError(f'the test write worked but restoring the volume failed: '
                           f'set the base volume back to {volume} in the Eufy app, '
                           'then try again.') from None


def connect(serial: str, email: str, password: str, country: str, path: str,
            lan_lock, captcha=None, verify_code=None,
            progress=lambda message: None) -> None:
    serial = serial.strip().upper()
    if not re.fullmatch(r'[A-Z0-9]{16}', serial):
        raise ConnectError('the serial number is 16 letters and digits')
    if os.environ.get('EUFY_AES_KEY') or os.environ.get('EUFY_ACCOUNT_ID'):
        raise ConnectError('EUFY_AES_KEY / EUFY_ACCOUNT_ID are set and would override this; '
                           'remove them and restart')
    # LAN first: no point asking Eufy for anything if the base is not there.
    progress('Looking for the base on the network')
    with lan_lock:
        did = eufy_client.read_did()
    progress('Base found. Logging in to Eufy')
    account = eufy_account.fetch_account_id(email, password, country, captcha, verify_code)
    credentials = {'station_sn': serial, 'account_id': account,
                   'aes_key': registry.derive_aes_key(serial, did)}

    target = Path(path)
    progress('Logged in. Waiting for any other base traffic to finish')
    with lan_lock:  # also keeps the history sampler out while the file is unproven
        previous = target.read_text() if target.exists() else None
        _save(target, json.dumps(credentials))
        ok = False
        try:
            progress('Reading the base settings (retries if the reply is incomplete)')
            try:
                eufy_client.read_params()
            except eufy_client.EufyBaseError as e:
                raise ConnectError('could not read the base. Check the serial number. '
                                   f'Detail: {e}') from None
            _check_write(progress)
            ok = True
        finally:
            if not ok:
                if previous is None:
                    target.unlink()
                else:
                    _save(target, previous)
