# open-sock

Reverse-engineering the eufy Baby Smart Sock (T8340) and its base (T8351) so the
device can be used without the official app at any stage — pairing, reading
telemetry, and sending commands directly.

**Status: full app-independent pairing, read, AND write access is working
end-to-end** — a standalone client can pair a factory-reset base from
scratch (BLE Wi-Fi provisioning + account binding, no cloud TLS involved at
all), pair a sock to that base, read live sock telemetry, and change base
settings including speaker volume — all with the official app completely
closed throughout, proven against real hardware.

## TL;DR

- The sock talks BLE to the base only. The phone app never talks to the sock
  directly, and the sock's BLE link to the base is still an unknown, separately
  encrypted channel.
- Everything useful — live telemetry, settings, alert thresholds, firmware
  info — actually flows over a **UDP P2P protocol (PPCS)** between the phone
  and the base on the LAN, **not BLE**. That's the protocol this project
  reverse-engineers.
- The encryption key is a static value the app itself leaks in cleartext via
  Android's `logcat` (a real bug in the vendor's app, not something we had to
  break). It's AES-128-ECB, used directly as the 16 raw ASCII bytes — no KDF.
- The base only answers a device it already trusts by **IP address** (set up
  during original pairing). There's no extra cloud-side authorization check,
  no app-session binding — any process running on the paired device's IP can
  open its own independent session with the base. We've proven this: a
  from-scratch Python client (no app involved at all) completes the full
  handshake and receives live data pushes from the base.

## What works right now

- Full session handshake from scratch (discovery → announce → echo → ping/pong)
- Correct acking so the base doesn't get stuck retransmitting
- Decoding live telemetry: heart rate, SpO2, wear status, battery, sleep
  session, movement, charging state
- Decoding settings pushes: HR/SpO2 alert thresholds, movement sensitivity,
  base LED brightness
- A full device-parameter dump (firmware versions, 77 config parameters)
- **Writing** a setting back to the base and having it take effect — verified
  by reading the changed value back afterward, not just by getting an ack,
  including base speaker **volume** (`cmd 1235`, a different, older binary
  wire format than the JSON commands — see "Known commands" below)
- **Pairing a sock to the base** with no app involved at all (`scripts/sock_pair.py`)
- **A small self-hosted HTTP API + web UI** (`scripts/server.py` +
  `scripts/web/`) for controlling the sock from a browser, with no app or
  cloud involved — see "Self-hosted web UI" below.

## Project goals

**Done:** full app/cloud-independent pairing (from a factory-reset base,
over BLE only — no cloud TLS contact needed at all) and read + write over the
local LAN protocol (telemetry, brightness, movement threshold, HR/SpO2
thresholds, working mode), a self-hosted HTTP API + web UI with history
charts, and confirmation (via a real isolated-network experiment) that
day-to-day LAN control doesn't need the base to reach the internet at all.

Pairing turned out simpler than this project originally assumed: the BLE
Wi-Fi provisioning step's encryption is AES-128-CBC with a serial-derived
temp key and an XOR'd session key (`scripts/ble_pairing_client.py` implements
the full handshake and is now confirmed working live, not just on paper).
**The earlier assumption that cloud account-binding (real TLS to
`care-app.eufylife.com`) gates the base committing its Wi-Fi credentials was
wrong** — a from-scratch BLE client completed the Wi-Fi write, and the base
joined the real network, with zero cloud contact. The *local* LAN/PPCS
control service (the one this README is mainly about) turned out to need one
more thing, also BLE-only: the account-binding messages the official app
sends right after Wi-Fi provisioning (serial, account hash, domain/timezone)
— skip those and the base is online but its LAN control port stays silent;
send them and it answers on the very next discovery attempt. See
`docs/findings.md`'s 2026-12-01 entries for the full byte-level story,
including the still-unsolved small stuff (an unidentified 1-byte trailer
turned out to be a plain XOR checksum, not worth re-deriving) and the
now-dead `3.141.175.104:8006` lead (superseded — this path doesn't need it).

**Update, same day:** account-binding alone turned out not to be the whole
story — the account value itself can be arbitrary (the base accepts any
40-hex string; it just has to match between BLE pairing and later LAN
writes), but LAN control additionally needs one genuine round-trip to
Eufy's cloud for `get_p2p_connectinfo` (see "Requirements" above for the
full detail, including the fabricated-reply test that ruled out inventing
those values). This is now the actual minimum cloud dependency for this
whole project, not the account-binding messages by themselves.

