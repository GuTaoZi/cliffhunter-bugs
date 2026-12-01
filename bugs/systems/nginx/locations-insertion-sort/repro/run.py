#!/usr/bin/env python3
"""nginx/locations-insertion-sort: ngx_queue_sort() was an insertion sort, O(n*n), and nginx sorts every server's
location list with it while reading the configuration; fixed by c93cb45ae (merge sort).  No load generator: the
workload is `nginx -t` (parse and test the configuration) on a generated configuration of 34,000 locations in 129 servers.

    run.py build            parent and fix worktrees (plain) and their per-call-timing copies, in $CLIFF_DATA/nginx-repro/qsort (run outside inenv)
    run.py measure [REPS]   alternate parent/fix: wall, CPU, peak RSS of `nginx -t`, pinned to one CPU (24; CLIFF_SUT_CPUS changes it)
    run.py perf             perf profile of one `nginx -t` per arm
    run.py calls            per-call latency of ngx_queue_sort (outermost call only), each arm
    run.py report
Run inside: tools/reproduce/inenv.sh "perf binutils python3" 'python3 run.py ...'  (builds: tools/reproduce/nginx/build.py)
CLIFF_RAW names a directory for the raw output instead of the recorded data.
"""
import json, os, random, shutil, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../../../.."))
sys.path.insert(0, ROOT + "/tools/reproduce/nginx")
from common import *
SLUG = "locations-insertion-sort"; PARENT, FIX = "c93cb45ae^", "c93cb45ae"
W = f"{WORK}/qsort"; RAW = RAW_OVERRIDE or f"{ROOT}/data/experiments/2026-11-30-nginx-{SLUG}/raw"; TARGET = "ngx_queue_sort"
SIZES = [20000, 5000, 2000, 1000, 1000] + [500] * 4 + [100] * 20 + [10] * 100       # locations per server; 34,000 in 129 servers

def build():
    os.makedirs(W, exist_ok=True); b = ROOT + "/tools/reproduce/nginx/build.py"; F = "src/core/ngx_queue.c"
    decl = f"{F}=#include <ngx_core.h>=>#include <ngx_core.h>\nextern void calls_bb(void);"
    count = {"parent": f"{F}=prev = ngx_queue_prev(prev);=>prev = ngx_queue_prev(prev); calls_bb();",      # one count per step back of the insertion
             "fix": f"{F}=if (cmp(q1, q2) <= 0) {{=>calls_bb(); if (cmp(q1, q2) <= 0) {{"}              # one count per comparison of the merge
    for arm, c in (("parent", PARENT), ("fix", FIX)):
        subprocess.check_call([sys.executable, b, "plain", f"{W}/{arm}", c])
        subprocess.check_call([sys.executable, b, "instr", f"{W}/{arm}", f"{W}/{arm}-instr", decl, count[arm]])

def conf(prefix):
    rnd = random.Random(7); out = [f"daemon off; pid {prefix}/nginx.pid; error_log {prefix}/error.log crit;", "events { worker_connections 64; }", "http {", "  access_log off;"]
    for i, n in enumerate(SIZES):
        out.append(f"  server {{ listen 127.0.0.1:18081; server_name s{i}.example; root /tmp;")
        out += [f"    location /api/v1/resources/{rnd.getrandbits(48):012x} {{ }}" for _ in range(n)]
        out.append("  }")
    out.append("}")
    os.makedirs(prefix + "/logs", exist_ok=True); open(prefix + "/nginx.conf", "w").write("\n".join(out) + "\n"); return prefix + "/nginx.conf"

