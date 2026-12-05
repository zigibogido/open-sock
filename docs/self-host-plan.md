# Self-hosted replacement -- architecture plan (drafted 2026-12-04)

> **Status (2026-12-05): built and working.** This is the original plan; the implementation differs in
> places. For what exists and how to use it see `README.md`, for the no-internet setup
> `docs/isolated-network.md`, and for the current handover the top of `docs/findings.md`.

Not findings -- this is the forward-looking plan discussed with the user, kept
separate from `docs/findings.md` so empirical results and design decisions
don't get mixed. Supersede this file in place as the plan evolves; don't
append a parallel "v2" doc.

## Components

1. **Server: a single Docker container.** Runs the fake-cloud HTTP endpoints
   (`bind_hub`, `update_hub_info`, `cipher/generate`, `upload_hub_params`,
   `get_p2p_connectinfo`, `check_hub`, `unbind_hub_force`) plus the LAN PPCS
   listener on UDP 32108, reusing/extending `tools/tcp_logger.py` and
   `scripts/standalone_client.py`. Both transports can live in one container;
   no reason to split them.
2. **Setup: a web UI served by the container**, used from a phone or
   computer for the one-time BLE pairing step. See "Secure-context
   workaround" below -- Web Bluetooth needs this to work at all.
3. **Notifications: Home Assistant integration**, not a native app. HA
   already provides push notifications (via its own companion app),
   dashboards, history and automation triggers; building and maintaining
   push infra (APNs/FCM, app-store accounts) for a bespoke native app is a
   much bigger surface for no real gain here. Expose telemetry/events via
   MQTT discovery or a small custom HA component.
4. **Ongoing settings/stats: a web UI.** No BLE needed post-pairing --
   everything after setup is plain LAN UDP (port 32108) or HA/MQTT, so this
   has no secure-context requirement and works fine over plain HTTP.

## iOS: no Web Bluetooth, and switching browsers does not fix it

Every browser on iOS is required to run on WebKit (outside the EU; and even
under the EU's DMA-forced alternative engines, no shipped browser has added
Web Bluetooth support). WebKit itself has never implemented the Web
Bluetooth API. So "install Chrome on your iPhone" does not help.

**Plan (first implementation): don't solve this for iOS at all.** BLE is only
needed once, for pairing. Everything after setup (web UI, HA) needs no BLE.
So an iPhone-only household just needs *something* with a Bluetooth radio
and a Web-Bluetooth-capable browser for the two-minute pairing step:

- an Android phone (Chrome/Edge), or
- any desktop/laptop with Bluetooth (Chrome/Edge, any OS), or
- the CLI fallback below, for advanced users with neither.

A wrapped app (Capacitor/Cordova + a native BLE plugin, reusing the same
pairing-page JS) or a thin native Swift pairing-only companion are both
viable later if "no borrowing another device" becomes a real requirement --
not needed for v1.

## CLI fallback (advanced users)

`scripts/ble_pair_direct.py` already does the whole pairing handshake
directly over BlueZ (`bleak`), no browser and no secure-context requirement
at all. Document this as the always-available fallback path, independent of
the web UI's Web Bluetooth limitations.

## Secure-context workaround for the setup page

Web Bluetooth only runs in a "secure context": `https:` (any cert, including
self-signed -- the browser just checks the scheme, not CA trust) or the
literal hostname `localhost`/loopback. A container's setup page served as
plain `http://<lan-ip>:<port>` will silently have no Bluetooth API at all --
`navigator.bluetooth` won't exist, so fail early and visibly rather than
letting the pairing button do nothing.

**Chosen approach: container generates its own self-signed TLS cert on first
boot and serves the setup page over HTTPS on that cert.**

- On first run, generate a self-signed cert (and a stable key) for the
  container's LAN IP/hostname, persisted in the container's volume so it
  doesn't regenerate (and re-trigger the browser warning) on every restart.
- Serve the pairing wizard at `https://<container-ip>:<port>/setup`. The
  browser will show an interstitial ("Your connection is not private" /
  "Proceed to <ip> (unsafe)"). This is expected and fine: `isSecureContext`
  only cares about the scheme, not whether the user's browser trusts the
  CA, so once they click through, Web Bluetooth works normally.
- The setup page itself should explain this warning *before* the user hits
  it (e.g. a short "why am I seeing this" line above the pairing button),
  so it doesn't read as a sign something's broken or malicious.