**Base volume turned out to be local too, not cloud-only** (the opposite of
what this README said until 2026-12-03): `cmd 1235`
(`APP_CMD_SET_HUB_SPK_VOLUME`) writes it, and `cmd 1201` plays the preview
tone at that volume — both over the same local UDP protocol as everything
else. The catch was the wire format: this is an older command family that
carries a raw binary `uint32 LE` payload, not JSON like `3515`/`3516`/etc.
`scripts/set_volume.py` does both steps. See "Known commands" below and
`docs/findings.md` for the byte-level story.

**Sock-to-base pairing is also done**, with no app involved: the base's own
`cmd 3500` (BLE scan) finds the sock, and `cmd 3501` with that scan result's
MAC binds it — `scripts/sock_pair.py` automates both. The base's own BLE
radio drives the actual sock link; the phone was never involved in that part
even when using the official app.

**Next priorities, in rough order:**

1. **The remaining cloud dependency for pairing a brand-new base**: LAN
   control still needs one real round-trip to Eufy for `get_p2p_connectinfo`
   per physical device (see "Requirements" below), because the base validates
   the per-device `p2p_did`/`p2p_license`/`did_id` triple it gets back.
   2026-12-03 work found the actual validating code (ThroughTek's
   `libPPCS_API.so`, bundled in the firmware but never previously isolated)
   and fully **cracked `p2p_license`'s checksum algorithm** — it's a
   deterministic function of `p2p_did` alone, no server secret involved.
   `did_id` is the one piece still unexplained: live tests show it's
   independently checked, but the string never appears in the binary that
   handles everything else, and a positive-control retest of that same test
   rig also failed — so that specific live result needs re-confirming (with
   a genuine factory reset, not just a pairing-mode button hold) before
   trusting it further. See `docs/findings.md`'s 2026-12-03 entries for the
   full algorithm and the open thread.
2. **Local alerting matching the official app's notifications** (HR/SpO2 out
   of range, sock not worn, battery low) — no new reverse engineering needed,
   just code: every notification type maps onto fields already fully
   decoded and already flowing through `history.py`. See "Future: local
   alerting" below for the exact condition each one needs.
3. **The base's own anonymous-registration `sec_code`/`sec_ts` algorithm**
   (used for `get_p2p_connectinfo` and a couple of other `as_domain` calls)
   is reverse-engineered almost completely — SHA-256 plus a byte-fold step,
   three real bugs in the original analysis found and fixed across two
   sessions — but still doesn't reproduce a real captured value. Parked:
   further progress needs either live instrumentation of a running base (no
   UART/root available) or a fresh instruction-level audit of
   `zx_ccode_sha256` itself. Not actually necessary for the item above, since
   the base computes this correctly on its own every time — the practical
   path is still "relay the base's own real request to Eufy once, cache the
   reply."

### Future: local alerting (not yet built)

