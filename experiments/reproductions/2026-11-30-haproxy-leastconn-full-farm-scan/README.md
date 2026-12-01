# P61 haproxy-leastconn-full-farm-scan: leastconn visits every saturated server for each request that will only be queued

Reproduced on 2026-11-30 (third system after databases and caches: a proxy). Code: `bugs/systems/haproxy/leastconn-full-farm-scan/repro/`; raw data: `data/experiments/2026-11-30-haproxy-leastconn-full-farm-scan/raw/`.

**The bug.** With `balance leastconn` and `maxconn` on each server, `fwlc_get_next_server()` (`src/lb_fwlc.c`) walks the servers in least-connections order and skips the ones at `maxconn`, under the backend's `lbprm` spin lock. When the whole farm is full it visits all N servers and finds none, and the request goes to the backend queue anyway. Fixed in 82cd5c13a (2020-09-29, "OPTIM: backend: skip LB when we know the backend is full"): in `assign_server()` (`src/backend.c`), when the backend queue is not empty (`be->nbpend`), leastconn, first, roundrobin and static-rr go straight to the queue.

**Arms.** Parent b88ae1802 against the fix 82cd5c13a, both built by `tools/reproduce/build.sh haproxy` (GCC 15.3, `make TARGET=linux-glibc`, `-O2 -g -fno-omit-frame-pointer -fcommon -std=gnu11`, no TLS, PCRE or zlib), each run on 8 threads pinned to CPUs 0-7; the origin (a second HAProxy answering `200 ok` from `http-request return`) on CPUs 12-15 and `wrk` on CPUs 8-11. Arms alternate within each repetition (the order flips on even repetitions); 3 repetitions of 20 s after a 3 s warm-up. Before each run the script waits until CPUs 0-15 and CPUs 24-39 (the hyper-thread siblings of 0-15, where another job works) are both under 5% busy; each run records the busy share of the siblings during its 20 s window (`sib_busy_window` in `runs.jsonl`; at most 0.2% here), and a run with the siblings over 5% busy is repeated (0 runs were, in `runs-noisy.jsonl`). The one-minute load average before each run (10.1 to 10.7) is recorded too; it counts our own previous runs (about 16 busy threads each), so it is not the gate.

A first run of the same script, taken while another job was measuring on the sibling CPUs, is kept in `raw/first-run-shared-cores/` (parent vs fix: 272k vs 282k req/s, p99 2900 vs 2690 us, proxy CPU 6.16 vs 6.14 cores); the tables below are the re-run.

**Results** (median of the repetitions; `raw/results.md`, per-run lines in `raw/runs.jsonl`):

| metric | parent (median of 3) | fix (median) | parent / fix |
|---|---|---|---|
| requests per second | 2.77e+05 | 2.819e+05 | 0.983 |
| p50 latency, us | 1670 | 1650 | 1.01 |
| p99 latency, us | 2900 | 2700 | 1.07 |
| max latency, us | 9210 | 9190 | 1 |
| proxy CPU, cores | 6.15 | 6.12 | 1 |
| proxy CPU, s | 129.2 | 128.5 | 1.01 |
| origin CPU, cores | 1.95 | 1.94 | 1.01 |
| wrk CPU, s | 29.47 | 30.87 | 0.955 |
| proxy peak RSS, MB | 36.5 | 36.2 | 1.01 |
| load average before | 10.11 | 10.32 | 0.98 |
| busy share of CPUs 24-39 (siblings), % | 0.1 | 0.2 | 0.5 |

wrk's own CPU and peak RSS are in `runs.jsonl` (`wrk_cpu_s`, `wrk_peak_rss_mb`). Latency is the client's (wrk, closed loop).

**Where the time goes (perf).** `perf record -e cpu-clock:u -F 999 -g -p <proxy>` for 20 s under the same load, user space only, frame-pointer call graphs. Top self-time symbols, parent then fix (`raw/parent.perf-top.txt`, `raw/fix.perf-top.txt`):

parent:
```
22.08%  [.] fwlc_srv_reposition                  -      -
14.29%  [.] fwlc_get_next_server                 -      -
5.44%  [.] run_tasks_from_lists                 -      -
4.10%  [.] process_stream                       -      -
3.07%  [.] pool_alloc                           -      -
2.86%  [.] eb_insert_dup                        -      -
2.85%  [.] eb32_insert                          -      -
2.48%  [.] pool_alloc                           -      -
```

fix:
```
20.94%  [.] fwlc_srv_reposition                  -      -
10.48%  [.] fwlc_get_next_server                 -      -
5.95%  [.] run_tasks_from_lists                 -      -
4.19%  [.] process_stream                       -      -
3.30%  [.] pool_alloc                           -      -
3.04%  [.] eb_insert_dup                        -      -
2.75%  [.] eb32_insert                          -      -
2.57%  [.] pool_alloc                           -      -
```

