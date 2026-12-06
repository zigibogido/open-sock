#!/usr/bin/env bash
# Pairing mode ON for the isolated rig. Run before pairing a base or after a factory reset:
#   sudo tools/isolated/pair-setup.sh
# Adds the three port-443 rules (mangle ACCEPT, nat REDIRECT 443 -> 9443, ufw/INPUT allow 9443),
# makes a throwaway certificate once, and starts the care-app HTTPS responder in the background.
# Undo with pair-teardown.sh. Idempotent; DRY_RUN=1 prints instead of running. Config: see pair-lib.sh.
set -u
. "$(dirname "$0")/pair-lib.sh"
[ -r "$CARE_TLS" ] || { echo "missing $CARE_TLS" >&2; exit 1; }

ensure mangle PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 "${NEW[@]}" -j ACCEPT
ensure nat    PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 -j REDIRECT --to-ports "$TLS_PORT"
if command -v ufw >/dev/null; then run ufw allow in on "$AP" from "$BASE" to any port "$TLS_PORT" proto tcp
else ensure filter INPUT -i "$AP" -s "$BASE" -p tcp --dport "$TLS_PORT" -j ACCEPT; fi

run install -d -m 700 "$STATE" "$RUN"
if [ ! -f "$STATE/care.pem" ]; then
  echo "making a throwaway certificate in $STATE"
  run openssl req -x509 -newkey rsa:2048 -nodes -keyout "$STATE/care.key" -out "$STATE/care.pem" -days 365 \
    -subj "/CN=care-app.eufylife.com" -addext "subjectAltName=DNS:care-app.eufylife.com" 2>/dev/null
fi

if [ -f "$RUN/care_tls.pid" ] && kill -0 "$(cat "$RUN/care_tls.pid")" 2>/dev/null; then
  echo "ok      responder already running (pid $(cat "$RUN/care_tls.pid"))"
else
  echo "start   care-app responder on :$TLS_PORT (log $RUN/care_tls.log: paths and body keys only)"
  if [ "${DRY_RUN:-0}" = 1 ]; then echo "+ python3 $CARE_TLS ..."; else
    nohup python3 "$CARE_TLS" "$STATE/care.pem" "$STATE/care.key" "$TLS_PORT" "$RUN/care_tls.log" >/dev/null 2>&1 &
    echo $! > "$RUN/care_tls.pid"; sleep 1
  fi
fi

echo; echo "== check"
if [ "${DRY_RUN:-0}" != 1 ]; then
  ss -ltn | grep -q ":$TLS_PORT " && echo "OK   listening on :$TLS_PORT" || { echo "FAIL nothing listening on :$TLS_PORT"; exit 1; }
fi
echo "Pairing mode is ON. Factory-reset the base and run the wizard."
echo "Watch:  sudo tail -f $RUN/care_tls.log   (expect check_hub, then get_p2p_connectinfo on :8080)"
echo "When the base says setup successful:  sudo $HERE/pair-teardown.sh"
