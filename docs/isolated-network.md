# Running the base on an isolated (no-internet) network

This is the full recipe for pairing and running a base with **no route to the
internet at all**, as proven on this project's own "Deepnest" rig. Read
`README.md`'s "Minimal setup" first: most people do not need this.

**What "isolated" buys you, and what it doesn't.** On a normal LAN the base's
first few calls (factory-reset unbind, `check_hub`, the public-IP checks, NTP) go
to Eufy's real servers *before* the wizard's `as_domain` takes effect, which sends
your base's serial and a `sec_code` to Eufy once. On an isolated network all of
those are answered locally, so nothing can leave. The base still *tries* to send
a UDP serial beacon to a Eufy IP (`3.141.175.104:8006`, every ~10 s); with no
route out it is dropped, and the base doesn't mind.

**Provenance, so you know how much to trust this.** Observed on one base (T8351),
one sock (T8340), firmware main `2.1.2.5s_0.1` / sec `1.0.4.8`, EU region. The
*behaviour* tables below are measured (packet captures, container logs, the
firmware). The *config templates* (hostapd, dnsmasq, firewall) are written from
that behaviour and from the firewall rules that rig actually runs; they are
**not** copies of a known-working config. Treat them as a starting point and
verify with the checklist at the end.

Minimum image: **`v0.2.0-rc19`** (earlier tags are missing fixes this setup
depends on; see the troubleshooting table).

---

## 1. The shape of it

```
 phone/laptop (Bluetooth + browser, on your normal LAN)
        │  https://HOST:8443  (wizard)      http://HOST:8420  (dashboard)
        ▼
 ┌─────────────────────── HOST (a Linux box with Wi-Fi + Docker) ───────────────────────┐
 │  open-sock container (network_mode: host)   :8443 wizard  :8420 dashboard             │
 │                                             :8080 fake cloud  UDP 32109 LAN client    │
 │  dnsmasq   :53 DNS (wildcard)  :67 DHCP                                               │
 │  ntp_responder.py    UDP :123                                                         │
 │  ipecho_responder.py :8099   (port 80 from the base is redirected here)               │
 │  deepnest_care_tls.py :9443  (port 443 from the base is redirected here; pairing only)│
 │  hostapd → AP interface (10.10.10.1/24) ── firewall: default-deny from the AP ──┐     │
 └───────────────────────────────────────────────────────────────────────────────│─────┘
                                                                     BASE 10.10.10.10 ◄┘
```

The HOST is both the base's access point and its entire "internet". Nothing is
forwarded between the AP and anything else.

## 2. What the base does (measured)

Everything here was seen on the wire or in the firmware. You must answer every row
marked **needed**.

| Phase | The base does | You must | Needed |
|---|---|---|---|
| Join | DHCP | Lease it an address (reserve one; set `EUFY_BASE_IP` to it) | yes |
| Join | DNS: `A` plus `AAAA` (sent three times) for every name below | Answer `A` for **every** name with the HOST's AP address. `AAAA` may be refused or empty; both worked | yes |
| Shortly after join | NTP, **once per boot**, from a rotating name (`time.windows.com`, `pool.ntp.org`, `time4.google.com`, …). Its clock starts at **1970** | Answer from the HOST's clock (`ntp_responder.py`) | yes |
| Join+ | Plain HTTP `GET` on **port 80** to public-IP services, one every ~40 s, rotating: `ident.me`, `icanhazip.com`, `ipecho.net/plain`, `whatismyip.akamai.com`, `tnx.nl/ip`, `myip.dnsomatic.com`. Only `Host` and `Accept` headers | Reply `200` with a plain public-looking IP and a `Content-Length` (`ipecho_responder.py`). Not loopback or private-looking: the firmware rejects `127.*`, `192.168.*`, `172.16.*` | yes |
| After IP check | `POST /v2/hub/check_hub` to **`https://care-app.eufylife.com:443`**, default host, **no certificate validation** (a self-signed cert was accepted) | Reply `code 20003` ("not bound"). `code 0` makes a fresh base idle forever | pairing / reset only |
| Factory reset | `POST /v2/hub/unbind_hub_force` to the same host | Any `code 0` ack | reset only |
| Wizard `msg 5` | Switches to your `as_domain`, **plain HTTP** to `HOST:8080`: `get_p2p_connectinfo` (twice), `bind_hub`, `update_hub_info`, `cipher/generate`, `upload_hub_params`; later `check_hub` (now answer `code 0`), `upload_hub_params`, and after a sock add `bind_devs`, `update_devs_info`, `upload_devs_params`, `upload_sensor_record` | The container's fake cloud does all of it | yes |
| Always | UDP serial beacon to `3.141.175.104:8006` every ~10 s | Nothing (drop it) | no |
| LAN control | Listens on UDP **32108**; answers a probe from a **different (high) source port** | Pin the client's port and let the replies through (section 5) | yes |

