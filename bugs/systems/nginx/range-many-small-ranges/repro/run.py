#!/usr/bin/env python3
"""nginx/range-many-small-ranges (GitHub issue #988, fix cb9252ae6): a Range request with many one-byte ranges is served
as a multipart response with one header and one body piece per range, and the limit only compared the ranges' own bytes
with the file size.  The fix adds 256 bytes per range to the size it compares, so on a small file such a request gets 200.

    run.py build                   parent and fix worktrees (plain) and their per-call-timing copies, in $CLIFF_DATA/nginx-repro/range (run outside inenv)
    run.py measure [REPS] [MODE]   alternate parent/fix, REPS runs each (MODE mixed: 1 in 10 requests has 700 ranges; allranges: every request)
    run.py perf [MODE]             perf profile of the workers under load, each arm
    run.py calls [MODE]            per-call latency of the range filter's functions (the -finstrument-functions copies)
    run.py report
Run inside: tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 run.py ...'   (builds: tools/reproduce/nginx/build.py, see README)
CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS change the CPUs (24-31, 32-35); CLIFF_RAW names a directory for the raw output instead of the recorded data.
"""
import json, os, shutil, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../../../.."))
sys.path.insert(0, ROOT + "/tools/reproduce/nginx")
from common import *
SLUG = "range-many-small-ranges"; PARENT, FIX = "cb9252ae6^", "cb9252ae6"
W = f"{WORK}/range"; RAW = RAW_OVERRIDE or f"{ROOT}/data/experiments/2026-11-30-nginx-{SLUG}/raw"
TARGETS = ["ngx_http_range_multipart_header", "ngx_http_range_body_filter", "ngx_http_range_parse", "ngx_http_range_header_filter"]
MODES = {"mixed": 10, "allranges": 1}; RANGES = 700; PORT = 15468; FILE_BYTES = 65536
os.environ["WRK_REPORT"] = ROOT + "/tools/reproduce/nginx/wrk_report.lua"

def build():
    os.makedirs(W, exist_ok=True); b = ROOT + "/tools/reproduce/nginx/build.py"; F = "src/http/modules/ngx_http_range_filter_module.c"
    specs = [f"{F}=#include <ngx_http.h>=>#include <ngx_http.h>\nextern void calls_bb(void);",
             f"{F}=range = ngx_array_push(&ctx->ranges);=>range = ngx_array_push(&ctx->ranges); calls_bb();",                      # the parse loop
             f"{F}=range[i].content_range.len = ngx_sprintf(range[i].content_range.data,=>calls_bb(); range[i].content_range.len = ngx_sprintf(range[i].content_range.data,"]   # the header loop
    for arm, c in (("parent", PARENT), ("fix", FIX)):
        subprocess.check_call([sys.executable, b, "plain", f"{W}/{arm}", c])
        subprocess.check_call([sys.executable, b, "instr", f"{W}/{arm}", f"{W}/{arm}-instr"] + specs)