Nothing in this project has found evidence the base sends discrete alert
*events* — it only streams continuous raw telemetry. Every notification the
official app shows appears to be computed downstream (app-side when open,
cloud-side for push when it's closed) from fields this project already fully
decodes. Conditions for a future `history.py` addition, by confidence level:

**HR out of range** (solid):
```
telemetry.hr > 0                                    # 0 = "no reading," not a real value
  AND (hr >= thresholds.hr_warning_up OR hr <= thresholds.hr_warning_down)  → warning
  AND (hr >= thresholds.hr_dangerous_up OR hr <= thresholds.hr_dangerous_down) → danger
# thresholds from param_type 3519's packed string (already parsed by the web UI);
# gate on hr_advance_enable, same as the app's own toggle.
```

**SpO2 out of range** (solid, same source):
```
telemetry.oxy > 0
  AND oxy <= thresholds.o2_warning_down    → warning
  AND oxy <= thresholds.o2_dangerous_down  → danger
# gated on oxy_advance_enable.
```

**Sock not worn correctly** (medium confidence): the raw `wear`/`wear_val`/
`wear_threshold` fields clearly carry more detail (values `1`, `16`, `18`
seen in different states, exact bitmask not decoded), but across every
sample logged so far, `hr == 0 AND oxy == 0` reliably means "not worn well
enough for a reading" — the same signal the history charts already use to
treat `0` as missing rather than a real zero. That's the trustworthy
condition; don't build this on `wear` directly without a dedicated capture
correlating specific values to known worn/unworn states first.

**Battery low / shutting down** (real gap): no decoded threshold parameter
exists anywhere in the command catalog for this. `telemetry.battery_vol <=
20` (or whatever number) would be an arbitrary pick, not something sourced
from the device — the app's own actual cutoff isn't known.

**Sock disconnected** (not implementable yet): no confirmed signal at all.
The only lead is the still-undecoded `rssi_list` message (BLE signal
strength base↔sock, both directions) — needs a dedicated capture (toggle the
sock off/on the base, watch what changes) before this has a real condition.

## What's still in progress

- Write commands `3515` (brightness), `3516` (movement threshold), `3519`
  (HR/SpO2 thresholds), `3546` (working mode), `1235`+`1201` (volume +
  preview tone), and `3500`+`3501` (sock pairing) are all exercised
  end-to-end.
- Pairing a brand-new base from scratch, bypassing the official app/phone
  setup flow entirely, **is now done** — see "Project goals" above and
  `scripts/ble_pairing_client.py`. Not yet wired into a minimal web-based
  pairing flow of its own (the BLE step still needs a real Bluetooth radio,
  separate from the server this web UI runs on).
- A smaller remaining class of settings (device name, time/timezone, app
  notification toggles) never touches this protocol at all and goes over
  `care-app.eufylife.com`'s still-unbroken login/ECIES wall instead. Out of
  scope for this repo, and moot without the official app anyway since app
  notification toggles only control what the app itself displays.

## Requirements

- A Eufy Smart Sock (T8340) and its base (T8351). It doesn't need to have
  been paired with the official app first — `scripts/ble_pairing_client.py`
  (or the adb-driven `scripts/ble_adb_pair.py`, see below) can pair a
  factory-reset base from scratch — but that script needs a real
  Bluetooth radio with BlueZ (a normal Linux/Mac/Windows machine; it can't
  run through an Android phone's own Bluetooth stack, which isn't
  BlueZ-compatible — see `docs/findings.md` for the live-test workaround used
  when only a phone was available).
- A computer or Android device on the same LAN as the base.
- Python 3 (standard library only — no `pip install` needed) to run
  `scripts/standalone_client.py`.
- **No root needed, even to extract the AES key** — confirmed with a plain
  `adb logcat -d` on an unrooted phone after a factory reset + fresh pairing
  (root was used in earlier sessions for unrelated Frida work and the key
  extraction was mistakenly assumed to need it too). See
  `docs/protocol-findings.md` for the exact command.
- **For LAN/PPCS control specifically, one extra requirement found this
  session: the base will not open its local control port at all until it
  has received a real, Eufy-issued P2P connection-info reply** (the cloud's
  response to `POST <as_domain>/v2/hub/get_p2p_connectinfo`, sent as part of
  BLE account-binding). This reply carries a per-device PPCS DID, license,
  and connection strings. Tested three ways against real hardware:
  - A generic/stub reply (even an explicit `{"code":0,"msg":"Succeed!"}`)
    does **not** bring LAN control up.
  - The *real* reply, fetched once by relaying exactly that one call to
    Eufy's real server (sending only the serial + two opaque per-request
    fields, no account) and then cached, **does** bring LAN control up —
    and continues to on repeat pairings with no further Eufy contact, by
    serving the cached copy instead of relaying again.
  - A **fully fabricated** reply (same JSON shape, random values in the same
    formats) does **not** work — the base validates `p2p_did`/`p2p_license`/
    `did_id`, so these fields can't be invented wholesale and must come from
    Eufy at least once per device. `p2p_license`'s check turned out to be a
    deterministic checksum of `p2p_did` alone (cracked 2026-12-03, no server
    secret involved) — but `did_id` is still an open question, see
    `docs/findings.md`'s 2026-12-03 entries.
  - In short: **one real round-trip to Eufy per physical device is
    currently unavoidable** for LAN control to activate at all, even though
    day-to-day operation afterward needs zero further cloud contact (see
    "Does the base need the internet at all?" below). `scripts/ble_adb_pair.py`
    and `tools/tcp_logger.py` (relay/replay modes) implement this flow.

