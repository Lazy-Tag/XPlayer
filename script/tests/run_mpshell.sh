#!/usr/bin/env bash
# run_mpshell.sh  ——  BDP multiplier support with configurable Wi-Fi/LTE loss rates
# Usage:
#   ./tests/run_mpshell.sh <cell_ul> <cell_dl> <wifi_ul> <wifi_dl> [bdp_factor] <mode> <group> <wifi_delay_or_rtt_trace> <cell_delay_or_rtt_trace> <wifi_loss> <cell_loss> [client_args...]
#
# Example:
#   ./tests/run_mpshell.sh cell.up trace cell.down trace wifi.up trace wifi.down trace 5 qos 001 20 40 0.01 0.02 -M -X
#
# Arguments:
#   <cell_ul>      Cell uplink trace
#   <cell_dl>      Cell downlink trace
#   <wifi_ul>      Wi-Fi uplink trace
#   <wifi_dl>      Wi-Fi downlink trace
#   [bdp_factor]   (optional) Multiply the base BDP by this factor; default 3
#   <mode>         qos | qoe
#   <group>        Test-group ID used as the log prefix
#   <wifi_delay_or_rtt_trace> Wi-Fi RTT/2 in ms, or an mpshell rtt-trace-v1 file
#   <cell_delay_or_rtt_trace> LTE/Cell RTT/2 in ms, or an mpshell rtt-trace-v1 file
#   <wifi_loss>    Wi-Fi loss rate; for example, 0.01 means 1%
#   <cell_loss>    LTE/Cell loss rate
#   [client_args]  Additional arguments passed to the test script

set +e
set -o pipefail
ulimit -c unlimited

usage() {
  cat <<'EOF'
Usage:
  ./tests/run_mpshell.sh <cell_ul> <cell_dl> <wifi_ul> <wifi_dl> [bdp_factor] <mode> <group> <wifi_delay_or_rtt_trace> <cell_delay_or_rtt_trace> <wifi_loss> <cell_loss> [client_args...]

Notes:
  - bdp_factor defaults to 3
  - wifi_loss / cell_loss are fractions between 0 and 1 (for example, 0.02 = 2%)
EOF
  exit 1
}

mpshell_pid=""
namespace_claim=""
RUN_DIR=${XQC_RUN_DIR:?launch via script/run_test.py}
PARALLEL_RUN=${XQC_PARALLEL_RUN:-0}
cleanup() {
  if [[ "$PARALLEL_RUN" != "1" ]]; then
    sudo pkill -9 -f \
      "(mpshell|demo_client|(^|[ /])player(_debug)?( |$))"
  elif [[ -n "${mpshell_pid:-}" ]]; then
    sudo kill -TERM -- "-$mpshell_pid" 2>/dev/null || true
    for _ in {1..20}; do
      if ! kill -0 "$mpshell_pid" 2>/dev/null; then
        break
      fi
      sleep 0.05
    done
    if kill -0 "$mpshell_pid" 2>/dev/null; then
      sudo kill -KILL -- "-$mpshell_pid" 2>/dev/null || true
    fi
  fi
  if [[ -n "${namespace_claim:-}" ]]; then
    rm -f "$namespace_claim"
    namespace_claim=""
  fi
}
trap cleanup EXIT INT TERM

