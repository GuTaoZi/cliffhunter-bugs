#!/usr/bin/env python3
"""nginx/chash-tries-unbounded (ticket #1030): `hash ... consistent` keeps walking the hash ring, one point per try, until
it finds an available server; with a large ring and most servers unavailable one call runs hundreds of thousands of tries.

    run.py build            parent and fix worktrees (plain) and their per-call-timing copies, in $CLIFF_DATA/nginx-repro/chash
    run.py measure [REPS] [MODE]   alternate parent/fix, REPS runs each: wrk, worker CPU, peak RSS      (MODE mixed or alldown)
    run.py perf [MODE]      perf profile of the workers under load, each arm
    run.py calls [MODE]     per-call latency of ngx_http_upstream_get_chash_peer, each arm (the -finstrument-functions copies)
    run.py report           tables from raw/runs.jsonl
Run measure/perf/calls inside: tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 run.py ...'
CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS change the CPUs (24-31, 32-35, 36-39); CLIFF_RAW names a directory for the raw output instead of the recorded data.
"""
import json, os, shutil, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../../../.."))
sys.path.insert(0, ROOT + "/tools/reproduce/nginx")
from common import *
SLUG = "chash-tries-unbounded"; PARENT, FIX = "3a2ca34548ab", "a10ec2db91b4"
W = f"{WORK}/chash"; RAW = RAW_OVERRIDE or f"{ROOT}/data/experiments/2026-11-30-nginx-{SLUG}/raw"
TARGET = "ngx_http_upstream_get_chash_peer"
SRC = "src/http/modules/ngx_http_upstream_hash_module.c"
LOOP = "server = point[hp->hash % points->number].server;"
NDOWN, WLIVE = 16, 1       # 16 down servers, one live server of weight 1; 160 ring points per unit of weight
MODES = {"mixed": 100, "mixed500": 500, "alldown": 100, "typical": 1}   # mode -> weight of each down server; alldown has no live server; typical is the control: 4 live servers of weight 1, none down
PORT, BPORT = 15463, 15464        # the proxy; the backend listens on 15464-15467

def proxy_conf(prefix, mode):
    down = "\n".join(f"    server 127.0.0.1:{19001 + i} weight={MODES[mode]} down;" for i in range(NDOWN))
    live = f"    server 127.0.0.1:{BPORT} weight={WLIVE};" if mode != "alldown" else ""
    if mode == "typical": down = ""; live = "\n".join(f"    server 127.0.0.1:{BPORT + i};" for i in range(4))
    c = f"""daemon off; master_process on; worker_processes {PROXY_WORKERS}; pid {prefix}/nginx.pid; error_log {prefix}/error.log warn;
events {{ worker_connections 4096; }}
http {{
  access_log off;
  upstream u {{
    hash $request_id consistent;
{down}
{live}
    keepalive 64;
  }}
  server {{ listen 127.0.0.1:{PORT}; location / {{ proxy_pass http://u; proxy_http_version 1.1; proxy_set_header Connection ""; }} }}
}}
"""
    open(f"{prefix}/nginx.conf", "w").write(c); return f"{prefix}/nginx.conf"

def start_backend():
    pre = f"{W}/run/backend"; shutil.rmtree(pre, ignore_errors=True); os.makedirs(pre + "/www")
    open(pre + "/www/index.html", "w").write("hello from the backend\n")
    open(pre + "/nginx.conf", "w").write(f"""daemon off; worker_processes 2; pid {pre}/nginx.pid; error_log {pre}/error.log warn;
events {{ worker_connections 4096; }}
http {{ access_log off; keepalive_requests 1000000; keepalive_timeout 3600s;
  server {{ {" ".join(f"listen 127.0.0.1:{BPORT + i};" for i in range(4))} location / {{ root {pre}/www; }} }} }}
""")
    b = Nginx(f"{W}/fix/objs/nginx", pre, pre + "/nginx.conf", BACKEND_CPUS); assert http_up(BPORT); return b