## Self-hosted web UI

`scripts/server.py` is a small HTTP API (Python stdlib only, no `pip
install`) built directly on the same protocol as `standalone_client.py`,
plus a static web UI (`scripts/web/index.html`) for day-to-day control from
a browser — the point being to replace the official app/cloud for this
device entirely, not just to script it.

```
cd scripts
python3 server.py --host 127.0.0.1 --port 8420
```

It must run on something that's on the same LAN as the base (e.g. your home
server), **and a firewall rule allowing inbound UDP from the base's IP is
required** if that host runs a default-deny firewall — the base replies from
a different ephemeral port than the one you send to, which defeats normal
connection tracking:

```
sudo ufw allow from <base's LAN IP> comment 'eufy base PPCS replies'
```

Expose it to yourself remotely via your own reverse proxy / subdomain with
auth in front — this process only speaks plain HTTP and expects a proxy (or
`EUFY_API_TOKEN` + `Authorization: Bearer <token>`, as a fallback) in front
of it for anything beyond localhost/LAN access.

Each API call is a fresh ~1-6s session (discovery → handshake → action →
listen briefly → close), not a persistent connection — simple, and matches
how the protocol was already proven to work.

Endpoints: `GET /api/telemetry`, `GET /api/params`, `GET
/api/history?minutes=N`, `POST /api/settings/{brightness,movement,alerts}`.
See `scripts/eufy_client.py` for the request bodies (same field names as the
command catalog).

### History (stats over time, like the official app's dashboard)

`scripts/history.py` runs a background sampler (every `EUFY_HISTORY_INTERVAL`
seconds, default 90) that takes one telemetry reading and logs it to a local
SQLite file (`scripts/eufy_history.sqlite3`, gitignored — it's runtime data,
not source). The web UI charts HR, SpO2, movement, and battery over 1h/6h/24h/7d
as separate single-metric line charts (never one combined dual-axis chart),
with hover detail and a table-view fallback. A reading of `0` for HR/SpO2 is
treated as "not currently being worn," not a real zero, and leaves a gap in
the line rather than plotting a false zero.

### Does the base need the internet at all?

Evidence from this project says no, for everything this UI does: the base's
local-protocol trust gating is by source IP, not by any active cloud
session, and LAN control (telemetry + settings writes) kept working in
every test here even while the base's own internet path was cut off. Firmly
block it at your router if you want to; just don't assume that's been
stress-tested over days, only minutes, and note OTA updates and the
cloud-only settings above would stop working too.

## Running in Docker

A prebuilt image is published to `ghcr.io/zigibogido/open-sock` whenever a version tag is pushed. Minimal `docker-compose.yml`:

```yaml
services:
  open-sock:
    image: ghcr.io/zigibogido/open-sock:0.2.0-rc3  # see tags on ghcr.io for the latest
    container_name: open-sock
    network_mode: host
    restart: unless-stopped
    env_file: .env
    volumes:
      - open-sock-data:/data

volumes:
  open-sock-data:
```

Copy `.env.example` to `.env` and fill it in, or build the image yourself with `docker build -t open-sock .`.