def run_t(arm, instr=False, env=None, wrap=()):
    pre = f"{W}/run/{arm}"; shutil.rmtree(pre, ignore_errors=True); os.makedirs(pre); c = conf(pre); tf = pre + "/time.txt"
    e = dict(os.environ); e.update(env or {})
    cmd = list(wrap) + ["/usr/bin/env", "time", "-f", "%e %U %S %M", "-o", tf, "taskset", "-c", ONE_CPU, f"{W}/{arm}{'-instr' if instr else ''}/objs/nginx", "-t", "-p", pre, "-c", c]
    a = cpu_times(); r = subprocess.run(cmd, env=e, capture_output=True, text=True); b = cpu_times(); bp = busy_pct(a, b, SIB_CPUS)
    w, u, s, m = open(tf).read().split()[-4:]
    return dict(wall_s=float(w), user_s=float(u), sys_s=float(s), cpu_s=float(u) + float(s), peak_rss_kb=int(m), ok="test is successful" in r.stderr, cpus0_15_busy_mean=sum(bp.values()) / max(len(bp), 1), cpus0_15_busy_max=max(bp.values(), default=0.0))

def measure(reps=3):
    os.makedirs(RAW, exist_ok=True); run_t("fix")                   # warm the page cache
    for rep in range(reps):
        for arm in (("parent", "fix") if rep % 2 == 0 else ("fix", "parent")):
            l0 = wait_load(); r = run_t(arm); r.update(slug=SLUG, arm=arm, rep=rep, loadavg_before=l0, quiet=dict(QUIET), loadavg_after=loadavg(), locations=sum(SIZES), servers=len(SIZES),
                nginx_version=subprocess.run([f"{W}/{arm}/objs/nginx", "-v"], capture_output=True, text=True).stderr.strip())
            open(RAW + "/runs.jsonl", "a").write(json.dumps(r) + "\n"); print(arm, rep, r, flush=True)

def perf():
    os.makedirs(RAW, exist_ok=True)
    for arm in ("parent", "fix"):
        data = f"{W}/perf-{arm}.data"; wait_load()
        rr = run_t(arm, wrap=["perf", "record", "-F", "2999", "--call-graph", "fp", "-o", data, "--"])
        txt, js = perf_summary(data, TARGET); js.update(rr, quiet=dict(QUIET)); open(f"{RAW}/perf-{arm}.txt", "w").write(txt + "\n"); json.dump(js, open(f"{RAW}/perf-{arm}.json", "w"), indent=1); print(arm); print(txt, flush=True)

def calls():
    os.makedirs(RAW, exist_ok=True)
    for arm in ("parent", "fix"):
        out = f"{W}/calls/{arm}"; shutil.rmtree(out, ignore_errors=True); os.makedirs(out); wait_load()
        rr = run_t(arm, instr=True, env={"CALLS_OUT": out + "/log"})
        res = analyze_calls(out + "/log", f"{W}/{arm}-instr/objs/nginx", TARGET, RAW, arm, depth0=True)
        json.dump(dict(rr, quiet=dict(QUIET)), open(f"{RAW}/calls-{arm}-resources.json", "w"), indent=1)
        t = fmt_calls(res, arm); open(f"{RAW}/calls-{arm}.txt", "w").write(t + "\n"); print(t, flush=True)

def report():
    rows = [json.loads(l) for l in open(RAW + "/runs.jsonl")]
    out = ["| arm | runs | wall s | user s | sys s | CPU s | peak RSS MB |", "|---|---|---|---|---|---|---|"]
    for arm in ("parent", "fix"):
        R = [r for r in rows if r["arm"] == arm]; m = lambda k: sum(r[k] for r in R) / len(R)
        sd = lambda k: (sum((r[k] - m(k)) ** 2 for r in R) / len(R)) ** .5
        out.append(f"| {arm} | {len(R)} | {m('wall_s'):.2f} (sd {sd('wall_s'):.2f}) | {m('user_s'):.2f} | {m('sys_s'):.2f} | {m('cpu_s'):.2f} | {m('peak_rss_kb') / 1024:.0f} |")
    out.append(f"load average before runs: {min(r['loadavg_before'] for r in rows):.2f} to {max(r['loadavg_before'] for r in rows):.2f}; all runs reported 'test is successful': {all(r['ok'] for r in rows)}")
    open(RAW + "/results.md", "w").write("\n".join(out) + "\n"); print("\n".join(out))

if __name__ == "__main__":
    a = sys.argv[1:]
    {"build": build, "measure": lambda: measure(int(a[1]) if len(a) > 1 else 3), "perf": perf, "calls": calls, "report": report}[a[0]]()
