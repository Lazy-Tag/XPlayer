#!/usr/bin/env bash
set -euo pipefail
cd /XPlayer

case "${1:-}" in
    prepare) shift; exec ./script/experiments/prepare_media.py "$@" ;;
    ./script/run_test.py) shift ;;
    -*) ;;
    *) exec "$@" ;;
esac

for option in "$@"; do
    case "$option" in
        -h|--help) exec ./script/run_test.py "$@" ;;
    esac
done

if [[ ! -c /dev/net/tun ]]; then
    echo "Missing /dev/net/tun. See docs/docker.md for the experiment runtime options." >&2
    exit 1
fi
./script/experiments/prepare_media.py
if ! message=$(openssl req -newkey rsa:2048 -x509 -nodes -days 1 \
    -subj /CN=test.xquic.com -keyout build/server.key -out build/server.crt 2>&1); then
    printf '%s\n' "$message" >&2
    exit 1
fi
exec ./script/run_test.py "$@"