| Variable | Default | Purpose |
|---|---|---|
| `EUFY_AES_KEY` | unset | 16-character device key; overrides whatever the pairing wizard derived, for manual extraction (see `docs/findings.md`) or pinning a specific base |
| `EUFY_ACCOUNT_ID` | unset | account ID used in command packets; same override relationship as above |
| `EUFY_CREDENTIALS_PATH` | `/data/active_base.json` | where the pairing wizard persists the derived AES key + account id; `eufy_client.py` reads it when the env vars above aren't both set |
| `EUFY_BASE_IP` | `10.10.10.10` | IP address of the base on your network |
| `EUFY_BIND_HOST` | `0.0.0.0` | address the web UI and API listen on |
| `EUFY_PORT` | `8420` | port for the web UI and API |
| `EUFY_LOCAL_PORT` | `0` (random) | fixed local UDP port for the base protocol; `.env.example` sets `32109`, use it if a firewall pins the port |
| `EUFY_HISTORY_INTERVAL` | `90` | seconds between history samples |
| `EUFY_API_TOKEN` | empty | optional bearer token for the API |
| `EUFY_ENABLE_CLOUD` | `1` | run the fake-cloud endpoints (`cloud_server.py`) a paired base reports to |
| `EUFY_CLOUD_PORT` | `8080` | port for the fake-cloud endpoints |
| `EUFY_ENABLE_SETUP` | `1` | run the one-time BLE pairing wizard (HTTPS) |
| `EUFY_SETUP_PORT` | `8443` | port for the pairing wizard |
| `EUFY_MQTT_HOST` | unset | if set, publishes telemetry to Home Assistant via MQTT discovery |
| `EUFY_CLOUD_DOMAIN` | unset | overrides the pairing wizard's auto-derived `as_domain` (`http://<wizard's own host>:<EUFY_CLOUD_PORT>`); set this if `cloud_server.py` is bound to a different address than the wizard itself (e.g. a multi-homed host where the wizard is reached on your LAN but the cloud listener is deliberately restricted to the base's own isolated network) |

Without `EUFY_AES_KEY`/`EUFY_ACCOUNT_ID` set, the container still starts fine -- the dashboard, fake-cloud and pairing wizard all come up -- but LAN API calls return a clear error until a base has actually been paired. Once it is (via the wizard), the derived credentials are picked up automatically, no restart needed; manual extraction (`docs/findings.md`) remains available as an override via the env vars above.

### Minimal setup (single LAN, no network isolation)

Most people don't need a second NIC or a dedicated access point for this. The container needs exactly one thing from your firewall that a typical default-deny host firewall (`ufw`, etc.) will otherwise silently break:

1. Put the base on your normal home LAN like any other device, and run the container (`network_mode: host`, as in the compose file above) on a machine on that same LAN.
2. Allow the base's *reply* traffic through your firewall: it answers UDP from a different source port than the one you sent to, which a stateful firewall treats as an unsolicited inbound connection and drops. Allow UDP from the base's IP to `EUFY_LOCAL_PORT`. This is the one rule almost everyone hits — the same fix this project needed for itself (`sudo ufw allow from <base-ip>`).
3. If `8420`/`8443` aren't reachable from wherever you're browsing from, open those too (e.g. `sudo ufw allow 8420/tcp`, `sudo ufw allow 8443/tcp`), scoped to your LAN.
4. Open `https://<host>:8443/` from a phone or laptop with Bluetooth, physically near the base, and run through the pairing wizard (see "Self-hosted web UI" below). It self-mints a fake cloud identity and points the base at this container's own fake-cloud endpoint (`EUFY_CLOUD_PORT`, default `8080`) instead of Eufy's real servers — no manual AES-key extraction needed for a fresh base (see the status note right below for what has been confirmed).
5. That's the whole setup. The base will still make a handful of IP-level contacts to Eufy's real infrastructure regardless of `as_domain` (PPCS relay IPs, an NTP check, a UDP serial beacon — see "Does the base need the internet at all?" above); block those at your router only if you want full isolation, which is what the next section is for.

**Status of the pairing wizard (2026-12-05): confirmed working end to end on one base.** On an isolated network, a factory-reset T8351 was paired through the wizard (Wi-Fi scan, credentials, registration against the built-in fake cloud), a T8340 sock was added from the wizard's step 3, and the dashboard then loaded telemetry, settings and base volume (all confirmed live). The alert-threshold card was fixed afterwards and is not yet confirmed live. Getting there took several fixes, all recorded in `docs/findings.md`: fixed BLE message types, the specific answers the base needs from its first cloud calls, a capability hello computed from the base's own key, and the legacy volume write. This is one base, one sock and one firmware version, so a second base is the real test of the per-device parts (the derived identity and AES key). For a network with no internet access, see [`docs/isolated-network.md`](docs/isolated-network.md).