def start_proxy(arm, mode, env=None, instr=False):
    pre = f"{W}/run/{arm}-{mode}"; shutil.rmtree(pre, ignore_errors=True); os.makedirs(pre)
    n = Nginx(f"{W}/{arm}{'-instr' if instr else ''}/objs/nginx", pre, proxy_conf(pre, mode), PROXY_CPUS, env)
    assert http_up(PORT), open(pre + "/stderr.log").read(); return n

def build():
    os.makedirs(W, exist_ok=True)
    b = ROOT + "/tools/reproduce/nginx/build.py"
    for arm, c in (("parent", PARENT), ("fix", FIX)):
        subprocess.check_call([sys.executable, b, "plain", f"{W}/{arm}", c])
        subprocess.check_call([sys.executable, b, "instr", f"{W}/{arm}", f"{W}/{arm}-instr", f"{SRC}=#include <ngx_http.h>=>#include <ngx_http.h>\nextern void calls_bb(void);",
                               f"{SRC}={LOOP}=>{LOOP} calls_bb();"])

def measure(reps=3, mode="mixed", secs=15):
    os.makedirs(RAW, exist_ok=True); be = start_backend()
    try:
        for rep in range(reps):
            for arm in (("parent", "fix") if rep % 2 == 0 else ("fix", "parent")):
                l0 = wait_load(); n = start_proxy(arm, mode); ws = n.workers()
                wrk(f"http://127.0.0.1:{PORT}/", 3)                     # warm-up
                c0 = {p: cpu_s(p) for p in ws}; b0 = {p: cpu_s(p) for p in be.workers()}; t0 = time.time()
                j, txt = wrk(f"http://127.0.0.1:{PORT}/", secs)
                wall = time.time() - t0; cpu = sum(cpu_s(p) - c0[p] for p in ws); bcpu = sum(cpu_s(p) - b0[p] for p in be.workers() if p in b0)
                hwm = [hwm_kb(p) for p in ws]; mh = hwm_kb(n.pid); l1 = loadavg(); n.stop()
                r = dict(slug=SLUG, mode=mode, arm=arm, rep=rep, loadavg_before=l0, quiet=dict(QUIET), loadavg_after=l1, wall_s=wall, wrk=j, server_cpu_s=cpu,
                         backend_cpu_s=bcpu, workers=len(ws), worker_hwm_kb_max=max(hwm), worker_hwm_kb_sum=sum(hwm), master_hwm_kb=mh,
                         nginx_version=subprocess.run([f"{W}/{arm}/objs/nginx", "-v"], capture_output=True, text=True).stderr.strip())
                open(RAW + "/runs.jsonl", "a").write(json.dumps(r) + "\n"); open(f"{RAW}/wrk-{mode}-{arm}-{rep}.txt", "w").write(txt)
                print(arm, mode, rep, "rps %.0f p50 %d p99 %d max %d us cpu %.1fs rss %d MB" % (j["requests"] / (j["duration_us"] / 1e6), j["p50"], j["p99"], j["max"], cpu, max(hwm) / 1024), flush=True)
    finally: be.stop()

def perf(mode="mixed"):
    os.makedirs(RAW, exist_ok=True); be = start_backend()
    try:
        for arm in ("parent", "fix"):
            wait_load(); n = start_proxy(arm, mode); ws = n.workers(); wrk(f"http://127.0.0.1:{PORT}/", 2)
            c0 = {p: cpu_s(p) for p in ws}; t, box = wrk_bg(f"http://127.0.0.1:{PORT}/", 14); time.sleep(3)
            data = f"{W}/perf-{arm}-{mode}.data"; perf_record(ws, data, 8); t.join()
            cpu = sum(cpu_s(p) - c0[p] for p in ws); hwm = [hwm_kb(p) for p in ws]; n.stop()
            txt, js = perf_summary(data, TARGET); js.update(quiet=dict(QUIET), server_cpu_s=cpu, window_s=14, worker_hwm_kb_max=max(hwm), wrk=box.get("json"))
            open(f"{RAW}/perf-{arm}-{mode}.txt", "w").write(txt + "\n"); json.dump(js, open(f"{RAW}/perf-{arm}-{mode}.json", "w"), indent=1); print(arm, mode); print(txt, flush=True)
    finally: be.stop()

