#!/bin/bash
# File: mahimahi_qoe_test.sh
# Run the client inside mpshell, detecting ingress-cell and ingress-wifi automatically
#       Usage: ./tests/mahimahi_qoe_test.sh [client_args...]

set -e

usage() {
  cat <<EOF
Usage: $0 [client_args...]
  player_args   Arguments passed to the player
EOF
  exit 1
}

player_pid=""
RUN_DIR=${XQC_RUN_DIR:?launch via script/run_test.py}
PARALLEL_RUN=${XQC_PARALLEL_RUN:-0}
write_status() {
  if [[ -n "${XQC_MPSHELL_STATUS_FILE:-}" ]]; then
    mkdir -p "$(dirname "$XQC_MPSHELL_STATUS_FILE")"
    printf "%s\n" "$1" > "$XQC_MPSHELL_STATUS_FILE"
  fi
}

cleanup() {
  if [[ "$PARALLEL_RUN" != "1" ]]; then
    sudo pkill -9 -f \
      "(mpshell|demo_client|(^|[ /])player(_debug)?( |$))"
  elif [[ -n "${player_pid:-}" ]]; then
    sudo kill -TERM -- "-$player_pid" 2>/dev/null || true
    sleep 0.2
    sudo kill -KILL -- "-$player_pid" 2>/dev/null || true
  fi
}

trap cleanup EXIT INT TERM

# 3) Detect Mahimahi interface names
cell_iface=$(ip addr | awk -F': ' '/^[0-9]+: ingress-cell/ {print $2; exit}' | sed 's/:.*//')
wifi_iface=$(ip addr | awk -F': ' '/^[0-9]+: ingress-wifi/ {print $2; exit}' | sed 's/:.*//')

if [[ -z "$cell_iface" || -z "$wifi_iface" ]]; then
  echo "Failed to detect isolated mpshell interfaces" >&2
  write_status 1
  exit 1
fi

echo "Detected interfaces: cell=$cell_iface, wifi=$wifi_iface"

