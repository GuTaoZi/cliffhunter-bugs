#!/usr/bin/env python3
"""Print the numbers a reproduction record quotes, from one raw/ directory: the quiet-gate readings, the per-call latency of the
target function in every calls-*.json, the head of every perf-*.txt, and the CPU and peak RSS of the profiling steps.

    summarize.py RAW_DIR
"""
import glob, json, os, sys
raw = sys.argv[1]
rows = [json.loads(l) for l in open(raw + "/runs.jsonl")] if os.path.exists(raw + "/runs.jsonl") else []
def mx(k, f=lambda r: r): return max((f(r).get(k, 0) for r in rows if f(r)), default=0)
if rows:
    print(f"runs {len(rows)}; gate before each run: CPUs 0-15 mean busy max {mx('cpus0_15_mean', lambda r: r.get('quiet', {})):.2f}%, CPUs 24-39 mean busy max {mx('cpus24_39_mean', lambda r: r.get('quiet', {})):.2f}%; "
          f"load1 at the gate {min(r.get('quiet', {}).get('load1', 0) for r in rows):.2f}-{mx('load1', lambda r: r.get('quiet', {})):.2f}; "
          f"CPUs 0-15 busy during the runs: mean of means {sum(r.get('wrk', r).get('cpus0_15_busy_mean', 0) for r in rows) / len(rows):.2f}%, worst single CPU {max(r.get('wrk', r).get('cpus0_15_busy_max', 0) for r in rows):.1f}%; "
          f"first run {min(r.get('quiet', {}).get('t', '') for r in rows)}, last {max(r.get('quiet', {}).get('t', '') for r in rows)}")
print("\n== per-call latency of the target (microseconds)")
print("file                                  target                              calls      mean     CV      p50      p99      max | loop count mean p50 p99 max | Pearson Spearman ns/iter")
for f in sorted(glob.glob(raw + "/calls-*.json")):
    if "-resources" in f or "-sample" in f: continue
    d = json.load(open(f)); t = d.get("target")
    if not t: continue
    s = d["functions"][t]; b = d["bb"]
    print(f"{os.path.basename(f)[:36]:36s}  {t[:34]:34s} {s['count']:9d} {s['mean']:9.2f} {s['cv']:6.2f} {s['p50']:8.2f} {s['p99']:8.1f} {s['max']:8.1f} | {b['mean']:9.1f} {b['p50']:6.0f} {b['p99']:7.0f} {b['max']:8.0f} | {d['pearson']:.3f} {d['spearman']:.3f} {d['us_per_bb_slope'] * 1000:.1f} | trimmed ({d.get('trim', {}).get('dropped', '-')} slowest dropped): CV {d.get('trim', {}).get('cv', float('nan')):.2f} Pearson {d.get('trim', {}).get('pearson', float('nan')):.3f}")
print("\n== perf (head of each profile)")
for f in sorted(glob.glob(raw + "/perf-*.txt")):
    L = open(f).read().splitlines(); print("--", os.path.basename(f)); print("\n".join(L[:6])); print("\n".join(l for l in L if ": self" in l)[:400])
    st = [l for l in L if "<-" in l][:1]; print("\n".join(x[:260] for x in st))
print("\n== resources of the profiling steps (CPU s over the window, peak worker RSS MB, 1-min load at the gate)")
for f in sorted(glob.glob(raw + "/perf-*.json") + glob.glob(raw + "/calls-*-resources.json")):
    d = json.load(open(f))
    if "server_cpu_s" in d: print(f"{os.path.basename(f)[:40]:40s} cpu {d['server_cpu_s']:.1f} s in {d.get('window_s', '?')} s, peak RSS {d.get('worker_hwm_kb_max', 0) / 1024:.1f} MB, gate {d.get('quiet', {}).get('t', '')} CPUs0-15 {d.get('quiet', {}).get('cpus0_15_mean', 0):.2f}%")
    elif "cpu_s" in d: print(f"{os.path.basename(f)[:40]:40s} wall {d['wall_s']:.2f} s, cpu {d['cpu_s']:.2f} s, peak RSS {d['peak_rss_kb'] / 1024:.0f} MB, gate {d.get('quiet', {}).get('t', '')}")
