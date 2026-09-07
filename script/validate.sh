#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
LEVEL=${1:-test}
case "$LEVEL" in
    build|test|protocol) ;;
    *) echo "usage: $0 [build|test|protocol]" >&2; exit 2 ;;
esac
if (( $# > 1 )); then
    echo "usage: $0 [build|test|protocol]" >&2
    exit 2
fi

BUILD_DIR=${XPLAYER_BUILD_DIR:-$ROOT_DIR/build}
[[ "$BUILD_DIR" = /* ]] || BUILD_DIR="$ROOT_DIR/$BUILD_DIR"
XQUIC_DIR="$ROOT_DIR/third_party/xquic"
if [[ ! -f "$XQUIC_DIR/CMakeLists.txt" ]]; then
    echo "XQUIC submodule missing: $XQUIC_DIR" >&2
    echo "See README.md for anonymous dependency download instructions." >&2
    exit 1
fi
SSL_TYPE=${XQC_SSL_TYPE:-boringssl}
SSL_PATH=${XQC_SSL_PATH:-$ROOT_DIR/third_party/xquic/third_party/boringssl}
SSL_INCLUDE=${XQC_SSL_INCLUDE:-$SSL_PATH/include}
SSL_LIBS=${XQC_SSL_LIBS:-$SSL_PATH/build/libssl.a;$SSL_PATH/build/libcrypto.a}
JOBS=${XPLAYER_BUILD_JOBS:-4}
XQUIC_TESTS=${XPLAYER_XQUIC_TESTS:-ON}
[[ "$LEVEL" != protocol ]] || XQUIC_TESTS=ON
mkdir -p "$BUILD_DIR/artifacts"
LOG_FILE="$BUILD_DIR/artifacts/$LEVEL.log"
exec > >(tee "$LOG_FILE") 2>&1

HEADER="$XQUIC_DIR/include/xquic/xqc_configure.h"
BACKUP="$BUILD_DIR/artifacts/xqc_configure.h.before-validation"
cp -p "$HEADER" "$BACKUP"
trap 'cp -p "$BACKUP" "$HEADER"' EXIT

cmake -S "$ROOT_DIR" -B "$BUILD_DIR" \
    -UAPP_DEPEND_LIBS -UCUTEST_DEPEND_LIBS -UGETOPT_SOURCES \
    -DCMAKE_BUILD_TYPE="${XPLAYER_BUILD_TYPE:-Debug}" \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DBUILD_TESTING=ON -DXQC_ENABLE_TESTING="$XQUIC_TESTS" \
    -DGCOV=on -DSSL_TYPE="$SSL_TYPE" -DSSL_PATH="$SSL_PATH" \
    -DSSL_INC_PATH="$SSL_INCLUDE" -DSSL_LIB_PATH="$SSL_LIBS" \
    -DXQC_ENABLE_BBR2=ON -DXQC_ENABLE_COPA=ON -DXQC_ENABLE_RENO=ON \
    -DXQC_ENABLE_UNLIMITED=ON -DXQC_COMPAT_DUPLICATE=ON \
    -DXQC_PRINT_SECRET=ON -DXQC_ENABLE_EVENT_LOG=ON \
    -DXQC_ENABLE_MOQ=OFF -DXQC_ENABLE_FEC=OFF \
    -DXQC_ENABLE_XOR=OFF -DXQC_ENABLE_RSC=OFF -DXQC_ENABLE_PKM=OFF \
    -DXQC_SUPPORT_SENDMMSG_BUILD="$(if [[ $(uname -s) = Linux ]]; then echo ON; else echo OFF; fi)"
cmake --build "$BUILD_DIR" --parallel "$JOBS"
if [[ ! -f "$BUILD_DIR/server.key" || ! -f "$BUILD_DIR/server.crt" ]]; then
    openssl req -newkey rsa:2048 -x509 -nodes \
        -keyout "$BUILD_DIR/server.key" -out "$BUILD_DIR/server.crt" \
        -subj /CN=test.xquic.com -days 1
fi
for name in server.key server.crt; do
    if [[ ! -e "$ROOT_DIR/script/$name" && ! -L "$ROOT_DIR/script/$name" ]]; then
        ln -s "$BUILD_DIR/$name" "$ROOT_DIR/script/$name"
    fi
done
[[ "$LEVEL" != build ]] || exit 0

if [[ "$LEVEL" = protocol ]]; then
    ctest --test-dir "$BUILD_DIR" --output-on-failure -V -R '^run_tests$'
else
    ctest --test-dir "$BUILD_DIR" --output-on-failure -L xplayer
    PYTHON=${XPLAYER_PYTHON:-$ROOT_DIR/script/.venv/bin/python}
    if [[ -z "${XPLAYER_PYTHON:-}" && ! -x "$PYTHON" ]]; then
        PYTHON=python3
    fi
    if ! command -v "$PYTHON" >/dev/null 2>&1; then
        echo "Python executable not found: $PYTHON" >&2
        exit 1
    fi
    "$PYTHON" -B -m unittest discover -s "$ROOT_DIR/script/tests" \
        -t "$ROOT_DIR/script" -p 'test_*.py'
fi
