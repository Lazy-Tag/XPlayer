#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-
"""Unix-socket policy server for the Gamora baseline."""

from __future__ import annotations

import argparse
import os
import signal
import socket
import sys
from typing import Optional

if __package__ is None or __package__ == "":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from gamora_training.gamora_policy import decide, load_policy
else:
    from .gamora_policy import decide, load_policy

from experiments.config import DEFAULT_GAMORA_MODEL

def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser("Gamora policy server")
    ap.add_argument("--socket", default="/tmp/xqc_gamora.sock")
    ap.add_argument("--model", default=str(DEFAULT_GAMORA_MODEL))
    ap.add_argument("--backlog", type=int, default=32)
    return ap.parse_args()


def recv_line(conn: socket.socket) -> str:
    chunks = []
    while True:
        data = conn.recv(4096)
        if not data:
            break
        chunks.append(data)
        if b"\n" in data:
            break
    raw = b"".join(chunks).split(b"\n", 1)[0]
    return raw.decode("utf-8", errors="replace")


def main() -> None:
    args = parse_args()
    sock_path = os.path.abspath(args.socket)
    os.makedirs(os.path.dirname(sock_path), exist_ok=True)
    try:
        os.unlink(sock_path)
    except FileNotFoundError:
        pass

    policy = load_policy(args.model)
    running = True

    def stop(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    srv.listen(args.backlog)
    srv.settimeout(0.2)
    print(f"[GamoraPolicy] listening on {sock_path}", flush=True)
    print(f"[GamoraPolicy] model={'loaded' if policy else 'expert fallback'}",
          flush=True)

    try:
        while running:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                try:
                    raw = recv_line(conn)
                    if not raw:
                        continue
                    out = decide(raw, policy) + "\n"
                except Exception as exc:
                    out = (
                        '{"candidate":0,"rep":0,"source":"server-error",'
                        f'"error":"{type(exc).__name__}"}}\n'
                    )

                try:
                    conn.sendall(out.encode("utf-8"))
                except (BrokenPipeError, ConnectionResetError):
                    # The player may have timed out and fallen back locally.
                    # Keep the policy server alive for subsequent decisions.
                    continue
    finally:
        srv.close()
        try:
            os.unlink(sock_path)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main()