Timing seen on the reference rig: the cloud calls start within seconds of the base's
first successful IP check, and LAN control came up about a minute after that.

## 3. Host services

Replace `10.10.10.1` with your AP address everywhere.

**hostapd** (template). The base's radio is 2.4 GHz only:
```
interface=wlan0            # your AP interface
country_code=US                # set your own regulatory domain
ssid=open-sock-iso
hw_mode=g
channel=6
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_passphrase=CHANGE-ME-8-to-63-chars
```
The interface needs a static address, e.g. `ip addr add 10.10.10.1/24 dev wlan0`.

**dnsmasq** (template): DHCP plus a wildcard resolver that answers every name with
the HOST:
```
interface=wlan0
bind-interfaces
dhcp-range=10.10.10.50,10.10.10.99,12h
dhcp-host=<BASE-MAC>,10.10.10.10         # reserve the base's address
no-resolv                                 # never forward upstream
address=/#/10.10.10.1                     # every name -> the HOST
```
Any resolver that answers `A` for all names works; the reference rig used a
different one (`AAAA` queries were refused) and the base was fine with that.

**NTP and IP-echo** (this repo):
```
sudo python3 tools/isolated/ntp_responder.py    --bind 10.10.10.1            # UDP 123
python3      tools/isolated/ipecho_responder.py --bind 10.10.10.1 --port 8099
```
systemd units (adjust the path; `DynamicUser` keeps them unprivileged):
```ini
# /etc/systemd/system/open-sock-ntp.service
[Unit]
After=network.target hostapd.service
[Service]
ExecStart=/usr/bin/python3 /opt/open-sock/tools/isolated/ntp_responder.py --bind 10.10.10.1
DynamicUser=yes
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
Restart=always
[Install]
WantedBy=multi-user.target
```
```ini
# /etc/systemd/system/open-sock-ipecho.service
[Unit]
After=network.target hostapd.service
[Service]
ExecStart=/usr/bin/python3 /opt/open-sock/tools/isolated/ipecho_responder.py --bind 10.10.10.1 --port 8099
DynamicUser=yes
Restart=always
[Install]
WantedBy=multi-user.target
```
The `After=` line matters: if the AP address isn't up yet the bind fails, and
`Restart=always` just retries until it is.

**The `care-app` HTTPS responder** (pairing and factory reset only). Make a throwaway
certificate, then run the tool on a spare port; the redirect in section 4 sends the
base's port 443 to it:
```
openssl req -x509 -newkey rsa:2048 -nodes -keyout care.key -out care.pem -days 365 \
  -subj "/CN=care-app.eufylife.com" -addext "subjectAltName=DNS:care-app.eufylife.com"
sudo python3 tools/deepnest_care_tls.py care.pem care.key 9443 /var/log/care_tls.log
```
The tool answers `check_hub` with `20003` and everything else with a generic ack,
and logs only the request path and body *keys*, never values. It is only needed
while the base pairs or is factory-reset; once registered, the base talks to
`HOST:8080` and never calls 443 again.

## 4. Firewall

Goal: **nothing new from the base is accepted except the rows below, and nothing is
forwarded.** The reference rig does this in the `mangle PREROUTING` chain (before
`nat`, and before any Docker NAT), allowing a short list and dropping every other
*new* connection from the AP; established and related traffic passes untouched.

