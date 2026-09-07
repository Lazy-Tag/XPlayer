import os
import pty
import select
import signal
import shutil
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple, Union

from .config import SCRIPT_DIR, SERVER_ARGS, flatten_args
from .parsers import parse_client_output
from paths import player_binary, server_binary


RUNTIME_PROCESS_NAMES = (
    "mpshell",
    "demo_server",
    "player",
    "player_debug",
    "demo_client",
)
SERVER_READY_MARKER = "create ipv6 socket fd:"
SERVER_SUMMARY_MARKER = "avg_allocation_ack_delay:"
SERVER_READY_TIMEOUT_SEC = 1.5
SERVER_SUMMARY_TIMEOUT_SEC = 0.5
SERVER_OUTPUT_TAIL_SIZE = 64 * 1024


class ActiveProcessRegistry:
    """Track parallel client wrappers for targeted interrupt cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processes: Dict[int, subprocess.Popen] = {}

    def register(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._processes[proc.pid] = proc

    def unregister(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._processes.pop(proc.pid, None)

    def terminate_all(self, grace_sec: float = 1.0) -> int:
        with self._lock:
            processes: List[subprocess.Popen] = list(
                self._processes.values())

        active = [proc for proc in processes if proc.poll() is None]
        for proc in active:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

        deadline = time.monotonic() + max(0.0, grace_sec)
        while active and time.monotonic() < deadline:
            active = [proc for proc in active if proc.poll() is None]
            if active:
                time.sleep(0.05)

        for proc in active:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        return len(processes)


def start_client_process(
    cmd,
    slave: int,
    env: Dict[str, str],
    cwd: Optional[str] = None,
) -> subprocess.Popen:
    """Start a client wrapper without access to the caller's terminal."""
    return subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=slave,
        stderr=slave,
        close_fds=True,
        env=env,
        cwd=cwd,
        start_new_session=True,
    )


def terminate_process_group(
    proc: subprocess.Popen,
    grace_sec: float = 1.0,
) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=grace_sec)
    except ProcessLookupError:
        return
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass


class ServerOutputDrainer:
    """Continuously drain server stdout so log volume cannot block the server."""

    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self._chunks = []
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._observed_tail = ""
        self._closed = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        if self.proc.stdout is None:
            with self._condition:
                self._closed = True
                self._condition.notify_all()
            return

        fd = self.proc.stdout.fileno()
        try:
            while True:
                try:
                    data = os.read(fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                text = data.decode(errors="replace")
                with self._condition:
                    self._chunks.append(text)
                    self._observed_tail = (
                        self._observed_tail + text
                    )[-SERVER_OUTPUT_TAIL_SIZE:]
                    self._condition.notify_all()
        finally:
            with self._condition:
                self._closed = True
                self._condition.notify_all()

    def wait_for_text(self, marker: str, timeout: float) -> bool:
        if not marker:
            raise ValueError("server output marker cannot be empty")

        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while marker not in self._observed_tail:
                if self._closed:
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def take(self) -> str:
        with self._lock:
            if not self._chunks:
                return ""
            out = "".join(self._chunks)
            self._chunks.clear()
            return out

    def close(self) -> None:
        self._thread.join(timeout=1)
        if self.proc.stdout is not None:
            self.proc.stdout.close()


def start_demo_server(
    server_args: Optional[Dict[str, str]] = None,
    quiet: bool = False,
    run_dir: Optional[str] = None,
    extra_env: Optional[Dict[str, str]] = None,
) -> Tuple[subprocess.Popen, ServerOutputDrainer]:
    stdbuf = shutil.which("stdbuf") or shutil.which("gstdbuf")
    effective_args = dict(SERVER_ARGS if server_args is None else server_args)
    server_cwd = SCRIPT_DIR
    if run_dir:
        server_cwd = os.path.abspath(run_dir)
        os.makedirs(server_cwd, exist_ok=True)
        effective_args.setdefault("-D", SCRIPT_DIR)
        for name in ("server.key", "server.crt"):
            source = os.path.join(SCRIPT_DIR, name)
            target = os.path.join(server_cwd, name)
            if not os.path.lexists(target):
                os.symlink(source, target)
    server_bin = str(server_binary())
    if not os.access(server_bin, os.X_OK):
        raise RuntimeError(
            f"demo_server executable not found: {server_bin}; "
            "run ./script/validate.sh build first")
    cmd = [server_bin]
    cmd += flatten_args(effective_args)
    if stdbuf:
        cmd = [stdbuf, "-oL", "-eL"] + cmd
    else:
        print("[WARN] stdbuf/gstdbuf is unavailable; using default buffering, which may delay output.")

    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=False,
        preexec_fn=os.setsid,
        cwd=server_cwd,
        env=env,
    )
    drainer = ServerOutputDrainer(proc)
    proc._xqc_output_drainer = drainer

    if not quiet:
        print("[Server up] cmd:", *cmd)
    drainer.wait_for_text(SERVER_READY_MARKER, SERVER_READY_TIMEOUT_SEC)
    if proc.poll() is not None:
        drainer.close()
        output = drainer.take().strip()
        detail = f": {output}" if output else ""
        raise RuntimeError(
            f"demo_server exited during startup with status {proc.returncode}"
            f"{detail}"
        )
    return proc, drainer


