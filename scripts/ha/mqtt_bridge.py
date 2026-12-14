#!/usr/bin/env python3
"""Publishes telemetry to MQTT with Home Assistant discovery. Read-only.

Does not poll the base itself: it registers a listener on history's sampler,
so the base is read once per interval for both. Only started by main.py if
EUFY_MQTT_HOST is set. Auth: EUFY_MQTT_USER / EUFY_MQTT_PASSWORD.

Topics: eufy_sock_base/state (JSON telemetry), eufy_sock_base/bridge
(online/offline, last will), eufy_sock_base/base (online/offline, set by
a watchdog when samples stop arriving).
"""
import json
import os
import sys
import threading
import time

import history

MQTT_HOST = os.environ.get('EUFY_MQTT_HOST')
MQTT_PORT = int(os.environ.get('EUFY_MQTT_PORT', 1883))
MQTT_USER = os.environ.get('EUFY_MQTT_USER')
MQTT_PASSWORD = os.environ.get('EUFY_MQTT_PASSWORD')
DISCOVERY_PREFIX = os.environ.get('EUFY_MQTT_DISCOVERY_PREFIX', 'homeassistant')
STALE_SECONDS = float(os.environ.get('EUFY_HISTORY_INTERVAL', 90)) * 4
DEVICE_ID = 'eufy_sock_base'
STATE = f'{DEVICE_ID}/state'
BRIDGE_AVAIL = f'{DEVICE_ID}/bridge'
BASE_AVAIL = f'{DEVICE_ID}/base'

# wear: 0 = worn and reading, 2 = worn/no valid reading yet, 1 = unworn,
# 16/18 = unexplained (see docs/findings.md). hr/oxy are 0 when not worn.
_WORN_ONLY = "{{ 'online' if (value_json.%s | int(0)) > 0 else 'offline' }}"

# key: (name, unit, device_class, state_class, entity_category, worn_only)
SENSORS = {
    'hr': ('Heart rate', 'bpm', None, 'measurement', None, True),
    'oxy': ('Blood oxygen', '%', None, 'measurement', None, True),
    'move_val': ('Movement', None, None, 'measurement', None, False),
    'rssi': ('Signal strength', 'dBm', 'signal_strength', 'measurement', 'diagnostic', False),
    'signal_quality': ('Signal quality', None, None, 'measurement', 'diagnostic', False),
    'battery_vol': ('Battery voltage', 'mV', 'voltage', 'measurement', 'diagnostic', False),
    'wear_val': ('Wear value', None, None, 'measurement', 'diagnostic', False),
    'wear': ('Wear state code', None, None, None, 'diagnostic', False),
}
# (key, name, device_class, on-expression) -- on-expression is a jinja test
BINARY = [
    ('worn', 'Sock worn', 'occupancy', "value_json.wear in (0, 2)"),
    ('charging', 'Sock charging', 'battery_charging', "value_json.charge == 1"),
]

_last_sample = 0.0
_base_state = None
_client = None
_lock = threading.Lock()


def _device():
    return {'identifiers': [DEVICE_ID], 'name': 'Eufy sock base',
            'manufacturer': 'Eufy', 'model': 'Smart Sock base'}


def _avail(extra=None):
    a = [{'topic': BRIDGE_AVAIL}, {'topic': BASE_AVAIL}]
    if extra:
        a.append({'topic': STATE, 'value_template': extra})
    return a


def discovery_messages():
    """Returns [(topic, payload_dict)] for every discovery config."""
    out = []
    for key, (name, unit, dclass, sclass, cat, worn_only) in SENSORS.items():
        p = {
            'name': name, 'unique_id': f'{DEVICE_ID}_{key}',
            'state_topic': STATE, 'value_template': f'{{{{ value_json.{key} }}}}',
            'availability': _avail(_WORN_ONLY % key if worn_only else None),
            'availability_mode': 'all', 'device': _device(),
        }
        if unit:
            p['unit_of_measurement'] = unit
        if dclass:
            p['device_class'] = dclass
        if sclass:
            p['state_class'] = sclass
        if cat:
            p['entity_category'] = cat
        out.append((f'{DISCOVERY_PREFIX}/sensor/{DEVICE_ID}_{key}/config', p))
    for key, name, dclass, expr in BINARY:
        out.append((f'{DISCOVERY_PREFIX}/binary_sensor/{DEVICE_ID}_{key}/config', {
            'name': name, 'unique_id': f'{DEVICE_ID}_{key}', 'device_class': dclass,
            'state_topic': STATE,
            'value_template': f"{{{{ 'ON' if {expr} else 'OFF' }}}}",
            'availability': _avail(), 'availability_mode': 'all', 'device': _device(),
        }))
    return out


def _on_connect(client, userdata, flags, reason_code, properties=None):
    failed = reason_code.is_failure if hasattr(reason_code, 'is_failure') else reason_code != 0
    if failed:
        sys.stderr.write(f'[ha-bridge] connect refused: {reason_code}\n')
        return
    print('[ha-bridge] connected to broker')
    for topic, payload in discovery_messages():
        client.publish(topic, json.dumps(payload), retain=True)
    client.publish(BRIDGE_AVAIL, 'online', retain=True)
    # re-assert base state so a reconnect doesn't leave entities stale
    if _base_state:
        client.publish(BASE_AVAIL, _base_state, retain=True)


def _set_base(state):
    global _base_state
    if state != _base_state and _client is not None:
        _base_state = state
        _client.publish(BASE_AVAIL, state, retain=True)


def _on_sample(telemetry):
    global _last_sample
    _last_sample = time.time()
    if _client is None:
        return
    _client.publish(STATE, json.dumps(telemetry), retain=True)
    _set_base('online')


def run(shutdown_event):
    global _client
    import paho.mqtt.client as mqtt  # only needed when the bridge is enabled
    try:
        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()  # paho-mqtt <2.0 (on_connect then gets 4 args)
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASSWORD)
    client.will_set(BRIDGE_AVAIL, 'offline', retain=True)
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.on_connect = _on_connect
    _client = client
    history.add_listener(_on_sample)
    client.connect_async(MQTT_HOST, MQTT_PORT)
    client.loop_start()
    try:
        while not shutdown_event.wait(15):
            if _last_sample and time.time() - _last_sample > STALE_SECONDS:
                _set_base('offline')
    finally:
        if client.is_connected():
            client.publish(BRIDGE_AVAIL, 'offline', retain=True).wait_for_publish(2)
        client.loop_stop()
        client.disconnect()
