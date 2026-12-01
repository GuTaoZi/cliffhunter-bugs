"""Helpers shared by the nginx reproductions: process control and /proc accounting (CPU seconds, peak RSS), wrk runs
with CPU pinning, perf profiles, and the per-call latency analysis of calls_shim.c logs.

CPUs: nginx on 24-31, wrk on 32-35, the backend on 36-39; CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS change them
(tools/reproduce/cpuset.py). In the records, the keys cpus24_39_* and cpus0_15_* hold the busy share of our CPUs and of their
hyper-thread siblings (24-39 and 0-15 by default)."""
import os
import bisect, collections, glob, json, os, random, re, signal, struct, subprocess, sys, time, urllib.request, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import cpuset
WORK = os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs")) + "/nginx-repro"
CLK = os.sysconf("SC_CLK_TCK")
PROXY_CPUS = cpuset.get("CLIFF_SUT_CPUS", "24-31")
LOAD_CPUS = cpuset.get("CLIFF_LOAD_CPUS", "32-35")
BACKEND_CPUS = cpuset.get("CLIFF_BACKEND_CPUS", "36-39")
OWN_CPUS = sorted(set(cpuset.parse(PROXY_CPUS) + cpuset.parse(LOAD_CPUS) + cpuset.parse(BACKEND_CPUS)))     # 24-39 by default
SIB_CPUS = cpuset.siblings(OWN_CPUS)                                                                         # 0-15 by default
PROXY_WORKERS = len(cpuset.parse(PROXY_CPUS))       # one nginx worker per CPU: 8 by default
ONE_CPU = str(cpuset.parse(PROXY_CPUS)[0])          # the one CPU of the single-process workloads (nginx -t)
RAW_OVERRIDE = os.environ.get("CLIFF_RAW")          # a directory for the raw output instead of the bug's recorded data

def loadavg(): return float(open("/proc/loadavg").read().split()[0])
def cpu_times():
    d = {}
    for l in open("/proc/stat"):
        if l.startswith("cpu") and l[3].isdigit():
            f = l.split(); v = list(map(int, f[1:9])); d[int(f[0][3:])] = (v[0] + v[1] + v[2] + v[5] + v[6] + v[7], sum(v))
    return d
def busy_pct(a, b, cpus):
    return {c: (100.0 * (b[c][0] - a[c][0]) / (b[c][1] - a[c][1]) if b[c][1] > a[c][1] else 0.0) for c in cpus}
QUIET = {}
def wait_quiet(maxb=5.0, window=3.0, timeout=7200):
    """Wait until our CPUs (24-39 by default) and their hyper-thread siblings (0-15) are each under maxb% busy on average over a
    window; called with our own processes stopped. The reading is kept in QUIET."""
    cpuset.check(("CLIFF_SUT_CPUS", PROXY_CPUS), ("CLIFF_LOAD_CPUS", LOAD_CPUS), ("CLIFF_BACKEND_CPUS", BACKEND_CPUS))
    t = time.time()
    while True:
        a = cpu_times(); time.sleep(window); b = cpu_times()
        x, y = busy_pct(a, b, SIB_CPUS), busy_pct(a, b, OWN_CPUS)
        QUIET.clear(); QUIET.update(t=time.strftime("%H:%M:%S"), cpus0_15_mean=sum(x.values()) / max(len(x), 1), cpus0_15_max=max(x.values(), default=0.0),
                                    cpus24_39_mean=sum(y.values()) / max(len(y), 1), cpus24_39_max=max(y.values(), default=0.0), load1=loadavg())
        if (QUIET["cpus0_15_mean"] < maxb and QUIET["cpus24_39_mean"] < maxb) or time.time() - t > timeout: return dict(QUIET)
def wait_load(maxl=4.0, timeout=1800):
    wait_quiet(); return loadavg()
def children(pid):
    try: return [int(x) for x in open(f"/proc/{pid}/task/{pid}/children").read().split()]
    except OSError: return []
def cpu_s(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / CLK
def hwm_kb(pid):
    for l in open(f"/proc/{pid}/status"):
        if l.startswith("VmHWM"): return int(l.split()[1])
    return 0
def http_up(port, path="/"):
    for _ in range(100):
        try: urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2).read(); return True
        except urllib.error.HTTPError: return True
        except Exception: time.sleep(0.2)
    return False