def cleanup_runtime_processes() -> None:
    """Best-effort cleanup between experiment runs.

    Each run creates a fresh mpshell namespace, client, and server.  Make the
    boundary explicit so a stuck process from the previous run cannot affect the
    next run.
    """
    try:
        subprocess.run(["bash", "./kill.sh"],
                       stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,
                       check=False,
                       cwd=SCRIPT_DIR)
    except Exception as e:
        print(f"[WARN] cleanup_runtime_processes: Failed to invoke kill.sh: {e}")

    for process_name in RUNTIME_PROCESS_NAMES:
        try:
            subprocess.run(
                ["pkill", "-9", "-x", process_name],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except FileNotFoundError:
            break

    time.sleep(0.3)


def stop_demo_server(proc: subprocess.Popen, isolated: bool = False) -> None:
    if proc is None:
        return
    if not isolated:
        try:
            cleanup_runtime_processes()
        except Exception as e:
            print(f"[WARN] stop_demo_server: Failed to clean up processes: {e}")
        finally:
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            drainer = getattr(proc, "_xqc_output_drainer", None)
            if drainer is not None:
                drainer.close()
        return

    try:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=3)
    except ProcessLookupError:
        pass
    except Exception as e:
        print(f"[WARN] stop_demo_server: Failed to stop the server: {e}")
        try:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    finally:
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        drainer = getattr(proc, "_xqc_output_drainer", None)
        if drainer is not None:
            drainer.close()


def read_server_delta(drainer: ServerOutputDrainer) -> str:
    return drainer.take() if drainer is not None else ""


def wait_for_server_summary(
    drainer: ServerOutputDrainer,
    timeout: float = SERVER_SUMMARY_TIMEOUT_SEC,
) -> bool:
    return (
        drainer is not None
        and drainer.wait_for_text(SERVER_SUMMARY_MARKER, timeout)
    )