The symptom function is `fwlc_get_next_server`; its callers in the parent are in `raw/parent.perf-stack.txt`:
```
    14.29%  haproxy  haproxy      
            |          
            |--11.25%--fwlc_get_next_server
            |          |          
            |           --11.25%--assign_server
            |                     assign_server_and_queue
            |                     srv_redispatch_connect
            |                     back_handle_st_req
            |                     process_stream
            |                     run_tasks_from_lists
            |                     process_runnable_tasks
            |                     run_poll_loop
            |                     run_thread_poll_loop
            |          
             --2.87%--eb_walk_down (inlined)
                       |          
                       |--1.87%--eb_first (inlined)
                       |          eb32_first (inlined)
                       |          fwlc_get_next_server
                       |          assign_server
                       |          assign_server_and_queue
                       |          srv_redispatch_connect
```

**Per-call latency of `fwlc_get_next_server`** (timing shim from `tools/reproduce/haproxy_shim.py`: the time stamp counter read on entry and on return, callees included, with the loop count of each call; one record per call, `raw/*.shim.json`, from a separate 20 s run of a build with the shim; the buffer keeps the first 4 Mi calls of each thread and counts the rest as dropped):

| | parent | fix |
|---|---|---|
| calls recorded | 6,400,193 | 6,028,340 |
| calls dropped (buffer full) | 0 | 0 |
| calls per second (all calls over the process's life) | 253,976 | 239,220 |
| mean, us | 2.328 | 1.918 |
| coefficient of variation | 2.414 | 1.988 |
| coefficient of variation without the slowest 0.01% of calls | 2.328 | 1.945 |
| five slowest calls, us | [227.5, 257.8, 279.3, 288.3, 312.8] | [112.6, 113.3, 114.6, 118.2, 122.1] |
| p50, us | 1.133 | 1.133 |
| p99, us | 23.728 | 10.786 |
| p99.9, us | 78.315 | 60.379 |
| max, us | 312.794 | 122.145 |
| loop rounds per call, mean | 10.45 | 2.33 |
| loop rounds per call, max | 200 | 200 |
| correlation of rounds with latency (Pearson r) | 0.5448 | 0.7177 |
| latency per round, us (regression slope) | 0.07711 | 0.21439 |

Parent, by loop rounds in the call (calls, mean latency in us, share of all time in the function):

| rounds | calls | mean us | share of time |
|---|---|---|---|
| 1 | 4,513,643 | 1.284 | 39% |
| 2-9 | 1,510,533 | 2.463 | 25% |
| 10-99 | 101,640 | 9.535 | 6% |
| 100-999 | 274,377 | 16.092 | 30% |

**The count that explains the slow calls:** the loop at `src/lb_fwlc.c:323` at the parent (`s = eb32_entry(node, struct server, lb_node);`), bumped once per round by the shim (`cliff_cnt++`).

**Developer discussion.**

- https://github.com/haproxy/haproxy/commit/82cd5c13a (message: O(N) lookup on a saturated farm, 110k to 148k requests/s for 200 saturated servers on 8 threads, `fwlc_reposition_srv()` gone from `perf top`)
- https://github.com/haproxy/haproxy/issues/880 ("Segfault with maxconn when backend capacity exceeded", 13 comments, the report the commit points to for context)

**What the developers looked at.** From the commit message: `perf top` on a farm of 200 saturated servers on 8 threads showed `fwlc_reposition_srv()` (the other function that takes the same `lbprm` lock); the author reasoned that the lookup is O(N) and held under the lock, wrote the shortcut for the algorithms where a non-empty backend queue proves all servers are full, and reported the request rate before and after (110k to 148k per second). Issue #880 is the user report (a crash when every server reached `maxconn`) in which the saturated farm was exercised.

**Benchmark to run for the placement check.** No VTest file covers leastconn or the backend queue (`reg-tests/balance/` has balance-rr, balance-uri and the two hash-preserve-affinity files; there is no `reg-tests/queue/`). Use `wrk` against a `balance leastconn` farm of `maxconn`-limited servers (as here).

**Fit for the metric-placement tool: yes.** `fwlc_get_next_server` is 14.29% of the parent's user-space samples (10.48% in the fix); fixed upstream; discussed (links above); reproduced on one machine with `wrk`; its per-call latency varies widely in the parent (CV 2.414, at least 1; 1.988 in the fix) and a count explains the slow calls (loop rounds, r=0.5448).

**Limits.** The latency distribution comes from a source-level timing shim (XRay was tried and works with clang 21 here, but carries no per-call count), not Pin or Dyninst; the shim run is a separate run from the measured ones, so its throughput is not used. User-space samples only (`cpu-clock:u`). Closed-loop `wrk`, one origin, loopback. The two hyper-threads of a physical core share its caches and execution units, so a busy sibling slows a run; that is why the sibling CPUs are checked.