import atexit
_live = []
atexit.register(lambda: [n.stop() for n in _live if n.p.poll() is None])
class Nginx:
    def __init__(self, binary, prefix, conf, cpus, env=None):
        os.makedirs(prefix + "/logs", exist_ok=True)
        e = dict(os.environ); e.update(env or {})
        self.p = subprocess.Popen(["taskset", "-c", cpus, binary, "-p", prefix, "-c", conf], env=e,
                                  stdout=subprocess.DEVNULL, stderr=open(prefix + "/stderr.log", "w"))
        _live.append(self)
    @property
    def pid(self): return self.p.pid
    def workers(self): return children(self.p.pid)
    def stop(self):
        try: self.p.send_signal(signal.SIGQUIT); self.p.wait(30)
        except Exception: self.p.kill(); self.p.wait()

def wrk(url, secs, conns=64, threads=4, cpus=LOAD_CPUS, script=HERE + "/wrk_report.lua", timeout_s=None):
    cmd = ["taskset", "-c", cpus, "wrk", "-t", str(threads), "-c", str(conns), "-d", f"{secs}s", "--latency",
           "-s", script] + (["--timeout", timeout_s] if timeout_s else []) + [url]
    a = cpu_times(); out = subprocess.run(cmd, capture_output=True, text=True).stdout; b = cpu_times()
    m = re.search(r"WRKJSON (\{.*\})", out); j = json.loads(m.group(1)) if m else {}
    p = busy_pct(a, b, SIB_CPUS); j["cpus0_15_busy_mean"] = sum(p.values()) / max(len(p), 1); j["cpus0_15_busy_max"] = max(p.values(), default=0.0)
    return j, out
def wrk_bg(url, secs, **kw):
    import threading
    box = {}
    t = threading.Thread(target=lambda: box.update(zip(("json", "text"), wrk(url, secs, **kw))))
    t.start(); return t, box

def stats(x):
    x = sorted(x); n = len(x)
    if not n: return {}
    m = sum(x) / n; sd = (sum((v - m) ** 2 for v in x) / n) ** .5
    q = lambda p: x[min(n - 1, int(p * n))]
    return {"count": n, "mean": m, "cv": sd / m if m else 0, "p50": q(.5), "p90": q(.9), "p99": q(.99), "max": x[-1], "sum": sum(x)}

# ---- perf
def perf_record(pids, out, secs=8, freq=1999):
    subprocess.run(["perf", "record", "-F", str(freq), "--call-graph", "fp", "-p", ",".join(map(str, pids)), "-o", out,
                    "--", "sleep", str(secs)], capture_output=True, check=True)
def perf_summary(data, target=None, top=15, depth=7):
    """Top self-time functions from a perf data file, over the user-space samples (the pipeline's on-CPU symptom picker), with the
    kernel share and the target's share of all samples as well."""
    txt = subprocess.run(["perf", "script", "-i", data, "-F", "ip,sym,dso"], capture_output=True, text=True).stdout
    selfc, tot, kern, incl, stacks = collections.Counter(), 0, 0, 0, collections.Counter()
    tgt_all = 0
    for b in txt.split("\n\n"):
        fr = []
        for l in b.splitlines():
            q = l.split()
            if len(q) >= 3: fr.append((q[1], q[-1], q[0]))
        if not fr: continue
        tot += 1
        if int(fr[0][2], 16) >= 0xffff800000000000: kern += 1; leaf_user = False
        else: selfc[fr[0][0]] += 1; leaf_user = True
        if target and fr[0][0] == target: tgt_all += 1
        if target and any(f[0] == target for f in fr):
            incl += 1; stacks[tuple(f[0] for f in fr[:depth])] += 1
    ut = tot - kern
    lines = [f"samples {tot}; user-space {ut} ({100 * ut / tot:.1f}%), kernel {kern} ({100 * kern / tot:.1f}%)", "top self-time functions, share of the user-space samples:"]
    lines += [f"  {100 * c / ut:6.2f}%  {s}" for s, c in selfc.most_common(top)]
    if target:
        lines += [f"{target}: self {100 * selfc[target] / ut:.2f}% of user-space samples ({100 * tgt_all / tot:.2f}% of all), inclusive {100 * incl / tot:.2f}% of all", "most common stacks through it (leaf first, share of all samples):"]
        for st, c in stacks.most_common(3): lines.append(f"  {100 * c / tot:6.2f}%  " + " <- ".join(st))
    return "\n".join(lines), {"samples": tot, "user_samples": ut, "kernel_share": kern / tot, "self_user": {s: c / ut for s, c in selfc.most_common(top)},
                              "target_self": tgt_all / tot if target else None, "target_self_user": selfc[target] / ut if target else None,
                              "target_inclusive": incl / tot if target else None}