### Network-isolated setup (optional, advanced)

**Full step-by-step recipe, with the exact services the base needs and the firewall layout, is in [`docs/isolated-network.md`](docs/isolated-network.md).** What follows is the summary.

If you want the base fully dark — no contact with Eufy's infrastructure at all, not even the IP-level checks above — put it on its own access point or VLAN that a firewall mediates, rather than your normal LAN:

- Default-deny everything leaving that network, with narrow exceptions only for DHCP, DNS, NTP, and the base's own protocol ports — answered *locally* (a wildcard DNS resolver, a local NTP responder, this container) rather than let through to the real internet.
- Add `EUFY_CLOUD_PORT` (default `8080`) to that same exception list, same as the UDP reply port above — a paired base's `as_domain` calls land there, and if it's not excepted, pairing will *look* like it succeeded (the BLE writes ack regardless) while LAN control silently never comes up.
- If you bind `cloud_server.py` to the isolated network's own address rather than `0.0.0.0` (tighter, since otherwise it's also reachable from your main LAN on that port), set `EUFY_CLOUD_DOMAIN` explicitly to match (e.g. `http://10.10.10.1:8080`) — the wizard can't correctly guess an `as_domain` that differs from whatever address it itself was loaded on.
- The dashboard (`EUFY_PORT`) and pairing wizard (`EUFY_SETUP_PORT`) only need to be reachable from your normal LAN, not from the isolated network itself.

This is considerably more moving parts than most people need — reach for it only if "the base makes a few outbound IP connections to Eufy" is unacceptable for your situation, not as a default.

The container binds `0.0.0.0` by default (so host networking actually exposes it on your LAN) and has no authentication unless `EUFY_API_TOKEN` is set. Put it behind an authenticating reverse proxy, or your own firewall rules, instead of exposing it directly to anything wider than your LAN.

## Repo layout

- `docs/protocol-findings.md` — the detailed, narrative reverse-engineering
  log for the local LAN protocol covered by this README: hardware IDs, BLE
  pairing capture, the PPCS/UDP packet format, the handshake sequence, how
  the AES key was found, and the full command catalog. Read this if you want
  the "how do we know that" story, not just the result.
- `docs/findings.md` — a much larger, rawer, continuously-updated working
  log kept during the investigation, including a separate, not-yet-finished
  side investigation into the app's cloud account API (a different,
  much harder problem — reverse-engineering a vendor's HTTPS backend rather
  than a LAN device you own — tracked independently of this repo's main,
  finished local-protocol result above). Mentioned here for completeness;
  `docs/protocol-findings.md` is the one to read for the actual, working
  local protocol this README describes.
- `docs/params.md` — the full 78-entry bulk-params table (every `param_type`
  seen in the device's own dump), one row per ID with a confidence rating.
  56 of the 66 originally-`Unknown` rows now have a name pulled straight
  from the app's own `CommandType.java` constants (e.g. `1230` →
  `APP_CMD_SET_DEV_SPEAKER_VOLUME`) — a strong hint for what each field
  means, but **not** a behaviorally-verified meaning the way the `High`/
  `Medium` confidence rows in the "Known commands" table below are.
- `scripts/standalone_client.py` — a working, dependency-free (pure Python,
  no pip packages) standalone client. Runs on the paired phone itself (e.g.
  via Termux) and independently discovers the base, completes the handshake,
  and decodes live data pushes — without the official app running at all.
- `scripts/pure_aes.py` — a small pure-Python AES-128 implementation used by
  both clients below (ECB for the LAN protocol, CBC+PKCS5 for BLE pairing),
  since neither `openssl` nor a crypto pip package were worth installing
  on-device for this.
