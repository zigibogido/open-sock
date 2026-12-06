# open-sock

Run the eufy Baby Smart Sock (T8340) and its base (T8351) **without the official
app or Eufy's cloud**: pair a factory-reset base, add the sock, read live
telemetry, and change base settings from a self-hosted web dashboard.

Everything runs in one Docker container on your LAN. It pairs the base over
Bluetooth from your browser, points the base at its own built-in stand-in for
Eufy's cloud, then talks to the base over the same local UDP protocol (PPCS) the
app uses.

## Status

- **Working end to end on one base:** pairing through the wizard (Wi-Fi scan,
  credentials, registration), adding the sock, the dashboard (live telemetry,
  history charts, brightness, speaker volume, working mode, voice-prompt toggles).
  Also confirmed: running the base on a network with **no internet at all**.
- **Known issue:** the base voice-prompt toggles ("Base alerts") only work some of the time; being investigated.
- **Fixed but not yet confirmed on hardware:** the heart-rate alert card.
- **Tested on:** one T8351 base, one T8340 sock, one firmware (main `2.1.2.5s_0.1`),
  EU region. A second base is the real test of the per-device parts (the derived
  identity and AES key). **Next:** final testing, a Home Assistant integration (the
  MQTT bridge is only a sketch), and small web UI tidy-ups.
- **You lose** the official app and cloud control for a base paired this way
  (its account is a random value the wizard makes up), plus OTA updates and the
  settings the app keeps in Eufy's cloud (device name, time format and similar).

## Requirements

- A T8351 base and T8340 sock. The base must be **factory-reset** to pair it.
- A Linux (or other Docker) host on the **same LAN** as the base.
- For pairing only: a phone or computer with **Bluetooth and Chrome or Edge**
  (Android or desktop; iOS can't do Web Bluetooth), near the base.
- Python 3 (standard library only) for the command-line tools.

## Quick start

`docker-compose.yml`:
```yaml
services:
  open-sock:
    image: ghcr.io/zigibogido/open-sock:0.2.0-rc21   # newest tag: see ghcr.io
    container_name: open-sock
    network_mode: host
    restart: unless-stopped
    env_file: .env
    volumes:
      - open-sock-data:/data
volumes:
  open-sock-data:
```
Copy `.env.example` to `.env` (no values are required), then `docker compose up -d`.

1. **Allow the base's replies through your firewall.** The base answers from a
   *different* UDP port than the one it was sent to, which a stateful firewall
   drops. Allow UDP from the base's IP to `EUFY_LOCAL_PORT` (set to `32109`), e.g.
   `sudo ufw allow in from <base-ip> to any port 32109 proto udp`.
2. **Factory-reset the base**, then open `https://<host>:8443` from a device with
   Bluetooth (accept the self-signed certificate warning; Web Bluetooth needs HTTPS).
3. **Step 1:** scan the QR code on the base's underside or type its 16-character
   serial, then **Connect**.
4. **Step 2:** scan for Wi-Fi networks or type one (2.4 GHz only), enter the
   password, **Pair**. The base should say "setup successful".
5. **Step 3:** put the sock on the base and press **Pair my sock**. It unlocks once
   the base is online (usually about a minute after step 2).
6. Open `http://<host>:8420`. (The example `.env` binds the dashboard to localhost; set
   `EUFY_BIND_HOST=0.0.0.0` to reach it from other machines, ideally behind a reverse proxy.)

The wizard saves the base's keys inside the container (`/data/active_base.json`), so
no manual key extraction is needed.

## Dashboard

Live sock telemetry (heart rate, SpO2, wear, battery, movement, sleep), history
charts (1 h to 7 d), and controls for brightness, speaker volume (with the preview
tone), working mode (standard or mute), heart-rate alert thresholds, base
voice-prompt toggles and the movement threshold. An experimental, untested MQTT
bridge for Home Assistant exists (`EUFY_MQTT_HOST`; read-only sketch, see
`scripts/ha/mqtt_bridge.py`).

## Configuration

All optional, set in `.env`:

| Variable | Default | Purpose |
|---|---|---|
| `EUFY_BASE_IP` | `10.10.10.10` | the base's address on your network (**set this**) |
| `EUFY_LOCAL_PORT` | `0` (random); `.env.example` sets `32109` | fixed local UDP port, needed if a firewall must allow the base's replies |
| `EUFY_PORT` / `EUFY_BIND_HOST` | `8420` / `0.0.0.0` (`.env.example` sets `127.0.0.1`) | dashboard and API port and bind address |
| `EUFY_API_TOKEN` | empty | optional bearer token for the API |
| `EUFY_SETUP_PORT` / `EUFY_ENABLE_SETUP` | `8443` / `1` | pairing wizard (HTTPS) |
| `EUFY_CLOUD_PORT` / `EUFY_ENABLE_CLOUD` | `8080` / `1` | built-in stand-in for Eufy's cloud |
| `EUFY_CLOUD_DOMAIN` | derived | address the wizard tells the base to call; set it if the base can't reach the address your browser used |
| `EUFY_HISTORY_INTERVAL` | `90` | seconds between history samples |
| `EUFY_MQTT_HOST` | unset | enable the experimental Home Assistant bridge (untested sketch) |
| `EUFY_AES_KEY`, `EUFY_ACCOUNT_ID` | wizard-derived | override the saved credentials (manual extraction, pinning a base) |

The container has **no authentication** unless `EUFY_API_TOKEN` is set. Keep it on
your LAN or behind an authenticating reverse proxy.

## Does the base need the internet?

For day-to-day use, no. For pairing, the base's first few calls (the factory-reset
unbind, `check_hub`, public-IP checks, NTP) go to **Eufy's real servers** on a normal
LAN, before the wizard's address takes effect, which sends its serial once. After
that it only talks to the container. To keep it fully dark, put the base on its own
isolated network and answer those calls locally: see
[`docs/isolated-network.md`](docs/isolated-network.md).

