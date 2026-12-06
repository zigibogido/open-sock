#!/usr/bin/env bash
# Pairing mode OFF: undoes pair-setup.sh. Run once the base has registered:
#   sudo tools/isolated/pair-teardown.sh [--purge]
# Stops the responder, removes the three port-443 rules, and deletes the responder's log (it holds
# request paths and body key names). --purge also deletes the throwaway certificate.
# Idempotent; safe to run when pairing mode is already off. DRY_RUN=1 prints instead of running.
set -u
. "$(dirname "$0")/pair-lib.sh"

if [ -f "$RUN/care_tls.pid" ]; then
  pid=$(cat "$RUN/care_tls.pid")
  if kill -0 "$pid" 2>/dev/null && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q deepnest_care_tls; then
    echo "stop    responder (pid $pid)"; run kill "$pid"
  else echo "ok      responder not running"; fi
  run rm -f "$RUN/care_tls.pid"
else echo "ok      no responder pid file"; fi

remove mangle PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 "${NEW[@]}" -j ACCEPT
remove nat    PREROUTING -i "$AP" -s "$BASE" -p tcp --dport 443 -j REDIRECT --to-ports "$TLS_PORT"
if command -v ufw >/dev/null; then run ufw delete allow in on "$AP" from "$BASE" to any port "$TLS_PORT" proto tcp
else remove filter INPUT -i "$AP" -s "$BASE" -p tcp --dport "$TLS_PORT" -j ACCEPT; fi

run rm -f "$RUN/care_tls.log" && echo "delete  $RUN/care_tls.log"
[ "${1:-}" = --purge ] && { run rm -rf "$STATE"; echo "delete  $STATE (certificate)"; }
echo "Pairing mode is OFF."