def calls(mode="mixed"):
    os.makedirs(RAW, exist_ok=True); be = start_backend()
    try:
        for arm in ("parent", "fix"):
            out = f"{W}/calls/{arm}-{mode}"; shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
            wait_load(); n = start_proxy(arm, mode, {"CALLS_OUT": out + "/log"}, instr=True)
            ws = n.workers(); c0 = {p: cpu_s(p) for p in ws}; j, _ = wrk(f"http://127.0.0.1:{PORT}/", 10)
            cpu = sum(cpu_s(p) - c0[p] for p in ws); hwm = [hwm_kb(p) for p in ws]; n.stop(); time.sleep(1)
            json.dump(dict(quiet=dict(QUIET), server_cpu_s=cpu, window_s=10, worker_hwm_kb_max=max(hwm), wrk=j), open(f"{RAW}/calls-{arm}-{mode}-resources.json", "w"), indent=1)
            res = analyze_calls(out + "/log", f"{W}/{arm}-instr/objs/nginx", TARGET, RAW, f"{arm}-{mode}", skip_pids={n.pid})
            t = fmt_calls(res, f"{arm}, {mode}"); open(f"{RAW}/calls-{arm}-{mode}.txt", "w").write(t + "\n"); print(t, flush=True)
    finally: be.stop()

def report():
    rows = [json.loads(l) for l in open(RAW + "/runs.jsonl")]; out = []
    for mode in sorted({r["mode"] for r in rows}):
        out += [f"mode {mode}", "| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | peak RSS worker MB (max / sum) | non-2xx |", "|---|---|---|---|---|---|---|---|---|---|"]
        for arm in ("parent", "fix"):
            R = [r for r in rows if r["mode"] == mode and r["arm"] == arm]
            if not R: continue
            f = lambda g: (lambda v: f"{sum(v) / len(v):,.0f} (sd {(sum((x - sum(v) / len(v)) ** 2 for x in v) / len(v)) ** .5:,.0f})")([g(r) for r in R])
            rps = lambda r: r["wrk"]["requests"] / (r["wrk"]["duration_us"] / 1e6)
            out.append(f"| {arm} | {len(R)} | {f(rps)} | {f(lambda r: r['wrk']['p50'])} | {f(lambda r: r['wrk']['p99'])} | {f(lambda r: r['wrk']['max'])} | "
                       f"{sum(r['server_cpu_s'] for r in R) / len(R):.1f} | {1000 * sum(r['server_cpu_s'] for r in R) / sum(r['wrk']['requests'] for r in R):.3f} | "
                       f"{max(r['worker_hwm_kb_max'] for r in R) / 1024:.1f} / {sum(r['worker_hwm_kb_sum'] for r in R) / len(R) / 1024:.1f} | {sum(r['wrk']['err_status'] for r in R)} |")
        out.append(f"load average before runs: {min(r['loadavg_before'] for r in rows if r['mode'] == mode):.2f} to {max(r['loadavg_before'] for r in rows if r['mode'] == mode):.2f}\n")
    open(RAW + "/results.md", "w").write("\n".join(out)); print("\n".join(out))

if __name__ == "__main__":
    a = sys.argv[1:]
    {"build": lambda: build(), "measure": lambda: measure(int(a[1]) if len(a) > 1 else 3, a[2] if len(a) > 2 else "mixed"),
     "perf": lambda: perf(*a[1:2]), "calls": lambda: calls(*a[1:2]), "report": lambda: report()}[a[0]]()
