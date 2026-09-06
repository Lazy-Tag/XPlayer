import argparse, os, random, statistics, bisect
from typing import List, Tuple
from qos_test import read_rtt_file, make_pair_key, is_up, is_down   # 直接复用已有函数

# ────────────────────────────── 工具函数 ──────────────────────────────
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

# ───────────────────────────────── 主流程 ─────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace_dir")
    ap.add_argument("--max-seed", type=int, default=1_000_000,
                    help="遍历 0..max_seed-1 的种子 (若过大可改成抽样)")
    ap.add_argument("--stride", type=int, default=1,
                    help="步长>1 则相当于抽样：只看 0,stride,2*stride,... 的种子")
    args = ap.parse_args()

    wifi_rtts = read_rtt_file(os.path.join(args.trace_dir, "wifi_rtt"))
    lte_rtts  = read_rtt_file(os.path.join(args.trace_dir, "lte_rtt"))
    wifi_files, lte_pairs = collect_traces(args.trace_dir)
    n_pairs = len(wifi_files) * len(lte_pairs)
    if n_pairs == 0:
        raise RuntimeError("No WiFi/LTE traces found")

    # ───── 第一遍：收集所有 avg_rtt 值 ─────
    avgs: List[float] = []
    for s in range(0, args.max_seed, args.stride):
        res = avg_rtt_for_seed(s, wifi_rtts, lte_rtts, n_pairs)
        avgs.append(res)

    # 计算 95-th 百分位阈值
    avgs_sorted = sorted(avgs)
    k95 = int(len(avgs_sorted) * 0.95)            # 向下取整
    p95_value = avgs_sorted[k95]

    # ───── 第二遍：找最贴近 P95 的种子 ─────
    best_seed, best_delta, best_avg = None, float("inf"), None
    for idx, s in enumerate(range(0, args.max_seed, args.stride)):
        delta = avgs[idx] - p95_value
        if delta >= 0 and delta < best_delta:     # 既 >= P95 又最接近
            best_seed, best_delta, best_avg = s, delta, avgs[idx]
            if delta == 0:                        # 已经刚好相等，可提前结束
                break

    print(f"P95 阈值 ≈ {p95_value:.2f} ms (基于 {len(avgs)} 颗种子)")
    print(f"候选种子: {best_seed}")
    print(f"该种子平均 RTT: {best_avg:.2f} ms  (超阈值 {best_delta:.2f})")

    print("\n在主脚本中使用:")
    print(f"  python3 qos_test.py {args.trace_dir} --seed {best_seed}")

if __name__ == "__main__":
    main()