## Command-line tools

| Tool | Does |
|---|---|
| `scripts/standalone_client.py [cmd.json]` | read live data, or send one command (pure Python) |
| `scripts/sock_pair.py` | scan for and bind a sock |
| `scripts/set_volume.py <1-26>` | set base volume and play the preview tone |
| `scripts/ble_pair_direct.py` | pair over BLE from a desktop with `bleak` (a developer script that reads its credentials from gitignored `work/secrets/`, not a polished CLI) |

Run from a checkout with `EUFY_AES_KEY`, `EUFY_ACCOUNT_ID` and `EUFY_BASE_IP` set (or
pass them through the container's saved credentials). Packet layout and the full
command catalogue: [`docs/commands.md`](docs/commands.md).

## How it works

- The sock talks Bluetooth to the base only. Everything useful (telemetry, settings,
  thresholds) goes over **PPCS, a UDP protocol between a client and the base on the
  LAN**, encrypted with AES-128-ECB.
- The base answers a device by **IP address only**. A from-scratch client completes
  the handshake with no app involved.
- Pairing writes the Wi-Fi credentials, serial, account and a cloud address over
  Bluetooth. The base then registers with that address; the container answers with a
  made-up but valid device identity, so no real Eufy account or server is involved.

## Docs

| | |
|---|---|
| [`docs/isolated-network.md`](docs/isolated-network.md) | run the base with no internet access |
| [`docs/commands.md`](docs/commands.md) | packet layout and known commands |
| [`docs/protocol-findings.md`](docs/protocol-findings.md) | how the local protocol was reverse-engineered |
| [`docs/params.md`](docs/params.md) | the base's parameter table |
| [`docs/findings.md`](docs/findings.md) | the full investigation log, including every dead end |
| [`docs/ideas.md`](docs/ideas.md) | things that could be built (none in progress) |

## Enhancements

Ideas not built yet, so they are not lost. Background for each is in `docs/findings.md`
(the entry "Why sock pairing is slow and why a UI write sometimes needs a second click").

- **Faster sock pairing.** The wizard runs the LAN client as three separate subprocesses
  (scan, scan again, bind), each doing a full handshake and then listening a fixed 30 s,
  about 105 s in total. The firmware does not need that: the base's bind thread runs on its
  own and the scan list is global. Use one in-process session for scan then bind (cmd 3500
  then 3501), return as soon as the scan list arrives, and reuse the first scan's result
  for the bind. Expected: roughly 15-20 s. Needs a live pairing test.
- **Pair a second sock**, in the first-time workflow and from an "Add sock" button on the
  dashboard that runs the same workflow. Limit to two socks.
- **Wizard link on the dashboard.** Show a link to the pairing wizard and its disclaimer
  only when no base is paired or found.
- **Merge "Working mode" with the base prompts**, and make Mute switch all prompts off, as
  the official app does. (Firmware: Mute has its own mask, cmd 3547, and silences voice
  prompts anyway; see the findings.)
- **Option to use Eufy's own servers** in the workflow, with the user's real account
  details, instead of the self-hosted fake cloud.

## Tests

Offline, no base or browser needed:
```sh
for t in tools/test_*.py; do python3 $t; done
for t in tools/test_*.mjs; do node $t; done
```

## Scope

This only works against a base you own and that trusts your device's IP. It is not a
remote exploit: it needs LAN access to a base paired to you, by this project's own
wizard or by the official app.
