# Shared by pair-setup.sh and pair-teardown.sh (sourced, not run).
# Settings: environment, or tools/isolated/rig.env next to this file (copy rig.env.example).
# Defaults below are the owner's rig; change them in rig.env for any other.
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
[ -r "$HERE/rig.env" ] && . "$HERE/rig.env"
AP=${AP:-wlp2s0}                 # access-point interface
BASE=${BASE:-10.10.10.10}        # the base's reserved IP
TLS_PORT=${TLS_PORT:-9443}       # where port 443 from the base is redirected
STATE=${STATE:-/var/lib/open-sock-isolated}   # throwaway cert (root only)
RUN=${RUN:-/run/open-sock-isolated}           # pid file and the sensitive log
CARE_TLS="$HERE/../deepnest_care_tls.py"
NEW=(-m conntrack --ctstate NEW)

[ "$(id -u)" = 0 ] || [ "${DRY_RUN:-0}" = 1 ] || { echo "run with sudo" >&2; exit 1; }
run() { if [ "${DRY_RUN:-0}" = 1 ]; then echo "+ $*"; else "$@"; fi; }
ensure() { local tbl=$1 chain=$2; shift 2   # insert at the top unless already present
  if iptables -t "$tbl" -C "$chain" "$@" 2>/dev/null; then echo "ok      already: $tbl $chain $*"
  else echo "add     $tbl $chain $*"; run iptables -t "$tbl" -I "$chain" 1 "$@"; fi; }
remove() { local tbl=$1 chain=$2; shift 2
  if iptables -t "$tbl" -C "$chain" "$@" 2>/dev/null; then echo "delete  $tbl $chain $*"; run iptables -t "$tbl" -D "$chain" "$@"
  else echo "ok      absent:  $tbl $chain $*"; fi; }
