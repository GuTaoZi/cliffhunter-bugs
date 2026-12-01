# haproxy/chash-scan-unbounded

Reproduced, a fixed bug (parent vs fix): consistent hashing over servers of weight 256 and 1 with maxconn affinity walks the hash ring node by node past a full server; chash_get_server_hash is the top user-space self-time symbol (perf 14.35% vs 1.70%), per-call latency CV 1.551 vs 0.665 (mean 1.404 vs 0.254 us, p99 6.98 vs 0.852 us, max 515 vs 25 us), and the loop rounds (mean 101.14, max 8,214) correlate with latency at r=0.9454 (10.8 ns per round); end to end the fix queues on the full server instead of spilling over: 399k vs 273k req/s, p50 211 vs 321 us, p99 304 vs 423 us, proxy CPU 5.55 vs 5.09 cores, peak RSS 40.1 vs 40.1 MB

- **Upstream:** fixed upstream in bb782e2f4 (<https://github.com/haproxy/haproxy/commit/bb782e2f4>)
- **Effect:** cpu, small: proxy CPU 5.55 vs 5.09 cores (+9%) and chash_get_server_hash 14.35% vs 1.70% of user-space samples; no cost to clients: the fix queues on the full server instead of spilling over, so 399k vs 273k requests/s, p50 211 vs 321 us, p99 304 vs 423 us; peak RSS 40.1 vs 40.1 MB
- **Fit for the per-call timing study:** fit: `chash_get_server_hash` is the top user-space symbol (14.35% of samples), its per-call CV is 1.551, and the count of ring nodes visited explains the slow calls (r = 0.945) (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P60, report: [experiments/reproductions/2026-11-30-haproxy-chash-scan-unbounded/README.md](../../../../experiments/reproductions/2026-11-30-haproxy-chash-scan-unbounded/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh); wrk and perf (Nix, or deps-ubuntu.sh wrk perf); a clone of HAProxy (tools/reproduce/setup.sh haproxy); 16 free CPUs (default: proxy 0-7, wrk 8-11, origin 12-15; CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS set others); a hard open-files limit (ulimit -Hn) of at least 400,017: HAProxy refuses to start with the configurations' maxconn 200000 below it

**Build:**

```sh
tools/reproduce/build.sh haproxy d9550ce4f300
tools/reproduce/build.sh haproxy bb782e2f48fa
tools/reproduce/build.sh haproxy d9550ce4f300 bugs/systems/haproxy/chash-scan-unbounded/repro/shim-parent.patch
tools/reproduce/build.sh haproxy bb782e2f48fa bugs/systems/haproxy/chash-scan-unbounded/repro/shim-fix.patch
```

**Run:**

```sh
tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/chash-scan-unbounded/repro/run.py --reps 3'
```

**Writes:** data/experiments/2026-11-30-haproxy-chash-scan-unbounded/raw/ (runs.jsonl, results.md, {parent,fix}.perf-top.txt, {parent,fix}.perf-stack.txt, {parent,fix}.shim.json); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 6

**Notes:** run.py does three parts one after the other (runs: the measured table; perf: a profile per arm; shim: the per-call timing per arm), --parts picks some, --reps and --secs shorten them; the origin that answers 200 is the build of bb782e2f48fa; runs.jsonl is appended to, so use a fresh CLIFF_RAW directory. Ports 15451 and 15461

## The report

Copied from [`experiments/reproductions/2026-11-30-haproxy-chash-scan-unbounded/README.md`](../../../../experiments/reproductions/2026-11-30-haproxy-chash-scan-unbounded/README.md).

### P60 haproxy-chash-scan-unbounded: consistent hashing walks the hash ring one node at a time past a full server

Reproduced on 2026-11-30 (third system after databases and caches: a proxy). Code: `bugs/systems/haproxy/chash-scan-unbounded/repro/`; raw data: `data/experiments/2026-11-30-haproxy-chash-scan-unbounded/raw/`.

**The bug.** With `balance uri`, `hash-type consistent` and `hash-preserve-affinity maxconn`, `chash_get_server_hash()` finds the ring node closest to the request's hash; if that node's server is at `maxconn` it steps to the next node with `eb32_next()` until it meets a server with room. A server of weight 256 owns 4,096 of the ring's 4,112 nodes (16 per weight point), the server of weight 1 owns 16, so after a node of the big server it takes 256 steps on average, and up to 4,096, to reach the small one; when both are full the walk goes around the ring twice (8,224 steps). Fixed upstream by the maintainer in bb782e2f4 (2026-11-13, "OPTIM: lb-chash: limit the scan to few consecutive nodes"): stop after 3 consecutive nodes of the same server, and after twice the number of servers.

**Arms.** Parent d9550ce4f against the fix bb782e2f4, both built by `tools/reproduce/build.sh haproxy` (GCC 15.3, `make TARGET=linux-glibc`, `-O2 -g -fno-omit-frame-pointer -fcommon -std=gnu11`, no TLS, PCRE or zlib), each run on 8 threads pinned to CPUs 0-7; the origin (a second HAProxy answering `200 ok` from `http-request return`) on CPUs 12-15 and `wrk` on CPUs 8-11. Arms alternate within each repetition (the order flips on even repetitions); 3 repetitions of 20 s after a 3 s warm-up. Before each run the script waits until CPUs 0-15 and CPUs 24-39 (the hyper-thread siblings of 0-15, where another job works) are both under 5% busy; each run records the busy share of the siblings during its 20 s window (`sib_busy_window` in `runs.jsonl`; at most 0.2% here), and a run with the siblings over 5% busy is repeated (0 runs were, in `runs-noisy.jsonl`). The one-minute load average before each run (8.2 to 11.3) is recorded too; it counts our own previous runs (about 16 busy threads each), so it is not the gate.

A first run of the same script, taken while another job was measuring on the sibling CPUs, is kept in `raw/first-run-shared-cores/` (parent vs fix: 398k vs 272k req/s, p99 305 vs 427 us, proxy CPU 5.57 vs 5.11 cores); the tables below are the re-run.

**Results** (median of the repetitions; `raw/results.md`, per-run lines in `raw/runs.jsonl`):

| metric | parent (median of 3) | fix (median) | parent / fix |
|---|---|---|---|
| requests per second | 3.99e+05 | 2.731e+05 | 1.46 |
| p50 latency, us | 211 | 321 | 0.657 |
| p99 latency, us | 304 | 423 | 0.719 |
| max latency, us | 2090 | 1.82e+04 | 0.115 |
| proxy CPU, cores | 5.55 | 5.09 | 1.09 |
| proxy CPU, s | 116.7 | 107 | 1.09 |
| origin CPU, cores | 2.32 | 2.07 | 1.12 |
| wrk CPU, s | 46.03 | 40.52 | 1.14 |
| proxy peak RSS, MB | 40.1 | 40.1 | 1 |
| load average before | 9.27 | 9.51 | 0.975 |
| busy share of CPUs 24-39 (siblings), % | 0.1 | 0.1 | 1 |

wrk's own CPU and peak RSS are in `runs.jsonl` (`wrk_cpu_s`, `wrk_peak_rss_mb`). Latency is the client's (wrk, closed loop).

**Where the time goes (perf).** `perf record -e cpu-clock:u -F 999 -g -p <proxy>` for 20 s under the same load, user space only, frame-pointer call graphs. Top self-time symbols, parent then fix (`raw/parent.perf-top.txt`, `raw/fix.perf-top.txt`):

parent:
```
14.35%  [.] chash_get_server_hash                   -      -
4.11%  [.] process_stream                          -      -
3.56%  [.] run_tasks_from_lists                    -      -
2.87%  [.] stream_process_counters                 -      -
2.87%  [.] conn_backend_get                        -      -
2.17%  [.] stream_set_backend                      -      -
1.99%  [.] h1_headers_to_hdr_list                  -      -
1.96%  [.] raw_sock_from_buf                       -      -
```

fix:
```
4.99%  [.] pl_wait_unlock_long.constprop.0.isra.0  -      -
4.29%  [.] run_tasks_from_lists                    -      -
3.93%  [.] process_stream                          -      -
3.79%  [.] conn_backend_get                        -      -
3.06%  [.] pendconn_process_next_strm              -      -
2.32%  [.] _do_poll                                -      -
2.24%  [.] process_srv_queue                       -      -
2.23%  [.] __syscall_cancel_arch_end               -      -
```

The symptom function is `chash_get_server_hash`; its callers in the parent are in `raw/parent.perf-stack.txt`:
```
    14.35%  haproxy  haproxy      
            |          
            |--6.66%--chash_get_server_hash
            |          |          
            |           --6.66%--assign_server
            |                     assign_server_and_queue
            |                     srv_redispatch_connect
            |                     back_handle_st_req
            |                     process_stream
            |                     switch_exec_ctx (inlined)
            |                     run_tasks_from_lists
            |                     process_runnable_tasks
            |                     run_poll_loop
            |                     run_thread_poll_loop
            |          
            |--4.80%--eb_walk_down (inlined)
            |          |          
            |           --4.73%--eb_next (inlined)
            |                     eb32_next (inlined)
            |                     chash_get_server_hash
            |                     assign_server
            |                     assign_server_and_queue
```

**Per-call latency of `chash_get_server_hash`** (timing shim from `tools/reproduce/haproxy_shim.py`: the time stamp counter read on entry and on return, callees included, with the loop count of each call; one record per call, `raw/*.shim.json`, from a separate 20 s run of a build with the shim; the buffer keeps the first 4 Mi calls of each thread and counts the rest as dropped):

| | parent | fix |
|---|---|---|
| calls recorded | 9,137,632 | 6,367,169 |
| calls dropped (buffer full) | 0 | 0 |
| calls per second (all calls over the process's life) | 362,604 | 252,665 |
| mean, us | 1.404 | 0.254 |
| coefficient of variation | 1.551 | 0.665 |
| coefficient of variation without the slowest 0.01% of calls | 1.371 | 0.63 |
| five slowest calls, us | [455.0, 463.9, 482.0, 514.0, 514.9] | [17.2, 18.5, 19.4, 23.0, 25.4] |
| p50, us | 0.735 | 0.228 |
| p99, us | 6.98 | 0.852 |
| p99.9, us | 17.537 | 2.214 |
| max, us | 514.865 | 25.373 |
| loop rounds per call, mean | 101.14 | 2.71 |
| loop rounds per call, max | 8214 | 3 |
| correlation of rounds with latency (Pearson r) | 0.9454 | -0.081 |
| latency per round, us (regression slope) | 0.01075 | -0.01558 |

Parent, by loop rounds in the call (calls, mean latency in us, share of all time in the function):

| rounds | calls | mean us | share of time |
|---|---|---|---|
| 0 | 3,767,422 | 0.267 | 8% |
| 1 | 30,385 | 0.362 | 0% |
| 2-9 | 202,877 | 0.425 | 1% |
| 10-99 | 2,031,215 | 0.958 | 15% |
| 100-999 | 3,073,966 | 2.971 | 71% |
| 1000+ | 31,767 | 20.527 | 5% |

**The count that explains the slow calls:** the loop at `src/lb_chash.c:486` at the parent (`next = eb32_next(next);`), bumped once per round by the shim (`cliff_cnt++`).

**Developer discussion.**

- https://github.com/haproxy/haproxy/commit/bb782e2f4 (the commit message is the whole discussion: no issue or list thread was found; it gives the 256 and 4,096 figures and the two limits)
- sibling commits of the same day: d9550ce4f (one server: no scan) and e6ed42090 (random draws)

**What the developers looked at.** The commit message names the symptom as "high CPU usage with consistent hashing" in "strongly imbalanced configs such as one server of weight 256 and another one of weight 1", gives the expected scan length from the ring geometry (average 256, worst 4,096 consecutive nodes of one server) and picks limits from it (3 same-server nodes, 2 x the server count). No profile or log is quoted; the numbers are reasoning about the ring.

**Benchmark to run for the placement check.** `reg-tests/balance/balance-hash-maxconn.vtc` and `balance-hash-maxqueue.vtc` run the two affinity paths this bug sits in (they need VTest, which was not run here, and check which server is chosen, not what the choice costs). For the cost: `wrk` against `balance uri` or `url_param` with `hash-type consistent`, skewed weights and `maxconn` (as here); with equal weights the walk is a few nodes long, so only a skewed weight or a full server shows it.

**Fit for the metric-placement tool: yes.** `chash_get_server_hash` is 14.35% of the parent's user-space samples (1.70% in the fix); fixed upstream; discussed (links above); reproduced on one machine with `wrk`; its per-call latency varies widely in the parent (CV 1.551, at least 1; 0.665 in the fix) and a count explains the slow calls (loop rounds, r=0.9454).

**Limits.** The latency distribution comes from a source-level timing shim (XRay was tried and works with clang 21 here, but carries no per-call count), not Pin or Dyninst; the shim run is a separate run from the measured ones, so its throughput is not used. User-space samples only (`cpu-clock:u`). Closed-loop `wrk`, one origin, loopback. The two hyper-threads of a physical core share its caches and execution units, so a busy sibling slows a run; that is why the sibling CPUs are checked.

## Files

- [`repro/run.py`](repro/run.py)
- [`repro/shim-fix.patch`](repro/shim-fix.patch)
- [`repro/shim-parent.patch`](repro/shim-parent.patch)
- [`repro/uris.lua`](repro/uris.lua)
