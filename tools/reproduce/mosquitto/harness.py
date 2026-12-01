#!/usr/bin/env python3
"""Shared pieces of the Mosquitto reproductions (P66-P68): the broker under test pinned to CPUs 16-19 and the clients to
CPUs 20-23 (CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS change them: tools/reproduce/cpuset.py), a gate that waits for those CPUs and
their hyper-thread siblings (40-47) to be quiet, CPU and peak memory from /proc, perf profiles, and the per-call records
of the timing shim (tools/reproduce/mosquitto/shim.py).

    tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/<slug>/repro/run.py ...'

CLIFF_RAW names the directory for the raw output (default: the bug's data/experiments/2026-11-30-mosquitto-<slug>/raw/,
which holds the recorded runs).

One measured run (run_arm): wait until quiet, start the broker (taskset), call the bug's workload function, which starts
client processes (mqttclient.py, pinned) and marks the measured window with window_start()/window_end(), stop the broker
(SIGTERM; the shim build writes its records at exit).  Builds come from tools/reproduce/mosquitto/build.py.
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import cpuset  # noqa: E402

REPO_ROOT = os.path.normpath(os.path.join(HERE, "../../.."))
DATA = os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs"))
BUILD = DATA + "/build"
BROKER_CPUS = cpuset.get("CLIFF_SUT_CPUS", "16-19")
CLIENT_CPUS = cpuset.get("CLIFF_LOAD_CPUS", "20-23")
OWN_CPUS = sorted(set(cpuset.parse(BROKER_CPUS) + cpuset.parse(CLIENT_CPUS)))      # 16-23 by default
SIB_CPUS = cpuset.siblings(OWN_CPUS)          # their hyper-thread siblings (cpuN/topology/thread_siblings_list): 40-47 by default
TICK = os.sysconf("SC_CLK_TCK")
CLIENT = HERE + "/mqttclient.py"
_ARGN = 0


def loadavg():
    return float(open("/proc/loadavg").read().split()[0])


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


def wait_quiet(limit=5.0, maxwait=1800):
    """Wait until our CPUs (16-23 by default) and their siblings (40-47) are both under `limit`% busy (2 s samples). The
    one-minute load average counts our own earlier runs and other jobs on other CPUs, so it is only recorded."""
    t0 = time.time()
    while True:
        a = stat_snap()
        time.sleep(2)
        b = stat_snap()
        own, sib = busy_pct(a, b, OWN_CPUS), busy_pct(a, b, SIB_CPUS)
        if (own < limit and sib < limit) or time.time() - t0 > maxwait:
            return dict(load_before=loadavg(), own_busy_before=round(own, 1), sib_busy_before=round(sib, 1),
                        waited_s=round(time.time() - t0))
        time.sleep(3)


def cpu_seconds(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / TICK          # utime + stime


def vm_hwm_mb(pid):
    for ln in open(f"/proc/{pid}/status"):
        if ln.startswith("VmHWM"):
            return int(ln.split()[1]) / 1024
    return 0.0


def wait_port(port, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def raise_fd_limit():
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(hard, 1 << 17), hard))


def client(role, args, wait_line=None):
    """Start a client role pinned to the client CPUs; returns the Popen. Its stdout lines are read by read_until()."""
    global _ARGN
    _ARGN += 1
    path = "/tmp/mq-args-%d-%d.json" % (os.getpid(), _ARGN)          # topic lists are too long for argv
    json.dump(args, open(path, "w"))
    return subprocess.Popen(["taskset", "-c", CLIENT_CPUS, sys.executable, CLIENT, role, "@" + path],
                            stdout=subprocess.PIPE, text=True, bufsize=1)


def read_until(proc, prefix, timeout=600):
    """Read stdout lines of a client until one starts with prefix; returns the line."""
    t0 = time.time()
    marks = proc.__dict__.setdefault("marks", {})
    while time.time() - t0 < timeout:
        ln = proc.stdout.readline()
        if not ln:
            raise RuntimeError("client exited before %r" % prefix)
        w = ln.split()
        if len(w) == 2 and w[0] in ("START", "END"):
            marks[w[0]] = int(w[1])                       # CLOCK_MONOTONIC ns, the same clock in every process
        if ln.startswith(prefix):
            return ln.strip()
    raise TimeoutError(prefix)


def finish(proc, timeout=600):
    """Wait for a client and return its final JSON line parsed."""
    last = None
    marks = proc.__dict__.setdefault("marks", {})
    for ln in proc.stdout:
        w = ln.split()
        if len(w) == 2 and w[0] in ("START", "END"):
            marks[w[0]] = int(w[1])
        if ln.startswith("{"):
            last = ln
    proc.wait(timeout)
    res = json.loads(last) if last else {}
    res["marks"] = dict(marks)
    return res


def stop(proc, sig=signal.SIGTERM, timeout=60):
    proc.send_signal(sig)
    try:
        return finish(proc, timeout)
    except Exception:
        proc.kill()
        return {}


class Run:
    """One broker process and the accounting of a measured window."""

    def __init__(self, binpath, conf_text, port, outdir, tag, env=None, perf_out=None):
        self.port, self.outdir, self.tag = port, outdir, tag
        os.makedirs(outdir, exist_ok=True)
        self.conf = f"{outdir}/{tag}.conf"
        open(self.conf, "w").write(conf_text)
        self.q = wait_quiet()
        raise_fd_limit()
        e = dict(os.environ, **(env or {}))
        self.log = open(f"{outdir}/{tag}.broker.log", "w")
        self.p = subprocess.Popen(["taskset", "-c", BROKER_CPUS, binpath, "-c", self.conf], stdout=self.log,
                                  stderr=subprocess.STDOUT, env=e, start_new_session=True)
        assert wait_port(port), "broker did not start: see %s/%s.broker.log" % (outdir, tag)
        self.t_spawn = time.time()
        self.perf_out = perf_out
        self.perf = None

    def window_start(self, perf_secs=None):
        self.c0, self.t0, self.s0 = cpu_seconds(self.p.pid), time.time(), stat_snap()
        if self.perf_out:
            self.perf = subprocess.Popen(["perf", "record", "-e", "cpu-clock:u", "-F", "999", "-g", "-p", str(self.p.pid), "-o",
                                          self.perf_out, "--", "sleep", str(perf_secs or 3600)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def window_end(self):
        self.c1, self.t1, self.s1 = cpu_seconds(self.p.pid), time.time(), stat_snap()
        if self.perf:
            self.perf.send_signal(signal.SIGINT)          # perf record stops sampling and writes its file on SIGINT
            self.perf.wait()
        wall = self.t1 - self.t0
        return dict(tag=self.tag, **self.q, own_busy_window=round(busy_pct(self.s0, self.s1, OWN_CPUS), 1),
                    sib_busy_window=round(busy_pct(self.s0, self.s1, SIB_CPUS), 1), wall_s=round(wall, 2),
                    broker_cpu_s=round(self.c1 - self.c0, 2), broker_cores=round((self.c1 - self.c0) / wall, 2),
                    broker_peak_rss_mb=round(vm_hwm_mb(self.p.pid), 1), uptime_s=round(time.time() - self.t_spawn, 1))

    def close(self):
        self.p.send_signal(signal.SIGTERM)
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
            self.p.kill()
        time.sleep(0.5)


# ---------------------------------------------------------------- perf
def perf_text(perf_data, outdir, tag, sym, also=()):
    """Top self-time symbols and the callers of the symptom function, as text files in outdir.  The compiler may have cloned
    the function (sub__search.isra.0): the first symbol in the profile that starts with `sym` is the one whose callers are
    shown.  `also`: prefixes of leaf library symbols (__strcmp) whose callers are shown too (perf-stack-<prefix>.txt)."""
    top = subprocess.run(["perf", "report", "-i", perf_data, "--no-children", "--sort", "symbol", "--stdio", "-g", "none",
                          "--percent-limit", "0.5"], capture_output=True, text=True).stdout
    open(f"{outdir}/{tag}.perf-top.txt", "w").write(top)
    names = [m.group(1) for m in (re.match(r"\s*\d+\.\d+%\s+\[\.\]\s+(\S+)", ln) for ln in top.splitlines()) if m]
    for want, fname in [(sym, "perf-stack")] + [(x, "perf-stack-" + x.strip("_")) for x in also]:
        got = next((n for n in names if n == want or n.startswith(want + ".") or (want.startswith("__") and n.startswith(want))), None)
        if not got:
            continue
        st = subprocess.run(["perf", "report", "-i", perf_data, "--no-children", "--stdio", "-S", got, "-g",
                             "caller,0.5,callee,function,percent", "--max-stack", "10"], capture_output=True, text=True).stdout
        open(f"{outdir}/{tag}.{fname}.txt", "w").write(st)
    return top


# ---------------------------------------------------------------- shim
def read_shim(path):
    """-> (ghz, cycles array, count array, count2 array, dropped) from the file the shim writes at exit."""
    b = open(path, "rb").read()
    ghz = array.array("d", b[:8])[0]
    n, drop = array.array("I", b[8:16])
    a = array.array("I", b[16:16 + 12 * n])
    return ghz, a[0::3], a[1::3], a[2::3], drop


def _corr(x, y):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x) / n)
    sy = math.sqrt(sum((b - my) ** 2 for b in y) / n)
    cov = sum((a - mx) * (b - my) for a, b in zip(x, y)) / n
    return (cov / (sx * sy) if sx > 0 and sy > 0 else float("nan")), (cov / (sx * sx) if sx > 0 else float("nan"))


def shim_stats(path, uptime_s=None):
    ghz, cyc, cnt, cnt2, drop = read_shim(path)
    n = len(cyc)
    us = [c / ghz / 1000.0 for c in cyc]
    mean = sum(us) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in us) / n)
    s = sorted(us)
    k = max(1, n // 10000)                       # without the slowest 0.01% of calls
    t = s[:-k]
    tm = sum(t) / len(t)
    cv_trim = math.sqrt(sum((x - tm) ** 2 for x in t) / len(t)) / tm
    mk = sum(cnt) / n
    sk = math.sqrt(sum((x - mk) ** 2 for x in cnt) / n)
    r, slope = _corr(cnt, us)
    r2, slope2 = _corr(cnt2, us) if any(cnt2) else (float("nan"), float("nan"))
    r_log = float("nan")
    pos = [(math.log(c), math.log(u)) for c, u in zip(cnt, us) if c > 0 and u > 0]
    if len(pos) > 10:
        r_log = _corr([p[0] for p in pos], [p[1] for p in pos])[0]
    buckets = {}
    for c, x in zip(cnt, us):
        key = "0" if c == 0 else "1-9" if c < 10 else "10-99" if c < 100 else "100-999" if c < 1000 else "1000-9999" if c < 10000 \
            else "10000-99999" if c < 100000 else "100000+"
        b = buckets.setdefault(key, [0, 0.0])
        b[0] += 1
        b[1] += x
    tot = sum(x for _, x in buckets.values())
    order = ["0", "1-9", "10-99", "100-999", "1000-9999", "10000-99999", "100000+"]
    return dict(calls=n, dropped=drop, ghz=round(ghz, 3), mean_us=round(mean, 3), cv=round(sd / mean, 3), cv_trim=round(cv_trim, 3),
                slowest_us=[round(x, 1) for x in s[-5:]], p50_us=round(pct(s, 50), 3), p99_us=round(pct(s, 99), 3),
                p999_us=round(pct(s, 99.9), 3), max_us=round(s[-1], 3), count_mean=round(mk, 2),
                count_cv=round(sk / mk, 3) if mk else None, count_max=max(cnt), pearson_r=round(r, 4),
                slope_us_per_count=round(slope, 5), pearson_r_log=round(r_log, 4), count2_mean=round(sum(cnt2) / n, 2),
                count2_max=max(cnt2), pearson_r2=round(r2, 4), calls_per_s=round(n / uptime_s) if uptime_s else None,
                by_count={k: dict(calls=buckets[k][0], mean_us=round(buckets[k][1] / buckets[k][0], 3),
                                  share_of_time=round(buckets[k][1] / tot, 3)) for k in order if k in buckets})


def pct(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(q / 100.0 * len(sorted_vals)))]


def load_rtts(path, lo_ns=None, hi_ns=None):
    a = array.array("q")
    a.frombytes(open(path, "rb").read())
    return a


# ---------------------------------------------------------------- driver
def main(spec):
    """Run one reproduction.  spec: slug, parent, fix (12-character commit prefixes), sym (the symptom function), port,
    conf (broker configuration text), workload (a function (run, arm, secs) -> dict that starts the clients, calls
    run.window_start() and run.window_end() around the measured part and returns the clients' results).  Parts: runs (3 or
    more alternating parent/fix measured runs), perf (one profile per arm), shim (per-call timing per arm)."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--secs", type=int, default=20)
    ap.add_argument("--parts", default="runs,perf,shim")
    ap.add_argument("--quick", action="store_true", help="short runs into /tmp, to try a workload")
    a = ap.parse_args()
    cpuset.check(("CLIFF_SUT_CPUS", BROKER_CPUS), ("CLIFF_LOAD_CPUS", CLIENT_CPUS))
    slug = spec["slug"]
    out = "/tmp/mq-quick-" + slug if a.quick else os.environ.get("CLIFF_RAW") or os.path.join(
        REPO_ROOT, "data/experiments/2026-11-30-mosquitto-%s/raw" % slug)
    os.makedirs(out, exist_ok=True)
    os.sched_setaffinity(0, cpuset.parse(CLIENT_CPUS))          # this driver and every client it starts run on the client CPUs
    plain = {k: f"{BUILD}/mosquitto-{spec[k]}/src/mosquitto" for k in ("parent", "fix")}
    shim = {k: f"{BUILD}/mosquitto-{spec[k]}+shim-{k}/src/mosquitto" for k in ("parent", "fix")}

    def one(arm, tag, binpath, secs, perf_out=None, shim_out=None):
        """A run is repeated (up to 3 attempts) when the siblings of our CPUs were over 5% busy during its window."""
        for attempt in range(3):
            env = {"CLIFF_SHIM_OUT": shim_out} if shim_out else {}
            run = Run(binpath, spec["conf"], spec["port"], out, tag, env=env, perf_out=perf_out)
            try:
                res = spec["workload"](run, arm, secs)
            finally:
                run.close()
            if res["window"]["sib_busy_window"] < 5.0:
                break
            open(f"{out}/runs-noisy.jsonl", "a").write(json.dumps(res) + "\n")
        return res

    parts = a.parts.split(",")
    os.makedirs(f"{DATA}/perf", exist_ok=True)
    for name, fn in spec.get("extra", {}).items():                  # parts only some bugs have, e.g. connect
        if name in parts:
            fn(out, plain, a)
    if "runs" in parts:
        for rep in range(1, a.reps + 1):
            for arm in ("parent", "fix") if rep % 2 else ("fix", "parent"):          # alternate the order too
                r = one(arm, f"{arm}-{rep}", plain[arm], a.secs)
                r.update(arm=arm, rep=rep)
                open(f"{out}/runs.jsonl", "a").write(json.dumps(r) + "\n")
                print(arm, rep, json.dumps(r["summary"]), flush=True)
    if "perf" in parts:
        for arm in ("parent", "fix"):
            pd = f"{DATA}/perf/mosquitto-{slug}-{arm}.data"
            r = one(arm, f"{arm}-perf", plain[arm], a.secs, perf_out=pd)
            perf_text(pd, out, arm, spec["sym"], spec.get("also", ()))
            print(arm, "perf done", json.dumps(r["summary"]), flush=True)
    if "shim" in parts:
        for arm in ("parent", "fix"):
            sp = f"{DATA}/perf/mosquitto-{slug}-{arm}.shim.bin"
            if os.path.exists(sp):
                os.remove(sp)
            r = one(arm, f"{arm}-shim", shim[arm], a.secs, shim_out=sp)
            st = shim_stats(sp, r["window"]["uptime_s"])
            st["arm"] = arm
            json.dump(st, open(f"{out}/{arm}.shim.json", "w"), indent=1)
            print(arm, "shim", {k: st[k] for k in ("calls", "mean_us", "cv", "cv_trim", "p50_us", "p99_us", "max_us", "pearson_r")}, flush=True)
    write_results(out, spec)


