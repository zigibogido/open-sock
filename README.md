# open-sock

Read and control a eufy Baby Smart Sock (T8340) and its base (T8351) **from your own
network**, without the official app: live heart rate, oxygen and wear state, history
charts and base settings in a self-hosted web dashboard, or in Home Assistant through a
read-only MQTT bridge.

**Why this exists:** eufy [has discontinued the Smart Sock](https://www.eufy.com/blogs/baby/eufy-smart-sock-discontinued-alternatives).
It says the app and support continue for existing owners, but gives no end date, and the
official way to use the sock depends on eufy's servers. This project keeps the hardware
useful if those servers or that support go away, or if you would rather not send your
child's data to them.

Two ways to set it up:

| | [Keep your existing pairing](#base-already-set-up-in-the-eufy-app) | [Pair from scratch](#quick-start) |
|---|---|---|
| Base | stays as it is | factory-reset |
| Official app | keeps working | no longer controls it |
| Eufy's servers | one login to set up; the base keeps using them | replaced by a stand-in in the container |
| Account | your Eufy account | a random one made up by the wizard |
| Suits | trying it out, or running alongside the app | going without Eufy altogether |

If you pair from scratch, it is recommended to use the project's HTTP responders together
with either Pi-hole or an [isolated network](docs/isolated-network.md). With DNS blocking
alone the base still sends its serial number to a fixed IP address, which most people will
not mind. See [Does the base need the internet?](#does-the-base-need-the-internet).

Everything runs in one Docker container. It talks to the base over the same local UDP
protocol (PPCS) the app uses, and for a new base it also does the Bluetooth pairing from
your browser.

> This is an unofficial project, not affiliated with eufy or Anker, and not a medical
> device. Do not rely on it, or on any consumer sock, to keep a child safe.

## Status

- **Confirmed on hardware:** pairing from scratch through the wizard (isolated network),
  adding the sock, connecting a base already set up in the Eufy app, finding the base on
  the network without an address, the dashboard (telemetry, history, brightness, speaker
  volume, working mode, voice-prompt toggles), and running with **no internet at all**.
- **Outstanding:**
  - pairing a sock from the dashboard, for when it was skipped during the base's first
    setup (not built);
  - changing the oxygen alert limits and confirming that the base actually alerts on them
    (the official app has no control for this; not yet tested).
- **Tested on:** one T8351 base, one T8340 sock, one firmware (main `2.1.2.5s_0.1`). A
  second base would be the real test of the per-device parts.
- **Pairing from scratch gives up** the official app, firmware updates and the settings
  the app keeps in Eufy's cloud (device name, time format and similar).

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
    image: ghcr.io/zigibogido/open-sock:0.2.0-rc38   # newest tag: see ghcr.io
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
   [that section](#base-already-set-up-in-the-eufy-app). Otherwise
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

## Base already set up in the Eufy app
Keeps the base on your account, so the Eufy app carries on working. No reset or Bluetooth.

1. Make sure the firewall rule from step 1 above is in place, and that the host is on the same
   network as the base. Leave `EUFY_AES_KEY` and `EUFY_ACCOUNT_ID` unset.
2. Open `https://<host>:8443` and choose **A base already in the Eufy app**.
3. Enter the base's 16-character serial, and the email, password and country of the account
   that **owns** the base (a shared family member's login will not work). The host needs internet
   access for this login.
4. The base's volume is moved one step and back, silently, to prove controls work. Nothing is
   saved unless that succeeds; the password is never saved.

Confirmed on one base. Not yet checked: that the app's alerts still arrive while the
dashboard is running, and Eufy's captcha and emailed-code prompts. Check your alerts
before relying on this setup.

## Dashboard

Tiles for the latest reading (heart rate, SpO2, sock state, battery, signal), history
charts (1 h to 7 d) with a sock-state strip, and controls for brightness, speaker volume
(with the preview tone), working mode (standard or mute), heart-rate alert limits, base
voice-prompt toggles and the movement threshold. Raw samples are kept for 30 days,
including charge and sleep fields that are not charted yet.

## Home Assistant

Set `EUFY_MQTT_HOST` (plus `EUFY_MQTT_USER` / `EUFY_MQTT_PASSWORD` if the broker needs a
login) and the container publishes the base's telemetry to MQTT with Home Assistant
discovery under `homeassistant/`. It is read-only: alert limits, volume and the other
settings stay in the dashboard on purpose. The bridge reuses the history sampler's
readings, so the base is not polled twice. Keep the container on `network_mode: host`,
because the base replies from a different UDP port.

- **Entities** (device "Eufy sock base"): heart rate (bpm), blood oxygen (%), movement,
  signal strength (dBm), signal quality, battery voltage (mV), wear value and wear code,
  plus "Sock worn" and "Sock charging". Heart rate and SpO2 go unavailable when the sock
  is not worn. Telemetry has no battery percentage.
- **Topics:** `eufy_sock_base/state` (retained JSON), `eufy_sock_base/bridge` (online or
  offline, with a last will) and `eufy_sock_base/base` (offline after four missed
  sample intervals).
- **Status:** the sensors appear in Home Assistant against a live base. Wear codes 16 and
  18 are unexplained and show as "not worn". Keep the official app's alerts as the
  primary alarm; treat Home Assistant as secondary.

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
| `EUFY_MQTT_HOST` | unset | enable the Home Assistant MQTT bridge (read-only; shares the history sampler's reads) |
| `EUFY_MQTT_PORT` / `EUFY_MQTT_USER` / `EUFY_MQTT_PASSWORD` | 1883 / unset / unset | broker port and login |
| `EUFY_AES_KEY`, `EUFY_ACCOUNT_ID` | wizard-derived | override the saved credentials (manual extraction, pinning a base) |

The container has **no authentication** unless `EUFY_API_TOKEN` is set. Keep it on
your LAN or behind an authenticating reverse proxy.

## Does the base need the internet?

For day-to-day use, no. A base you kept on your Eufy account carries on as before.

A base paired from scratch registers with the container instead, using a random account
rather than yours. On an ordinary network some of its own traffic still goes out:

- when it joins the network (and at factory reset) it calls eufy's servers (`unbind`,
  `check_hub`, public-IP checks, NTP); these carry its serial number;
- about every 10 s it sends its serial number by UDP to a fixed IP address
  (`3.141.175.104:8006`). DNS blocking does not stop this; a firewall rule does.

**Pi-hole with the responders** (not tested on an ordinary network yet):

1. Make sure the base uses Pi-hole for DNS, and add a local DNS record pointing
   `care-app.eufylife.com` at the host. The record applies to every device using that
   Pi-hole, including phones running eufy apps.
2. Before pairing or a factory reset, run `sudo tools/isolated/rig.sh responders` with
   `HOST_IP` set to the host's address (see `rig.env.example`). It needs ports 80, 443 and
   123 free, so it will not start on a host where Pi-hole's web page already uses 80 or 443.
3. Once the base is paired, `sudo tools/isolated/rig.sh responders stop`. The base then
   talks to the container, not to `care-app.eufylife.com`.

The IP checks and NTP go to third parties and can be left alone. If you redirect those too,
keep the responders running: the base repeats them each time it joins the network. Section
12 of [`docs/isolated-network.md`](docs/isolated-network.md) has more; the rest of that
guide keeps the base fully offline.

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

Recent work (details in `docs/findings.md`): settings that apply on the first click,
automatic discovery of the base, sock-state strip and extra stored fields, pairing that
waits for the base's answer, and one command (`tools/isolated/rig.sh pair`) to prepare the
isolated network before pairing.

Not built yet:

- **Home Assistant control entities** (the bridge is read-only; volume would be the first to add).
- **A nightly summary** of each sleep, kept longer than the raw samples.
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