- Explicitly rejected for v1: a loopback/`localhost` tunnel (e.g.
  `adb reverse`/SSH port-forward) -- works for Android-over-adb but doesn't
  generalize to "any phone on the LAN," so it's not a real fix, just a
  developer-only trick. Also rejected: requiring a real CA-signed cert
  (Let's Encrypt, mkcert-distributed local CA) -- unnecessary complexity for
  a LAN-only one-time setup step; revisit only if the self-signed warning
  proves to be a real adoption blocker.
- On page load, feature-detect (`if (!navigator.bluetooth) ...`) and show a
  clear "this browser/connection can't do Bluetooth setup -- use the CLI
  fallback or a different device" message rather than a silently dead
  button, covering both the "forgot HTTPS" and "iOS browser" cases with one
  code path.

## Repo/container layout (sketch, reusing the existing Dockerfile/server.py/web UI)

The existing root `Dockerfile` (`python:3.13-slim`, non-root `eufy` user,
`COPY scripts/ /app/`, `/data` volume) and `scripts/server.py` (stdlib
`ThreadingHTTPServer`, serves `scripts/web/index.html` + `/api/*`, already
has telemetry/params/volume-read/brightness/movement/prompts/alarm/alerts
endpoints backed by `eufy_client.py`, with a `history.py` SQLite sampler)
are the base to extend, not replace. One container, one Python entrypoint
that starts a few `ThreadingHTTPServer`s on different ports/threads --
no supervisord needed, same pattern `server.py` already uses for its
background history-sampler thread.

```
.
├── Dockerfile                    # existing, unchanged pattern
├── docker-compose.yml            # NEW: ports, /data volume, env (EUFY_API_TOKEN, MQTT_*)
├── .dockerignore                 # existing
├── docs/
│   ├── findings.md
│   ├── self-host-plan.md
│   └── ...
└── scripts/
    ├── main.py                   # NEW: entrypoint: starts lan_server, cloud_server,
    │                             #   setup_server (and ha/mqtt_bridge if configured)
    │                             #   as threads; replaces `CMD ["python3","server.py"]`
    ├── server.py                 # existing LAN API + settings/stats web UI -- add
    │                             #   POST /api/settings/volume (wraps set_volume.py's
    │                             #   cmd 1235) and surface the existing
    │                             #   /api/settings/alerts (cmd 3519) in the frontend
    ├── eufy_client.py            # existing LAN PPCS client -- unchanged
    ├── history.py                # existing SQLite telemetry sampler -- unchanged
    ├── set_volume.py             # existing standalone script -- logic moves into
    │                             #   eufy_client.py so server.py can call it directly
    ├── web/
    │   └── index.html            # existing settings/stats UI -- add a volume slider
    │                             #   and an alerts panel (hr/o2 thresholds), both
    │                             #   already backed by server.py's API, just not
    │                             #   exposed in the page yet
    ├── crack_license.py          # existing -- used by cloud/registry.py below
    ├── pure_aes.py                # existing
    ├── cloud/                    # NEW: the fake-cloud HTTP endpoints, promoted from
    │   │                         #   the dev-only scripts/fake_relay_server.py
    │   ├── cloud_server.py       #   bind_hub / update_hub_info / cipher/generate /
    │   │                         #   upload_hub_params / get_p2p_connectinfo /
    │   │                         #   check_hub / unbind_hub_force, plain HTTP
    │   └── registry.py           #   the {station_sn: {aes_key, p2p_did, p2p_license}}
    │                             #   table discussed earlier -- one row written per
    │                             #   base at pairing time, read by cloud_server.py
    │                             #   on every subsequent get_p2p_connectinfo call
    ├── setup/                    # NEW: the one-time BLE pairing web wizard
    │   ├── setup_server.py       #   HTTPS server (self-signed cert from certs.py),
    │   │                         #   serves setup/web/, handles the pairing POST that
    │   │                         #   writes a new row into cloud/registry.py
    │   ├── certs.py              #   generates + persists the self-signed cert/key
    │   │                         #   under /data on first boot (see secure-context
    │   │                         #   section above)
    │   └── web/
    │       └── index.html        #   pairing wizard: Web Bluetooth, feature-detects
    │                             #   navigator.bluetooth and points unsupported
    │                             #   browsers (iOS, plain HTTP) at the CLI fallback
    ├── ble_pairing_client.py     # existing low-level BLE protocol -- shared by both
    │                             #   setup_server.py (via a small bridge, see below)
    │                             #   and the CLI fallback
    ├── ble_pair_direct.py        # existing -- CLI fallback, documented, unchanged
    └── ha/                       # NEW: Home Assistant integration
        └── mqtt_bridge.py        #   publishes telemetry + alert events via MQTT
                                   #   discovery topics; reads the same eufy_client.py
                                   #   calls server.py already uses

/data/                            # volume-mounted, gitignored, unchanged pattern
├── eufy_history.sqlite3          # existing
├── base_registry.sqlite3         # NEW: cloud/registry.py's per-base table
└── setup_cert/                   # NEW: certs.py's persisted self-signed cert+key
```

**One real wrinkle to flag now rather than discover later**: Web Bluetooth
runs in the *browser*, not in the container -- `setup_server.py` can serve
the pairing page and receive the final result, but the actual BLE
handshake (temp-key bootstrap, `sendAppKey`/`devkey` exchange, `sendWifiPwd`)
has to be re-implemented in **JavaScript** for the browser to execute against
`navigator.bluetooth`, mirroring `ble_pairing_client.py`'s already-proven
Python logic (AES-CBC/PKCS5 framing, XOR session-key derivation) rather than
calling that Python module directly. `ble_pairing_client.py` stays the
source of truth for the protocol, but the setup wizard needs its own JS port
of it, not a shared import, since nothing in a browser tab can invoke local
Python.

## Network isolation (user's own deployment, documented for others too)

Already covered in `docs/findings.md`'s recent entries: the base's own
liveness checks (NTP, ip-echo) are known-fakeable/blockable, and a custom
`as_domain` fully redirects the cloud API path, but a fully-internet-dark
pairing + extended-operation run combining *all* of this (custom domain +
blocked NTP/ip-echo/relay/beacon simultaneously) has not been run end to end
-- treat that as an open validation item before documenting "internet-free"
as a supported mode for other users, even though the user's own planned
deployment (dedicated locked-down AP) doesn't strictly need that proof first.
