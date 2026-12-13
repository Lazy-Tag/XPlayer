#!/usr/bin/env python3
"""Run XPlayer with one job by default and save results under result/."""

import os
import sys
from datetime import datetime
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent
ROOT = SCRIPT.parent

# The serial runner cleans processes by name. Keep its PID tree, forwarding
# and privileged emulator private to this run.
NAMESPACE = r"""
ip link set lo up
sysctl -qw net.ipv4.ip_forward=1
mount -t tmpfs -o mode=1777,nodev tmpfs /tmp
install -d -o root -g root -m 755 /tmp/ae-bin
install -o root -g "$(id -gn "$1")" -m 4750 ./build/mpshell/mpshell /tmp/ae-bin/mpshell
account=$1
shift
# unshare --fork can leave SIGINT and SIGTERM ignored across exec.
# Let tini reap orphaned emulator workers as PID 1 inside the namespace.
exec env --default-signal=INT,TERM tini -- sudo -n -H -u "$account" env \
    PATH="/tmp/ae-bin:$PWD/.venv/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
    PYTHONPATH="$PWD/script" PYTHONDONTWRITEBYTECODE=1 MPLBACKEND=Agg OMP_NUM_THREADS=1 \
    "$PWD/.venv/bin/python" -B -c 'from run_test import run_experiment; run_experiment()' "$@"
"""


def run_experiment():
    import fcntl
    from experiments import qoe

    sys.argv[0] = "./script/run_test.py"
    with (SCRIPT / "run_test.py").open() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("An XPlayer experiment is already running.")
        if not any(a == "--out-dir" or a.startswith("--out-dir=") for a in sys.argv):
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            output = ROOT / "result" / f"stats_{stamp}"
            sys.argv[1:1] = ["--out-dir", str(output)]
            print(f"QoE results: {output}", flush=True)
        qoe.cli()


def main():
    if {"-h", "--help"}.intersection(sys.argv[1:]):
        sys.dont_write_bytecode = True
        from experiments.qoe import parse_args
        parse_args()
        return
    if not Path("/dev/net/tun").is_char_device():
        raise SystemExit("XPlayer requires /dev/net/tun.")
    args = sys.argv[1:]
    for i, value in enumerate(args):
        if value == "--out-dir" and i + 1 < len(args) and not args[i+1].startswith("-"):
            args[i+1] = str(Path(args[i+1]).absolute())
        elif value.startswith("--out-dir="):
            args[i] = "--out-dir=" + str(Path(value.split("=", 1)[1]).absolute())
    os.chdir(ROOT)
    import pwd
    account = pwd.getpwuid(os.getuid()).pw_name
    os.execvp("sudo", [
        "sudo", "-n", "unshare", "--mount", "--net", "--pid", "--fork",
        "--kill-child", "--mount-proc", "/bin/bash", "-euc", NAMESPACE,
        "run_test", account, *args,
    ])


if __name__ == "__main__":
    main()
