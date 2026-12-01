# mosquitto/message-write-walks-queue

Reproduced, a fixed bug (parent vs fix): the broker walks a client's whole message list on every main-loop pass; db__message_write is the top user-space self-time symbol (perf 98.01% vs 2.78%), per-call latency CV 8.572 vs 6.511 (mean 2.137 vs 0.051 us, p99 99.991 vs 0.819 us, max 730 vs 123 us), list nodes visited per call average 290.01 (max 25,000) and correlate with latency at r=0.9653; end to end draining 25,000 queued messages takes 3.11 vs 1.45 s (8045 vs 17197 msg/s), a probe's round trip p50 116 vs 48 us, p99 309 vs 69 us, broker CPU 0.85 vs 0.25 cores, peak RSS 11.7 vs 11.7 MB

- **Upstream:** fixed upstream in 44f23252 (<https://github.com/eclipse-mosquitto/mosquitto/commit/44f23252> <https://github.com/eclipse-mosquitto/mosquitto/pull/141> <https://github.com/eclipse-mosquitto/mosquitto/pull/140>)
- **Effect:** latency, strong: draining 25,000 queued messages takes 3.11 vs 1.45 s (8,045 vs 17,197 messages/s), a probe's round trip p50 116 vs 48 us, p99 309 vs 69 us; broker CPU 0.85 vs 0.25 cores, peak RSS 11.7 vs 11.7 MB
- **Fit for the per-call timing study:** fit: `db__message_write` is 98.01% of user-space samples, its per-call CV is 8.572, and the count of list nodes visited explains the slow calls (r = 0.965) (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P66, report: [experiments/reproductions/2026-11-30-mosquitto-message-write-walks-queue/README.md](../../../../experiments/reproductions/2026-11-30-mosquitto-message-write-walks-queue/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh); perf for the profile part (Nix, or deps-ubuntu.sh perf); a clone of Mosquitto (tools/reproduce/setup.sh mosquitto); 8 free CPUs (default: broker 16-19, clients 20-23; CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS set others)

**Build:**

```sh
python3 tools/reproduce/mosquitto/build.py 62402f7b60c1
python3 tools/reproduce/mosquitto/build.py 44f23252a0d6
python3 tools/reproduce/mosquitto/build.py 62402f7b60c1 bugs/systems/mosquitto/message-write-walks-queue/repro/shim-parent.patch
python3 tools/reproduce/mosquitto/build.py 44f23252a0d6 bugs/systems/mosquitto/message-write-walks-queue/repro/shim-fix.patch
```

**Run:**

```sh
tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/message-write-walks-queue/repro/run.py --reps 5'
```

**Writes:** data/experiments/2026-11-30-mosquitto-message-write-walks-queue/raw/ (runs.jsonl, results.md, {parent,fix}.perf-top.txt, {parent,fix}.perf-stack.txt, {parent,fix}.shim.json); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 3

**Notes:** run.py does three parts one after the other (runs: the measured table, 5 repetitions as recorded; perf: a profile per arm; shim: the per-call timing per arm), --parts picks some, --reps and --secs shorten them; runs.jsonl is appended to, so use a fresh CLIFF_RAW directory. Port 15501

## The report

Copied from [`experiments/reproductions/2026-11-30-mosquitto-message-write-walks-queue/README.md`](../../../../experiments/reproductions/2026-11-30-mosquitto-message-write-walks-queue/README.md).

### P66 mosquitto-message-write-walks-queue: the broker walks a client's whole message list on every main-loop iteration

Reproduced on 2026-11-30 (fourth kind of system after databases, caches and a proxy: a message broker). Code: `bugs/systems/mosquitto/message-write-walks-queue/repro/`; raw data: `data/experiments/2026-11-30-mosquitto-message-write-walks-queue/raw/`.

**The bug.** `mosquitto_main_loop()` (`src/loop.c:194`) calls `db__message_write()` for every connected client on every pass of its poll loop, and the parent's `db__message_write()` (`src/database.c`) walks the client's whole message list (`context->msgs`: the messages in flight and every queued one, in one list) to find the ones that can be sent. A persistent client (clean_session=0) that was offline while thousands of QoS 1 messages queued for it, and then reconnects, makes every pass cost the length of its list: draining N messages costs about N squared / 2 node visits (25,000 messages: 3.1e8 visits, one pass per acknowledgement). Fixed in 44f23252 (2016-04-18, a contributor, merged 2016-05-15 as PR #141, first released in 1.5, "Improve performance with lots of queued message": "Split message queue in two queues: in-flight and queued to avoid the need to iterate over all messages"): the function walks only `inflight_msgs`, at most `max_inflight_messages` (20 by default) long.

**Arms.** Parent 62402f7b against the fix 44f23252, both built by `tools/reproduce/mosquitto/build.py` (a git worktree of the clone, GCC 15.3, `make -C src mosquitto` with `CFLAGS=-O2 -g -fno-omit-frame-pointer -std=gnu11 -fcommon`, no TLS, websockets, SRV, cJSON, plugins or docs, `nice 10`, 16 jobs); the broker (single threaded) pinned to CPUs 16-19 and every client to CPUs 20-23 with `taskset`. Arms alternate within each repetition (the order flips on even repetitions); 5 repetitions. Before each run the script waits until CPUs 16-23 and CPUs 40-47 (the hyper-thread siblings of 16-23) are both under 5% busy (2 s samples; at most 0.7% on 16-23 and 2.2% on 40-47 before the runs here); each run records the busy share of the siblings during its window (`sib_busy_window` in `runs.jsonl`; at most 2.3% here), and a run with the siblings over 5% busy is repeated (0 runs were, in `runs-noisy.jsonl`). The one-minute load average before each run (7.0 to 9.1) is recorded too; it counts another job's work on other CPUs, so it is not the gate.

**Workload** (the PR's test, with other clients connected as on a real broker): a consumer with clean_session=0 subscribes to `q/t` at QoS 1 and disconnects; a producer sends 25,000 QoS 1 messages (100 byte payloads) to `q/t` (the broker queues them; `max_queued_messages 26000`); 20 other clients stay connected, each subscribed to its own topic; the consumer reconnects and receives all 25,000, doing about 50 us of work on each message before it acknowledges it (a client library's `on_message` handler takes about that long; the PR's consumer reached 19k messages a second against the fixed broker, ours 17k). The measured window is the drain. The client-side latency is the round trip of a probe client that publishes QoS 0 to its own topic and waits to receive it, every millisecond during the drain (the time a bystander waits for the broker's single thread).

**Results** (median of the 5 repetitions; `raw/results.md`, per-run lines in `raw/runs.jsonl`):

| metric | parent (median of 5) | fix (median) | parent / fix |
|---|---|---|---|
| messages drained per second | 8045 | 1.72e+04 | 0.468 |
| drain time, s | 3.11 | 1.45 | 2.14 |
| probe round trip p50, us | 115.9 | 47.8 | 2.42 |
| probe round trip p99, us | 309 | 68.6 | 4.5 |
| probe round trip p99.9, us | 328 | 87.8 | 3.74 |
| probe round trip max, us | 1747 | 1575 | 1.11 |
| broker CPU, cores | 0.85 | 0.25 | 3.4 |
| broker CPU, s (measured window) | 2.65 | 0.36 | 7.36 |
| clients CPU, s (whole life of the client processes) | 1.87 | 1.61 | 1.16 |
| broker peak RSS, MB | 11.7 | 11.7 | 1 |
| clients peak RSS, MB (largest process) | 16.3 | 16.3 | 1 |
| load average before | 8.4 | 8.77 | 0.958 |
| busy share of CPUs 40-47 (siblings), % | 0.4 | 0.2 | 2 |

Clients' own CPU and peak RSS are in `runs.jsonl` (`clients_cpu_s`, `client_peak_rss_mb`); latency is the client's, from Python raw-socket clients (`tools/reproduce/mosquitto/mqttclient.py`), the same code in both arms.

**Where the time goes (perf).** `perf record -e cpu-clock:u -F 999 -g -p <broker>` over the measured window, user space only, frame-pointer call graphs. Top self-time symbols, parent then fix (`raw/parent.perf-top.txt`, `raw/fix.perf-top.txt`):

parent:
```
98.01%  [.] db__message_write            -      -
0.56%  [.] mosquitto_main_loop          -      -
```

fix:
```
19.44%  [.] __internal_syscall_cancel    -      -
16.67%  [.] __vdso_clock_gettime         -      -
13.89%  [.] mosquitto_main_loop          -      -
13.89%  [.] pthread_sigmask@GLIBC_2.2.5  -      -
11.11%  [.] malloc                       -      -
2.78%  [.] __malloc_usable_size         -      -
2.78%  [.] __strcmp_evex                -      -
2.78%  [.] __syscall_cancel             -      -
```

The symptom function is `db__message_write`; its callers in the parent are in `raw/parent.perf-stack.txt`:
```
    98.01%  mosquitto  mosquitto    
            |
            ---db__message_write
               mosquitto_main_loop
               main
               __libc_start_call_main
               __libc_start_main@@GLIBC_2.34
               _start
```

**Per-call latency of `db__message_write`** (source-level timing shim from `tools/reproduce/mosquitto/shim.py`: the time stamp counter read on entry and on return, callees included, with the block counts of each call; one record per call, `raw/*.shim.json`, from a separate run of a build with the shim running the same workload; the buffer keeps the first 4 Mi calls and counts the rest as dropped):

| | parent | fix |
|---|---|---|
| calls recorded | 1,084,440 | 1,086,424 |
| calls dropped (buffer full) | 0 | 0 |
| calls per second (all calls over the process's life) | 204,611 | 285,901 |
| mean, us | 2.137 | 0.051 |
| coefficient of variation | 8.572 | 6.511 |
| coefficient of variation without the slowest 0.01% of calls | 8.569 | 5.373 |
| five slowest calls, us | [630.4, 634.8, 637.4, 652.8, 729.7] | [20.0, 20.2, 29.1, 38.1, 123.1] |
| p50, us | 0.032 | 0.019 |
| p99, us | 99.991 | 0.819 |
| p99.9, us | 223.517 | 5.436 |
| max, us | 729.689 | 123.138 |
| list nodes visited per call, mean | 290.01 | 0.47 |
| list nodes visited per call, max | 25,000 | 20 |
| correlation of the count with latency (Pearson r) | 0.9653 | 0.429 |
| same, on logarithms (calls with a count above 0) | 0.5849 | -0.6897 |
| latency per count, us (regression slope) | 0.00813 | 0.04665 |

Parent, by list nodes visited in the call (calls, mean latency in us, share of all time in the function):

| list nodes visited | calls | mean us | share of time |
|---|---|---|---|
| 0 | 1,056,572 | 0.026 | 1% |
| 1-9 | 2,530 | 9.305 | 1% |
| 10-99 | 95 | 0.918 | 0% |
| 100-999 | 918 | 1.902 | 0% |
| 1000-9999 | 9,282 | 12.234 | 5% |
| 10000-99999 | 15,043 | 142.93 | 93% |

**The count that explains the slow calls:** the loop at `src/database.c:276` at the parent (`while(tail){`, the walk over `context->msgs`), bumped once per node by the shim (`cliff_cnt++`); the call that makes it run on every pass is `if(db__message_write(db, context) == MOSQ_ERR_SUCCESS){` in `src/loop.c`.

**Developer discussion.**

- https://github.com/eclipse-mosquitto/mosquitto/pull/141 (merged 2016-05-15, 6 comments: the maintainer first suggested separate arrays for in-flight and queued messages, then tested it with `make test` and on test.mosquitto.org)
- https://github.com/eclipse-mosquitto/mosquitto/pull/140 (the first version, closed for #141: the diagnosis and the numbers are in its description)
- https://github.com/eclipse-mosquitto/mosquitto/commit/44f23252 (the fix); follow-ups by the maintainer in the 2.0 cycle: 58aa41c8 (2020-02-16, "Optimise use of db__message_write()": "New messages are now queued for clients when old ones are sent, rather than on every iteration of the main loop. This produces good performance improvements.") and b91e7831 (2020-02-18, "Don't always iterate over entire inflight messages list")

**What the developers looked at.** PR #140's description: "each time a message could be sent to client, it iterate over whole list of message for this client. With thousands of messages Mosquitto starts to use a lots of CPU and message consumption is way slower". The author's test (a consumer that subscribes with clean_session=False and disconnects, a producer that sends N messages, the consumer reconnecting to consume them) gave, without and with the change: 2,500 messages 16,700 and 18,100 messages/s; 7,500: 15,400 and 18,400; 10,000: 13,100 and 19,200; 25,000: 3,800 and 19,100. The first version kept counters so as to stop early; the maintainer preferred two lists ("separate arrays for the in-flight and queued messages"), and the author rebuilt it that way (PR #141), also asking about odd cases it exposed (the in-flight limit counted only incoming messages in one place; a missing `last_msg` update in `handle_connect.c`).

**Benchmark to run for the placement check.** `test/broker/05-clean-session-qos1.py` (with its helper) and `03-publish-b2c-disconnect-qos1.py` run the persistent-session and queued-message paths this bug sits in, but with a handful of messages (checked for correct delivery, not for what the walk costs; they need Python and a free port, not run here). For the cost: a persistent QoS 1 consumer draining a long queue, as the PR did and as here.

**Fit for the metric-placement tool: yes.** `db__message_write` is 98.01% of the parent's user-space samples (2.78% in the fix); fixed upstream; discussed (links above); reproduced on one machine with a short Python client; its per-call latency varies widely in the parent (CV 8.572, around 1 or more; 6.511 in the fix) and a count explains the slow calls (list nodes visited, r=0.9653). The fix's CV is also above 1 (6.511): most calls do nothing and a few do real work, so the CV alone does not tell the arms apart; what does is that the counted block no longer explains the slow calls (r=0.429, mean count 0.47).

**Limits.** The latency distribution comes from a source-level timing shim (the time stamp counter, two reads per call), not Pin or Dyninst; the shim run is a separate run from the measured ones, so its throughput is not used. User-space samples only (`cpu-clock:u`): the kernel's share (system calls, `poll`/`epoll`) is not in the percentages. The drain is paced by a consumer that does 50 us of work per message, as the PR's Python consumer did (a consumer with no work drained the fix's 25,000 messages in 0.16 s in a trial run, which is not kept: too short a window to sample); the probe is one client; Python raw-socket clients (not `mosquitto_pub`/`mosquitto_sub` or a benchmark tool), one broker, loopback. The old trees need `-fcommon -std=gnu11` to build with GCC 15; the options that were switched off (TLS, websockets, plugins) do not touch these paths. The two hyper-threads of a physical core share its caches and execution units, so a busy sibling slows a run; that is why the sibling CPUs are checked.

## Files

- [`repro/run.py`](repro/run.py)
- [`repro/shim-fix.patch`](repro/shim-fix.patch)
- [`repro/shim-parent.patch`](repro/shim-parent.patch)