```bash
AP=wlan0; BASE=10.10.10.10
# allowlist, then a final drop of everything else new from the AP
for r in "-p tcp --dport 80" "-p tcp --dport 8080" "-p udp --dport 53" "-p udp --dport 123" "-p udp --dport 32109"; do
  iptables -t mangle -A PREROUTING -i $AP -s $BASE $r -m conntrack --ctstate NEW -j ACCEPT
done
iptables -t mangle -A PREROUTING -i $AP -p udp --sport 68 --dport 67 -m conntrack --ctstate NEW -j ACCEPT   # DHCP
# the base pings its gateway (the host) every ~6 min; the final DROP would eat it and the base drops its session
iptables -t mangle -I PREROUTING 1 -i $AP -s $BASE -p icmp --icmp-type echo-request -j ACCEPT
iptables -t mangle -A PREROUTING -i $AP -m conntrack --ctstate NEW -j DROP
ip6tables -t mangle -A PREROUTING -i $AP -m conntrack --ctstate NEW -j DROP   # the base needs no IPv6
```
Port 80 goes to the IP-echo responder:
```bash
iptables -t nat -I PREROUTING 1 -i $AP -s $BASE -p tcp --dport 80 -j REDIRECT --to-ports 8099
```
**While pairing** add three temporary rules (insert *before* the final drop, and
remove them afterwards):
```bash
iptables -t mangle -I PREROUTING 1 -i $AP -s $BASE -p tcp --dport 443 -m conntrack --ctstate NEW -j ACCEPT
iptables -t nat    -I PREROUTING 1 -i $AP -s $BASE -p tcp --dport 443 -j REDIRECT --to-ports 9443
iptables -I INPUT 1 -i $AP -s $BASE -p tcp --dport 9443 -j ACCEPT
```
Why a `REDIRECT` to a spare port and not binding 443: another service on the HOST (a
reverse proxy, or Docker's own published-port DNAT, which matches *any* local
address) would otherwise swallow the base's connection. Inserting the redirect at
position 1, for the base's address and the AP interface only, leaves everything
else alone.

**Host INPUT policy.** If the HOST has a default-deny input policy (ufw, nftables),
the same ports must also be accepted there from the base, or packets that pass the
mangle chain are still dropped on arrival. The INPUT chain sees the *redirected* port,
so allow from the base: tcp 8099 (port 80 after the redirect), tcp 8080, udp 53,
udp 123, udp 67, and udp 32109 (plus tcp 9443 while pairing). Make the 32109 rule
**permanent**:
```bash
sudo ufw allow in on wlan0 from 10.10.10.10 to any port 32109 proto udp
```
Keep the dashboard (8420) and wizard (8443) reachable from your normal LAN only.

## 5. The container

Use `compose.example.yml` (host networking) and a `.env`:
```
EUFY_BASE_IP=10.10.10.10                 # the base's reserved address
EUFY_LOCAL_PORT=32109                    # the client's fixed UDP port (see below)
EUFY_CLOUD_DOMAIN=http://10.10.10.1:8080 # what the wizard tells the base to call
```
- **`EUFY_LOCAL_PORT`.** The base answers the LAN probe from a different source
  port than the one it was sent to, which a stateful firewall sees as a new inbound
  flow and drops. Pinning the client's port makes the replies land on a port you can
  allow. (The dashboard's background sampler and `sock_pair.py` share that port and
  take turns through a lock file, from `rc13` on.)
- **`EUFY_CLOUD_DOMAIN`** is needed because the wizard otherwise derives `as_domain`
  from the address your *browser* used, which is on your normal LAN, not the AP.
- No AES key goes in `.env`: the wizard derives it and saves it to the container's
  `/data/active_base.json`.

## 6. Pairing, in order

1. Bring everything up and run the checklist in section 7. **Start a capture** if you
   want one (`tcpdump -i wlan0 -n host 10.10.10.10 -w /tmp/pair.pcap`); it will
   contain your serial and account in plain text, so delete it afterwards.
