#!/usr/bin/env bash
# Helper for the isolated ("Deepnest") rig: firewall baseline and pairing mode in one place,
# so nothing depends on commands typed by hand and lost on reboot.
#
#   rig.sh status      what is configured / listening / answering (read-only)
#   rig.sh up          baseline firewall for the base (idempotent; also run at boot by
#                      open-sock-firewall.service)
#   responders [stop] no isolation: run the IP-echo (:80), NTP (:123) and care-app (:443)
#                      responders directly on HOST_IP, for when Eufy's servers are gone but the
#                      base may stay on a normal network (docs/isolated-network.md section 12)
#   rig.sh pair        everything before pairing a base, in one go: "up", the NTP and IP-echo
#                      responders (only those not already listening), then pair-setup.sh
#   rig.sh unpair      pairing mode off again (pair-teardown.sh); the responders stay running
#
# Settings: environment, /etc/open-sock-isolated.env or tools/isolated/rig.env (see rig.env.example):
# AP (interface), BASE (the base's reserved IP), HOST_IP (the AP-side address). Defaults = the owner's rig.
# DRY_RUN=1 prints the commands instead of running them. Run as root. Nothing here touches
# the container or any secret.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
for f in /etc/open-sock-isolated.env "$HERE/rig.env"; do [ -r "$f" ] && . "$f"; done
AP=${AP:-wlp2s0}; BASE=${BASE:-10.10.10.10}; HOST_IP=${HOST_IP:-10.10.10.1}   # the owner's rig; override in rig.env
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
  # the base pings its gateway every ~6 min; unanswered, it drops its session
  ensure mangle I PREROUTING -i "$AP" -s "$BASE" -p icmp --icmp-type echo-request -j ACCEPT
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

cmd_status() {
  echo "== firewall (mangle/nat rules for the base)"
  iptables -t mangle -S PREROUTING | grep -E "$BASE|DROP" ; iptables -t nat -S PREROUTING | grep -E "$BASE"
  echo "== listeners (want $HOST_IP:$IPECHO_PORT and :$CLOUD_PORT; $TLS_PORT only in pairing mode; udp 123)"
  ss -ltnp 2>/dev/null | grep -E ":($IPECHO_PORT|$CLOUD_PORT|$TLS_PORT)\b" || echo "(none of the tcp ports)"
  ss -lunp 2>/dev/null | grep -E ":123\b" || echo "(nothing on udp 123: NTP responder down)"
  echo "== services"
  for u in open-sock-ipecho open-sock-ntp open-sock-firewall; do
    printf '%-24s %s\n' "$u" "$(systemctl is-active $u 2>&1) ($(systemctl is-enabled $u 2>&1))"; done
  echo "== answers"
  curl -s -m 3 -H 'Host: icanhazip.com' "http://$HOST_IP:$IPECHO_PORT" || echo "ip-echo: NO ANSWER"
  command -v dig >/dev/null && echo "dns care-app -> $(dig +short +time=2 +tries=1 @"$HOST_IP" care-app.eufylife.com)"
  echo "== pairing mode is ON when: the 443 rules, ufw $TLS_PORT and a $TLS_PORT listener are all present"
  ufw status 2>/dev/null | grep -E "$TLS_PORT" || echo "(no ufw rule for $TLS_PORT)"
}

STATE=${STATE:-/var/lib/open-sock-isolated}; RUN_DIR=${RUN:-/run/open-sock-isolated}
# start one background responder unless its pid file points at a live process; $1=name, rest=command
start_bg() { local name=$1; shift
  if [ -f "$RUN_DIR/$name.pid" ] && kill -0 "$(cat "$RUN_DIR/$name.pid")" 2>/dev/null; then echo "ok      $name already running"; return; fi
  echo "start   $name"
  if [ "${DRY_RUN:-0}" = 1 ]; then echo "+ $*"; return; fi
  nohup "$@" >/dev/null 2>&1 & echo $! > "$RUN_DIR/$name.pid"; }