def run_shell(cell_up, cell_down, wifi_up, wifi_down,
              wifi_rtt: Union[int, str],
              lte_rtt: Union[int, str],
              test_idx,
              cli_args: Dict[str, str],
              wifi_loss: float, lte_loss: float,
              bdp_factor: int,
              first_path: Optional[str] = None,
              log_path: Optional[str] = None,
              run_dir: Optional[str] = None,
              stream_output: bool = False,
              quiet: bool = False,
              timeout_sec: float = 0.0,
              cancel_event: Optional[threading.Event] = None,
              process_registry: Optional[ActiveProcessRegistry] = None,
              extra_env: Optional[Dict[str, str]] = None,
              player_variant: str = "release"):
    def delay_or_trace_arg(rtt: Union[int, str]) -> str:
        if isinstance(rtt, str) and os.path.isfile(rtt):
            return rtt
        return str(int(rtt) // 2)

    runner_script = os.path.join(SCRIPT_DIR, "network", "run_mpshell.sh")
    cmd = [runner_script,
           cell_up, cell_down, wifi_up, wifi_down,
           str(bdp_factor), "qoe", str(test_idx),
           delay_or_trace_arg(wifi_rtt), delay_or_trace_arg(lte_rtt),
           f"{wifi_loss:g}", f"{lte_loss:g}"] + flatten_args(cli_args)
    if not quiet:
        print("Client →", " ".join(cmd))

    if player_variant not in ("release", "debug"):
        raise ValueError(f"unsupported player variant: {player_variant}")
    player_bin = str(player_binary(player_variant))
    if not os.path.isfile(player_bin) or not os.access(player_bin, os.X_OK):
        raise RuntimeError(
            f"player executable not found: {player_bin}; "
            "run ./script/validate.sh build first"
        )

    master, slave = pty.openpty()
    env = os.environ.copy()
    if first_path in ("wifi", "cell"):
        env["XQC_FIRST_PATH"] = first_path
    if extra_env:
        env.update(extra_env)
    env["XQC_PLAYER_BIN"] = player_bin

    if not run_dir:
        proc = start_client_process(cmd, slave, env, cwd=SCRIPT_DIR)
        os.close(slave)

        buf = []
        log_fp = None
        if log_path:
            try:
                log_fp = open(log_path, "wb")
            except Exception as e:
                print(f"[WARN] Failed to open client log: {e}")

        try:
            while True:
                try:
                    chunk = os.read(master, 1024)
                except OSError:
                    break
                if not chunk:
                    break
                buf.append(chunk)
                if log_fp is not None:
                    try:
                        log_fp.write(chunk)
                    except Exception as e:
                        print(f"[WARN] Failed to write client log: {e}")
                        log_fp.close()
                        log_fp = None
        finally:
            terminate_process_group(proc)
            os.close(master)
            if log_fp is not None:
                log_fp.close()
        return_code = proc.wait()

        text = b"".join(buf).decode(errors="ignore")
        try:
            client_metrics, delay_str, bandwidth_val, buffer_levels = (
                parse_client_output(text)
            )
        except Exception as e:
            if return_code != 0:
                raise RuntimeError(
                    f"client exited with status {return_code}"
                ) from e
            raise
        return (
            client_metrics,
            delay_str,
            bandwidth_val,
            text,
            buffer_levels,
        )

    if run_dir:
        run_dir = os.path.abspath(run_dir)
        os.makedirs(run_dir, exist_ok=True)
        env["XQC_PARALLEL_RUN"] = "1"
        env["XQC_RUN_DIR"] = run_dir
        env["XQC_MPSHELL_TMP_DIR"] = os.path.join(run_dir, "mpshell_tmp")
        env["XQC_MPSHELL_LOG_DIR"] = os.path.join(run_dir, "link_log")
        env["XQC_MPSHELL_STATUS_FILE"] = os.path.join(
            run_dir, "mpshell_status")
        env["XQC_MPSHELL_READY_FILE"] = os.path.join(
            run_dir, "mpshell_ready")
        env["XQC_HOST_NETNS"] = os.readlink("/proc/self/ns/net")
        env["XQC_MPSHELL_NAMESPACE_DIR"] = os.path.join(
            os.path.dirname(run_dir), "active_netns")
        env.setdefault(
            "XQC_MPSHELL_LOCK",
            os.path.join(os.path.dirname(run_dir), "mpshell_start.lock"),
        )
    proc = start_client_process(cmd, slave, env, cwd=SCRIPT_DIR)
    if process_registry is not None:
        process_registry.register(proc)
    os.close(slave)

    buf = []
    log_fp = None
    if log_path:
        try:
            log_fp = open(log_path, "wb")
        except Exception as e:
            print(f"[WARN] Failed to open client log: {e}")

    timed_out = False
    cancelled = False
    deadline = (
        time.monotonic() + timeout_sec
        if timeout_sec and timeout_sec > 0
        else None
    )

    def terminate_client() -> None:
        terminate_process_group(proc, grace_sec=3)

    def consume(chunk: bytes) -> None:
        buf.append(chunk)
        if stream_output:
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        nonlocal log_fp
        if log_fp is not None:
            try:
                log_fp.write(chunk)
                log_fp.flush()
            except Exception as e:
                print(f"[WARN] Failed to write client log: {e}")
                log_fp.close()
                log_fp = None

    try:
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    terminate_client()
                if deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                    terminate_client()

                if proc.poll() is not None:
                    while True:
                        ready, _, _ = select.select([master], [], [], 0)
                        if not ready:
                            break
                        try:
                            chunk = os.read(master, 4096)
                        except OSError:
                            break
                        if not chunk:
                            break
                        consume(chunk)
                    break

                ready, _, _ = select.select([master], [], [], 0.25)
                if not ready:
                    continue
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    continue
                consume(chunk)
        finally:
            if proc.poll() is None:
                terminate_client()
            os.close(master)
            if log_fp is not None:
                log_fp.close()
        return_code = proc.wait()
    finally:
        if process_registry is not None:
            process_registry.unregister(proc)

    text = b"".join(buf).decode(errors="ignore")
    if cancelled:
        raise RuntimeError("client run cancelled")
    if timed_out:
        raise TimeoutError(f"client timed out after {timeout_sec:.1f}s")
    if return_code != 0:
        raise RuntimeError(f"client exited with status {return_code}")

    try:
        client_metrics, delay_str, bandwidth_val, buffer_levels = parse_client_output(text)
    except Exception as e:
        raise
    return client_metrics, delay_str, bandwidth_val, text, buffer_levels
