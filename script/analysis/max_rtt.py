import argparse, os, random, statistics, bisect
from typing import List, Tuple
from qos_test import read_rtt_file, make_pair_key, is_up, is_down   # Reuse existing helpers

# ────────────────────────────── Helper functions ──────────────────────────────
def collect_traces(root: str) -> Tuple[List[str], List[Tuple[str, str]]]:
    wifi_dir, lte_dir = os.path.join(root, 'wifi'), os.path.join(root, 'lte')

    wifi_files = sorted(os.path.join(wifi_dir, f)
                        for f in os.listdir(wifi_dir)
                        if os.path.isfile(os.path.join(wifi_dir, f)))

    groups = {}
    for f in os.listdir(lte_dir):
        if os.path.isfile(os.path.join(lte_dir, f)):
            groups.setdefault(make_pair_key(f), []).append(f)
    lte_pairs = [(os.path.join(lte_dir, up), os.path.join(lte_dir, dn))
                 for lst in groups.values()
                 for up in lst if is_up(up)
                 for dn in lst if is_down(dn)]
    return wifi_files, lte_pairs

def avg_rtt_for_seed(seed: int,
                     wifi_rtts: List[int],
                     lte_rtts: List[int],
                     n_pairs: int) -> float:
    rng = random.Random(seed)
    total = 0.0
    for _ in range(n_pairs):
        p = rng.random()
        w = wifi_rtts[int(p * (len(wifi_rtts) - 1))]
        l = lte_rtts [int(p * (len(lte_rtts)  - 1))]
        total += (w + l) / 2
    return total / n_pairs

# ───────────────────────────────── Main routine ─────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace_dir")
    ap.add_argument("--max-seed", type=int, default=1_000_000,
                    help="Search seeds from 0 to max_seed-1; use a stride to sample large ranges")
    ap.add_argument("--stride", type=int, default=1,
                    help="A stride greater than 1 samples seeds 0,stride,2*stride,...")
    args = ap.parse_args()

    wifi_rtts = read_rtt_file(os.path.join(args.trace_dir, "wifi_rtt"))
    lte_rtts  = read_rtt_file(os.path.join(args.trace_dir, "lte_rtt"))
    wifi_files, lte_pairs = collect_traces(args.trace_dir)
    n_pairs = len(wifi_files) * len(lte_pairs)
    if n_pairs == 0:
        raise RuntimeError("No WiFi/LTE traces found")

    # ───── First pass: collect all avg_rtt values ─────
    avgs: List[float] = []
    for s in range(0, args.max_seed, args.stride):
        res = avg_rtt_for_seed(s, wifi_rtts, lte_rtts, n_pairs)
        avgs.append(res)

    # Compute the 95th-percentile threshold
    avgs_sorted = sorted(avgs)
    k95 = int(len(avgs_sorted) * 0.95)            # Round down
    p95_value = avgs_sorted[k95]

    # ───── Second pass: find the seed closest to P95 ─────
    best_seed, best_delta, best_avg = None, float("inf"), None
    for idx, s in enumerate(range(0, args.max_seed, args.stride)):
        delta = avgs[idx] - p95_value
        if delta >= 0 and delta < best_delta:     # Closest value at or above P95
            best_seed, best_delta, best_avg = s, delta, avgs[idx]
            if delta == 0:                        # Stop early on an exact match
                break

    print(f"P95 threshold: approximately {p95_value:.2f} ms (from {len(avgs)} seeds)")
    print(f"Candidate seed: {best_seed}")
    print(f"Mean RTT for this seed: {best_avg:.2f} ms  (Above threshold by {best_delta:.2f})")

    print("\nUse in the main script:")
    print(f"  python3 qos_test.py {args.trace_dir} --seed {best_seed}")

if __name__ == "__main__":
    main()