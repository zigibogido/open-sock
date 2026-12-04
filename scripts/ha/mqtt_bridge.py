#!/usr/bin/env python3
"""SKETCH -- publishes telemetry + alert events to MQTT with Home Assistant
discovery topics, reusing the same eufy_client.py calls server.py already
makes (no new protocol work, just a second consumer of read_telemetry()).
Only started by main.py if EUFY_MQTT_HOST is set.
"""
import json
import os
import time

import eufy_client

MQTT_HOST = os.environ.get('EUFY_MQTT_HOST')
MQTT_PORT = int(os.environ.get('EUFY_MQTT_PORT', 1883))
POLL_SECONDS = float(os.environ.get('EUFY_MQTT_POLL_SECONDS', 30))
DISCOVERY_PREFIX = 'homeassistant'
DEVICE_ID = 'eufy_sock_base'


def _publish_discovery(client):
    # one sensor per telemetry field worth surfacing in HA; trimmed sketch
    sensors = {'rssi': 'signal_strength', 'battery': 'battery', 'move': None}
    for key, device_class in sensors.items():
        topic = f'{DISCOVERY_PREFIX}/sensor/{DEVICE_ID}_{key}/config'
        payload = {
            'name': f'Eufy base {key}',
            'state_topic': f'{DEVICE_ID}/state',
            'value_template': f'{{{{ value_json.{key} }}}}',
            'unique_id': f'{DEVICE_ID}_{key}',
            'device': {'identifiers': [DEVICE_ID], 'name': 'Eufy sock base'},
        }
        if device_class:
            payload['device_class'] = device_class
        client.publish(topic, json.dumps(payload), retain=True)


def run(shutdown_event):
    import paho.mqtt.client as mqtt  # extra dependency, only needed in this module
    try:
        # paho-mqtt >=2.0 made this a required constructor arg; VERSION2 is
        # safe here since this module defines no on_connect/on_message
        # callbacks whose signature changed between API versions.
        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()  # paho-mqtt <2.0
    client.connect(MQTT_HOST, MQTT_PORT)
    client.loop_start()
    _publish_discovery(client)
    try:
        while not shutdown_event.is_set():
            try:
                telemetry = eufy_client.read_telemetry()
                client.publish(f'{DEVICE_ID}/state', json.dumps(telemetry))
            except eufy_client.EufyBaseError as e:
                print(f'[ha-bridge] read failed: {e}')
            shutdown_event.wait(POLL_SECONDS)
    finally:
        client.loop_stop()
        client.disconnect()
