#!/usr/bin/env bash

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$SCRIPT_DIR" || exit 1

scp ../build/demo/demo_server Huoshan:/home/lazytag/xquic-mptack-test/
scp ../build/player/player Huoshan:/home/lazytag/xquic-mptack-test/
scp network/mahimahi_qoe_test.sh Huoshan:/home/lazytag/xquic-mptack-test/test/
scp network/run_mpshell.sh Huoshan:/home/lazytag/xquic-mptack-test/test/
scp qoe_test.py Huoshan:/home/lazytag/xquic-mptack-test/
scp -r experiments network paths.py Huoshan:/home/lazytag/xquic-mptack-test/
scp /usr/local/bin/mpshell Huoshan:/home/lazytag/xquic-mptack-test/
