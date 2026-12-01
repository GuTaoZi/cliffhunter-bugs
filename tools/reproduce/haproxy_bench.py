#!/usr/bin/env python3
"""Shared pieces of the HAProxy reproductions (P60-P62): an origin and the proxy under test pinned to CPUs, wrk,
CPU and peak memory from /proc, perf profiles, and the timing shim's per-call records.

    nix-shell -p perf wrk --run 'python3 bugs/systems/haproxy/<slug>/repro/run.py ...'

Layout of one measured run (run_arm): the origin (a HAProxy that answers 200 at once) on CPUs 12-15, wrk on CPUs 8-11,
the proxy under test on CPUs 0-7 (CLIFF_BACKEND_CPUS, CLIFF_LOAD_CPUS and CLIFF_SUT_CPUS change them: tools/reproduce/
cpuset.py). A run waits until its CPUs and their hyper-thread siblings are under 5% busy; the one-minute load average is
read before every run and stored with it. CLIFF_RAW names the directory for the raw output (default: the bug's
data/experiments/2026-11-30-haproxy-<slug>/raw/, which holds the recorded runs). Builds come from
tools/reproduce/build.sh haproxy (see each bug's README).
"""
import array
import json
import math
import os
import re
import resource
import signal
import socket
import subprocess
import sys
import time

import cpuset

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.normpath(os.path.join(HERE, "../.."))
DATA = os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs"))
BUILD = DATA + "/build"
PROXY_CPUS = cpuset.get("CLIFF_SUT_CPUS", "0-7")
WRK_CPUS = cpuset.get("CLIFF_LOAD_CPUS", "8-11")
ORIGIN_CPUS = cpuset.get("CLIFF_BACKEND_CPUS", "12-15")
PROXY_THREADS, ORIGIN_THREADS = len(cpuset.parse(PROXY_CPUS)), len(cpuset.parse(ORIGIN_CPUS))      # one HAProxy thread per CPU: 8 and 4 by default
TICK = os.sysconf("SC_CLK_TCK")
ORIGIN_PORT = 15461
ORIGIN_CFG = """global
    nbthread %d
    maxconn 200000
defaults
    mode http
    timeout client 60s
    timeout server 60s
    timeout connect 5s
frontend o
    bind 127.0.0.1:%d
    http-request return status 200 content-type text/plain string ok
""" % (ORIGIN_THREADS, ORIGIN_PORT)


def loadavg():
    return float(open("/proc/loadavg").read().split()[0])


OWN_CPUS = sorted(set(cpuset.parse(PROXY_CPUS) + cpuset.parse(WRK_CPUS) + cpuset.parse(ORIGIN_CPUS)))     # 0-15 by default
SIB_CPUS = cpuset.siblings(OWN_CPUS)      # their hyper-thread siblings (cpuN/topology/thread_siblings_list): 24-39 by default


def stat_snap():
    d = {}
    for ln in open("/proc/stat"):
        if ln.startswith("cpu") and ln[3].isdigit():
            f = ln.split()
            v = [int(x) for x in f[1:]]
            d[int(f[0][3:])] = (v[3] + v[4], sum(v))
    return d


def busy_pct(a, b, cpus):
    i = sum(b[c][0] - a[c][0] for c in cpus)
    t = sum(b[c][1] - a[c][1] for c in cpus)
    return 100.0 * (1 - i / t) if t else 0.0


def wait_quiet(limit=5.0, maxwait=600):
    """Wait until our CPUs (0-15 by default) and their hyper-thread siblings (24-39) are both under `limit`% busy (2 s samples). The
    one-minute load average counts our own earlier runs (about 16 busy threads each) and another job's, so it is only
    recorded. After maxwait seconds the run goes ahead anyway, and its window is checked again (run_arm)."""
    t0 = time.time()
    while True:
        a = stat_snap()
        time.sleep(2)
        b = stat_snap()
        own, sib = busy_pct(a, b, OWN_CPUS), busy_pct(a, b, SIB_CPUS)
        if (own < limit and sib < limit) or time.time() - t0 > maxwait:
            return dict(load_before=loadavg(), own_busy_before=round(own, 1), sib_busy_before=round(sib, 1),
                        waited_s=round(time.time() - t0))
        time.sleep(5)


