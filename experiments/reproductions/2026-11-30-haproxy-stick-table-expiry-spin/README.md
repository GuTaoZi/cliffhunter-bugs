# P62 haproxy-stick-table-expiry-spin: the stick-table expiry task visits entries it cannot remove over and over

Reproduced on 2026-11-30 (third system after databases and caches: a proxy). Code: `bugs/systems/haproxy/stick-table-expiry-spin/repro/`; raw data: `data/experiments/2026-11-30-haproxy-stick-table-expiry-spin/raw/`.

**The bug.** `process_table_expire()` (`src/stick_table.c`) walks a table's entries in expiry order, up to `STKTABLE_MAX_UPDATES_AT_ONCE` (100) per call. An entry that is expired but still referenced (`ref_cnt != 0`: a long session tracks it with `track-sc`) cannot be freed, and since 324f0a60a (2025-09-03) it is requeued with the same, already past, expiry date, so the next round meets it first again; when the 100 visits are used up the task wakes itself at once. With a few thousand idle tracked connections the task never rests. Fixed in 993c09438 (2025-09-10, "BUG/MEDIUM: stick-tables: don't loop on non-expirable entries"): a referenced entry's expiry is pushed out by the table's lifetime when it is met.

**Arms.** Parent 997d217de against the fix 993c09438, both built by `tools/reproduce/build.sh haproxy` (GCC 15.3, `make TARGET=linux-glibc`, `-O2 -g -fno-omit-frame-pointer -fcommon -std=gnu11`, no TLS, PCRE or zlib), each run on 8 threads pinned to CPUs 0-7; the origin (a second HAProxy answering `200 ok` from `http-request return`) on CPUs 12-15 and `wrk` on CPUs 8-11. Arms alternate within each repetition (the order flips on even repetitions); 3 repetitions of 20 s after a 3 s warm-up. Before each run the script waits until CPUs 0-15 and CPUs 24-39 (the hyper-thread siblings of 0-15, where another job works) are both under 5% busy; each run records the busy share of the siblings during its 20 s window (`sib_busy_window` in `runs.jsonl`; at most 0.2% here), and a run with the siblings over 5% busy is repeated (1 run was, in `runs-noisy.jsonl`). The one-minute load average before each run (7.8 to 9.9) is recorded too; it counts our own previous runs (about 16 busy threads each), so it is not the gate.

A first run of the same script, taken while another job was measuring on the sibling CPUs, is kept in `raw/first-run-shared-cores/` (parent vs fix: 352k vs 333k req/s, p99 299 vs 193 us, proxy CPU 5.67 vs 4.85 cores); the tables below are the re-run.

**Results** (median of the repetitions; `raw/results.md`, per-run lines in `raw/runs.jsonl`):

| metric | parent (median of 3) | fix (median) | parent / fix |
|---|---|---|---|
| requests per second | 3.604e+05 | 3.445e+05 | 1.05 |
| p50 latency, us | 75 | 82 | 0.915 |
| p99 latency, us | 273 | 123 | 2.22 |
| max latency, us | 1.712e+04 | 1.706e+04 | 1 |
| proxy CPU, cores | 5.71 | 4.93 | 1.16 |
| proxy CPU, s | 119.9 | 103.5 | 1.16 |
| origin CPU, cores | 2.29 | 2.27 | 1.01 |
| wrk CPU, s | 24.18 | 23.85 | 1.01 |
| proxy peak RSS, MB | 39.3 | 39.3 | 1 |
| load average before | 9.41 | 8.99 | 1.05 |
| busy share of CPUs 24-39 (siblings), % | 0.2 | 0.1 | 2 |

wrk's own CPU and peak RSS are in `runs.jsonl` (`wrk_cpu_s`, `wrk_peak_rss_mb`). Latency is the client's (wrk, closed loop).

**Where the time goes (perf).** `perf record -e cpu-clock:u -F 999 -g -p <proxy>` for 20 s under the same load, user space only, frame-pointer call graphs. Top self-time symbols, parent then fix (`raw/parent.perf-top.txt`, `raw/fix.perf-top.txt`):

parent:
```
8.54%  [.] eb32_insert                             -      -
5.59%  [.] wake_expired_tasks                      -      -
5.55%  [.] process_table_expire                    -      -
4.82%  [.] run_tasks_from_lists                    -      -
3.76%  [.] next_timer_expiry                       -      -
3.42%  [.] process_stream                          -      -
2.53%  [.] eb32_lookup_ge                          -      -
2.39%  [.] pl_wait_unlock_long.isra.0              -      -
```

fix:
```
5.08%  [.] process_stream                          -      -
3.29%  [.] run_tasks_from_lists                    -      -
2.82%  [.] fd_leaving_poll                         -      -
2.79%  [.] __syscall_cancel_arch_end               -      -
2.71%  [.] h1_headers_to_hdr_list                  -      -
2.61%  [.] __vdso_clock_gettime                    -      -
2.59%  [.] h1_io_cb                                -      -
2.54%  [.] srv_add_to_idle_list                    -      -
```