- `scripts/ble_pairing_client.py` — a working, dependency-free (just `bleak`)
  standalone client for the BLE Wi-Fi-provisioning step itself: pairs a
  factory-reset base from scratch (temp-key handshake, account binding,
  Wi-Fi credential write), with no official app involved. Confirmed live
  against real hardware; needs an actual BlueZ-capable Bluetooth radio to
  run (see "Requirements" above).
- `scripts/sock_pair.py` — pairs a sock to the base (`cmd 3500` scan, then
  `cmd 3501` bind), no app involved.
- `scripts/set_volume.py` — sets the base speaker volume (`cmd 1235`) and
  plays the preview tone (`cmd 1201`) at that level.
- `docs/isolated-network.md` — the full recipe for running the base on a network
  with no internet access: what the base asks for, the services and firewall
  rules that answer it locally, and a troubleshooting table.
- `tools/isolated/` — the small responders that recipe needs: `ntp_responder.py`
  (the base's clock starts at 1970) and `ipecho_responder.py` (its public-IP
  checks). `tools/deepnest_care_tls.py` answers the base's first HTTPS calls to
  the vendor host during pairing or a factory reset.
- `tools/test_*.py`, `tools/test_*.mjs` — offline tests (no base or browser
  needed) for the wizard, the new endpoints, the volume and alert writes, the
  capability hello and the responders. Run any of them directly.
- `work/` — gitignored scratch space (decompiled app code, packet captures,
  device backups). Not part of this repo; mentioned so it doesn't come as a
  surprise if you're working from a clone of the working directory rather
  than the GitHub repo itself.

## Sending commands directly (without the official app)

`scripts/standalone_client.py` can both *read* live telemetry/settings and
*write* settings back to the base, over the same local UDP PPCS protocol the
official app uses — just without the app running.

### Quick start

Reading is the default mode — just run the script with no arguments and it
discovers the base, completes the handshake, and prints decoded telemetry and
settings pushes as they arrive:

```sh
python3 scripts/standalone_client.py
```

To send a **write** command, put the command as JSON in a file and pass its
path as the one argument:

```sh
echo '{"cmd":3515,"payload":{"brightness":9,"brightness_auto":0}}' > cmd.json
python3 scripts/standalone_client.py cmd.json
```

`account_id`, `mChannel`, and `mValue3` are filled in automatically if you
omit them (see `ACCOUNT_ID`/`TEST_CMD_OBJ` near the top of the script) — you
normally only need to supply `cmd` and `payload`.

### How a command packet is built

Every command — read or write — is a UDP packet with this wire layout:

```
f1 d0 <total_len:u16be> d1 00 <msgid:u16be> 58 5a 59 48 <12-byte subtype> <AES-128-ECB ciphertext>
```

- The 24 bytes before the ciphertext are a fixed header; `XZYH` (`58 5a 59
  48`) is a constant tag.
- The **12-byte "subtype"** right after `XZYH` is a real P2P header, not an
  opaque constant: `commandType (u16 LE) | dataLen (u16 LE) | 0000 | 0100 |
  channel (u8) | encType (u8, =1) | 0000` — decoded by cross-referencing the
  `eufy-security-client` open-source project. JSON commands (`3515`,
  `3516`, `3500`/`3501`, etc.) all share `commandType 1350`
  (`CMD_SET_PAYLOAD`, bytes `46 05`) since the real command number lives
  inside the JSON; older binary-payload commands like `1235` use their own
  command number as the wire `commandType` instead (`1235` → `d3 04`).
  Getting this wrong (e.g. wrapping a `12xx` command in the JSON header) gets
  the packet silently dropped by the wrong handler — no ack, looks identical
  to "the base rejected the value." `COMMAND_SUBTYPES` in the script holds
  the ones already worked out; `SUBTYPE_HEX` env var overrides it for testing.
- For JSON commands, the ciphertext is the command's JSON, with keys in this
  exact order (`account_id`, `cmd`, `mChannel`, `mValue3`, `payload`),
  zero-padded to a 16-byte boundary, encrypted with AES-128-ECB using the key
  documented in `docs/findings.md` (not repeated here to avoid a second place
  to keep in sync — see the script for the literal key and account ID
  already in use). For the older binary family (currently just `1235`), the
  plaintext is instead a raw `uint32 LE` value followed by the account-id
  string, zero-padded to 128 bytes then to a 16-byte boundary — see
  `build_legacy_command_packet()`.