def start(arm, mode, env=None, instr=False):
    pre = f"{W}/run/{arm}-{mode}"; shutil.rmtree(pre, ignore_errors=True); os.makedirs(pre + "/www")
    open(pre + "/www/file.bin", "wb").write(bytes(range(256)) * (FILE_BYTES // 256))
    open(pre + "/nginx.conf", "w").write(f"""daemon off; master_process on; worker_processes {PROXY_WORKERS}; pid {pre}/nginx.pid; error_log {pre}/error.log warn;
events {{ worker_connections 4096; }}
http {{ access_log off; sendfile on; keepalive_requests 1000000; keepalive_timeout 3600s;
  server {{ listen 127.0.0.1:{PORT}; location / {{ root {pre}/www; }} }} }}
""")
    os.environ["EVERY"] = str(MODES[mode]); os.environ["RANGES"] = str(RANGES)
    n = Nginx(f"{W}/{arm}{'-instr' if instr else ''}/objs/nginx", pre, pre + "/nginx.conf", PROXY_CPUS, env)
    assert http_up(PORT, "/file.bin"), open(pre + "/stderr.log").read(); return n
LUA = os.path.dirname(os.path.abspath(__file__)) + "/range_load.lua"; URL = f"http://127.0.0.1:{PORT}/file.bin"

def measure(reps=3, mode="mixed", secs=15):
    os.makedirs(RAW, exist_ok=True)
    for rep in range(reps):
        for arm in (("parent", "fix") if rep % 2 == 0 else ("fix", "parent")):
            l0 = wait_load(); n = start(arm, mode); ws = n.workers(); wrk(URL, 3, script=LUA)
            c0 = {p: cpu_s(p) for p in ws}; t0 = time.time(); j, txt = wrk(URL, secs, script=LUA); wall = time.time() - t0
            cpu = sum(cpu_s(p) - c0[p] for p in ws); hwm = [hwm_kb(p) for p in ws]; mh = hwm_kb(n.pid); l1 = loadavg(); n.stop()
            r = dict(slug=SLUG, mode=mode, arm=arm, rep=rep, loadavg_before=l0, quiet=dict(QUIET), loadavg_after=l1, wall_s=wall, wrk=j, server_cpu_s=cpu, workers=len(ws),
                     worker_hwm_kb_max=max(hwm), worker_hwm_kb_sum=sum(hwm), master_hwm_kb=mh, ranges=RANGES, every=MODES[mode], file_bytes=FILE_BYTES,
                     nginx_version=subprocess.run([f"{W}/{arm}/objs/nginx", "-v"], capture_output=True, text=True).stderr.strip())
            open(RAW + "/runs.jsonl", "a").write(json.dumps(r) + "\n"); open(f"{RAW}/wrk-{mode}-{arm}-{rep}.txt", "w").write(txt)
            print(arm, mode, rep, "rps %.0f p50 %d p99 %d max %d us cpu %.1fs rss %d MB" % (j["requests"] / (j["duration_us"] / 1e6), j["p50"], j["p99"], j["max"], cpu, max(hwm) / 1024), flush=True)

def perf(mode="mixed"):
    os.makedirs(RAW, exist_ok=True)
    for arm in ("parent", "fix"):
        wait_load(); n = start(arm, mode); ws = n.workers(); wrk(URL, 2, script=LUA)
        c0 = {p: cpu_s(p) for p in ws}; t, box = wrk_bg(URL, 14, script=LUA); time.sleep(3)
        data = f"{W}/perf-{arm}-{mode}.data"; perf_record(ws, data, 8); t.join()
        cpu = sum(cpu_s(p) - c0[p] for p in ws); hwm = [hwm_kb(p) for p in ws]; n.stop()
        txt, js = perf_summary(data, TARGETS[0])
        for tg in TARGETS[1:]:
            t2, j2 = perf_summary(data, tg); txt += "\n" + [l for l in t2.splitlines() if l.startswith(tg + ":")][0]; js[tg] = {"self": j2["target_self"], "inclusive": j2["target_inclusive"]}
        js.update(quiet=dict(QUIET), server_cpu_s=cpu, window_s=14, worker_hwm_kb_max=max(hwm), wrk=box.get("json"))
        open(f"{RAW}/perf-{arm}-{mode}.txt", "w").write(txt + "\n"); json.dump(js, open(f"{RAW}/perf-{arm}-{mode}.json", "w"), indent=1); print(arm, mode); print(txt, flush=True)

def calls(mode="mixed"):
    os.makedirs(RAW, exist_ok=True)
    for arm in ("parent", "fix"):
        out = f"{W}/calls/{arm}-{mode}"; shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
        wait_load(); n = start(arm, mode, {"CALLS_OUT": out + "/log"}, instr=True); ws = n.workers(); c0 = {p: cpu_s(p) for p in ws}
        j, _ = wrk(URL, 10, script=LUA); cpu = sum(cpu_s(p) - c0[p] for p in ws); hwm = [hwm_kb(p) for p in ws]; mpid = n.pid; n.stop(); time.sleep(1)
        json.dump(dict(quiet=dict(QUIET), server_cpu_s=cpu, window_s=10, worker_hwm_kb_max=max(hwm), wrk=j), open(f"{RAW}/calls-{arm}-{mode}-resources.json", "w"), indent=1)
        lines = []
        for tg in TARGETS:
            res = analyze_calls(out + "/log", f"{W}/{arm}-instr/objs/nginx", tg, RAW, f"{arm}-{mode}-{tg.replace('ngx_http_range_', '')}", skip_pids={mpid})
            if tg == TARGETS[0]: lines.append(fmt_calls(res, f"{arm}, {mode}"))
            elif "target" in res: lines.append(f"{tg}: loop count per call mean {res['bb']['mean']:.1f}, p99 {res['bb']['p99']:.0f}, max {res['bb']['max']:.0f}; Pearson {res['pearson']:.3f}, Spearman {res['spearman']:.3f}, {res['us_per_bb_slope'] * 1000:.1f} ns per count")
        t = "\n".join(lines); open(f"{RAW}/calls-{arm}-{mode}.txt", "w").write(t + "\n"); print(t, flush=True)

def report():
    rows = [json.loads(l) for l in open(RAW + "/runs.jsonl")]; out = []
    for mode in sorted({r["mode"] for r in rows}):
        out += [f"mode {mode}", "| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | response KB per request | peak RSS worker MB (max / sum) |", "|---|---|---|---|---|---|---|---|---|---|"]
        for arm in ("parent", "fix"):
            R = [r for r in rows if r["mode"] == mode and r["arm"] == arm]
            if not R: continue
            f = lambda g: (lambda v: f"{sum(v) / len(v):,.0f} (sd {(sum((x - sum(v) / len(v)) ** 2 for x in v) / len(v)) ** .5:,.0f})")([g(r) for r in R])
            rps = lambda r: r["wrk"]["requests"] / (r["wrk"]["duration_us"] / 1e6)
            out.append(f"| {arm} | {len(R)} | {f(rps)} | {f(lambda r: r['wrk']['p50'])} | {f(lambda r: r['wrk']['p99'])} | {f(lambda r: r['wrk']['max'])} | "
                       f"{sum(r['server_cpu_s'] for r in R) / len(R):.1f} | {1000 * sum(r['server_cpu_s'] for r in R) / sum(r['wrk']['requests'] for r in R):.3f} | "
                       f"{sum(r['wrk']['bytes'] for r in R) / sum(r['wrk']['requests'] for r in R) / 1024:.1f} | {max(r['worker_hwm_kb_max'] for r in R) / 1024:.1f} / {sum(r['worker_hwm_kb_sum'] for r in R) / len(R) / 1024:.1f} |")
        out.append(f"load average before runs: {min(r['loadavg_before'] for r in rows if r['mode'] == mode):.2f} to {max(r['loadavg_before'] for r in rows if r['mode'] == mode):.2f}\n")
    open(RAW + "/results.md", "w").write("\n".join(out)); print("\n".join(out))

if __name__ == "__main__":
    a = sys.argv[1:]
    {"build": build, "measure": lambda: measure(int(a[1]) if len(a) > 1 else 3, a[2] if len(a) > 2 else "mixed"), "perf": lambda: perf(*a[1:2]), "calls": lambda: calls(*a[1:2]), "report": report}[a[0]]()
