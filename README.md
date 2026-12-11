# open-sock

Run the eufy Baby Smart Sock (T8340) and its base (T8351) **without the official
app or Eufy's cloud**: pair a factory-reset base, add the sock, read live
telemetry, and change base settings from a self-hosted web dashboard.

Everything runs in one Docker container on your LAN. It pairs the base over
Bluetooth from your browser, points the base at its own built-in stand-in for
Eufy's cloud, then talks to the base over the same local UDP protocol (PPCS) the
app uses.

There is also a second mode, **now being tested**: keep the base on your Eufy
account (the app keeps working) and add the local dashboard alongside it. See
[below](#base-already-set-up-in-the-eufy-app-testing-underway).

## Status

- **Working end to end on one base:** pairing through the wizard (Wi-Fi scan,
  credentials, registration), adding the sock, the dashboard (live telemetry,
  history charts, brightness, speaker volume, working mode, voice-prompt toggles).
  Also confirmed: running the base on a network with **no internet at all**.
- **Testing underway (rc26):** connecting a base that is already set up in the
  Eufy app. Passes offline tests; not yet confirmed on hardware.
- **Fixed but not yet confirmed on hardware:** the heart-rate alert card.
- **Tested on:** one T8351 base, one T8340 sock, one firmware (main `2.1.2.5s_0.1`),
  EU region. A second base is the real test of the per-device parts (the derived
  identity and AES key). **Next:** final testing, a Home Assistant integration (the
  MQTT bridge is only a sketch), and small web UI tidy-ups.
- **With a reset-and-pair setup you lose** the official app and cloud control for a base paired this way
  (its account is a random value the wizard makes up), plus OTA updates and the
  settings the app keeps in Eufy's cloud (device name, time format and similar).

## Requirements

- A T8351 base and T8340 sock. To pair it here it must be **factory-reset**
  (not needed to connect a base already in the Eufy app).
- A Linux (or other Docker) host on the **same LAN** as the base.
- For pairing only: a phone or computer with **Bluetooth and Chrome or Edge**
  (Android or desktop; iOS can't do Web Bluetooth), near the base.
- Python 3 (standard library only) for the command-line tools.

## Quick start

`docker-compose.yml`:
```yaml
services:
  open-sock:
    image: ghcr.io/zigibogido/open-sock:0.2.0-rc32   # newest tag: see ghcr.io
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
   drops. Allow UDP from your LAN to `EUFY_LOCAL_PORT` (set to `32109`), e.g.
   `sudo ufw allow in from 192.168.1.0/24 to any port 32109 proto udp` (use your
   own subnet). The base is then found by a LAN broadcast; there is no address to set.

   **Setting up a new or reset base** also needs the base to reach the built-in cloud stand-in
   on TCP 8080, and the device running the wizard to reach TCP 8443:
   `sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp` and
   `sudo ufw allow from 192.168.1.0/24 to any port 8443 proto tcp`. Open the wizard by the
   host's LAN address, not `localhost`: the base is told to call back to that same address.
2. **Base already in the Eufy app?** Skip to
   [that section](#base-already-set-up-in-the-eufy-app-testing-underway). Otherwise
   **factory-reset the base**, then open `https://<host>:8443` from a device with
   Bluetooth (accept the self-signed certificate warning; Web Bluetooth needs HTTPS).
3. **Step 1:** scan the QR code on the base's underside or type its 16-character
   serial, then **Connect** (choose "A new or reset base" first if asked).
4. **Step 2:** scan for Wi-Fi networks or type one (2.4 GHz only), enter the
   password, **Pair**. The base should say "setup successful".
5. **Step 3:** put the sock on the base and press **Pair my sock**. It unlocks once
   the base is online (usually about a minute after step 2).
6. Open `http://<host>:8420`. (The example `.env` binds the dashboard to localhost; set
   `EUFY_BIND_HOST=0.0.0.0` to reach it from other machines, ideally behind a reverse proxy.)

The wizard saves the base's keys inside the container (`/data/active_base.json`), so
no manual key extraction is needed.

## Base already set up in the Eufy app (testing underway)
Keeps the base on your account, so the Eufy app carries on working. No reset or Bluetooth.

1. Make sure the firewall rule from step 1 above is in place, and that the host is on the same
   network as the base. Leave `EUFY_AES_KEY` and `EUFY_ACCOUNT_ID` unset.
2. Open `https://<host>:8443` and choose **A base already in the Eufy app**.
3. Enter the base's 16-character serial, and the email, password and country of the account
   that **owns** the base (a shared family member's login will not work). The host needs internet
   access for this login.
4. The base's volume is moved one step and back, silently, to prove controls work. Nothing is
   saved unless that succeeds; the password is never saved.

Not yet confirmed on hardware: the whole flow, whether the dashboard and app interfere with
each other (check that app alerts still arrive), and Eufy's captcha / emailed-code prompts.
Do not rely on this setup for monitoring until you have checked those.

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
| `EUFY_BASE_IP` | unset (found by LAN broadcast) | the base's address; set it if the base is on another subnet, or you have more than one |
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

Built and confirmed on hardware (rc21 to rc25, see `docs/findings.md`): settings that no
longer need several clicks (connect retry and verified writes), faster sock pairing (one
session, no fixed 30 s listens), working mode merged with the base prompts (Mute shows
them off and locked), the wizard link shown only when no base is paired or answering, a
busy overlay while settings are sent, and Bluetooth troubleshooting help in the wizard.

Not built yet:

- **Pair a second sock**, in the first-time workflow and from an "Add sock" button on the
  dashboard that runs the same workflow. Limit to two socks. The firmware supports channels
  44 and 45; the dashboard currently reads and writes only the first sock's rows.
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