### Known commands

| `cmd` | Direction | Status | Payload shape | Notes |
|---|---|---|---|---|
| 3503 | base → phone | read (periodic) | `{"sn","rssi","wear","hr","oxy","move","move_val","wear_val","wear_threshold","charge","battery_vol","signal_quality","cur_sleep_start/end/duration","time"}` | Live sock telemetry, pushed frequently while worn. |
| 3515 | phone → base | **write verified** | `{"brightness":0-11,"brightness_auto":0\|1}` | Base status LED. `brightness_auto:1` = auto mode (ignores explicit `brightness`). |
| 3516 | phone → base | **write verified** | `{"move_threshold":N,"tones_pushes":N}` | Movement alert threshold; also sent periodically as a heartbeat with just `tones_pushes` incrementing. |
| 3519 | phone → base | **write verified** | `{"hr_advance_enable","hr_dangerous_down/up","hr_warning_down/up","hr_warning_down_real/up_real","o2_dangerous_down","o2_warning_down","o2_warning_down_real","oxy_advance_enable"}` | HR/SpO2 safety-alert thresholds. UI range for warning thresholds is roughly 40-250 bpm. Test with a small tweak, not by disabling (`*_advance_enable:0`). |
| 3546 | phone → base | **write verified** | `{"mode":0\|1}` | Working Mode: `0` = Standard, `1` = Mute. |
| 3509 | phone → base | read only so far | `{"bindStatus","birthdate","child_id","gender","height","name","race","weight"}` | Child/baby profile (the "Me → Child profile" screen). Contains personal info by design. |
| 1201 | phone → base | **write verified** | `{"time_out":1-4,"user_name":"..."}` | Plays the `DiDi.wav` volume-preview tone at the currently-stored speaker volume. `time_out==0` or `>=5` take a different tone path (`zx_hub_play_tone`, untested). |
| 1235 (legacy binary wire format, see above) | phone → base | **write verified** | raw `uint32 LE` value, 1-26 | Base speaker volume (`APP_CMD_SET_HUB_SPK_VOLUME`). `scripts/set_volume.py <1-26>` does this plus the `1201` preview tone. |
| 3500 | phone → base | **write verified** (read) | `{}`  → replies `{"scan_list":[{"dev_name","mac","rssi"}]}` | Base scans for nearby socks over its own BLE radio. The scan result that bound a sock no longer appears (filtered or already-bound). |
| 3501 | phone → base | **write verified** | `{"mac":"<scan_list mac>"}` | Binds the sock at that MAC to the base. Must follow a *fresh* `3500` scan in the same session — a stale/no scan reliably fails ("unable to add sock", audible). `scripts/sock_pair.py` does both steps. |
| — (bulk params dump) | base → phone | read only | `{"params":[{"dev_type","param_type","param_value"}, ...],"main_sw_version","sec_sw_version"}` | Fragmented across multiple ~1032-byte packets + a short terminator. 77 params observed. `param_type 3519` is the packed form of the `cmd 3519` thresholds; `param_type 1176` is the base's LAN IP; `param_type 1296` is the region code. Use this to verify a write actually took effect — read the relevant `param_type` back rather than trusting the ack alone. See `docs/params.md` for the full table of every ID seen, including the 56 since-named-but-unverified rows. |

A command's JSON field name doesn't necessarily match the closest-looking
`param_type` number in the bulk dump — confirm any new mapping by diffing the
params dump before/after a write, the same way each command above was
verified.

See `docs/findings.md` for the full handshake sequence, the AES key and how
it was found, and the complete, continuously-updated investigation log this
table is drawn from.

## Safety / scope note

This only works against a base that already trusts your device's IP, set up
either by normal pairing with the official app, or by this project's own
from-scratch BLE pairing client. It's not a remote exploit — it requires LAN
access to a base already paired to your own account, one way or the other.
