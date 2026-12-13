#!/usr/bin/env bash
# Set up the Linux testbed without installing privileged project binaries globally.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
ROOT=$PWD
apt=1
submodules=1
media=1
smoke=0
for option in "$@"; do
    case "$option" in
        --skip-submodules) submodules=0 ;;
        --skip-apt) apt=0 ;;
        --skip-media) media=0 ;;
        --smoke-test) smoke=1 ;;
        -h|--help)
            echo "Usage: ./install.sh [--skip-apt] [--skip-submodules] [--skip-media] [--smoke-test]"
            echo "Set PYTHON to a Python 3.10-3.12 executable and XPLAYER_BUILD_JOBS to the build parallelism."
            echo "The optional smoke test runs Amphi on one trace pair."
            exit 0 ;;
        *) echo "Unknown option: $option" >&2; exit 2 ;;
    esac
done

fail() { echo "Install failed: $*" >&2; exit 1; }
[[ $(uname -s) == Linux ]] || fail "XPlayer requires Linux."
export PATH="$PATH:/usr/sbin:/sbin"
export XPLAYER_BUILD_JOBS=${XPLAYER_BUILD_JOBS:-2}
[[ "$XPLAYER_BUILD_JOBS" =~ ^[1-9][0-9]*$ ]] || fail "Invalid XPLAYER_BUILD_JOBS."
export XPLAYER_BUILD_DIR="$ROOT/build"
export XPLAYER_PYTHON="$ROOT/.venv/bin/python"
export PYTHONDONTWRITEBYTECODE=1
export PIP_DISABLE_PIP_VERSION_CHECK=1

if (( apt )); then
    command -v apt-get >/dev/null || fail "Install system dependencies first and use --skip-apt."
    packages=(build-essential ca-certificates cmake git libevent-dev
              libxml2-dev libcunit1-dev libssl-dev openssl python3 python3-venv
              protobuf-compiler libprotobuf-dev iproute2 iptables util-linux procps time sudo tini)
    # Some Debian/Ubuntu images provide pkg-config via pkgconf.
    if ! command -v pkg-config >/dev/null && ! command -v pkgconf >/dev/null; then
        packages+=(pkg-config)
    fi
    if (( media )); then packages+=(ffmpeg curl); fi
    missing=()
    for pkg in "${packages[@]}"; do
        if [[ $(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null || :) != installed ]]; then
            missing+=("$pkg")
        fi
    done
    if (( ${#missing[@]} )); then
        admin=()
        if (( EUID != 0 )); then admin=(sudo); fi
        "${admin[@]}" apt-get update
        "${admin[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y \
            --no-install-recommends --no-remove "${missing[@]}"
    fi
fi
for cmd in git cmake c++ protoc ip iptables flock openssl tini; do
    command -v "$cmd" >/dev/null || fail "Missing program: $cmd"
done
if (( media )); then
    command -v ffmpeg >/dev/null && command -v curl >/dev/null || fail "Install ffmpeg and curl for media preparation."
fi

# Use the same lock as run_test.py while replacing experiment binaries.
exec 9<script/run_test.py
flock -n 9 || fail "An experiment or installation is already running."
echo "[1/5] Initializing pinned dependencies"
if (( submodules )); then
    git submodule sync --recursive
    git submodule update --init --recursive
fi
for input in xquic/CMakeLists.txt xquic/third_party/boringssl/CMakeLists.txt \
             mpshell/mpshell.cc short-video_streaming_trace_set/trace_set/wifi/00.down; do
    [[ -f "third_party/$input" ]] || fail "Missing third_party/$input. Run git submodule update --init --recursive before building."
done

echo "[2/5] Preparing Python packages"
if [[ ! -x "$XPLAYER_PYTHON" ]]; then
    "${PYTHON:-python3}" -m venv .venv
fi
"$XPLAYER_PYTHON" -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,12) else "Use Python 3.10 through 3.12")'
"$XPLAYER_PYTHON" -m pip install --timeout 90 --retries 4 -r requirements.txt
"$XPLAYER_PYTHON" -m pip check

echo "[3/5] Building mpshell"
# Build only the emulator, not the separate Apache record/replay tools.
mp="$ROOT/build/mpshell"
mkdir -p "$mp"
(
    cd third_party/mpshell
    printf '#define IP "%s"\n#define IPTABLES "%s"\n' "$(command -v ip)" "$(command -v iptables)" > "$mp/config.h"
    protoc -I protobufs --cpp_out="$mp" protobufs/http_record.proto
    "${CXX:-c++}" -std=c++17 -O2 -pthread -I"$mp" -I. \
        ezio.cc netdevice.cc timestamp.cc child_process.cc signalfd.cc \
        socket.cc address.cc system_runner.cc nat.cc util.cc dns_proxy.cc \
        get_address.cc poller.cc bytestream_queue.cc cell_queue.cc delay_queue.cc \
        ferry.cc packetshell.cc mpshell.cc rate_delay_queue.cc -lrt -o "$mp/mpshell"
)

echo "[4/5] Building BoringSSL, XPlayer and the server"
cmake -S third_party/xquic/third_party/boringssl -B build/boringssl \
    -DBUILD_SHARED_LIBS=OFF -DCMAKE_C_FLAGS=-fPIC -DCMAKE_CXX_FLAGS=-fPIC
cmake --build build/boringssl --target ssl crypto --parallel "$XPLAYER_BUILD_JOBS"
./script/tests/validate.sh test

if (( media )); then
    echo "[5/5] Preparing default video from the original source"
    ./script/experiments/prepare_media.py
fi
exec 9<&-
if (( smoke )); then
    [[ -c /dev/net/tun ]] || fail "Enable /dev/net/tun to run experiments."
    sudo -n true || fail "The launcher requires non-interactive sudo."
    mkdir -p "$ROOT/result"
    output=$(mktemp -d "$ROOT/result/stats_$(date +%Y%m%d_%H%M%S)_XXXXXX")
    echo "QoE results: $output"
    ./script/run_test.py -m 0 --only-group 1 --out-dir "$output"
    "$XPLAYER_PYTHON" - "$output" <<'CHECK'
import csv
from pathlib import Path
import sys

for name in ("qoe", "transport", "waste_rate", "others"):
    path = Path(sys.argv[1]) / (name + ".csv")
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 1 or rows[0]["test_name"] != "Amphi" or rows[0]["group"] != "1":
        raise SystemExit(f"Unexpected smoke test output in {path}")
print("Installation and playback smoke test passed.")
CHECK
else
    echo "Installation complete. Run ./script/run_test.py -m 0 --only-group 1 to test playback."
fi