def write_results(out, spec):
    """results.md: the median of each metric over the measured runs (runs.jsonl), parent against fix."""
    import statistics
    path = f"{out}/runs.jsonl"
    if not os.path.exists(path):
        return
    runs = [json.loads(x) for x in open(path)]
    n = len(runs) // 2
    med = lambda arm, k: statistics.median(r[k] for r in runs if r["arm"] == arm)
    rows = [(spec["rps_label"], "rps")]
    if "drain_s" in runs[0]:
        rows.append(("drain time, s", "drain_s"))
    lat = spec["lat_label"]
    rows += [(f"{lat} p50, us", "p50_us"), (f"{lat} p99, us", "p99_us"), (f"{lat} p99.9, us", "p999_us"), (f"{lat} max, us", "max_us"),
             ("broker CPU, cores", "broker_cores"), ("broker CPU, s (measured window)", "broker_cpu_s"),
             ("clients CPU, s (whole life of the client processes)", "clients_cpu_s"), ("broker peak RSS, MB", "broker_peak_rss_mb"),
             ("clients peak RSS, MB (largest process)", "client_peak_rss_mb"), ("load average before", "load_before"),
             ("busy share of CPUs 40-47 (siblings), %", "sib_busy_window")]
    lines = [f"| metric | parent (median of {n}) | fix (median) | parent / fix |", "|---|---|---|---|"]
    for lab, k in rows:
        a, b = med("parent", k), med("fix", k)
        lines.append(f"| {lab} | {a:.4g} | {b:.4g} | {(a / b if b else float('nan')):.3g} |")
    open(f"{out}/results.md", "w").write("\n".join(lines) + "\n")