# ---------- Argument parsing ----------
[[ $# -lt 10 ]] && usage

CELL_UL=$1;   shift
CELL_DL=$1;   shift
WIFI_UL=$1;   shift
WIFI_DL=$1;   shift

# Treat a numeric next argument as BDP_FACTOR; otherwise default to 3
if [[ $1 =~ ^[0-9]+([.][0-9]+)?$ ]]; then
  BDP_FACTOR=$1; shift
else
  BDP_FACTOR=3
fi

MODE=$1;        shift
index=$1;       shift
WIFI_DELAY=$1;  shift   # ms (RTT/2) or rtt-trace-v1 path
CELL_DELAY=$1;  shift   # ms (RTT/2) or rtt-trace-v1 path
WIFI_LOSS_RATE=$1; shift  # For example, 0.01
CELL_LOSS_RATE=$1; shift  # For example, 0.02

CLIENT_ARGS=("$@")

MTU=1500
# mpshell accounts for a full TUN packet as 1504 bytes.  Keep every link
# queue large enough for at least one packet; otherwise a sub-MTU BDP can
# silently discard every QUIC Initial packet before the connection starts.
MIN_LINK_QUEUE_BYTES=1504
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
EXP_DIR=$(dirname "$SCRIPT_DIR")
cd "$RUN_DIR" || exit 1
RUN_TMP_DIR=${XQC_MPSHELL_TMP_DIR:-$RUN_DIR/tmp}
RUN_LOG_DIR=${XQC_MPSHELL_LOG_DIR:-$RUN_DIR/log}
MPSHELL_LOCK=${XQC_MPSHELL_LOCK:-$RUN_TMP_DIR/mpshell_start.lock}
MPSHELL_STARTUP_TIMEOUT_SEC=${XQC_MPSHELL_STARTUP_TIMEOUT_SEC:-15}
MPSHELL_STATUS_FILE=${XQC_MPSHELL_STATUS_FILE:-$RUN_TMP_DIR/mpshell_status_$index}
MPSHELL_READY_FILE=${XQC_MPSHELL_READY_FILE:-$RUN_TMP_DIR/mpshell_ready_$index}
MPSHELL_NAMESPACE_DIR=${XQC_MPSHELL_NAMESPACE_DIR:-$RUN_TMP_DIR/active_netns}

if ! [[ "$MPSHELL_STARTUP_TIMEOUT_SEC" =~ ^[1-9][0-9]*$ ]]; then
  echo "XQC_MPSHELL_STARTUP_TIMEOUT_SEC must be a positive integer" >&2
  exit 2
fi

mkdir -p "$RUN_TMP_DIR" "$RUN_LOG_DIR" "$MPSHELL_NAMESPACE_DIR" \
  "$(dirname "$MPSHELL_LOCK")"

for f in "$CELL_UL" "$CELL_DL" "$WIFI_UL" "$WIFI_DL"; do
  [[ -f $f ]] || { echo "❌ Trace file not found: $f" >&2; exit 1; }
done

# ---------- Compute per-second throughput and take the 50th percentile ----------
calc_avg_bps() {
  python3 - "$1" "$MTU" <<'PY'
import sys, collections, math
path, mtu = sys.argv[1], int(sys.argv[2])
timestamps = [int(line) for line in open(path) if line.strip()]
secs = [ts // 1000 for ts in timestamps]
cnt = collections.Counter(secs)
bps_per_sec = [count * mtu * 8 for count in cnt.values()]
if not bps_per_sec:
    print(0)
else:
    bps_per_sec.sort()
    idx = int(math.ceil(0.5 * len(bps_per_sec))) - 1  # p50
    print(bps_per_sec[idx])
PY
}

delay_for_bdp_ms() {
  python3 - "$1" <<'PY'
import os
import sys

arg = sys.argv[1]
try:
    print(float(arg))
    raise SystemExit(0)
except ValueError:
    pass

vals = []
if os.path.isfile(arg):
    with open(arg, encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            parts = s.split()
            key = parts[0].lower()
            if key in ("rtt-trace-v1", "loop_ms"):
                continue
            token = parts[1] if len(parts) >= 2 else parts[0]
            try:
                v = float(token)
            except ValueError:
                continue
            if v > 0:
                vals.append(v)

if not vals:
    raise SystemExit(f"invalid delay or RTT trace: {arg}")

vals.sort()
n = len(vals)
mid = n // 2
rtt = vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0
print(rtt / 2.0)
PY
}

cell_up_bps=$(calc_avg_bps "$CELL_UL")
cell_dn_bps=$(calc_avg_bps "$CELL_DL")
wifi_up_bps=$(calc_avg_bps "$WIFI_UL")
wifi_dn_bps=$(calc_avg_bps "$WIFI_DL")

CELL_DELAY_BDP=$(delay_for_bdp_ms "$CELL_DELAY") || exit 1
WIFI_DELAY_BDP=$(delay_for_bdp_ms "$WIFI_DELAY") || exit 1

# ---------- avg_bps × delay × factor → BDP(Byte) ----------
calc_bdp() {
  python3 - "$1" "$2" "$3" "$MIN_LINK_QUEUE_BYTES" <<'PY'
import sys, math
bps   = float(sys.argv[1])          # bit/s
delay = float(sys.argv[2])          # ms (RTT/2)
k     = float(sys.argv[3])          # Multiplier
minimum = int(sys.argv[4])
bdp = int(bps * delay * 2 / 8000 * k)  # Byte (Multiply by 2 to convert RTT/2 to RTT)
print(max(bdp, minimum))
PY
}

CELL_UP_BDP=$(calc_bdp "$cell_up_bps" "$CELL_DELAY_BDP" "$BDP_FACTOR")
CELL_DN_BDP=$(calc_bdp "$cell_dn_bps" "$CELL_DELAY_BDP" "$BDP_FACTOR")
WIFI_UP_BDP=$(calc_bdp "$wifi_up_bps" "$WIFI_DELAY_BDP" "$BDP_FACTOR")
WIFI_DN_BDP=$(calc_bdp "$wifi_dn_bps" "$WIFI_DELAY_BDP" "$BDP_FACTOR")

echo -e "\n▶ Cell avg   : $cell_up_bps / $cell_dn_bps bit/s"
echo   "▶ Wi-Fi avg  : $wifi_up_bps / $wifi_dn_bps bit/s"
echo   "▶ BDP factor : $BDP_FACTOR"
echo   "▶ Delays(ms) : wifi $WIFI_DELAY  cell $CELL_DELAY"
echo   "▶ BDP delay  : wifi $WIFI_DELAY_BDP  cell $CELL_DELAY_BDP"
echo   "▶ Loss rate  : wifi $WIFI_LOSS_RATE  cell $CELL_LOSS_RATE"
echo   "▶ Final BDP  : cell $CELL_UP_BDP/$CELL_DN_BDP  wifi $WIFI_UP_BDP/$WIFI_DN_BDP"
echo

# ---------- Select the test script ----------
case "$MODE" in
  qos) TEST_SCRIPT="$EXP_DIR/mahimahi_qos_test.sh" ;;
  qoe) TEST_SCRIPT="$SCRIPT_DIR/mahimahi_qoe_test.sh" ;;
  *)   echo "Error: mode must be qos or qoe"; exit 1 ;;
esac

rm -f "$MPSHELL_STATUS_FILE" "$MPSHELL_READY_FILE"

# ---------- Run mpshell ----------
if [[ "$PARALLEL_RUN" != "1" ]]; then
  rm -f clog.log
  for f in slog.log skeys.log; do : > "$f"; done

  mpshell \
    "$CELL_DELAY" "$CELL_UL" "$CELL_DL" "$CELL_LOSS_RATE" "$CELL_LOSS_RATE" "$CELL_UP_BDP" "$CELL_DN_BDP" \
    "$RUN_LOG_DIR/$index+cell_up.log" "$RUN_LOG_DIR/$index+cell_down.log" \
    "$WIFI_DELAY" "$WIFI_UL" "$WIFI_DL" "$WIFI_LOSS_RATE" "$WIFI_LOSS_RATE" "$WIFI_UP_BDP" "$WIFI_DN_BDP" \
    "$RUN_LOG_DIR/$index+wifi_up.log" "$RUN_LOG_DIR/$index+wifi_down.log" \
    1 "$TEST_SCRIPT" "${CLIENT_ARGS[@]}"
  exit $?
fi

rm -f "$XQC_RUN_DIR/clog.log"

exec 9>"$MPSHELL_LOCK"
flock 9
XQC_MPSHELL_STATUS_FILE="$MPSHELL_STATUS_FILE" setsid mpshell \
  "$CELL_DELAY" "$CELL_UL" "$CELL_DL" "$CELL_LOSS_RATE" "$CELL_LOSS_RATE" "$CELL_UP_BDP" "$CELL_DN_BDP" \
  "$RUN_LOG_DIR/$index+cell_up.log" "$RUN_LOG_DIR/$index+cell_down.log" \
  "$WIFI_DELAY" "$WIFI_UL" "$WIFI_DL" "$WIFI_LOSS_RATE" "$WIFI_LOSS_RATE" "$WIFI_UP_BDP" "$WIFI_DN_BDP" \
  "$RUN_LOG_DIR/$index+wifi_up.log" "$RUN_LOG_DIR/$index+wifi_down.log" \
  1 "$TEST_SCRIPT" "${CLIENT_ARGS[@]}" &
mpshell_pid=$!

startup_status=0
startup_deadline=$((SECONDS + MPSHELL_STARTUP_TIMEOUT_SEC))
while [[ ! -f "$MPSHELL_READY_FILE" ]]; do
  if ! kill -0 "$mpshell_pid" 2>/dev/null; then
    wait "$mpshell_pid"
    startup_status=$?
    [[ "$startup_status" -ne 0 ]] || startup_status=1
    mpshell_pid=""
    break
  fi
  if (( SECONDS >= startup_deadline )); then
    echo "mpshell namespace startup timed out after ${MPSHELL_STARTUP_TIMEOUT_SEC}s" >&2
    cleanup
    wait "$mpshell_pid" >/dev/null 2>&1 || true
    mpshell_pid=""
    startup_status=124
    break
  fi
  sleep 0.05
done

if [[ "$startup_status" -eq 0 ]]; then
  namespace_id=$(sed -n 's/^netns=//p' "$MPSHELL_READY_FILE" | head -n 1)
  server_addr=$(sed -n 's/^server_addr=//p' "$MPSHELL_READY_FILE" | head -n 1)
  if [[ -z "$namespace_id" || "$namespace_id" == "${XQC_HOST_NETNS:-}" ]]; then
    echo "mpshell did not create an isolated network namespace" >&2
    cleanup
    wait "$mpshell_pid" >/dev/null 2>&1 || true
    mpshell_pid=""
    startup_status=125
  elif [[ -z "$server_addr" ]]; then
    echo "mpshell did not report an isolated server address" >&2
    cleanup
    wait "$mpshell_pid" >/dev/null 2>&1 || true
    mpshell_pid=""
    startup_status=125
  else
    echo "mpshell namespace ready: $namespace_id server=$server_addr"
    namespace_key=$(printf "%s" "$namespace_id" |
      sed 's/[^[:alnum:]_.-]/_/g')
    namespace_claim="$MPSHELL_NAMESPACE_DIR/$namespace_key"
    if [[ -f "$namespace_claim" ]]; then
      claim_pid=$(cat "$namespace_claim" 2>/dev/null || echo "")
      if [[ "$claim_pid" =~ ^[0-9]+$ ]] && kill -0 "$claim_pid" 2>/dev/null; then
        echo "network namespace collision: $namespace_id" >&2
        namespace_claim=""
        cleanup
        wait "$mpshell_pid" >/dev/null 2>&1 || true
        mpshell_pid=""
        startup_status=125
      else
        rm -f "$namespace_claim"
      fi
    fi
    if [[ "$startup_status" -eq 0 ]]; then
      printf "%s\n" "$mpshell_pid" > "$namespace_claim"
    fi
  fi
fi
flock -u 9

if [[ "$startup_status" -ne 0 ]]; then
  exit "$startup_status"
fi

while true; do
  if [[ -f "$MPSHELL_STATUS_FILE" ]]; then
    status=$(cat "$MPSHELL_STATUS_FILE" 2>/dev/null || echo 1)
    cleanup
    wait "$mpshell_pid" >/dev/null 2>&1 || true
    mpshell_pid=""
    exit "$status"
  fi

  if [[ ! -d "/proc/$mpshell_pid" ]]; then
    wait "$mpshell_pid"
    status=$?
    mpshell_pid=""
    exit "$status"
  fi

  state=$(awk '{print $3}' "/proc/$mpshell_pid/stat" 2>/dev/null || echo "")
  if [[ "$state" == "Z" ]]; then
    wait "$mpshell_pid"
    status=$?
    mpshell_pid=""
    exit "$status"
  fi

  sleep 0.1
done
