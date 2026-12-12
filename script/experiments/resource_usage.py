"""Per-run resource usage: CPU accounting and peak resident memory.

Player peak RSS comes from GNU time. Server/policy RSS is sampled every
100 ms (plus the run boundaries), so short-lived peaks may be missed.
Policy samples are reset for every run, even when the process is reused.
"""

from __future__ import annotations

import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional


GNU_TIME_BIN = "/usr/bin/time"
MEMORY_METRIC_FIELDS = (
    "client_peak_rss_mib", "server_peak_rss_mib", "policy_peak_rss_mib",
)
MEMORY_SAMPLE_INTERVAL_S = 0.1
_GNU_TIME_RE = re.compile(
    r"user_s=(?P<user>[0-9.]+)\s+"
    r"system_s=(?P<system>[0-9.]+)\s+"
    r"elapsed_s=(?P<elapsed>[0-9.]+)"
)
_GNU_TIME_RSS_RE = re.compile(r"\bmax_rss_kib=(\d+)")


def partition_resource_cpus(jobs: int, *, allowed=None,
                            topology_root="/sys/devices/system/cpu"):
    """Equal physical-core budgets; SMT siblings always stay in one case."""
    if jobs < 1:
        raise ValueError("resource jobs must be positive")
    allowed = sorted(os.sched_getaffinity(0) if allowed is None else allowed)
    cores = {}
    for cpu in allowed:
        topology = Path(topology_root) / f"cpu{cpu}" / "topology"
        try:
            key = (int((topology / "physical_package_id").read_text()),
                   int((topology / "core_id").read_text()))
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot determine physical CPU topology for CPU {cpu}") from exc
        cores.setdefault(key, []).append(cpu)
    groups = [cores[key] for key in sorted(cores)]
    per_job = len(groups) // jobs
    # The multithreaded player and its peer need room to execute concurrently.
    if per_job < 2:
        raise ValueError(f"--resource-usage --jobs {jobs} needs at least {2 * jobs} "
                         f"available physical cores; found {len(groups)}")
    return [tuple(cpu for group in groups[i * per_job:(i + 1) * per_job] for cpu in group)
            for i in range(jobs)]


HOST_CPUSET_ROOT = Path("/sys/fs/cgroup/cpuset/xquic_partition")


def host_partition_cpus(jobs):
    """Use administrator-installed fixed slots for resource measurements."""
    if not HOST_CPUSET_ROOT.exists():
        return None
    if not 1 <= jobs <= 8:
        raise ValueError("host CPU partition supports at most 8 jobs")
    result = []
    for i in range(jobs):
        cpus = []
        for part in (HOST_CPUSET_ROOT / f"slot{i}" / "cpuset.cpus").read_text().strip().split(","):
            bounds = [int(value) for value in part.split("-")]
            cpus.extend(range(bounds[0], bounds[-1] + 1))
        result.append(tuple(cpus))
    return result


@contextmanager
def host_worker_cpuset(slot):
    if not HOST_CPUSET_ROOT.exists():
        yield
        return
    tid = str(threading.get_native_id())
    (HOST_CPUSET_ROOT / f"slot{slot}" / "tasks").write_text(tid)
    try:
        yield
    finally:
        (HOST_CPUSET_ROOT / "background" / "tasks").write_text(tid)


@contextmanager
def resource_cpu_affinity(cpus):
    """Bind this worker thread; subprocesses and their new threads inherit it.

    Linux pid=0 targets the calling thread, so concurrent Python workers and
    the main thread keep their own affinity. Restore it when the slot is freed.
    """
    if cpus is None:
        yield
        return
    previous = os.sched_getaffinity(0)
    os.sched_setaffinity(0, cpus)
    try:
        yield
    finally:
        os.sched_setaffinity(0, previous)


@dataclass(frozen=True)
class CpuTimes:
    user_s: float
    system_s: float

    @property
    def total_s(self) -> float:
        return self.user_s + self.system_s

    def delta(self, earlier: "CpuTimes") -> "CpuTimes":
        return CpuTimes(
            user_s=max(0.0, self.user_s - earlier.user_s),
            system_s=max(0.0, self.system_s - earlier.system_s),
        )


@dataclass(frozen=True)
class TimedCommand:
    cpu: CpuTimes
    elapsed_s: float
    max_rss_kib: Optional[float] = None


def _parse_proc_stat(raw: str, clock_ticks: int) -> CpuTimes:
    # The command name is parenthesized and may itself contain spaces.
    close_paren = raw.rfind(")")
    if close_paren < 0:
        raise ValueError("invalid /proc task stat: missing command terminator")
    fields = raw[close_paren + 2:].split()
    if len(fields) <= 12:
        raise ValueError("invalid /proc task stat: missing CPU fields")
    return CpuTimes(
        user_s=float(fields[11]) / clock_ticks,
        system_s=float(fields[12]) / clock_ticks,
    )