# Every concurrent mpshell instance has a distinct host-side peer address.
# Use this run-local address instead of the globally reused 100.64.0.1.
server_addr=$(ip -4 -o addr show dev "$cell_iface" | awk '
  {
    for (i = 1; i <= NF; i++) {
      if ($i == "peer" && i < NF) {
        split($(i + 1), addr, "/")
        print addr[1]
        exit
      }
    }
  }
')
if [[ -z "$server_addr" ]]; then
  server_addr=$(ip -4 route show table all default dev "$cell_iface" | awk '
    $1 == "default" && $2 == "via" {
      print $3
      exit
    }
  ')
fi
if [[ -z "$server_addr" ]]; then
  echo "Failed to detect the mpshell host peer for $cell_iface" >&2
  write_status 1
  exit 1
fi
echo "Isolated server address: $server_addr"

if [[ -n "${XQC_MPSHELL_READY_FILE:-}" ]]; then
  netns_id=$(readlink /proc/self/ns/net)
  if [[ -z "$netns_id" || "$netns_id" == "${XQC_HOST_NETNS:-}" ]]; then
    echo "mpshell network namespace is not isolated" >&2
    write_status 1
    exit 1
  fi
  mkdir -p "$(dirname "$XQC_MPSHELL_READY_FILE")"
  ready_tmp="${XQC_MPSHELL_READY_FILE}.tmp.$$"
  printf "netns=%s\nserver_addr=%s\n" \
    "$netns_id" "$server_addr" > "$ready_tmp"
  mv -f "$ready_tmp" "$XQC_MPSHELL_READY_FILE"
fi

# The player resolves its UDP peer from -U, not -a. Rewrite both options so
# logs and transport behavior agree, while preserving explicitly non-default
# remote addresses.
default_server_addr="100.64.0.1"
original_args=("$@")
client_base_args=()
arg_idx=0
while (( arg_idx < ${#original_args[@]} )); do
  arg="${original_args[$arg_idx]}"
  case "$arg" in
    -a)
      if (( arg_idx + 1 >= ${#original_args[@]} )); then
        echo "Missing value after -a" >&2
        write_status 1
        exit 1
      fi
      value="${original_args[$((arg_idx + 1))]}"
      if [[ "$value" == "$default_server_addr" ]]; then
        value="$server_addr"
      fi
      client_base_args+=("-a" "$value")
      arg_idx=$((arg_idx + 2))
      ;;
    -U)
      if (( arg_idx + 1 >= ${#original_args[@]} )); then
        echo "Missing value after -U" >&2
        write_status 1
        exit 1
      fi
      value="${original_args[$((arg_idx + 1))]}"
      case "$value" in
        *"://$default_server_addr"|\
        *"://$default_server_addr/"*|\
        *"://$default_server_addr:"*)
          value="${value/\/\/$default_server_addr/\/\/$server_addr}"
          ;;
      esac
      client_base_args+=("-U" "$value")
      arg_idx=$((arg_idx + 2))
      ;;
    *)
      client_base_args+=("$arg")
      arg_idx=$((arg_idx + 1))
      ;;
  esac
done

# Check whether interfaces were already supplied with -i
inject_ifaces=true
for arg in "${client_base_args[@]}"; do
  if [[ "$arg" == "-i" ]]; then
    inject_ifaces=false
    break
  fi
done

# Build the final client argument list
if $inject_ifaces; then
  first_path="${XQC_FIRST_PATH:-wifi}"
  if [[ "$first_path" == "cell" ]]; then
    echo "Injecting interfaces into player command (first=cell)"
    CLIENT_ARGS=( -i "$cell_iface" -i "$wifi_iface" "${client_base_args[@]}" )
  else
    echo "Injecting interfaces into player command (first=wifi)"
    CLIENT_ARGS=( -i "$wifi_iface" -i "$cell_iface" "${client_base_args[@]}" )
  fi
else
  CLIENT_ARGS=( "${client_base_args[@]}" )
fi

echo "${CLIENT_ARGS[@]}"

PROJECT_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
PLAYER_BUILD_DIR=${XPLAYER_BUILD_DIR:-$PROJECT_ROOT/build}
[[ "$PLAYER_BUILD_DIR" = /* ]] || PLAYER_BUILD_DIR="$PROJECT_ROOT/$PLAYER_BUILD_DIR"
PLAYER_BIN=${XQC_PLAYER_BIN:-$PLAYER_BUILD_DIR/player/player}
cd "$RUN_DIR"

PLAYER_CMD=( "$PLAYER_BIN" "${CLIENT_ARGS[@]}" )
RESOURCE_METRICS_FILE="${XQC_RESOURCE_METRICS_FILE:-${XQC_CPU_METRICS_FILE:-}}"
if [[ -n "$RESOURCE_METRICS_FILE" ]]; then
  if [[ ! -x /usr/bin/time ]]; then
    echo "Resource measurement requires /usr/bin/time" >&2
    write_status 1
    exit 1
  fi
  mkdir -p "$(dirname "$RESOURCE_METRICS_FILE")"
  rm -f "$RESOURCE_METRICS_FILE"
  PLAYER_CMD=(
    /usr/bin/time
    -f "user_s=%U system_s=%S elapsed_s=%e max_rss_kib=%M"
    -o "$RESOURCE_METRICS_FILE"
    --
    "${PLAYER_CMD[@]}"
  )
fi

SUDO_CMD=( sudo )
FORWARDED_ENV=()
if [[ -n "${XQC_GAMORA_SOCKET:-}" ]]; then
  echo "Using Gamora socket: $XQC_GAMORA_SOCKET"
  FORWARDED_ENV+=( "XQC_GAMORA_SOCKET=$XQC_GAMORA_SOCKET" )
fi
if [[ -n "${XQC_OWD_MEASUREMENT:-}" ]]; then
  echo "OWD measurement diagnostics enabled"
  FORWARDED_ENV+=( "XQC_OWD_MEASUREMENT=$XQC_OWD_MEASUREMENT" )
fi
if (( ${#FORWARDED_ENV[@]} > 0 )); then
  SUDO_CMD+=( env "${FORWARDED_ENV[@]}" )
fi
SUDO_CMD+=( "${PLAYER_CMD[@]}" )

if [[ "$PARALLEL_RUN" != "1" ]]; then
  "${SUDO_CMD[@]}"
  exit $?
fi

setsid "${SUDO_CMD[@]}" &
player_pid=$!
set +e
wait "$player_pid"
status=$?
set -e
player_pid=""
write_status "$status"
exit "$status"
