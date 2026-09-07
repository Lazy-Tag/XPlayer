#!/usr/bin/env bash
# File: nload.sh
#
# Usage: ./nload.sh <wifi|lte>
# Description:
#   * wifi : Monitor the first interface whose name starts with "cw-wifi"
#   * lte  : Monitor the first interface starting with "cw-cell" ("lte" and "cell" are aliases)
#
# Features:
#   * If the monitored interface disappears or is renamed, search again within one second
#     and switch to a matching interface to resume nload monitoring.
#   * If no matching interface exists, retry every second until one appears.
#
# Dependencies:
#   * nload
#   * ip (from iproute2)

set -euo pipefail

###############################################################################
# Argument validation
###############################################################################
if [[ $# -ne 1 ]]; then
    echo "Usage: $0 <wifi|lte>"
    exit 1
fi

mode="$1"
case "$mode" in
    wifi)  pattern='cw-wifi' ;;
    lte|cell) pattern='cw-cell' ;;
    *)
        echo "Invalid mode \"$mode\". Please use \"wifi\" or \"lte\"."
        exit 1
        ;;
esac

###############################################################################
# Helper functions
###############################################################################
# Find the first interface matching the pattern in ip link output
find_iface() {
    ip -o link show | awk -v pat="$pattern" -F': ' '$2 ~ "^"pat {print $2; exit}'
}

# Check that nload is installed
if ! command -v nload >/dev/null 2>&1; then
    echo "Error: nload not found in PATH"
    exit 1
fi

###############################################################################
# Main loop: monitor with nload and reconnect when the interface changes
###############################################################################
echo "Monitoring pattern: $pattern (mode=$mode)"
while true; do
    iface=$(find_iface || true)

    if [[ -z "$iface" ]]; then
        printf "[%(%F %T)T] No interface matching \"%s\". Waiting...\n" -1 "$pattern"
        sleep 1
        continue
    fi

    printf "[%(%F %T)T] Using interface: %s\n" -1 "$iface"

    # Start nload in the background and monitor the interface's existence
    nload -t 100 "$iface" &
    nload_pid=$!

    # Leave the monitoring loop if the interface disappears or nload exits
    while kill -0 "$nload_pid" 2>/dev/null; do
        # Does the interface still exist?
        if ! ip link show "$iface" &>/dev/null; then
            printf "\n[%(%F %T)T] Interface %s disappeared. Re-detecting...\n" -1 "$iface"
            kill "$nload_pid" 2>/dev/null || true
            wait "$nload_pid" 2>/dev/null || true
            break
        fi
        sleep 1
    done

    # Handle nload exiting after Ctrl-C
    if ! ip link show "$iface" &>/dev/null && ! kill -0 "$nload_pid" 2>/dev/null; then
        # Retry after the interface disappears by continuing the outer loop
        continue
    else
        # After Ctrl-C exits nload, another Ctrl-C exits this script
        trap "exit 0" INT
        printf "\n[%(%F %T)T] nload exited. Hit Ctrl-C again to quit script, or wait to reconnect...\n" -1
        sleep 1
    fi
done
