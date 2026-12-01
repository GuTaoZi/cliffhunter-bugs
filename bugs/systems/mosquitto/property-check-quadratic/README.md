# mosquitto/property-check-quadratic

Reproduced, a fixed bug (parent vs fix): a v5 packet with many user properties makes the duplicate-property check quadratic; mosquitto_property_check_all is the top user-space self-time symbol (perf 92.50% vs 0.61%), per-call latency CV 9.229 vs 5.397 (mean 141.082 vs 0.183 us, p99 10872.878 vs 6.532 us, max 23385 vs 57 us), inner-loop iterations per call average 91676.33 (max 8,386,560) and correlate with latency at r=0.9906; end to end 5250 vs 19718 publishes/s, publish-to-PUBACK p50 41 vs 39 us, p99 11248 vs 441 us, max 24180 vs 2809 us, broker CPU 0.84 vs 0.48 cores, peak RSS 3.5 vs 3.5 MB

- **Upstream:** fixed upstream in 9d6a73f9 (2.0.12) (<https://github.com/eclipse-mosquitto/mosquitto/commit/9d6a73f9>)
- **Effect:** latency, strong: 5,250 vs 19,718 publishes/s, publish-to-PUBACK p50 41 vs 39 us, p99 11,248 vs 441 us, max 24,180 vs 2,809 us; broker CPU 0.84 vs 0.48 cores, peak RSS 3.5 vs 3.5 MB
- **Fit for the per-call timing study:** fit: `mosquitto_property_check_all` is 92.50% of user-space samples, its per-call CV is 9.229, and the count of inner-loop iterations explains the slow calls (r = 0.991) (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P68, report: [experiments/reproductions/2026-11-30-mosquitto-property-check-quadratic/README.md](../../../../experiments/reproductions/2026-11-30-mosquitto-property-check-quadratic/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh); perf for the profile part (Nix, or deps-ubuntu.sh perf); a clone of Mosquitto (tools/reproduce/setup.sh mosquitto); 8 free CPUs (default: broker 16-19, clients 20-23; CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS set others)

**Build:**

```sh
python3 tools/reproduce/mosquitto/build.py 32af599c81e6
python3 tools/reproduce/mosquitto/build.py 9d6a73f9f720
python3 tools/reproduce/mosquitto/build.py 32af599c81e6 bugs/systems/mosquitto/property-check-quadratic/repro/shim-parent.patch
python3 tools/reproduce/mosquitto/build.py 9d6a73f9f720 bugs/systems/mosquitto/property-check-quadratic/repro/shim-fix.patch
```

**Run:**

```sh
tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/property-check-quadratic/repro/run.py --reps 5'
```

**Writes:** data/experiments/2026-11-30-mosquitto-property-check-quadratic/raw/ (runs.jsonl, results.md, {parent,fix}.perf-top.txt, {parent,fix}.perf-stack.txt, {parent,fix}.shim.json, connect.jsonl); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 8

**Notes:** run.py does three parts one after the other (runs: the measured table, 5 repetitions as recorded; perf: a profile per arm; shim: the per-call timing per arm), --parts picks some, --reps and --secs shorten them; runs.jsonl is appended to, so use a fresh CLIFF_RAW directory; the connect part (--parts connect) times CONNECTs of 7,000 user properties. Port 15521

## The report

Copied from [`experiments/reproductions/2026-11-30-mosquitto-property-check-quadratic/README.md`](../../../../experiments/reproductions/2026-11-30-mosquitto-property-check-quadratic/README.md).

### P68 mosquitto-property-check-quadratic: a v5 packet with many user properties makes the property check quadratic

Reproduced on 2026-11-30 (fourth kind of system after databases, caches and a proxy: a message broker). Code: `bugs/systems/mosquitto/property-check-quadratic/repro/`; raw data: `data/experiments/2026-11-30-mosquitto-property-check-quadratic/raw/`.

**The bug.** Every MQTT v5 packet that carries properties goes through `property__read_all()`, which ends in `mosquitto_property_check_all()` (`lib/property_mosq.c`, compiled into the broker). For each property it checked that no later property in the list has the same identifier, user properties included, although the spec allows any number of those: n user properties cost n(n-1)/2 comparisons. A client could stall the single-threaded broker with one CONNECT (or PUBLISH) of a few thousand user properties. Fixed in 9d6a73f9 (2021-08-10, the maintainer, released in 2.0.12 and listed under Security: "An MQTT v5 client connecting with a large number of user-property properties could cause excessive CPU usage, leading to a loss of performance and possible denial of service"): the duplicate scan is skipped for `MQTT_PROP_USER_PROPERTY` (a 14 line change).

**Arms.** Parent 32af599c against the fix 9d6a73f9, both built by `tools/reproduce/mosquitto/build.py` (a git worktree of the clone, GCC 15.3, `make -C src mosquitto` with `CFLAGS=-O2 -g -fno-omit-frame-pointer -std=gnu11 -fcommon`, no TLS, websockets, SRV, cJSON, plugins or docs, `nice 10`, 16 jobs); the broker (single threaded) pinned to CPUs 16-19 and every client to CPUs 20-23 with `taskset`. Arms alternate within each repetition (the order flips on even repetitions); 5 repetitions. Before each run the script waits until CPUs 16-23 and CPUs 40-47 (the hyper-thread siblings of 16-23) are both under 5% busy (2 s samples; at most 0.4% on 16-23 and 0.4% on 40-47 before the runs here); each run records the busy share of the siblings during its window (`sib_busy_window` in `runs.jsonl`; at most 0.5% here), and a run with the siblings over 5% busy is repeated (0 runs were, in `runs-noisy.jsonl`). The one-minute load average before each run (0.9 to 1.6) is recorded too; it counts another job's work on other CPUs, so it is not the gate.

**Workload:** one MQTT v5 publisher sends QoS 1 messages to `props/t`, one at a time, each with a number of user properties drawn (seeded, the same sequence in both arms) from: none 50%, 4 30%, 32 14%, 512 5%, 4,096 1% (each property "k<i>" with a 5 byte value); one v5 subscriber receives them. The publish-to-PUBACK time is the client-side latency. An extra part, `connect`, repeats the upstream test's measurement: a v5 CONNECT with 0, 1,000, 2,500, 5,000 and 7,000 user properties ("key", "value", 13 bytes each), 30 times per size, timed to the CONNACK; the broker refuses a CONNECT over 100,000 bytes (`lib/packet_mosq.c`), so 7,000 is as large as it gets.

**Results** (median of the 5 repetitions; `raw/results.md`, per-run lines in `raw/runs.jsonl`):

| metric | parent (median of 5) | fix (median) | parent / fix |
|---|---|---|---|
| publishes acknowledged per second | 5250 | 1.972e+04 | 0.266 |
| publish-to-PUBACK p50, us | 41.3 | 39.4 | 1.05 |
| publish-to-PUBACK p99, us | 1.125e+04 | 440.9 | 25.5 |
| publish-to-PUBACK p99.9, us | 1.5e+04 | 579.9 | 25.9 |
| publish-to-PUBACK max, us | 2.418e+04 | 2809 | 8.61 |
| broker CPU, cores | 0.84 | 0.48 | 1.75 |
| broker CPU, s (measured window) | 16.8 | 9.73 | 1.73 |
| clients CPU, s (whole life of the client processes) | 3.39 | 9.16 | 0.37 |
| broker peak RSS, MB | 3.5 | 3.5 | 1 |
| clients peak RSS, MB (largest process) | 20 | 34.6 | 0.578 |
| load average before | 1.14 | 1.03 | 1.11 |
| busy share of CPUs 40-47 (siblings), % | 0.1 | 0.1 | 1 |

Clients' own CPU and peak RSS are in `runs.jsonl` (`clients_cpu_s`, `client_peak_rss_mb`); latency is the client's, from Python raw-socket clients (`tools/reproduce/mosquitto/mqttclient.py`), the same code in both arms.

**Where the time goes (perf).** `perf record -e cpu-clock:u -F 999 -g -p <broker>` over the measured window, user space only, frame-pointer call graphs. Top self-time symbols, parent then fix (`raw/parent.perf-top.txt`, `raw/fix.perf-top.txt`):

parent:
```
92.50%  [.] mosquitto_property_check_all           -      -
0.82%  [.] _int_malloc                            -      -
```

fix:
```
11.79%  [.] _int_malloc                            -      -
5.79%  [.] mosquitto_validate_utf8                -      -
5.69%  [.] malloc_consolidate                     -      -
4.85%  [.] packet__write_byte                     -      -
4.30%  [.] __malloc_usable_size                   -      -
4.05%  [.] __internal_syscall_cancel              -      -
3.86%  [.] packet__read_binary                    -      -
3.74%  [.] _int_free_chunk                        -      -
```

The symptom function is `mosquitto_property_check_all`; its callers in the parent are in `raw/parent.perf-stack.txt`:
```
    92.50%  mosquitto  mosquitto    
            |
            ---mosquitto_property_check_all
               property__read_all
               handle__publish
               handle__packet
               packet__read
               loop_handle_reads_writes (inlined)
               mux_epoll__handle
               mosquitto_main_loop
               main
               __libc_start_call_main
               __libc_start_main@@GLIBC_2.34
```

**Per-call latency of `mosquitto_property_check_all`** (source-level timing shim from `tools/reproduce/mosquitto/shim.py`: the time stamp counter read on entry and on return, callees included, with the block counts of each call; one record per call, `raw/*.shim.json`, from a separate run of a build with the shim running the same workload; the buffer keeps the first 4 Mi calls and counts the rest as dropped):

| | parent | fix |
|---|---|---|
| calls recorded | 117,139 | 454,058 |
| calls dropped (buffer full) | 0 | 0 |
| calls per second (all calls over the process's life) | 5,071 | 19,656 |
| mean, us | 141.082 | 0.183 |
| coefficient of variation | 9.229 | 5.397 |
| coefficient of variation without the slowest 0.01% of calls | 9.242 | 5.042 |
| five slowest calls, us | [22256.6, 22309.7, 22890.7, 23154.1, 23384.8] | [45.6, 47.2, 49.3, 53.4, 56.9] |
| p50, us | 0.02 | 0.032 |
| p99, us | 10872.878 | 6.532 |
| p99.9, us | 14722.566 | 9.157 |
| max, us | 23384.754 | 56.866 |
| inner-loop iterations per call, mean | 91676.33 | 0.0 |
| inner-loop iterations per call, max | 8,386,560 | 0 |
| correlation of the count with latency (Pearson r) | 0.9906 | nan |
| same, on logarithms (calls with a count above 0) | 0.9856 | nan |
| latency per count, us (regression slope) | 0.00154 | nan |
| outer-loop iterations (properties in the packet) per call, mean | 72.88 | 71.86 |
| correlation of the outer-loop count with latency (Pearson r) | 0.9643 | 0.8707 |

Parent, by inner-loop iterations in the call (calls, mean latency in us, share of all time in the function):

| inner-loop iterations | calls | mean us | share of time |
|---|---|---|---|
| 0 | 58,650 | 0.022 | 0% |
| 1-9 | 34,914 | 0.025 | 0% |
| 100-999 | 16,522 | 0.528 | 0% |
| 100000+ | 7,053 | 2341.602 | 100% |

**The count that explains the slow calls:** the inner duplicate-scan loop at `lib/property_mosq.c:972` at the parent (`tail = tail->next;`), bumped once per comparison by the shim (`cliff_cnt++`); the shim also counts the outer loop (`p = p->next;`, `cliff_cnt2++`), which is the number of properties in the packet.

**The upstream test's measurement (`connect` part):** time to CONNACK of a v5 CONNECT with that many user properties, median over the repetitions of each repetition's median of 30 (ms), broker CPU of the whole sequence:

| user properties | parent, ms | fix, ms | parent / fix |
|---|---|---|---|
| 0 | 0.07 | 0.07 | 1.0 |
| 1,000 | 0.84 | 0.28 | 3.0 |
| 2,500 | 4.37 | 0.31 | 14.1 |
| 5,000 | 16.70 | 0.54 | 30.9 |
| 7,000 | 32.45 | 0.82 | 39.6 |

Broker CPU for the whole sequence (150 CONNECTs): 1.62 s (parent) vs 0.06 s (fix); peak RSS 3.5 vs 3.5 MB. Doubling the property count from 2,500 to 5,000 multiplies the parent's time by 3.8 (a square law gives 4) and the fix's by 1.7 (a linear one gives 2).

**Developer discussion.**

- https://github.com/eclipse-mosquitto/mosquitto/commit/9d6a73f9 (the fix; its message and ChangeLog entry are the whole discussion: the report was private (a security report, the test is named for its tracker number 575314), no GitHub issue or mailing-list thread was found)
- `test/broker/01-connect-575314.py` (added by the fix: a CONNECT with 20,001 user properties against one with a 65,000 byte client id, "The slow performance manifests as a factor of >100. Fast is <10"; 1c6d74f2 (2021-09-13, "Fix test") cut it to 5,000 properties (the broker refuses a CONNECT over 100,000 bytes, which 20,001 properties of 13 bytes exceed) and f08fc279 (2026-04-27, "more reliable measurement") made it 1,000 CONNECTs compared by the broker's user CPU)

**What the developers looked at.** From the commit and its test: the maintainer measured the time to CONNACK of a CONNECT with 20,000 user properties against one with a 65,000 byte client id (a large packet with no properties), and set the test's threshold at a ratio of 20 ("a factor that works in plain mode and running under valgrind"); the fix itself is the early skip. Nothing else is recorded about how the problem was found.

**Benchmark to run for the placement check.** `test/broker/01-connect-575314.py` is the upstream test for this bug (Python, a free port; at HEAD it sends 1,000 CONNECTs of 5,000 user properties and compares the broker's user CPU with the same CONNECTs without properties; not run here, its measurement is repeated in the `connect` part). `11-pub-props.py` and the `12-prop-*` tests exercise properties on PUBLISH with a few properties.

**Fit for the metric-placement tool: yes.** `mosquitto_property_check_all` is 92.50% of the parent's user-space samples (0.61% in the fix); fixed upstream; discussed (links above); reproduced on one machine with a short Python client; its per-call latency varies widely in the parent (CV 9.229, around 1 or more; 5.397 in the fix) and a count explains the slow calls (inner-loop iterations, r=0.9906). In the fix the counted block never runs (the count is 0 in every call), and the work that is left is linear in the packet (the outer-loop count against latency: r=0.8707); its CV is 5.397, so the CV alone does not tell the arms apart, the block count does.

**Limits.** The latency distribution comes from a source-level timing shim (the time stamp counter, two reads per call), not Pin or Dyninst; the shim run is a separate run from the measured ones, so its throughput is not used. User-space samples only (`cpu-clock:u`): the kernel's share (system calls, `poll`/`epoll`) is not in the percentages. Closed loop with one request outstanding; the property mix (1% of messages carry 4,096 user properties) is a choice that sets how heavy the tail is, and the broker's 100,000 byte CONNECT limit caps the CONNECT test at 7,000 properties; Python raw-socket clients (not `mosquitto_pub`/`mosquitto_sub` or a benchmark tool), one broker, loopback. The old trees need `-fcommon -std=gnu11` to build with GCC 15; the options that were switched off (TLS, websockets, plugins) do not touch these paths. The two hyper-threads of a physical core share its caches and execution units, so a busy sibling slows a run; that is why the sibling CPUs are checked.

## Files

- [`repro/run.py`](repro/run.py)
- [`repro/shim-fix.patch`](repro/shim-fix.patch)
- [`repro/shim-parent.patch`](repro/shim-parent.patch)