def spawn(cmd, cpus, log, env=None):
    e = dict(os.environ, **(env or {}))
    return subprocess.Popen(["taskset", "-c", cpus] + cmd, stdout=open(log, "w"), stderr=subprocess.STDOUT, env=e,
                            start_new_session=True)


def wait_port(port, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


def cpu_seconds(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / TICK          # utime + stime, all threads


def vm_hwm_mb(pid):
    for ln in open(f"/proc/{pid}/status"):
        if ln.startswith("VmHWM"):
            return int(ln.split()[1]) / 1024
    return 0.0


def to_us(s):
    m = re.match(r"([\d.]+)\s*(us|ms|s|m)?", s)
    return float(m.group(1)) * {"us": 1, "ms": 1e3, "s": 1e6, "m": 6e7, None: 1}[m.group(2)]


def run_wrk(url, threads, conns, secs, lua=None):
    cmd = ["taskset", "-c", WRK_CPUS, "wrk", "-t%d" % threads, "-c%d" % conns, "-d%ds" % secs, "--latency"]
    if lua:
        cmd += ["-s", lua]
    r0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    p = subprocess.Popen(cmd + [url], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    hwm = 0.0
    while p.poll() is None:
        time.sleep(1)
        try:
            hwm = max(hwm, vm_hwm_mb(p.pid))
        except OSError:
            pass
    out = p.stdout.read()
    r1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    r = {"wrk_raw": out, "wrk_cpu_s": round((r1.ru_utime - r0.ru_utime) + (r1.ru_stime - r0.ru_stime), 2),
         "wrk_peak_rss_mb": round(hwm, 1)}
    m = re.search(r"Latency\s+(\S+)\s+(\S+)\s+(\S+)", out)
    r["lat_avg_us"], r["lat_max_us"] = to_us(m.group(1)), to_us(m.group(3))
    for q in (50, 75, 90, 99):
        r["p%d_us" % q] = to_us(re.search(r"\s%d%%\s+(\S+)" % q, out).group(1))
    r["requests"] = int(re.search(r"(\d+) requests in", out).group(1))
    r["rps"] = float(re.search(r"Requests/sec:\s+([\d.]+)", out).group(1))
    m = re.search(r"Non-2xx or 3xx responses: (\d+)", out)
    r["non2xx"] = int(m.group(1)) if m else 0
    m = re.search(r"Socket errors: (.*)", out)
    r["socket_errors"] = m.group(1) if m else ""
    return r


def idle_holder(port, n, cpus=WRK_CPUS):
    """A separate process that opens n connections to the proxy and keeps them open without sending anything."""
    code = ("import socket,time,sys,resource\nn=int(sys.argv[2]);s=[]\nh=resource.getrlimit(resource.RLIMIT_NOFILE)[1]\n"
            "resource.setrlimit(resource.RLIMIT_NOFILE,(min(h,n+64),h))\nfor i in range(n):\n c=socket.create_connection(('127.0.0.1',"
            "int(sys.argv[1])));s.append(c)\nprint('held',len(s),flush=True)\ntime.sleep(3600)\n")
    p = subprocess.Popen(["taskset", "-c", cpus, sys.executable, "-c", code, str(port), str(n)],
                         stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    return p


def run_arm(proxy_bin, cfg_text, outdir, tag, wrk_args, secs, front_port, perf_out=None, shim_out=None,
            holders=0, holder_port=None, pre_sleep=0, origin_bin=None, env_extra=None):
    """One measured run. Returns a dict (also appended to outdir/runs.jsonl by the caller)."""
    os.makedirs(outdir, exist_ok=True)
    q = wait_quiet()
    cfgp = f"{outdir}/{tag}.cfg"
    open(cfgp, "w").write(cfg_text.replace("nbthread 8", "nbthread %d" % PROXY_THREADS))      # the bugs' configurations say 8
    ocfg = f"{outdir}/origin.cfg"
    open(ocfg, "w").write(ORIGIN_CFG)
    origin = spawn([origin_bin or proxy_bin, "-f", ocfg], ORIGIN_CPUS, f"{outdir}/{tag}.origin.log")
    assert wait_port(ORIGIN_PORT), "origin did not start"
    env = {"CLIFF_SHIM_OUT": shim_out} if shim_out else {}
    env.update(env_extra or {})
    proxy = spawn([proxy_bin, "-f", cfgp], PROXY_CPUS, f"{outdir}/{tag}.proxy.log", env)
    t_spawn = time.time()
    assert wait_port(front_port), "proxy did not start"
    hold = idle_holder(holder_port or front_port, holders) if holders else None
    time.sleep(pre_sleep)
    run_wrk(wrk_args["url"], wrk_args["threads"], wrk_args["conns"], 3, wrk_args.get("lua"))   # warm up, not recorded
    c0, o0, t0, s0 = cpu_seconds(proxy.pid), cpu_seconds(origin.pid), time.time(), stat_snap()
    perf = None
    if perf_out:
        perf = subprocess.Popen(["perf", "record", "-e", "cpu-clock:u", "-F", "999", "-g", "-p", str(proxy.pid), "-o", perf_out,
                                 "--", "sleep", str(secs)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    w = run_wrk(wrk_args["url"], wrk_args["threads"], wrk_args["conns"], secs, wrk_args.get("lua"))
    wall = time.time() - t0
    c1, o1, s1 = cpu_seconds(proxy.pid), cpu_seconds(origin.pid), stat_snap()
    r = dict(tag=tag, **q, own_busy_window=round(busy_pct(s0, s1, OWN_CPUS), 1), sib_busy_window=round(busy_pct(s0, s1, SIB_CPUS), 1),
             wall_s=round(wall, 2), proxy_cpu_s=round(c1 - c0, 2),
             proxy_cores=round((c1 - c0) / wall, 2), origin_cores=round((o1 - o0) / wall, 2),
             proxy_peak_rss_mb=round(vm_hwm_mb(proxy.pid), 1), **w)
    r["uptime_s"] = round(time.time() - t_spawn, 1)
    if shim_out:                                  # ask the shim's helper thread to write its records
        open(shim_out + ".go", "w").close()
        for _ in range(100):
            time.sleep(0.5)
            if os.path.exists(shim_out) and not os.path.exists(shim_out + ".go"):
                time.sleep(2)
                break
    if perf:
        perf.wait()
    if hold:
        hold.kill()
    proxy.send_signal(signal.SIGTERM)
    try:
        proxy.wait(30)
    except subprocess.TimeoutExpired:
        proxy.kill()
    origin.send_signal(signal.SIGTERM)
    try:
        origin.wait(10)
    except subprocess.TimeoutExpired:
        origin.kill()
    time.sleep(1)
    return r


def read_shim(path):
    """-> (ghz, [(tid, cycles array, counts array, dropped)]) from the file the shim writes at exit."""
    b = open(path, "rb").read()
    ghz = array.array("d", b[:8])[0]
    off, out = 8, []
    while off < len(b):
        tid, n, drop = array.array("I", b[off:off + 12])
        off += 12
        a = array.array("I", b[off:off + 8 * n])
        off += 8 * n
        out.append((tid, a[0::2], a[1::2], drop))
    return ghz, out


def pct(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(q / 100.0 * len(sorted_vals)))]


def shim_stats(path):
    ghz, th = read_shim(path)
    cyc = array.array("I")
    cnt = array.array("I")
    drop = 0
    for _, c, k, d in th:
        cyc.extend(c)
        cnt.extend(k)
        drop += d
    n = len(cyc)
    us = [c / ghz / 1000.0 for c in cyc]
    mean = sum(us) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in us) / n)
    s = sorted(us)
    k = max(1, n // 10000)                       # without the slowest 0.01% of calls: a few calls that lost the CPU for
    t = s[:-k]                                   # milliseconds can carry the whole variance
    tm = sum(t) / len(t)
    cv_trim = math.sqrt(sum((x - tm) ** 2 for x in t) / len(t)) / tm
    mk = sum(cnt) / n
    sk = math.sqrt(sum((x - mk) ** 2 for x in cnt) / n)
    cov = sum((a - mk) * (b - mean) for a, b in zip(cnt, us)) / n
    r = cov / (sk * sd) if sk > 0 and sd > 0 else float("nan")
    slope = cov / (sk * sk) if sk > 0 else float("nan")           # microseconds per counted round
    buckets = {}
    for k, x in zip(cnt, us):
        key = "0" if k == 0 else "1" if k == 1 else "2-9" if k < 10 else "10-99" if k < 100 else "100-999" if k < 1000 else "1000+"
        b = buckets.setdefault(key, [0, 0.0])
        b[0] += 1
        b[1] += x
    tot = sum(x for _, x in buckets.values())
    return dict(calls=n, dropped=drop, ghz=round(ghz, 3), mean_us=round(mean, 3), cv=round(sd / mean, 3), cv_trim=round(cv_trim, 3), slowest_us=[round(x, 1) for x in s[-5:]],
                p50_us=round(pct(s, 50), 3), p99_us=round(pct(s, 99), 3), p999_us=round(pct(s, 99.9), 3),
                max_us=round(s[-1], 3), count_mean=round(mk, 2), count_cv=round(sk / mk, 3) if mk else None,
                count_max=max(cnt), pearson_r=round(r, 4), slope_us_per_round=round(slope, 5),
                by_count={k: dict(calls=v[0], mean_us=round(v[1] / v[0], 3), share_of_time=round(v[1] / tot, 3))
                          for k, v in sorted(buckets.items(), key=lambda kv: kv[0])})


def perf_text(perf_data, outdir, tag, sym):
    """Top self-time symbols and the callers of the symptom function, as text files in outdir."""
    top = subprocess.run(["perf", "report", "-i", perf_data, "--no-children", "--sort", "symbol", "--stdio", "-g", "none",
                          "--percent-limit", "0.5"], capture_output=True, text=True).stdout
    open(f"{outdir}/{tag}.perf-top.txt", "w").write(top)
    st = subprocess.run(["perf", "report", "-i", perf_data, "--no-children", "--stdio", "-S", sym, "-g",
                         "caller,0.5,callee,function,percent", "--max-stack", "10"], capture_output=True, text=True).stdout
    open(f"{outdir}/{tag}.perf-stack.txt", "w").write(st)
    return top


def raw_dir(slug):
    """Where a run writes its raw records: CLIFF_RAW, else the bug's recorded data directory in this repository."""
    return os.environ.get("CLIFF_RAW") or os.path.join(REPO_ROOT, "data/experiments/2026-11-30-haproxy-%s/raw" % slug)


def main(spec):
    """Run one reproduction. spec: slug, parent, fix (12-char commit prefixes), cfg (text), wrk (dict url, threads, conns,
    optional lua), front_port, sym (symptom function), holders (idle connections to open, optional), holder_port.
    Parts: runs (3+ alternating parent/fix measured runs), perf (one profile per arm), shim (per-call timing per arm)."""
    import argparse
    import statistics
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--secs", type=int, default=20)
    ap.add_argument("--parts", default="runs,perf,shim")
    ap.add_argument("--quick", action="store_true", help="short runs into /tmp, to try a workload")
    a = ap.parse_args()
    cpuset.check(("CLIFF_SUT_CPUS", PROXY_CPUS), ("CLIFF_LOAD_CPUS", WRK_CPUS), ("CLIFF_BACKEND_CPUS", ORIGIN_CPUS))
    slug = spec["slug"]
    out = "/tmp/hp-quick-" + slug if a.quick else raw_dir(slug)
    os.makedirs(out, exist_ok=True)
    big = {k: f"{BUILD}/haproxy-{spec[k]}/src/haproxy" for k in ("parent", "fix")}
    shim = {k: f"{BUILD}/haproxy-{spec[k]}+shim-{k}/src/haproxy" for k in ("parent", "fix")}
    origin = f"{BUILD}/haproxy-bb782e2f48fa/src/haproxy"
    kw = dict(wrk_args=spec["wrk"], front_port=spec["front_port"], holders=spec.get("holders", 0),
              holder_port=spec.get("holder_port"), pre_sleep=spec.get("pre_sleep", 0), origin_bin=origin)
    def one(arm, tag, **extra):
        """A run is repeated (up to 3 attempts) when the siblings of our CPUs were over 5% busy during its window."""
        binpath = extra.pop("bin", big[arm])
        for attempt in range(3):
            r = run_arm(binpath, spec["cfg"], out, tag, **extra, **kw)
            if r["sib_busy_window"] < 5.0:
                break
            open(f"{out}/runs-noisy.jsonl", "a").write(json.dumps(dict(r, wrk_raw="")) + "\n")
        return r
    parts = a.parts.split(",")
    os.makedirs(f"{DATA}/perf", exist_ok=True)
    if "runs" in parts:
        for rep in range(1, a.reps + 1):
            for arm in ("parent", "fix") if rep % 2 else ("fix", "parent"):          # alternate the order too
                r = one(arm, f"{arm}-{rep}", secs=a.secs)
                r.update(arm=arm, rep=rep)
                r.pop("wrk_raw_keep", None)
                open(f"{out}/runs.jsonl", "a").write(json.dumps(r) + "\n")
                print(arm, rep, {k: r[k] for k in ("rps", "p50_us", "p99_us", "lat_max_us", "proxy_cores", "proxy_peak_rss_mb", "load_before", "sib_busy_window")}, flush=True)
    if "perf" in parts:
        for arm in ("parent", "fix"):
            pd = f"{DATA}/perf/{slug}-{arm}.data"
            r = one(arm, f"{arm}-perf", secs=a.secs, perf_out=pd)
            perf_text(pd, out, arm, spec["sym"])
            print(arm, "perf done", r["rps"], flush=True)
    if "shim" in parts:
        for arm in ("parent", "fix"):
            sp = f"{DATA}/perf/{slug}-{arm}.shim.bin"
            r = one(arm, f"{arm}-shim", secs=a.secs, shim_out=sp, bin=shim[arm])
            st = shim_stats(sp)
            st["calls_total"] = st["calls"] + st["dropped"]          # the buffer keeps the first 4 Mi calls of each thread
            st["calls_per_s"] = round(st["calls_total"] / r["uptime_s"])
            st["run"] = {k: r[k] for k in ("rps", "p99_us", "proxy_cores", "load_before", "sib_busy_window", "uptime_s")}
            json.dump(st, open(f"{out}/{arm}.shim.json", "w"), indent=1)
            print(arm, "shim", {k: st[k] for k in ("calls", "mean_us", "cv", "p50_us", "p99_us", "max_us", "count_mean", "pearson_r")}, flush=True)
    rows = [json.loads(x) for x in open(f"{out}/runs.jsonl")] if os.path.exists(f"{out}/runs.jsonl") else []
    if rows:
        lines = ["| metric | parent (median of %d) | fix (median) | parent / fix |" % a.reps, "|---|---|---|---|"]
        for k, lab in (("rps", "requests per second"), ("p50_us", "p50 latency, us"), ("p99_us", "p99 latency, us"),
                       ("lat_max_us", "max latency, us"), ("proxy_cores", "proxy CPU, cores"), ("proxy_cpu_s", "proxy CPU, s"),
                       ("origin_cores", "origin CPU, cores"), ("wrk_cpu_s", "wrk CPU, s"),
                       ("proxy_peak_rss_mb", "proxy peak RSS, MB"), ("load_before", "load average before"),
                       ("sib_busy_window", "busy share of CPUs 24-39 (siblings), %")):
            m = {arm: statistics.median(r[k] for r in rows if r["arm"] == arm) for arm in ("parent", "fix")}
            lines.append("| %s | %.4g | %.4g | %.3g |" % (lab, m["parent"], m["fix"], m["parent"] / m["fix"] if m["fix"] else float("nan")))
        open(f"{out}/results.md", "w").write("\n".join(lines) + "\n")
        print("\n".join(lines))


def recompute(slug):
    """Rewrite raw/{parent,fix}.shim.json from the records kept in the data root (after shim_stats gained fields)."""
    raw = raw_dir(slug)
    for arm in ("parent", "fix"):
        old = json.load(open(f"{raw}/{arm}.shim.json"))
        st = shim_stats(f"{DATA}/perf/{slug}-{arm}.shim.bin")
        st["calls_total"] = st["calls"] + st["dropped"]
        st["calls_per_s"] = round(st["calls_total"] / old["run"]["uptime_s"])
        st["run"] = old["run"]
        json.dump(st, open(f"{raw}/{arm}.shim.json", "w"), indent=1)


if __name__ == "__main__":
    if sys.argv[1] == "recompute":
        recompute(sys.argv[2])
    else:
        print(json.dumps(shim_stats(sys.argv[1]), indent=1))
