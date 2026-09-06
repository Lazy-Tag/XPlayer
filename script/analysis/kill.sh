#!/usr/bin/env bash

set -u

process_names=(mpshell demo_server player player_debug demo_client)

if ! sudo -n true 2>/dev/null; then
    echo "kill.sh requires non-interactive sudo" >&2
    exit 1
fi

for process_name in "${process_names[@]}"; do
    sudo -n pkill -TERM -x -- "$process_name" 2>/dev/null || true
done

sleep 0.2

for process_name in "${process_names[@]}"; do
    sudo -n pkill -KILL -x -- "$process_name" 2>/dev/null || true
done