2. Add the three pairing rules (section 4).
3. Factory-reset the base so it advertises over Bluetooth (`eufy_…`).
4. From a phone or laptop with Bluetooth, near the base, open `https://HOST:8443`
   (accept the self-signed-cert warning). Scan or type the base's serial, scan Wi-Fi
   (or type the AP's SSID), enter the AP's password, press **Pair**.
5. Watch for, in order: the base joins and gets a lease; DNS and NTP lookups; the IP
   checks on port 80; a `check_hub` on 443 answered `20003`; then the container
   logs `get_p2p_connectinfo`, `bind_hub` and friends on 8080; the base says
   "setup successful".
6. Step 3 of the wizard unlocks once the base answers on the LAN. Put the sock on
   the base and press **Pair my sock**; the base plays "ready to add", then a
   success sound.
7. Remove the three pairing rules. Open `http://HOST:8420`.

## 7. Verify (and troubleshoot)

```bash
curl -s http://HOST:8420/api/status                     # container is up
dig +short @10.10.10.1 care-app.eufylife.com             # -> 10.10.10.1
curl -s -H 'Host: icanhazip.com' http://10.10.10.1:8099  # -> a public-looking IP
tshark -r /tmp/pair.pcap -q -z conv,tcp                  # the base's TCP conversations
docker logs open-sock --since 10m 2>&1 | grep -E ' (400|404) |non-JSON'   # should be empty
```

| Symptom | Cause | Fix |
|---|---|---|
| Base says "connecting", "checking network", then silence; the same lookups repeat forever | A responder is missing or answering badly (IP-echo, NTP) | Re-check section 2's rows against a capture |
| TCP SYNs to port 443 retry for ~30 s and get nothing | No 443 rule/responder, or the mangle drop is eating it | Add the pairing rules |
| Base reaches `check_hub` and then idles | It was answered `code 0` | Must be `code 20003` (the pairing responder does this) |
| "Setup successful", but nothing reaches port 8080 | `as_domain` points somewhere the base can't reach | Set `EUFY_CLOUD_DOMAIN` to the AP-side address |
| `no announce (f1 41)` / `no pong` | The base's high-port replies are dropped | `EUFY_LOCAL_PORT` plus the udp 32109 allow rule (mangle and INPUT) |
| Base session drops every ~6 min, gaps in the data | The final mangle DROP eats the base's gateway ping (ICMP echo-request) | Add the icmp echo-request ACCEPT rule above (`rig.sh` ≥ rc44) |
| `Address already in use` | Another process held the fixed port | Image ≥ `rc13` serialises this |
| Sock: "ready to add" then "unable to add" | Cloud returned `404` for `bind_devs` | Image ≥ `rc13` |
| Dashboard: `partial dump (37 params)` | The client's hello was a replayed ciphertext for another key | Image ≥ `rc17` |
| Volume changes do nothing | The dashboard had no legacy volume write | Image ≥ `rc18` |

## 8. Limits and cautions

- **The base does not validate TLS.** Anything on the AP network can impersonate the
  "cloud", so keep that network closed and trusted.
- You lose the official app and Eufy cloud for this base: its account is a random
  value the wizard makes up. OTA updates and the cloud-only settings stop working.
- Treat `care_tls.log`, container logs and any capture as sensitive (serial,
  `sec_code`, account). Delete them when done.
- Everything above is verified on a single base, sock and firmware. Other firmware
  may validate more; a second base is the real test of the per-device parts (the
  derived DID, license and AES key).

## 9. Helper scripts (so nothing is lost or typed by hand)

All in `tools/isolated/`, run from the checkout with `sudo`. Defaults are the reference rig
(`AP=wlp2s0`, `BASE=10.10.10.10`, `HOST_IP=10.10.10.1`); for another rig copy `rig.env.example`
to `rig.env` (gitignored) and edit it. `DRY_RUN=1` prints what a script would do.

**One command** (before pairing a base or after a factory reset):
```bash
sudo tools/isolated/rig.sh pair     # firewall, NTP and IP-echo responders, pairing mode
# factory-reset the base, run the wizard, wait for "setup successful"
sudo tools/isolated/rig.sh unpair
```
Responders it starts do not survive a reboot (use the systemd units below for that). Do not use it
where the host shares your normal network (it adds the final DROP): use `pair-setup.sh` there.

**Pairing mode only**:
```bash
sudo tools/isolated/pair-setup.sh        # 443 rules + ufw 9443 + throwaway cert + care-app responder
# factory-reset the base, run the wizard, wait for "setup successful"
sudo tools/isolated/pair-teardown.sh     # stops the responder, removes the rules, deletes its log and the certificate
```
`pair-setup.sh` checks that something is listening on 9443 and says FAIL if not; watch
`sudo tail -f /run/open-sock-isolated/care_tls.log` for `check_hub`. Both scripts are idempotent.
Skipping this is the usual cause of a re-pairing that stalls: the 443 redirect exists but
nothing answers on 9443.

**Baseline** (optional): `tools/isolated/rig.sh status` checks the rules, listeners, services and
responder answers read-only; `rig.sh up` applies the baseline firewall idempotently. The units in
`tools/isolated/systemd/` (`open-sock-ipecho`, `open-sock-ntp`, `open-sock-firewall`) run the
always-on responders and re-apply the firewall at boot: copy them to `/etc/systemd/system/`, put
`REPO` and `HOST_IP` in `/etc/open-sock-isolated.env`, `systemctl enable --now` them. They run as
a dynamic user, so the checkout they point at must be outside `/home`. Stop any copy of those
responders you started by hand first.

## 10. Replicating this on your own network

The scripts are tested on one rig. They give the base the startup answers it needs to
pair and run offline (`check_hub` code 20003, IP echo, NTP, the local cloud on 8080).
They do not reproduce what Eufy's servers return. To reuse them you need:

- [ ] A Linux host with `iptables` (and optionally `ufw`), running as root for the scripts.
- [ ] The base on a network the host routes or bridges. The reference rig uses the host's
      own Wi-Fi interface as the AP, so the host is the base's gateway.
- [ ] A fixed address for the base (DHCP reservation or static). Set `BASE` to it.
- [ ] Name resolution for the base that sends the cloud hostnames to the host:
      `care-app.eufylife.com` and your `EUFY_CLOUD_DOMAIN`. The AP's DNS (dnsmasq) must do this.
- [ ] `AP` (interface the base is on) and `HOST_IP` (host address on it) set in `rig.env`.
- [ ] Ports reachable from the base only: 80 (to 8099), 443 (to 9443, pairing only),
      123/udp, 8080, and 32109/udp for LAN control.
- [ ] A final DROP of everything else new from the base, so it stays offline.
- [ ] A phone or laptop with Chrome or Edge near the base for the Bluetooth step.

If the host is not the base's gateway, the DNS override and the redirects have to be
done on whatever device is, so the scripts will not apply unchanged.

## 11. Alternative: a router does the isolation (not tested)

Instead of the host being the AP, the base joins a network run by a router you control
(OpenWrt, pfSense/OPNsense, a UniFi-style VLAN, or any router that can do the three jobs
below). The host just runs the container and the responders.

**The router must:**
1. Give the base a fixed lease (`BASE`) and hand out DNS that answers `A` for **every**
   name the base asks for with the HOST's address (section 2: wildcard to the host).
   On OpenWrt/dnsmasq this is one line scoped to the base's tag or VLAN:
   `address=/#/<HOST_IP>` (a per-VLAN dnsmasq instance, or `dhcp-host=...,set:base`
   with `--address` rules, is the usual way to keep it from affecting other clients).
2. Allow the base to reach **only** the HOST on the ports in section 4 (tcp 80, 443 while
   pairing, 8080; udp 53 if DNS is not on the router, 123, 32109) and drop everything
   else from it, including IPv6. The hardcoded beacon to `3.141.175.104:8006` needs no
   answer; it just must not leave.
3. Optionally redirect any DNS (udp/tcp 53) the base sends elsewhere to the router's
   resolver, in case it ignores the DHCP-supplied server. This was not measured; the
   reference rig only ever saw it use the DHCP one.

**The host then only needs** the redirects and responders. Because the wildcard DNS
sends the base to the host's own address, `nat REDIRECT` (80→8099, 443→9443) works the
same on a host that is not the gateway. Check each of these:
- Run `pair-setup.sh` and `rig.sh` with `AP` set to the host's LAN interface and `BASE` to
  the base's address. **Do not use `rig.sh up` there**: its final mangle `DROP` matches the
  whole interface, not just `BASE`, and would block your other LAN clients. Use only
  the `nat`/`ufw` rules, or add `-s $BASE` to that DROP (and drop the router's role in
  step 2 only if the host is the only enforcement).
- Allow the base's ports in the host firewall (section 4, "Host INPUT policy").
- Set `HOST_IP` and the DNS name `EUFY_CLOUD_DOMAIN` to what the router hands out.
- Send LAN control (UDP 32108/32109) between the dashboard host and the base; a VLAN
  needs a rule allowing the host to reach the base too, not only the reverse.

**OpenWrt:** fits well. dnsmasq does DHCP and the wildcard, firewall4 does the
per-device drop, and a DNAT or `redirect` rule can send port 53 to itself.

**Pi-hole on the router, or on a separate box:** solves step 1 only. Pi-hole is a DNS
server; it cannot block traffic, so the router still has to do step 2, and the base must
be told to use Pi-hole's address as its DNS (DHCP option 6 for that lease). A wildcard
needs a custom dnsmasq line (`address=/#/<HOST_IP>` in Pi-hole's dnsmasq config), which
applies to *every* client of that Pi-hole unless you scope it with a group or a second
Pi-hole instance. With a Pi-hole shared by the whole home network, do not add the
wildcard there: give the base its own DNS server (the host's dnsmasq) instead.

## 12. If Eufy's servers are gone: responders only, no isolation

Pairing and running never need Eufy's servers once the fake cloud is in place. What the base
still does on its own is a few startup checks (section 2): the IP check on port 80, `check_hub` on
`care-app.eufylife.com:443`, and NTP. If the real hosts are down or unreachable, the base
stalls at `check_hub`. The fix is to answer those three yourself. The firewall allowlist and final
drop of section 4 are **not** needed for this; they only exist to keep the base offline.

Steps:
1. Run the container as usual (fake cloud on 8080, wizard, dashboard).
2. On the host, start the three responders on their real ports (needs root, and ports 80/443/123 free):
   ```bash
   sudo tools/isolated/rig.sh responders         # HOST_IP from rig.env; DRY_RUN=1 to preview
   sudo tools/isolated/rig.sh responders stop    # stops them, deletes the log and certificate
   ```
3. Make the base's DNS answer your host for the names it asks for. Any resolver works here
   (router, OpenWrt, Pi-hole, dnsmasq), because nothing has to be blocked. Pi-hole's "Local DNS
   records" can hold them.
   - `care-app.eufylife.com` is required.
   - The IP-check names (`ident.me`, `icanhazip.com`, `ipecho.net`, `whatismyip.akamai.com`,
     `tnx.nl`, `myip.dnsomatic.com`) and the NTP names (`time.windows.com`, `pool.ntp.org`,
     `time4.google.com`, ...) rotate, and the list is not known to be complete. If the base stalls
     on a name you missed, use a wildcard for the base alone (section 11), or take the names from a DNS log.
4. Pair with the wizard as normal. After `msg 5` the base talks to your fake cloud on 8080 only,
   so the responders matter only at boot and when pairing.

Notes:
- If the real servers are still up, this also works as a way to stop the base calling them for
  those three checks, but it does not stop the hardcoded UDP beacon (`3.141.175.104:8006`) or
  the PPCS relay traffic (UDP 32100). Those fail harmlessly if the servers are gone; if they are
  up, only the isolation in section 4 stops them.
- The care-app responder always answers "not bound" (20003). That is right for pairing; after
  pairing the base asks your fake cloud instead.
- Not tested on a rig that is not the reference one.
