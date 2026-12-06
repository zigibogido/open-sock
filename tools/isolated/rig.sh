#!/usr/bin/env bash
# Helper for the isolated ("Deepnest") rig: firewall baseline and pairing mode in one place,
# so nothing depends on commands typed by hand and lost on reboot.
#
#   rig.sh status      what is configured / listening / answering (read-only)
#   rig.sh up          baseline firewall for the base (idempotent; also run at boot by
#                      open-sock-firewall.service)
#   rig.sh pair-on     everything a pairing or factory reset needs: the three port-443 rules,
#                      the ufw allow for tcp 9443, and the care-app HTTPS responder
#   rig.sh pair-off    removes all of that again
#
# Settings come from /etc/open-sock-isolated.env (see open-sock-isolated.env.example) or the
# environment: AP (interface), BASE (the base's reserved IP), HOST_IP (the AP-side address).
# DRY_RUN=1 prints the commands instead of running them. Run as root. Nothing here touches
# the container or any secret.
set -u
CONF=${OPEN_SOCK_ISOLATED_ENV:-/etc/open-sock-isolated.env}
[ -r "$CONF" ] && . "$CONF"
: "${AP:?set AP (the access-point interface, e.g. wlan0)}"
: "${BASE:?set BASE: the reserved IP of the base, e.g. 10.10.10.10}"
: "${HOST_IP:?set HOST_IP (the AP-side address, e.g. 10.10.10.1)}"
IPECHO_PORT=${IPECHO_PORT:-8099}
TLS_PORT=${TLS_PORT:-9443}
CLOUD_PORT=${CLOUD_PORT:-8080}
LAN_PORT=${EUFY_LOCAL_PORT:-32109}

run() { if [ "${DRY_RUN:-0}" = 1 ]; then echo "+ $*"; else "$@"; fi; }
# add a rule only if it is not already there (-C checks, -I/-A add); delete only if present
ensure() { local tbl=$1 op=$2 chain=$3; shift 3
  if iptables -t "$tbl" -C "$chain" "$@" 2>/dev/null; then echo "ok    already: -t $tbl $chain $*"
  else echo "add   -t $tbl $chain $*"; if [ "$op" = I ]; then run iptables -t "$tbl" -I "$chain" 1 "$@"; else run iptables -t "$tbl" -A "$chain" "$@"; fi; fi; }
remove() { local tbl=$1 chain=$2; shift 2
  if iptables -t "$tbl" -C "$chain" "$@" 2>/dev/null; then echo "del   -t $tbl $chain $*"; run iptables -t "$tbl" -D "$chain" "$@"
  else echo "ok    absent:  -t $tbl $chain $*"; fi; }
NEW=(-m conntrack --ctstate NEW)

cmd_up() {
  # allowlist first (inserted at the top), the final drop appended once
  for r in "tcp 80" "tcp $CLOUD_PORT" "udp 53" "udp 123" "udp $LAN_PORT"; do
    set -- $r; ensure mangle I PREROUTING -i "$AP" -s "$BASE" -p "$1" --dport "$2" "${NEW[@]}" -j ACCEPT
  done
  ensure mangle I PREROUTING -i "$AP" -p udp --sport 68 --dport 67 "${NEW[@]}" -j ACCEPT   # DHCP
  ensure mangle A PREROUTING -i "$AP" "${NEW[@]}" -j DROP
  command -v ip6tables >/dev/null && { ip6tables -t mangle -C PREROUTING -i "$AP" "${NEW[@]}" -j DROP 2>/dev/null \
    || run ip6tables -t mangle -A PREROUTING -i "$AP" "${NEW[@]}" -j DROP; }
  ensure nat I PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 80 -j REDIRECT --to-ports "$IPECHO_PORT"
  if command -v ufw >/dev/null; then
    for p in "$IPECHO_PORT/tcp" "$CLOUD_PORT/tcp" "53/udp" "123/udp" "$LAN_PORT/udp"; do
      run ufw allow in on "$AP" from "$BASE" to any port "${p%/*}" proto "${p#*/}"
    done
    run ufw allow in on "$AP" from any port 68 to any port 67 proto udp
  fi
}

cmd_pair_on() {
  ensure mangle I PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 "${NEW[@]}" -j ACCEPT
  ensure nat    I PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 -j REDIRECT --to-ports "$TLS_PORT"
  if command -v ufw >/dev/null; then run ufw allow in on "$AP" from "$BASE" to any port "$TLS_PORT" proto tcp
  else ensure filter I INPUT -i "$AP" -s "$BASE" -p tcp --dport "$TLS_PORT" -j ACCEPT; fi
  run systemctl start open-sock-care-tls.service
  echo "Pairing mode ON. Factory-reset the base now, then pair; run '$0 pair-off' afterwards."
}

cmd_pair_off() {
  run systemctl stop open-sock-care-tls.service
  remove mangle PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 "${NEW[@]}" -j ACCEPT
  remove nat    PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 -j REDIRECT --to-ports "$TLS_PORT"
  if command -v ufw >/dev/null; then run ufw delete allow in on "$AP" from "$BASE" to any port "$TLS_PORT" proto tcp
  else remove filter INPUT -i "$AP" -s "$BASE" -p tcp --dport "$TLS_PORT" -j ACCEPT; fi
  echo "Pairing mode OFF. Delete /var/log/open-sock-isolated/care_tls.log (serial and account keys)."
}

cmd_status() {
  echo "== firewall (mangle/nat rules for the base)"
  iptables -t mangle -S PREROUTING | grep -E "$BASE|DROP" ; iptables -t nat -S PREROUTING | grep -E "$BASE"
  echo "== listeners (want $HOST_IP:$IPECHO_PORT and :$CLOUD_PORT; $TLS_PORT only in pairing mode; udp 123)"
  ss -ltnp 2>/dev/null | grep -E ":($IPECHO_PORT|$CLOUD_PORT|$TLS_PORT)\b" || echo "(none of the tcp ports)"
  ss -lunp 2>/dev/null | grep -E ":123\b" || echo "(nothing on udp 123: NTP responder down)"
  echo "== services"
  for u in open-sock-ipecho open-sock-ntp open-sock-firewall open-sock-care-tls; do
    printf '%-24s %s\n' "$u" "$(systemctl is-active $u 2>&1) ($(systemctl is-enabled $u 2>&1))"; done
  echo "== answers"
  curl -s -m 3 -H 'Host: icanhazip.com' "http://$HOST_IP:$IPECHO_PORT" || echo "ip-echo: NO ANSWER"
  command -v dig >/dev/null && echo "dns care-app -> $(dig +short +time=2 +tries=1 @"$HOST_IP" care-app.eufylife.com)"
  echo "== pairing mode is ON when: the 443 rules, ufw $TLS_PORT and a $TLS_PORT listener are all present"
  ufw status 2>/dev/null | grep -E "$TLS_PORT" || echo "(no ufw rule for $TLS_PORT)"
}

case "${1:-}" in
  status) cmd_status;; up) cmd_up;; pair-on) cmd_pair_on;; pair-off) cmd_pair_off;;
  *) sed -n '2,15p' "$0"; exit 2;;
esac
