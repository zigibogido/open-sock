#!/usr/bin/env python3
"""SKETCH -- single container entrypoint. Starts every component as a
thread inside one process (same pattern server.py already uses for its
background history sampler), rather than supervisord or multiple
containers. Replaces the Dockerfile's `CMD ["python3", "server.py"]`.

Components, each independently togglable by env var so a dev can run just
one piece locally without the rest (e.g. just the LAN API while iterating
on the web UI):

  - server.py's LAN API + settings/stats web UI   (always on)
  - cloud/cloud_server.py's fake-cloud endpoints   (EUFY_ENABLE_CLOUD=1, default on)
  - setup/setup_server.py's HTTPS pairing wizard   (EUFY_ENABLE_SETUP=1, default on)
  - ha/mqtt_bridge.py's Home Assistant bridge      (only if EUFY_MQTT_HOST is set)

Each sub-server is constructed directly here (its own ThreadingHTTPServer +
Handler) rather than by calling that module's own `main()`/argparse --
avoids one component's CLI flags fighting over sys.argv inside a single
process, and makes every port/bind address a plain env var, which is the
natural fit for a container anyway.
"""
import os
import signal
import sys
import threading
from http.server import ThreadingHTTPServer

import history
import server as lan_server
from cloud import cloud_server
from setup import setup_server

_servers: list[ThreadingHTTPServer] = []
_shutdown = threading.Event()


def _bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() not in ('0', 'false', 'no', '')


def _start(httpd: ThreadingHTTPServer, label: str):
    _servers.append(httpd)
    t = threading.Thread(target=httpd.serve_forever, name=label, daemon=True)
    t.start()
    print(f'[*] {label} up on {httpd.server_address}')
    return t


def _start_lan_api():
    host = os.environ.get('EUFY_BIND_HOST', '0.0.0.0')
    port = int(os.environ.get('EUFY_PORT', '8420'))
    history.start_sampler(
        float(os.environ.get('EUFY_HISTORY_INTERVAL', 90)), lan_server._lock)
    httpd = ThreadingHTTPServer((host, port), lan_server.Handler)
    return _start(httpd, 'lan-api')


def _start_cloud():
    host = os.environ.get('EUFY_CLOUD_BIND', '0.0.0.0')
    port = int(os.environ.get('EUFY_CLOUD_PORT', '8080'))
    httpd = ThreadingHTTPServer((host, port), cloud_server.Handler)
    return _start(httpd, 'fake-cloud')


def _start_setup():
    host = os.environ.get('EUFY_SETUP_BIND', '0.0.0.0')
    port = int(os.environ.get('EUFY_SETUP_PORT', '8443'))
    httpd = setup_server.build_https_server(host, port)  # handles cert gen internally
    return _start(httpd, 'setup-wizard')


def _start_ha_bridge():
    mqtt_host = os.environ.get('EUFY_MQTT_HOST')
    if not mqtt_host:
        print('[*] EUFY_MQTT_HOST unset -- skipping Home Assistant bridge')
        return None
    from ha import mqtt_bridge
    t = threading.Thread(
        target=mqtt_bridge.run, args=(_shutdown,), name='ha-bridge', daemon=True)
    t.start()
    print(f'[*] ha-bridge up, publishing to {mqtt_host}')
    return t


def _handle_signal(signum, frame):
    print(f'[*] got signal {signum}, shutting down')
    _shutdown.set()
    for httpd in _servers:
        threading.Thread(target=httpd.shutdown, daemon=True).start()


def main():
    if not os.environ.get('EUFY_API_TOKEN'):
        print('[!] EUFY_API_TOKEN not set -- no auth enforced on the LAN API. '
              'Fine behind an authenticating reverse proxy, not fine exposed directly.',
              file=sys.stderr)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    _start_lan_api()
    if _bool_env('EUFY_ENABLE_CLOUD', True):
        _start_cloud()
    if _bool_env('EUFY_ENABLE_SETUP', True):
        _start_setup()
    _start_ha_bridge()

    _shutdown.wait()
    print('[*] all components signalled to stop, exiting')


if __name__ == '__main__':
    main()