# ---- per-call latency from calls_shim.c logs
def load_calls(prefix, binary, depth0=False, skip_pids=()):
    syms = []
    es = None
    for l in subprocess.run(["nm", "-n", "--defined-only", binary], capture_output=True, text=True).stdout.splitlines():
        p = l.split()
        if len(p) == 3:
            if p[2] == "__executable_start": es = int(p[0], 16)
            if p[1] in "tTwW": syms.append((int(p[0], 16), p[2]))
    syms.sort(); addrs = [a for a, _ in syms]
    es = es if es is not None else 0
    per, hz = collections.defaultdict(list), []
    for f in glob.glob(prefix + ".*"):
        if int(f.rsplit(".", 1)[1]) in skip_pids: continue     # e.g. the master: start-up calls only
        d = open(f, "rb").read()
        magic, base, h, n, dropped = struct.unpack_from("<QQdQQ", d, 0)
        hz.append(h)
        for off, bb, dep, ticks in struct.iter_unpack("<QIIQ", d[40:40 + 24 * n]):
            if depth0 and dep: continue
            i = bisect.bisect_right(addrs, off + es) - 1
            per[syms[i][1] if i >= 0 else "?"].append((bb, ticks))
    return per, (sorted(hz)[len(hz) // 2] if hz else 1.0)
def rank(v):
    o = sorted(range(len(v)), key=v.__getitem__); r = [0.0] * len(v); i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]: j += 1
        for k in range(i, j + 1): r[o[k]] = (i + j) / 2
        i = j + 1
    return r
def corr(a, b):
    n = len(a); ma, mb = sum(a) / n, sum(b) / n
    sa = sum((x - ma) ** 2 for x in a) ** .5; sb = sum((y - mb) ** 2 for y in b) ** .5
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb) if sa and sb else float("nan")
def analyze_calls(prefix, binary, target, outdir, tag, sample=20000, depth0=False, skip_pids=()):
    per, hz = load_calls(prefix, binary, depth0, skip_pids)
    us = lambda t: t / hz * 1e6
    res = {"tsc_hz": hz, "functions": {}}
    for fn, rows in sorted(per.items(), key=lambda kv: -sum(t for _, t in kv[1])):
        res["functions"][fn] = {k: (us(v) if k not in ("count", "cv") else v) for k, v in stats([t for _, t in rows]).items()}
    rows = per.get(target, [])
    if rows:
        bb = [float(b) for b, _ in rows]; t = [us(x) for _, x in rows]
        mb, mt = sum(bb) / len(bb), sum(t) / len(t); sxx = sum((x - mb) ** 2 for x in bb)
        sl = sum((x - mb) * (y - mt) for x, y in zip(bb, t)) / sxx if sxx else float("nan")
        res["target"] = target
        res["bb"] = stats(bb)
        res["pearson"] = corr(bb, t); res["spearman"] = corr(rank(bb), rank(t))
        n = len(t); thr = sorted(t)[int(0.9999 * n)] if n > 1000 else float("inf")     # without the slowest 0.01% (preemptions, interrupts)
        keep = [i for i in range(n) if t[i] <= thr]; tb = [bb[i] for i in keep]; tt = [t[i] for i in keep]
        mt = sum(tt) / len(tt); sd = (sum((v - mt) ** 2 for v in tt) / len(tt)) ** .5
        res["trim"] = {"dropped": n - len(keep), "cv": sd / mt if mt else 0, "pearson": corr(tb, tt)}
        res["us_per_bb_slope"] = sl
        random.seed(1); smp = random.sample(rows, min(sample, len(rows)))
        with open(f"{outdir}/calls-{tag}-sample.tsv", "w") as f:
            f.write("bb\tmicroseconds\n"); f.writelines(f"{b}\t{us(x):.3f}\n" for b, x in smp)
    json.dump(res, open(f"{outdir}/calls-{tag}.json", "w"), indent=1)
    return res
def fmt_calls(res, tag):
    L = [f"== per-call latency, {tag} (microseconds, entry to return)", "function                               calls      mean       CV      p50      p99      max"]
    for fn, s in list(res["functions"].items())[:8]:
        L.append(f"{fn:34s} {s['count']:9d} {s['mean']:9.2f} {s['cv']:8.2f} {s['p50']:8.2f} {s['p99']:8.2f} {s['max']:8.1f}")
    if "target" in res:
        L.append(f"{res['target']}: loop count per call mean {res['bb']['mean']:.1f}, p50 {res['bb']['p50']:.0f}, p99 {res['bb']['p99']:.0f}, max {res['bb']['max']:.0f}; "
                 f"Pearson {res['pearson']:.3f}, Spearman {res['spearman']:.3f}, {res['us_per_bb_slope'] * 1000:.1f} ns per iteration; without the slowest {res['trim']['dropped']} calls: CV {res['trim']['cv']:.2f}, Pearson {res['trim']['pearson']:.3f}")
    return "\n".join(L)
