# mosquitto/sub-search-iterates-children

Reproduced, a fixed bug (parent vs fix): publishing to one of 10,000 subscribed topics walks every child of the topic level; sub__search is a top user-space self-time symbol (perf 49.02% vs 14.91%, with its leaf call __strcmp_evex 47.47% vs under 0.5%), per-call latency CV 1.021 vs 0.847 (mean 102.931 vs 0.579 us, p99 223.062 vs 2.319 us, max 1699 vs 28 us), children visited (parent) or lookups (fix) per call average 4994.87 (max 10,004) and correlate with latency at r=0.9776; end to end 4068 vs 24036 publishes/s, publish-to-PUBACK p50 237 vs 40 us, p99 286 vs 49 us, max 1783 vs 400 us, broker CPU 0.89 vs 0.43 cores, peak RSS 19.1 vs 19.1 MB

- **Upstream:** fixed upstream in 89f51aa5 (<https://github.com/eclipse-mosquitto/mosquitto/commit/89f51aa5> <https://github.com/eclipse-mosquitto/mosquitto/issues/216> <https://github.com/eclipse-mosquitto/mosquitto/issues/619> <https://github.com/eclipse-mosquitto/mosquitto/issues/930>)
- **Effect:** latency, strong: 4,068 vs 24,036 publishes/s, publish-to-PUBACK p50 237 vs 40 us, p99 286 vs 49 us, max 1,783 vs 400 us; broker CPU 0.89 vs 0.43 cores, peak RSS 19.1 vs 19.1 MB
- **Fit for the per-call timing study:** fit: `sub__search` is 49.02% of user-space samples (its leaf `strcmp` another 47.47%), its per-call CV is 1.021, and the count of children visited explains the slow calls (r = 0.978) (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P67, report: [experiments/reproductions/2026-11-30-mosquitto-sub-search-iterates-children/README.md](../../../../experiments/reproductions/2026-11-30-mosquitto-sub-search-iterates-children/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh); perf for the profile part (Nix, or deps-ubuntu.sh perf); a clone of Mosquitto (tools/reproduce/setup.sh mosquitto); 8 free CPUs (default: broker 16-19, clients 20-23; CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS set others)

**Build:**

```sh
python3 tools/reproduce/mosquitto/build.py 5be83ec1d70c
python3 tools/reproduce/mosquitto/build.py 89f51aa54a78
python3 tools/reproduce/mosquitto/build.py 5be83ec1d70c bugs/systems/mosquitto/sub-search-iterates-children/repro/shim-parent.patch
python3 tools/reproduce/mosquitto/build.py 89f51aa54a78 bugs/systems/mosquitto/sub-search-iterates-children/repro/shim-fix.patch
```

**Run:**

```sh
tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/sub-search-iterates-children/repro/run.py --reps 5'
```

**Writes:** data/experiments/2026-11-30-mosquitto-sub-search-iterates-children/raw/ (runs.jsonl, results.md, {parent,fix}.perf-top.txt, {parent,fix}.perf-stack.txt, {parent,fix}.shim.json); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 7

**Notes:** run.py does three parts one after the other (runs: the measured table, 5 repetitions as recorded; perf: a profile per arm; shim: the per-call timing per arm), --parts picks some, --reps and --secs shorten them; runs.jsonl is appended to, so use a fresh CLIFF_RAW directory. Port 15511

## The report

Copied from [`experiments/reproductions/2026-11-30-mosquitto-sub-search-iterates-children/README.md`](../../../../experiments/reproductions/2026-11-30-mosquitto-sub-search-iterates-children/README.md).

### P67 mosquitto-sub-search-iterates-children: publishing to one of many subscribed topics walks every child of the topic level

Reproduced on 2026-11-30 (fourth kind of system after databases, caches and a proxy: a message broker). Code: `bugs/systems/mosquitto/sub-search-iterates-children/repro/`; raw data: `data/experiments/2026-11-30-mosquitto-sub-search-iterates-children/raw/`.

**The bug.** The broker keeps subscriptions in a tree of topic levels, each node holding its children in a hash table. For every PUBLISH, `sub__messages_queue()` calls `sub__search()` (`src/subs.c`), which at each level of the topic ran `HASH_ITER` over all the children of the node and compared each child's name with the next topic token (`strcmp`), then with `+`, then with `#`; the subscribe path, `retain__search()`, did the same to find retained messages. So a level with 10,000 children (one per device) costs 10,000 string comparisons per level per message even though the answer is at most three hash lookups. Fixed in 89f51aa5 (2019-03-09, the maintainer, first released in 1.6, "Search sub topics, don't iterate (where possible)"): `HASH_FIND` for the token, for `+` and for `#` in `sub__search()`, and for the literal token in `retain__search()` (it still iterates for `+` and `#` subscriptions).

**Arms.** Parent 5be83ec1 against the fix 89f51aa5, both built by `tools/reproduce/mosquitto/build.py` (a git worktree of the clone, GCC 15.3, `make -C src mosquitto` with `CFLAGS=-O2 -g -fno-omit-frame-pointer -std=gnu11 -fcommon`, no TLS, websockets, SRV, cJSON, plugins or docs, `nice 10`, 16 jobs); the broker (single threaded) pinned to CPUs 16-19 and every client to CPUs 20-23 with `taskset`. Arms alternate within each repetition (the order flips on even repetitions); 5 repetitions. Before each run the script waits until CPUs 16-23 and CPUs 40-47 (the hyper-thread siblings of 16-23) are both under 5% busy (2 s samples; at most 1.0% on 16-23 and 2.9% on 40-47 before the runs here); each run records the busy share of the siblings during its window (`sib_busy_window` in `runs.jsonl`; at most 0.9% here), and a run with the siblings over 5% busy is repeated (0 runs were, in `runs-noisy.jsonl`). The one-minute load average before each run (6.0 to 10.6) is recorded too; it counts another job's work on other CPUs, so it is not the gate.

**Workload** (issue #216's shape, but with the subscriptions on few connections, because the broker's poll loop is O(connections) in both arms and at this version the fix does not touch it): 10,000 subscriptions `dev/<k>/telemetry/temp` (QoS 0) spread over 10 subscriber connections; one publisher sends QoS 1 messages, one at a time, to a random one of the 10,000 topics (the same seeded sequence in both arms, 20 byte payloads); the publish-to-PUBACK time is the client-side latency. The 10 subscriber connections receive the messages and discard them.

**Results** (median of the 5 repetitions; `raw/results.md`, per-run lines in `raw/runs.jsonl`):

| metric | parent (median of 5) | fix (median) | parent / fix |
|---|---|---|---|
| publishes acknowledged per second | 4068 | 2.404e+04 | 0.169 |
| publish-to-PUBACK p50, us | 237.2 | 39.7 | 5.97 |
| publish-to-PUBACK p99, us | 285.9 | 49 | 5.83 |
| publish-to-PUBACK p99.9, us | 632.6 | 56.8 | 11.1 |
| publish-to-PUBACK max, us | 1783 | 400.3 | 4.45 |
| broker CPU, cores | 0.89 | 0.43 | 2.07 |
| broker CPU, s (measured window) | 17.89 | 8.61 | 2.08 |
| clients CPU, s (whole life of the client processes) | 4.2 | 17.94 | 0.234 |
| broker peak RSS, MB | 19.1 | 19.1 | 1 |
| clients peak RSS, MB (largest process) | 20.7 | 40.4 | 0.512 |
| load average before | 8.58 | 7.85 | 1.09 |
| busy share of CPUs 40-47 (siblings), % | 0.3 | 0.3 | 1 |

Clients' own CPU and peak RSS are in `runs.jsonl` (`clients_cpu_s`, `client_peak_rss_mb`); latency is the client's, from Python raw-socket clients (`tools/reproduce/mosquitto/mqttclient.py`), the same code in both arms.

**Where the time goes (perf).** `perf record -e cpu-clock:u -F 999 -g -p <broker>` over the measured window, user space only, frame-pointer call graphs. Top self-time symbols, parent then fix (`raw/parent.perf-top.txt`, `raw/fix.perf-top.txt`):

parent:
```
49.02%  [.] sub__search.isra.0               -      -
47.47%  [.] __strcmp_evex                    -      -
1.34%  [.] strcmp@plt                       -      -
```

fix:
```
21.14%  [.] __internal_syscall_cancel        -      -
14.91%  [.] sub__search                      -      -
7.63%  [.] pthread_sigmask@GLIBC_2.2.5      -      -
5.77%  [.] mosquitto_main_loop              -      -
5.01%  [.] malloc                           -      -
4.43%  [.] __memcmp_evex_movbe              -      -
3.09%  [.] __vdso_clock_gettime             -      -
2.62%  [.] __malloc_usable_size             -      -
```

The symptom function is `sub__search`; its callers in the parent are in `raw/parent.perf-stack.txt`:
```
    49.02%  mosquitto  mosquitto    
            |
            ---sub__search (inlined)
               |          
                --49.00%--sub__search (inlined)
                          |          
                           --48.99%--sub__search (inlined)
                                     |          
                                      --48.91%--sub__messages_queue
                                                handle__publish
                                                packet__read
                                                loop_handle_reads_writes (inlined)
                                                mosquitto_main_loop
                                                main
                                                __libc_start_call_main
                                                __libc_start_main@@GLIBC_2.34
```

**Per-call latency of `sub__search`** (source-level timing shim from `tools/reproduce/mosquitto/shim.py`: the time stamp counter read on entry and on return, callees included, with the block counts of each call; one record per call, `raw/*.shim.json`, from a separate run of a build with the shim running the same workload; the buffer keeps the first 4 Mi calls and counts the rest as dropped):

| | parent | fix |
|---|---|---|
| calls recorded | 548,650 | 3,332,764 |
| calls dropped (buffer full) | 0 | 0 |
| calls per second (all calls over the process's life) | 23,248 | 143,654 |
| mean, us | 102.931 | 0.579 |
| coefficient of variation | 1.021 | 0.847 |
| coefficient of variation without the slowest 0.01% of calls | 1.016 | 0.815 |
| five slowest calls, us | [1483.5, 1484.0, 1697.8, 1698.3, 1698.7] | [24.1, 27.7, 28.0, 28.0, 28.1] |
| p50, us | 2.884 | 0.512 |
| p99, us | 223.062 | 2.319 |
| p99.9, us | 604.304 | 4.632 |
| max, us | 1698.745 | 28.055 |
| children visited (parent) or lookups (fix) per call, mean | 4994.87 | 8.5 |
| children visited (parent) or lookups (fix) per call, max | 10,004 | 19 |
| correlation of the count with latency (Pearson r) | 0.9776 | 0.5157 |
| same, on logarithms (calls with a count above 0) | 0.9952 | 0.8091 |
| latency per count, us (regression slope) | 0.02054 | 0.04938 |

Parent, by children visited (parent) or lookups (fix) in the call (calls, mean latency in us, share of all time in the function):

| children visited (parent) or lookups (fix) | calls | mean us | share of time |
|---|---|---|---|
| 0 | 91,439 | 0.086 | 0% |
| 1-9 | 182,888 | 0.518 | 0% |
| 10-99 | 390 | 0.624 | 0% |
| 10000-99999 | 273,933 | 205.781 | 100% |

**The count that explains the slow calls:** the loop at `src/subs.c:396` at the parent (`HASH_ITER` over `subhier->children`; the shim counts at its first line, `sr = set_retain;`), bumped once per child by the shim (`cliff_cnt++`); in the fix the same counter is bumped after each of the three `HASH_FIND`s, so it counts lookups. The counts are running totals taken on entry and return, so a recursive call counts its callees' children too.

**Developer discussion.**

- https://github.com/eclipse-mosquitto/mosquitto/issues/216 ("Throughput drops disproportionally as number of consumers increases", 2016-07-17, 21 comments; gprof profiles attached; the maintainer's diagnosis: "the HASH_ITER() call in sub__search() needs to be replaced with multiple HASH_FIND() calls - one for the topic element being sought, and one each for +, #"; closed 2020-12-02 with "I believe this is now addressed in version 2.0")
- https://github.com/eclipse-mosquitto/mosquitto/issues/619 ("Why we list all the items in the hash table in sub.c ?", 2017: the same question asked of the code) and https://github.com/eclipse-mosquitto/mosquitto/issues/930 ("Subscription matching is inefficient", closed as a duplicate of #216)
- https://github.com/eclipse-mosquitto/mosquitto/commit/89f51aa5 (the fix; the commit message is empty); the partial first step is 883af8af (2016-07-19, "Better subtree searching")

**What the developers looked at.** In #216 the reporter measured a 2-core VM, one producer and N consumers on `/c<N>` topics, QoS 0: 50,000 messages/s with 1 consumer, 25,000 with 100, 7,000 with 500, 3,500 with 1,000 (IBM's MessageSight, for comparison, 60,000 down to 35,000), and attached gprof output for 1 and 100 consumers. The maintainer read the profile and named the `HASH_ITER` in `sub__search()`; a later comment from the reporters' side observed that 100 subscriptions on one connection hardly slowed the broker while 100 connections did, which is the other half of the problem (the main loop visits every connection on each pass; the issue was closed in 2020 as addressed in 2.0). A contributor (PierreF) reproduced it with `mosquitto_pub -l` at about 30k messages/s and hundreds of idle subscriber connections.

**Benchmark to run for the placement check.** `test/broker/02-subpub-qos0.py` and `02-subpub-qos1.py` (and the `04-retain-*` tests for the subscribe path) run publish matching on a handful of topics (checked for correctness, not cost; not run here). For the cost: issue #216's setup, a producer publishing round robin over N topics with N subscribers (here with the subscribers on few connections).

**Fit for the metric-placement tool: yes.** `sub__search` is 49.02% of the parent's user-space samples (14.91% in the fix); fixed upstream; discussed (links above); reproduced on one machine with a short Python client; its per-call latency varies widely in the parent (CV 1.021, around 1 or more; 0.847 in the fix) and a count explains the slow calls (children visited (parent) or lookups (fix), r=0.9776). perf also ranks the loop's leaf call, `__strcmp_evex`, at 47.47% of the parent's samples (the string comparisons of the loop); the loop to count is in the caller, `sub__search`.

**Limits.** The latency distribution comes from a source-level timing shim (the time stamp counter, two reads per call), not Pin or Dyninst; the shim run is a separate run from the measured ones, so its throughput is not used. User-space samples only (`cpu-clock:u`): the kernel's share (system calls, `poll`/`epoll`) is not in the percentages. Closed loop with one request outstanding; the subscribers sit on 10 connections, so the poll loop's per-connection cost (which this commit does not touch) stays small in both arms; Python raw-socket clients (not `mosquitto_pub`/`mosquitto_sub` or a benchmark tool), one broker, loopback. The old trees need `-fcommon -std=gnu11` to build with GCC 15; the options that were switched off (TLS, websockets, plugins) do not touch these paths. The two hyper-threads of a physical core share its caches and execution units, so a busy sibling slows a run; that is why the sibling CPUs are checked.

## Files

- [`repro/run.py`](repro/run.py)
- [`repro/shim-fix.patch`](repro/shim-fix.patch)
- [`repro/shim-parent.patch`](repro/shim-parent.patch)