The symptom function is `process_table_expire`; its callers in the parent are in `raw/parent.perf-stack.txt`:
```
     5.55%  haproxy  haproxy      
            |          
            |--2.51%--process_table_expire
            |          |          
            |           --2.50%--run_tasks_from_lists
            |                     process_runnable_tasks
            |                     run_poll_loop
            |                     run_thread_poll_loop
            |                     start_thread
            |                     __GI___clone3
            |          
            |--0.69%--_task_wakeup (inlined)
            |          process_table_expire
            |          run_tasks_from_lists
            |          process_runnable_tasks
            |          run_poll_loop
            |          run_thread_poll_loop
            |          start_thread
            |          __GI___clone3
            |          
            |--0.68%--tick_is_expired (inlined)
            |          process_table_expire
```

**Per-call latency of `process_table_expire`** (timing shim from `tools/reproduce/haproxy_shim.py`: the time stamp counter read on entry and on return, callees included, with the loop count of each call; one record per call, `raw/*.shim.json`, from a separate 20 s run of a build with the shim; the buffer keeps the first 4 Mi calls of each thread and counts the rest as dropped):

| | parent | fix |
|---|---|---|
| calls recorded | 4,194,304 | 670 |
| calls dropped (buffer full) | 13,767,750 | 0 |
| calls per second (all calls over the process's life) | 613,039 | 23 |
| mean, us | 0.93 | 13.688 |
| coefficient of variation | 1.963 | 0.586 |
| coefficient of variation without the slowest 0.01% of calls | 0.176 | 0.573 |
| five slowest calls, us | [42.3, 44.5, 48.7, 75.5, 3720.0] | [40.1, 40.1, 40.5, 48.5, 61.8] |
| p50, us | 0.905 | 12.333 |
| p99, us | 1.427 | 36.452 |
| p99.9, us | 2.419 | 61.781 |
| max, us | 3720.008 | 61.781 |
| loop rounds per call, mean | 101.0 | 86.57 |
| loop rounds per call, max | 101 | 101 |
| correlation of rounds with latency (Pearson r) | nan | 0.4252 |
| latency per round, us (regression slope) | nan | 0.11693 |

Parent, by loop rounds in the call (calls, mean latency in us, share of all time in the function):

| rounds | calls | mean us | share of time |
|---|---|---|---|
| 100-999 | 4,194,304 | 0.93 | 100% |

**The count that explains the slow calls:** the loop at `src/stick_table.c:979` at the parent (`to_visit -= 1 + 3 * updt_locked;`), bumped once per round by the shim (`cliff_cnt++`). The branch that makes every visit a requeue is at `src/stick_table.c:991` (`if (!tick_is_expired(ts->expire, now_ms) || HA_ATOMIC_LOAD(&ts->ref_cnt) != 0) {`).

**Developer discussion.**

- https://github.com/haproxy/haproxy/commit/993c09438 (message: "eating CPU and causing lock contention")
- https://github.com/haproxy/haproxy/issues/3084 ("Crash in stktable_get_entry - 3.2.4", 84 comments; the commit says it addresses part of the degradation a reporter noticed there)
- related fixes of the same issue: 8da6ed6b6, 324f0a60a, 46463d685 (2025-09-03)

**What the developers looked at.** From the commit messages: the reporters shared traces and tested candidate fixes on 3.2.x; the author found orphan entries and contention in `process_table_expire()`, first requeued referenced entries (324f0a60a), then saw the requeued entries visited repeatedly "for long sessions, causing process_table_expire() to loop, eating CPU and causing lock contention" and refreshed their timer (993c09438). 46463d685 quotes a stress setup (2 x 64 cores, 1.5M requests/s, 5M entries) with the warnings gone.

**Benchmark to run for the placement check.** `reg-tests/stick-table/` (`converteers_ref_cnt_never_dec.vtc`, `sc_counters.vtc`, `src_conn_rate.vtc`, `unknown_key.vtc`) and `reg-tests/peers/basic_sync.vtc` exercise tables and tracking at a size too small to show the cost (VTest, not run here). For the cost: `wrk` against a config with a `stick-table` and `track-sc` over long-lived idle connections (as here).

**Fit for the metric-placement tool: reproduced, but not a fit.** `process_table_expire` is 5.55% of the parent's user-space samples (under 0.5% in the fix); fixed upstream; discussed (links above); reproduced on one machine with `wrk`. The raw per-call CV in the parent is 1.963 (the fix: 0.586), but it is carried by a few calls that lost the CPU (the five slowest are [42.3, 44.5, 48.7, 75.5, 3720.0] us against a p99 of 1.427 us; without the slowest 0.01% of calls the CV is 0.176), and no count can explain them: every call visits 101 entries (the task's budget, `STKTABLE_MAX_UPDATES_AT_ONCE` + 1), so the count is constant and its correlation with latency is undefined. The cost is how often the task runs, 613,039 calls a second in the parent against 23 in the fix, not how long one call takes. The pipeline's third step (a CV around 1 or more, then block counters that explain it) would either drop it or find nothing to explain; a call-rate measure beside the latency one would keep it. The spin's samples are spread over the task and what it calls (`eb32_insert` 8.54%, `wake_expired_tasks` 5.59%, `next_timer_expiry` 3.76%).

**Limits.** The latency distribution comes from a source-level timing shim (XRay was tried and works with clang 21 here, but carries no per-call count), not Pin or Dyninst; the shim run is a separate run from the measured ones, so its throughput is not used. User-space samples only (`cpu-clock:u`). Closed-loop `wrk`, one origin, loopback. The two hyper-threads of a physical core share its caches and execution units, so a busy sibling slows a run; that is why the sibling CPUs are checked.