def read_process_cpu_times(pid: int) -> CpuTimes:
    """Return process CPU time, including its current and exited threads."""
    clock_ticks = int(os.sysconf("SC_CLK_TCK"))
    try:
        with open(
            f"/proc/{int(pid)}/stat",
            "r",
            encoding="utf-8",
        ) as fh:
            return _parse_proc_stat(fh.read(), clock_ticks)
    except FileNotFoundError as exc:
        raise ProcessLookupError(pid) from exc


def read_process_rss_mib(pid: int) -> float:
    """Read current process RSS, not a lifetime peak or virtual address size."""
    try:
        with open(f"/proc/{int(pid)}/statm", "r", encoding="utf-8") as fh:
            resident_pages = int(fh.read().split()[1])
    except FileNotFoundError as exc:
        raise ProcessLookupError(pid) from exc
    return resident_pages * int(os.sysconf("SC_PAGE_SIZE")) / (1024.0 ** 2)


def read_timed_command(path: str) -> TimedCommand:
    with open(path, "r", encoding="utf-8") as fh:
        raw = fh.read().strip()
    match = _GNU_TIME_RE.search(raw)
    if not match:
        raise ValueError(f"invalid GNU time output in {path}: {raw!r}")
    elapsed_s = float(match.group("elapsed"))
    if elapsed_s <= 0.0:
        raise ValueError(f"non-positive elapsed time in {path}: {elapsed_s}")
    rss_match = _GNU_TIME_RSS_RE.search(raw)
    return TimedCommand(
        cpu=CpuTimes(
            user_s=float(match.group("user")),
            system_s=float(match.group("system")),
        ),
        elapsed_s=elapsed_s,
        max_rss_kib=float(rss_match.group(1)) if rss_match else None,
    )


def build_resource_metrics(
    client: TimedCommand,
    server: CpuTimes,
    policy: Optional[CpuTimes] = None,
) -> Dict[str, float]:
    policy = policy or CpuTimes(0.0, 0.0)
    wall_s = client.elapsed_s

    def usage(cpu_s: float) -> float:
        return 100.0 * cpu_s / wall_s

    total_cpu_s = client.cpu.total_s + server.total_s + policy.total_s
    return {
        "cpu_wall_time_s": wall_s,
        "client_cpu_time_s": client.cpu.total_s,
        "server_cpu_time_s": server.total_s,
        "policy_cpu_time_s": policy.total_s,
        "client_cpu_usage_pct": usage(client.cpu.total_s),
        "server_cpu_usage_pct": usage(server.total_s),
        "policy_cpu_usage_pct": usage(policy.total_s),
        "total_cpu_usage_pct": usage(total_cpu_s),
        # Old raw CPU files remain readable, with memory explicitly unknown.
        "client_peak_rss_mib": (
            client.max_rss_kib / 1024.0
            if client.max_rss_kib is not None else float("nan")
        ),
    }


class ResourceUsageRecorder:
    """Bracket one client run while sampling long-lived peer processes."""

    def __init__(self, server_pid: int, policy_pid: Optional[int] = None):
        self.server_pid = int(server_pid)
        self.policy_pid = int(policy_pid) if policy_pid is not None else None
        self.started_at = time.monotonic()
        self.server_start = read_process_cpu_times(self.server_pid)
        self.policy_start = (
            read_process_cpu_times(self.policy_pid)
            if self.policy_pid is not None
            else None
        )
        self._rss_peaks = {"server": 0.0, "policy": 0.0}
        self._sample_error: Optional[Exception] = None
        self._stop = threading.Event()
        self._sample_memory()
        self._thread = threading.Thread(
            target=self._sample_loop, name="qoe-memory-sampler", daemon=True)
        self._thread.start()

    def _sample_memory(self) -> None:
        for name, pid in (("server", self.server_pid), ("policy", self.policy_pid)):
            if pid is not None:
                self._rss_peaks[name] = max(
                    self._rss_peaks[name], read_process_rss_mib(pid))

    def _sample_loop(self) -> None:
        while not self._stop.wait(MEMORY_SAMPLE_INTERVAL_S):
            try:
                self._sample_memory()
            except Exception as exc:
                # Propagate sampling failures at finish instead of silently
                # emitting a partial measurement from a background thread.
                self._sample_error = exc
                return

    def close(self) -> None:
        """Stop the sampler, including on failed client runs; safe to repeat."""
        self._stop.set()
        self._thread.join()

    def finish(self, client_time_path: str) -> Dict[str, float]:
        self.close()
        if self._sample_error is not None:
            raise RuntimeError("per-run RSS sampling failed") from self._sample_error
        self._sample_memory()
        server = read_process_cpu_times(self.server_pid).delta(
            self.server_start)
        policy = None
        if self.policy_pid is not None and self.policy_start is not None:
            policy = read_process_cpu_times(self.policy_pid).delta(
                self.policy_start)
        metrics = build_resource_metrics(
            read_timed_command(client_time_path), server, policy)
        metrics["cpu_measurement_time_s"] = max(
            0.0, time.monotonic() - self.started_at)
        metrics["server_peak_rss_mib"] = self._rss_peaks["server"]
        # Zero denotes no policy process for non-Gamora configurations.
        metrics["policy_peak_rss_mib"] = self._rss_peaks["policy"]
        return metrics
