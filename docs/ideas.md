# Ideas (not built)

Nothing here is in progress. Kept so the reasoning is not lost.

## Local alerting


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


## Hidden sock settings worth exposing (from the firmware, untested)

None is in progress. In rough order of value and safety:
1. A **movement prompt** toggle (`tones_pushes` bit `0x08`): same write path as the four existing toggles.
2. **Advanced HR/SpO2 mode**: the two enable flags plus the danger limits, which the base honours but the app (this version) does not show. Note the clamp rules in `docs/findings.md`.
3. The **Mute-mode prompt mask** (cmd 3547).
Leave alone unless there is a reason: wear threshold, origin data, force value, sleep sensitivity (they change what the sock measures or reports), and the alarm-test flag.