cmd_responders() {
  [ "${DRY_RUN:-0}" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run as root (ports 80/123/443)" >&2; exit 1; }
  if [ "${DRY_RUN:-0}" != 1 ]; then   # fail early if something else already owns a port
    for p in 80 443; do ss -ltn "sport = :$p" | grep -q LISTEN && ! [ -f "$RUN_DIR/$([ $p = 80 ] && echo ipecho || echo care_tls).pid" ] \
      && { echo "FAIL tcp :$p is already in use; stop it or use the redirect approach (pair-setup.sh)" >&2; exit 1; }; done
  fi
  run install -d -m 700 "$STATE" "$RUN_DIR"
  if [ ! -f "$STATE/care.pem" ]; then
    echo "making a throwaway certificate in $STATE"
    run openssl req -x509 -newkey rsa:2048 -nodes -keyout "$STATE/care.key" -out "$STATE/care.pem" -days 365 \
      -subj "/CN=care-app.eufylife.com" -addext "subjectAltName=DNS:care-app.eufylife.com" 2>/dev/null
  fi
  start_bg ipecho   python3 "$HERE/ipecho_responder.py" --bind "$HOST_IP" --port 80
  start_bg ntp      python3 "$HERE/ntp_responder.py" --bind "$HOST_IP"
  start_bg care_tls python3 "$HERE/../deepnest_care_tls.py" "$STATE/care.pem" "$STATE/care.key" 443 "$RUN_DIR/care_tls.log"
  if [ "${DRY_RUN:-0}" != 1 ]; then sleep 1
    ss -ltn | grep -q "$HOST_IP:80 " && echo "OK   :80 ip-echo" || echo "FAIL :80 not listening"
    ss -ltn | grep -q ":443 " && echo "OK   :443 care-app" || echo "FAIL :443 not listening"
    ss -lun | grep -q ":123 " && echo "OK   :123 ntp" || echo "FAIL :123 not listening"
  fi
  echo; echo "Now point the base's DNS at $HOST_IP for these names (router, Pi-hole or dnsmasq):"
  echo "  care-app.eufylife.com  and, for the IP check and NTP, every name in section 2 of docs/isolated-network.md"
  echo "  (or a wildcard for the base alone). The fake cloud (:$CLOUD_PORT) is the open-sock container."
  echo "Stop with:  sudo $0 responders stop"
}
cmd_responders_stop() {
  for n in ipecho ntp care_tls; do f="$RUN_DIR/$n.pid"
    if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null && tr '\0' ' ' < "/proc/$(cat "$f")/cmdline" | grep -q -E 'responder|care_tls'; then
      echo "stop    $n"; run kill "$(cat "$f")"; else echo "ok      $n not running"; fi
    run rm -f "$f"; done
  run rm -f "$RUN_DIR/care_tls.log"; run rm -rf "$STATE"; echo "deleted the responder log and certificate"
}

# Is anything listening? $1 = t (tcp) or u (udp), $2 = port
listening() { ss -H -ln"$1" "sport = :$2" 2>/dev/null | grep -q .; }
cmd_pair() {
  [ "${DRY_RUN:-0}" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
  echo "== firewall";   cmd_up
  echo "== responders"; run install -d -m 700 "$RUN_DIR"
  if listening t "$IPECHO_PORT"; then echo "ok      ip-echo already listening on :$IPECHO_PORT"
  else start_bg ipecho python3 "$HERE/ipecho_responder.py" --bind "$HOST_IP" --port "$IPECHO_PORT"; fi
  if listening u 123; then echo "ok      ntp already listening on udp :123"
  else start_bg ntp python3 "$HERE/ntp_responder.py" --bind "$HOST_IP"; fi
  if [ "${DRY_RUN:-0}" != 1 ]; then sleep 1
    listening t "$IPECHO_PORT" || { echo "FAIL ip-echo is not listening on :$IPECHO_PORT" >&2; exit 1; }
    listening u 123 || { echo "FAIL ntp is not listening on udp :123" >&2; exit 1; }
    listening t "$CLOUD_PORT" || echo "WARN nothing on :$CLOUD_PORT -- is the open-sock container running?"
  fi
  echo "== pairing mode"; "$HERE/pair-setup.sh"
}

case "${1:-}" in
  status) cmd_status;; up) cmd_up;; pair) cmd_pair;; unpair) exec "$HERE/pair-teardown.sh";;
  responders) if [ "${2:-}" = stop ]; then cmd_responders_stop; else cmd_responders; fi;;
  *) sed -n '2,18p' "$0"; exit 2;;
esac
