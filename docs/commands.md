# Sending commands directly (without the official app)

Reference for the local protocol client and the command catalogue. Moved out of the README; for the narrative of how each piece was found, see `protocol-findings.md` and `findings.md`.

`scripts/standalone_client.py` can both *read* live telemetry/settings and
*write* settings back to the base, over the same local UDP PPCS protocol the
official app uses — just without the app running.

## Quick start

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

## How a command packet is built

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

## Known commands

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


## Handlers in the firmware that the app does not expose (untested)

Found by decompiling the base's dispatcher (`docs/findings.md`, "Sock thresholds and the settings the app never shows"). None of these has been sent from this project; treat them with care, since some are developer/test features.

| cmd | Payload | Effect (from the firmware) |
|---|---|---|
| 3516 | `tones_pushes` bit `0x08` | enables the movement voice prompt (`sock_moving.wav`) |
| 3519 | `hr_advance_enable`, `oxy_advance_enable`, `hr_dangerous_up/down`, `o2_dangerous_down` | "advanced" mode flags and the danger limits; advanced off pins danger to 220/60 and SpO2 danger to 80 and judges against those only. `_real` keys are ignored |
| 3521 | `{"wear_threshold": N}` | forwarded to the sock |
| 3522 | `{"enable": 0\|1}` | raw ("origin") data mode on the sock |
| 3545 | sleep sensitivity | forwarded to the sock |
| 3547 | `{"pushes": N}` | prompt/push mask used in Mute mode |
| 3548 | `{"enable": 0\|1}` | "force value" mode on the sock |
