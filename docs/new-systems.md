# HAProxy, nginx and Mosquitto: nine bugs, start here

Nine performance bugs from a proxy (HAProxy), a web server (nginx) and a message broker (Mosquitto). Each was fixed upstream, so each has a buggy parent commit and a fix commit, and each is reproduced the same way: build both commits, drive each with a load generator while the program runs pinned to fixed CPUs, and record what a client sees (latency or throughput; P64 has no client and times `nginx -t`), the CPU and the peak memory. Each is also profiled with `perf` and timed call by call, to check three properties that make a slow function easy to find and to explain (the fit criteria below); the Fit column says whether the bug has them.

Everything here is relative to the root of this repository. The bugs' own pages are `bugs/systems/<system>/<bug>/README.md`; each ends with the full report of the run that is recorded in `data/experiments/`.

## The nine bugs

In every pair of numbers the buggy parent comes first and the fix second. "Share" is the share of the user-space samples of a `perf` profile (`cpu-clock:u`, 999 Hz, call graphs) that the function takes as self time. CV is the coefficient of variation of the function's per-call latency (standard deviation over mean). "Count" is the number that explains the slow calls, with the correlation r between that count and the latency of each call.

| # | Bug | System, version | Parent, fix | Symptom function and its share | Per-call CV | Count that explains the slow calls, r | Client latency | Developer discussion | Fit |
|---|---|---|---|---|---|---|---|---|---|
| P60 | [haproxy/chash-scan-unbounded](../bugs/systems/haproxy/chash-scan-unbounded/README.md) | HAProxy 3.5-dev12 | `d9550ce4f`, `bb782e2f4` | `chash_get_server_hash` 14.35% / 1.70% | 1.551 / 0.665 | ring nodes walked per call, r = 0.945 | wrk p50 211 / 321 us, p99 304 / 423 us (the fix queues on the full server instead of spilling over; the cost is CPU) | [commit](https://github.com/haproxy/haproxy/commit/bb782e2f4) | **fit**: `chash_get_server_hash` is the top user-space symbol (14.35% of samples), its per-call CV is 1.551, and the count of ring nodes visited explains the slow calls (r = 0.945) |
| P61 | [haproxy/leastconn-full-farm-scan](../bugs/systems/haproxy/leastconn-full-farm-scan/README.md) | HAProxy 2.3-dev5 | `b88ae1802`, `82cd5c13a` | `fwlc_get_next_server` 14.29% / 10.48% | 2.414 / 1.988 | servers visited per call, r = 0.545 | wrk p50 1,670 / 1,650 us, p99 2,900 / 2,700 us (no end-to-end effect at this size) | [commit](https://github.com/haproxy/haproxy/commit/82cd5c13a), [issue 880](https://github.com/haproxy/haproxy/issues/880) | **fit**: `fwlc_get_next_server` is 14.29% of user-space samples, its per-call CV is 2.414, and the count of servers visited explains the slow calls (r = 0.545); the cost does not reach clients at this size |
| P62 | [haproxy/stick-table-expiry-spin](../bugs/systems/haproxy/stick-table-expiry-spin/README.md) | HAProxy 3.3-dev8 | `997d217de`, `993c09438` | `process_table_expire` 5.55% / under 0.5% | 1.963 / 0.586 (0.176 / 0.573 without the slowest 0.01% of calls) | none: every call visits 101 entries | wrk p50 75 / 82 us, p99 273 / 123 us | [commit](https://github.com/haproxy/haproxy/commit/993c09438), [issue 3084](https://github.com/haproxy/haproxy/issues/3084) | **not a fit**: the CPU goes to how often the task runs (613,039 calls a second against 23), not to long calls: every call visits 101 entries, so no count explains anything, and the CV comes from a few calls that lost the CPU |
| P63 | [nginx/chash-tries-unbounded](../bugs/systems/nginx/chash-tries-unbounded/README.md) | nginx 1.13.6 | `3a2ca3454`, `a10ec2db9` | `ngx_http_upstream_get_chash_peer` 81.1% / 9.3% | 2.21 / 1.01 | ring tries per call, rank r = 0.998 (Pearson 0.44) | wrk p99 496 / 336 us; on a ring 5 times larger 2,129 / 329 us at 64.0k / 244.3k requests/s | [ticket 1030](https://trac.nginx.org/nginx/ticket/1030), [commit](https://github.com/nginx/nginx/commit/a10ec2db91b4) | **fit**: `ngx_http_upstream_get_chash_peer` is 81% of user-space samples, its per-call CV is 2.2, and the ring tries per call explain the slow calls (rank r = 0.998); with no live server every call is equally long (CV 0.06) |
| P64 | [nginx/locations-insertion-sort](../bugs/systems/nginx/locations-insertion-sort/README.md) | nginx 1.25.3 | `284a0c737`, `c93cb45ae` | `ngx_queue_sort` 1.4% self, but on 96.5% / 8.4% of all samples with its callees; the top self-time symbols are its callbacks `ngx_filename_cmp` 57.0% and `ngx_http_cmp_locations` 39.9% | 11.05 / 8.34 | steps back in the sort, r = 0.999 | no clients: `nginx -t` on 34,000 locations takes 6.12 / 0.16 s | [nginx-devel thread](https://mailman.nginx.org/pipermail/nginx-devel/2023-September/NUL3Y2FPPFSHMPTFTL65KXSXNTX3NQMK.html), [commit](https://github.com/nginx/nginx/commit/c93cb45ae) | **partial fit**: the sort has the variance (CV 11.05 over 129 calls) and its step count explains it (r = 0.999), but self time sits in its two comparison callbacks (`ngx_queue_sort` itself is 1.4%) and the workload is `nginx -t`, with no load generator |
| P65 | [nginx/range-many-small-ranges](../bugs/systems/nginx/range-many-small-ranges/README.md) | nginx 1.29.5 | `7fa941a55`, `cb9252ae6` | kernel time is 96.8% of the samples; the top user-space function is `ngx_palloc_small` 14.0% | 2.93 / 0.29 for `ngx_http_range_body_filter` | none inside that function (counters in the parse and header loops explain `ngx_http_range_header_filter`, r = 0.985) | wrk p50 5,469 / 252 us, p99 15,143 / 466 us at 14.4k / 215.4k requests/s | [issue 988](https://github.com/nginx/nginx/issues/988), [commit](https://github.com/nginx/nginx/commit/cb9252ae6) | **not a fit**: 96.8% of the CPU samples are kernel time; the user-space range loops are about 1% of a multi-range request |
| P66 | [mosquitto/message-write-walks-queue](../bugs/systems/mosquitto/message-write-walks-queue/README.md) | Mosquitto 1.4.7 plus 89 commits (1.5 development) | `62402f7b`, `44f23252` | `db__message_write` 98.01% / 2.78% | 8.572 / 6.511 | list nodes visited per call, r = 0.965 | probe round trip p50 116 / 48 us, p99 309 / 69 us; draining 25,000 queued messages takes 3.11 / 1.45 s | [PR 141](https://github.com/eclipse-mosquitto/mosquitto/pull/141), [PR 140](https://github.com/eclipse-mosquitto/mosquitto/pull/140), [commit](https://github.com/eclipse-mosquitto/mosquitto/commit/44f23252) | **fit**: `db__message_write` is 98.01% of user-space samples, its per-call CV is 8.572, and the count of list nodes visited explains the slow calls (r = 0.965) |
| P67 | [mosquitto/sub-search-iterates-children](../bugs/systems/mosquitto/sub-search-iterates-children/README.md) | Mosquitto 1.5.5 plus 294 commits (1.6 development) | `5be83ec1`, `89f51aa5` | `sub__search` 49.02% / 14.91% (its leaf `strcmp` 47.47% / under 0.5%) | 1.021 / 0.847 | children visited per call (parent) or lookups (fix), r = 0.978 | publish to PUBACK p50 237 / 40 us, p99 286 / 49 us at 4,068 / 24,036 publishes/s | [issue 216](https://github.com/eclipse-mosquitto/mosquitto/issues/216), [commit](https://github.com/eclipse-mosquitto/mosquitto/commit/89f51aa5) | **fit**: `sub__search` is 49.02% of user-space samples (its leaf `strcmp` another 47.47%), its per-call CV is 1.021, and the count of children visited explains the slow calls (r = 0.978) |
| P68 | [mosquitto/property-check-quadratic](../bugs/systems/mosquitto/property-check-quadratic/README.md) | Mosquitto 2.0.11 plus 30 commits | `32af599c`, `9d6a73f9` | `mosquitto_property_check_all` 92.50% / 0.61% | 9.229 / 5.397 | inner-loop iterations per call, r = 0.991 | publish to PUBACK p50 41 / 39 us, p99 11,248 / 441 us at 5,250 / 19,718 publishes/s | [commit](https://github.com/eclipse-mosquitto/mosquitto/commit/9d6a73f9) (its message is the whole discussion: the report was private) | **fit**: `mosquitto_property_check_all` is 92.50% of user-space samples, its per-call CV is 9.229, and the count of inner-loop iterations explains the slow calls (r = 0.991) |

Six bugs fit (P60, P61, P63, P66, P67, P68), one fits in part (P64) and two do not (P62, P65). The three that do not fully fit are in the kit on purpose: they are real bugs with real fixes, and they show where the criteria stop.

## Fit criteria

A bug fits when all three hold:

1. **The slow code is on the CPU in user space.** The function that does the extra work is among the top user-space self-time symbols of a `perf` profile of the program under load. A bug whose cost is mostly kernel time, or waiting, does not fit.
2. **The per-call latency of one function varies a lot.** The coefficient of variation of that function's per-call latency is at least 1: some calls are far slower than the typical call.
3. **A block count explains the slow calls.** The number of times one block of the function ran in a call (a loop body, usually) correlates with the call's latency, so the slow calls are the ones that ran the block many times.

How the per-call latency was measured: with a **source-level shim, not with Pin or Dyninst**. The shim is a few lines of C compiled into the program under test. It reads the CPU's time stamp counter when the function is entered and when it returns (callees included), and bumps one counter each time the counted block runs; one record per call goes into a buffer that is written out when the run ends. The HAProxy and Mosquitto shims are patches (`bugs/systems/<system>/<bug>/repro/shim-parent.patch` and `shim-fix.patch`) that the build applies; the nginx copies compile one source file with `-finstrument-functions-after-inlining` and add one counter line (`tools/reproduce/nginx/build.py`). A shim only observes, and it adds time of its own, so its absolute latencies are a little higher than the profiled run's; the shape (CV, correlation) carries over. Numbers from a binary-instrumentation tool will differ somewhat. A shim run is a separate run from the measured ones, and its throughput is not used.

## Before you start

**What you need.** Linux on x86-64 (the shim reads the time stamp counter), `git`, `python3`, `taskset`, GNU `time` (P64 only), a C compiler and `make`. HAProxy and nginx also need `wrk`; nginx's per-call timing builds need `clang`; the profiles need `perf`. Either take them from the host (Ubuntu or Debian packages) or from Nix, as the top README describes.

```sh
git clone --branch new-systems --single-branch <URL of this repository> ~/cliffhunter-bugs
cd ~/cliffhunter-bugs
tools/reproduce/deps-ubuntu.sh haproxy nginx mosquitto tools wrk perf   # Ubuntu or Debian; with Nix there is nothing to install
tools/reproduce/setup.sh haproxy nginx mosquitto                        # clones the three upstream repositories into $CLIFF_DATA/src
```

`$CLIFF_DATA` defaults to `~/.cache/cliffhunter-bugs`; clones and builds go there. `J` sets the number of parallel build jobs (default 32 for HAProxy, 16 for nginx and Mosquitto): set it to your core count. With `J=8` the four HAProxy builds of one bug take about a minute, nginx's builds of one bug about 40 seconds and Mosquitto's four builds about 10 seconds; the three clones take under a minute.

`perf` can profile your own processes only if `kernel.perf_event_paranoid` is 2 or lower (Ubuntu's default, 4, blocks it); without perf, run `--parts runs,shim` (HAProxy and Mosquitto) and skip the `perf` step (nginx).

**CPUs.** Each reproduction pins the program under test, its load generator and its backend to fixed CPUs, so that nothing else competes with them. The defaults are the ones the recorded runs used, on a machine with 48 CPUs:

| | program under test | load generator | backend | CPUs needed |
|---|---|---|---|---|
| HAProxy (P60-P62) | proxy, 8 threads, CPUs 0-7 | wrk, CPUs 8-11 | an HAProxy that answers 200, CPUs 12-15 | 16 |
| nginx (P63, P65) | proxy, 8 workers, CPUs 24-31 | wrk, CPUs 32-35 | an nginx serving a small file, CPUs 36-39 | 16 |
| nginx (P64) | `nginx -t` on CPU 24 | none | none | 1 |
| Mosquitto (P66-P68) | broker, CPUs 16-19 (it is single threaded) | the Python test clients and the driver, CPUs 20-23 | none | 8 |

Set `CLIFF_SUT_CPUS`, `CLIFF_LOAD_CPUS` and `CLIFF_BACKEND_CPUS` to other CPU lists (for example `CLIFF_SUT_CPUS=0-3 CLIFF_LOAD_CPUS=4-5 CLIFF_BACKEND_CPUS=6-7`) when your machine has other CPUs free. The thread count follows the CPU list (one HAProxy thread or nginx worker per CPU of the program under test, 8 by default), so on fewer CPUs the absolute numbers change; the ratios between parent and fix are what to compare. Before every measured run the harness waits until its CPUs and their hyper-thread siblings are under 5% busy (at most 10 minutes for HAProxy, 30 for Mosquitto and 2 hours for nginx, then it goes on and records how busy the siblings were), so run on an otherwise idle machine, one reproduction at a time. The builds run at `nice 10`.

**Where the numbers go.** Every run command below starts with `CLIFF_RAW=$HOME/cliffhunter-runs/<bug>`, a new directory for that run's records. Without it a run writes into the bug's `data/experiments/<run>/raw/` and appends to the recorded `runs.jsonl`, so the recorded and the new runs mix. Compare your `results.md`, `*.perf-top.txt` and `*.shim.json` with the recorded ones in `data/experiments/`. Ports: HAProxy 15451, 15452 and 15461; nginx 15463 to 15468; Mosquitto 15501, 15511 and 15521. The HAProxy configurations set `maxconn 200000`, and HAProxy refuses to start when the hard open-files limit (`ulimit -Hn`) is below 400,017 (the usual default on Ubuntu and Debian is higher); P62 also keeps 2,000 idle connections open.

**A short run first.** Each command below can be shortened: `--reps 1 --secs 6` for HAProxy and Mosquitto (add `--quick` to write into `/tmp` instead of `CLIFF_RAW`), and `measure 1 mixed` for nginx. One repetition of P60 takes about 95 seconds for all three parts, of P66 about 45 seconds, of P63's `measure`, `perf` and `calls` about 45 seconds each. The ratios already show; the tables and the per-call numbers need the full length. The short runs of all three systems were checked from a checkout of this branch with an empty data root (so the clones and builds were made from scratch) on 8 CPUs (`CLIFF_SUT_CPUS=16-19 CLIFF_LOAD_CPUS=20-21 CLIFF_BACKEND_CPUS=22-23` for HAProxy and nginx, the defaults for Mosquitto), at `nice 10`, with Nix as the toolchain; the path through the Ubuntu and Debian packages of `deps-ubuntu.sh` has not been run.

## HAProxy

All three HAProxy runs share one harness (`tools/reproduce/haproxy_bench.py`): an origin (a second HAProxy that answers `200 ok` at once) on its CPUs, `wrk` on its CPUs and the proxy under test on its CPUs, 20 s per measured run after a 3 s warm-up, the two arms alternating. `run.py` does three parts one after the other: `runs` (the measured table), `perf` (a profile per arm) and `shim` (the per-call timing per arm). HAProxy is built by `tools/reproduce/build.sh haproxy COMMIT` (`make TARGET=linux-glibc` without TLS, PCRE or zlib, `-O2 -g -fno-omit-frame-pointer`); the origin of all three runs is the build of `bb782e2f48fa`, which the commands below build.

### P60 haproxy/chash-scan-unbounded (fit)

With `balance uri`, `hash-type consistent` and `hash-preserve-affinity maxconn`, servers of weight 256 and 1 put 4,096 and 16 nodes on the hash ring. When the node a request lands on belongs to a server at `maxconn`, the code steps to the next node until it meets a server with room: 256 steps on average past the big server, up to 4,096, and the whole ring twice when both servers are full.

```sh
# build both arms and their per-call timing copies
tools/reproduce/build.sh haproxy d9550ce4f300
tools/reproduce/build.sh haproxy bb782e2f48fa
tools/reproduce/build.sh haproxy d9550ce4f300 bugs/systems/haproxy/chash-scan-unbounded/repro/shim-parent.patch
tools/reproduce/build.sh haproxy bb782e2f48fa bugs/systems/haproxy/chash-scan-unbounded/repro/shim-fix.patch
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/haproxy-chash-scan-unbounded tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/chash-scan-unbounded/repro/run.py --reps 3'
```

Time: about 6 minutes for the run, plus the builds. Pins the proxy to CPUs 0-7, wrk to 8-11, the origin to 12-15.

Expect (medians of 3, `results.md`): 399k / 273k requests per second, p50 211 / 321 us, p99 304 / 423 us, proxy CPU 5.55 / 5.09 cores, peak RSS 40.1 / 40.1 MB. The parent serves more because it spills over to the other server where the fix queues on the full one; the bug's cost is the CPU spent walking. `parent.perf-top.txt`: `chash_get_server_hash` is the top user-space symbol at about 14%, and about 1.7% in `fix.perf-top.txt`. `*.shim.json`: CV 1.551 / 0.665; loop rounds per call average 101 (maximum 8,214) against 2.7 (maximum 3); r = 0.945 in the parent (10.8 ns per round).

Standard benchmark: HAProxy's `reg-tests/balance/balance-hash-maxconn.vtc` and `balance-hash-maxqueue.vtc` run the two affinity paths this bug sits in; they need VTest and check which server is chosen, not what the choice costs. For the cost, `wrk` against `balance uri` or `url_param` with `hash-type consistent`, skewed weights and `maxconn`, as here. With equal weights the walk is a few nodes long and the bug does not show.

### P61 haproxy/leastconn-full-farm-scan (fit)

With `balance leastconn` and a `maxconn` on every server, the server pick walks the servers in least-connections order and skips the saturated ones, under the backend's lock. When the whole farm of 200 servers is full it visits all of them, finds none, and the request goes to the queue anyway. The fix goes straight to the queue when the queue is not empty.

```sh
# build both arms and their per-call timing copies
tools/reproduce/build.sh haproxy b88ae180211b
tools/reproduce/build.sh haproxy 82cd5c13a55e
tools/reproduce/build.sh haproxy bb782e2f48fa
tools/reproduce/build.sh haproxy b88ae180211b bugs/systems/haproxy/leastconn-full-farm-scan/repro/shim-parent.patch
tools/reproduce/build.sh haproxy 82cd5c13a55e bugs/systems/haproxy/leastconn-full-farm-scan/repro/shim-fix.patch
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/haproxy-leastconn-full-farm-scan tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/leastconn-full-farm-scan/repro/run.py --reps 3'
```

Time: about 6 minutes for the run, plus the builds. Pins the proxy to CPUs 0-7, wrk to 8-11, the origin to 12-15.

Expect: 277k / 282k requests per second, p50 1,670 / 1,650 us, p99 2,900 / 2,700 us, proxy CPU 6.15 / 6.12 cores: no end-to-end difference at this size (the fix's commit message reports 110k to 148k requests per second on its own setup; that gain is not seen here). `perf-top`: `fwlc_get_next_server` 14.29% / 10.48%, next to `fwlc_srv_reposition` 22.08% / 20.94%. `*.shim.json`: CV 2.414 / 1.988; servers visited per call average 10.45 / 2.33 (maximum 200 in both); r = 0.545 / 0.718; calls that visit 100 or more servers are 4.3% / 0.4% of the calls and 30% / 9% of the function's time.

Standard benchmark: no HAProxy VTest file covers `leastconn` or the backend queue. Use `wrk` against a `balance leastconn` farm of `maxconn`-limited servers, as here.

### P62 haproxy/stick-table-expiry-spin (not a fit)

The stick-table expiry task walks entries in expiry order, up to 100 per call. An entry that has expired but is still referenced (a long session tracks it) cannot be freed; it was put back with the same, already past, expiry date, so the next round meets it first again, and the task wakes itself at once. With a couple of thousand idle tracked connections the task never rests. The fix pushes a referenced entry's expiry out by the table's lifetime. The run holds 2,000 idle connections open (`HOLDERS` sets the number).

```sh
# build both arms and their per-call timing copies
tools/reproduce/build.sh haproxy 997d217deecd
tools/reproduce/build.sh haproxy 993c09438ba9
tools/reproduce/build.sh haproxy bb782e2f48fa
tools/reproduce/build.sh haproxy 997d217deecd bugs/systems/haproxy/stick-table-expiry-spin/repro/shim-parent.patch
tools/reproduce/build.sh haproxy 993c09438ba9 bugs/systems/haproxy/stick-table-expiry-spin/repro/shim-fix.patch
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/haproxy-stick-table-expiry-spin tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/stick-table-expiry-spin/repro/run.py --reps 3'
```

Time: about 6 minutes for the run, plus the builds. Pins the proxy to CPUs 0-7, wrk and the idle connections to 8-11, the origin to 12-15.

Expect: 360k / 345k requests per second, p50 75 / 82 us, p99 273 / 123 us, proxy CPU 5.71 / 4.93 cores. `perf-top`: `process_table_expire` 5.55% in the parent (next to `eb32_insert` 8.54% and `wake_expired_tasks` 5.59%), under 0.5% in the fix. `*.shim.json`: the task runs 613,039 / 23 times a second; every parent call visits 101 entries, so the count is constant and the correlation undefined; the CV (1.963 / 0.586) comes from a few calls that lost the CPU (0.176 / 0.573 without the slowest 0.01%). The cost is the call rate, not the call length.

Standard benchmark: `reg-tests/stick-table/` (`converteers_ref_cnt_never_dec.vtc`, `sc_counters.vtc`, `src_conn_rate.vtc`, `unknown_key.vtc`) and `reg-tests/peers/basic_sync.vtc` exercise tables and tracking at a size too small to show the cost (they need VTest). For the cost, `wrk` against a configuration with a `stick-table` and `track-sc` over long-lived idle connections, as here.

## nginx

The three nginx runs share `tools/reproduce/nginx/` (build script, harness, the per-call timing shim `calls_shim.c`, the analysis). `run.py build` builds both commits and a timing copy of each in a git worktree of the clone (clang, `-O2 -g -fno-omit-frame-pointer`, without the rewrite, gzip and auth_basic modules); `measure`, `perf` and `calls` are the three steps of the run, and `report` writes `results.md` from `runs.jsonl`. Run the last four inside `inenv.sh` as shown; the build step starts its own.

### P63 nginx/chash-tries-unbounded (fit)

`hash $key consistent;` in an `upstream` block puts 160 points per unit of weight on a ring. For each request the code takes the first point at or after the key's hash, scans the peer list for a usable server of that name, and if there is none moves on to the next point, with no limit. With large weights and most servers down, one request spends hundreds of thousands of tries. The fix stops after 20 tries and falls back to round robin. The workload (`mixed`) has 16 servers marked `down` with weight 100 each and one live server of weight 1.

```sh
# build both arms and their per-call timing copies
python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py build
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-chash-tries-unbounded tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py measure 3 mixed'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-chash-tries-unbounded tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py perf mixed'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-chash-tries-unbounded tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py calls mixed'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-chash-tries-unbounded tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py report'
```

Time: about 4 minutes for `mixed` and 15 for all four modes, plus the builds. Pins the proxy to CPUs 24-31, wrk to 32-35, the backend to 36-39.

Expect (mean of 3, `measure 3 mixed`): 227.9k / 243.6k requests per second, p50 270 / 258 us, p99 496 / 336 us, server CPU 30 / 12 us per request, peak RSS 7.5 MB per worker in both. The `typical` control (4 live servers, small ring) is the same in both builds. The other modes: `mixed500` (weight 500): 64.0k / 244.3k requests per second, p99 2,129 / 329 us, 118 / 12 us per request; `alldown` (no live server): 2.9k / 660.8k requests per second, p99 87.6 ms / 0.12 ms, 2,654 / 7 us per request. `perf` (`mixed`): `ngx_http_upstream_get_chash_peer` is 81.1% of the user-space samples in the parent, 9.3% in the fix. `calls` (`mixed`): CV 2.21 / 1.01; tries per call average 1,585 (maximum 9,284) / 20.9; rank correlation 0.998 (Pearson 0.44: a thin tail of preempted calls pulls it down); about 17 ns per try. With no live server every call makes the same 255,988 tries (CV 0.06).

Standard benchmark: nginx's own test suite, `nginx-tests` (`upstream_hash.t` covers `hash ... consistent`), or `wrk` against a `hash` upstream. With a typical ring (the `typical` control) the function is 0.72% of the user-space samples and not among the top four, so a benchmark's own profile does not point at this loop unless its upstream has a large ring and unavailable servers.

### P64 nginx/locations-insertion-sort (partial fit)

nginx sorts the location list of every `server` block while it reads the configuration, with a stable insertion sort: n*n/4 comparisons for a list in random order. The fix is a merge sort. The workload is `nginx -t` on a generated configuration of 34,000 locations in 129 servers (one server has 20,000), random order, one CPU. There is no load generator.

```sh
# build both arms and their per-call timing copies
python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py build
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-locations-insertion-sort tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py measure 3'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-locations-insertion-sort tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py perf'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-locations-insertion-sort tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py calls'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-locations-insertion-sort tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py report'
```

Time: about 3 minutes for the run, plus the builds. Pins `nginx -t` to CPU 24.

Expect (mean of 3): wall time 6.12 / 0.16 s (38 times), CPU 6.09 / 0.15 s, peak RSS 170 MB in both. `perf`: `ngx_filename_cmp` 57.0% and `ngx_http_cmp_locations` 39.9% of the user-space samples, `ngx_queue_sort` itself 1.4% (on the stack of 96.5% of all samples). `calls`: 129 calls, CV 11.05 / 8.34 (the servers differ in size); steps per call average 830,011 (maximum 99,058,412); Pearson 0.999, 58.8 ns per step.

Standard benchmark: a steady `wrk` or `h2load` run never sorts locations, and `nginx-tests` start nginx with a few locations, where one sort call costs 1.4 to 1.9 us in both builds. Only a generated large configuration with `nginx -t` or `nginx -s reload` exercises the bug.

### P65 nginx/range-many-small-ranges (not a fit)

For a `Range:` header with several ranges, nginx accepted the request as a multipart 206 as long as the ranges' own bytes did not exceed the file, without counting the boundary headers. Seven hundred one-byte ranges of a 64 KB file became a response of 1,400 pieces. The fix charges 256 bytes per range, so such a request gets 200 and the whole file. The workload (`mixed`): one request in ten carries 700 ranges; `allranges` sends it on every request.

```sh
# build both arms and their per-call timing copies
python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py build
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-range-many-small-ranges tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py measure 3 mixed'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-range-many-small-ranges tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py perf mixed'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-range-many-small-ranges tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py calls mixed'
CLIFF_RAW=$HOME/cliffhunter-runs/nginx-range-many-small-ranges tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py report'
```

Time: about 5 minutes for `mixed` and 10 for both modes, plus the builds. Pins the server to CPUs 24-31 and wrk to 32-35.

Expect (mean of 3, `mixed`): 14.4k / 215.4k requests per second, p50 5,469 / 252 us, p99 15,143 / 466 us, server CPU 333 / 19 us per request, peak RSS 3.8 / 8.3 MB per worker; `allranges`: 1.5k / 215.2k requests per second. `perf`: 96.8% of the parent's samples are kernel time, so the user-space percentages are of a small part. `calls`: `ngx_http_range_body_filter` has CV 2.93 and p99 5.6 ms against a median of 14 us, but no counter inside it explains that; the counters in the parse and header loops are about 1% of a multi-range request's CPU.

Standard benchmark: `wrk` against a static file, or `nginx-tests` (`range.t`). The typical request has no `Range` header and never reaches the loops.

## Mosquitto

The three Mosquitto runs share `tools/reproduce/mosquitto/` (build script, harness, shim generator, a small MQTT client in Python). `build.py COMMIT` builds the broker at a commit in a git worktree (`-O2 -g -fno-omit-frame-pointer`, without TLS, websockets and plugins); `build.py COMMIT PATCH` builds it with a timing shim. `run.py` does three parts: `runs` (5 alternating runs per arm), `perf` and `shim`. The clients are Python raw-socket clients, the same code in both arms; latency is measured on the client side.

### P66 mosquitto/message-write-walks-queue (fit)

The main loop calls the message writer for every connected client on every pass, and the writer walked the client's whole message list (in flight and queued, in one list). A persistent client that was offline while 25,000 QoS 1 messages queued up, and then reconnects, makes every pass cost the length of its list: about N*N/2 node visits to drain N messages. The fix keeps in-flight messages in a separate short list.

```sh
# build both arms and their per-call timing copies
python3 tools/reproduce/mosquitto/build.py 62402f7b60c1
python3 tools/reproduce/mosquitto/build.py 44f23252a0d6
python3 tools/reproduce/mosquitto/build.py 62402f7b60c1 bugs/systems/mosquitto/message-write-walks-queue/repro/shim-parent.patch
python3 tools/reproduce/mosquitto/build.py 44f23252a0d6 bugs/systems/mosquitto/message-write-walks-queue/repro/shim-fix.patch
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/mosquitto-message-write-walks-queue tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/message-write-walks-queue/repro/run.py --reps 5'
```

Time: about 3 minutes for the run, plus the builds. Pins the broker to CPUs 16-19 and every client and the driver to CPUs 20-23.

Expect (median of 5): draining 25,000 messages takes 3.11 / 1.45 s (8,045 / 17,200 messages/s); a probe client's round trip p50 116 / 48 us, p99 309 / 69 us; broker CPU 0.85 / 0.25 cores; peak RSS 11.7 / 11.7 MB. `perf`: `db__message_write` is 98.01% of the user-space samples in the parent, 2.78% in the fix. `shim`: CV 8.572 / 6.511 (most calls do nothing and a few do real work, so the CV alone does not tell the arms apart); list nodes visited per call average 290 (maximum 25,000) / 0.47 (maximum 20); r = 0.965 / 0.429.

Standard benchmark: `test/broker/05-clean-session-qos1.py` and `03-publish-b2c-disconnect-qos1.py` run the persistent-session and queued-message paths, with a handful of messages (they check delivery, not cost; they need Python and a free port). For the cost, a persistent QoS 1 consumer draining a long queue, as here.

### P67 mosquitto/sub-search-iterates-children (fit)

Subscriptions live in a tree of topic levels, each node holding its children in a hash table. For every PUBLISH the match walked every child of a level and compared each child's name with the next topic token, then with `+`, then with `#`, so a level with 10,000 children (one per device) costs 10,000 string comparisons per message although the answer is at most three hash lookups. The fix does the lookups. The workload: 10,000 subscriptions on 10 connections; one publisher sends QoS 1 messages, one at a time, to a random one of the topics.

```sh
# build both arms and their per-call timing copies
python3 tools/reproduce/mosquitto/build.py 5be83ec1d70c
python3 tools/reproduce/mosquitto/build.py 89f51aa54a78
python3 tools/reproduce/mosquitto/build.py 5be83ec1d70c bugs/systems/mosquitto/sub-search-iterates-children/repro/shim-parent.patch
python3 tools/reproduce/mosquitto/build.py 89f51aa54a78 bugs/systems/mosquitto/sub-search-iterates-children/repro/shim-fix.patch
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/mosquitto-sub-search-iterates-children tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/sub-search-iterates-children/repro/run.py --reps 5'
```

Time: about 7 minutes for the run, plus the builds. Pins the broker to CPUs 16-19 and every client and the driver to CPUs 20-23.

Expect (median of 5): 4,068 / 24,036 publishes per second; publish to PUBACK p50 237 / 40 us, p99 286 / 49 us, max 1,783 / 400 us; broker CPU 0.89 / 0.43 cores; peak RSS 19.1 / 19.1 MB. `perf`: `sub__search` 49.02% / 14.91% of the user-space samples, and its leaf call `__strcmp_evex` 47.47% / under 0.5%. `shim`: CV 1.021 / 0.847 (mean 102.9 / 0.58 us); children visited (parent) or lookups (fix) per call average 4,995 (maximum 10,004); r = 0.978.

Standard benchmark: `test/broker/02-subpub-qos0.py` and `02-subpub-qos1.py` (and the `04-retain-*` tests for the subscribe path) run publish matching on a handful of topics, checking correctness, not cost. For the cost, a producer publishing round robin over N topics with N subscribers, as in the upstream issue.

### P68 mosquitto/property-check-quadratic (fit)

Every MQTT v5 packet that carries properties is checked for duplicate properties: for each property, a scan of all later ones for the same identifier, user properties included, although any number of those is allowed. n user properties cost n(n-1)/2 comparisons, and one CONNECT or PUBLISH with a few thousand of them stalls the single-threaded broker. The fix skips the scan for user properties. The workload: a v5 publisher sends QoS 1 messages one at a time; 50% carry no properties, 30% 4, 14% 32, 5% 512 and 1% 4,096 user properties. The extra part `connect` (`--parts connect`) times CONNECTs of 0 to 7,000 user properties.

```sh
# build both arms and their per-call timing copies
python3 tools/reproduce/mosquitto/build.py 32af599c81e6
python3 tools/reproduce/mosquitto/build.py 9d6a73f9f720
python3 tools/reproduce/mosquitto/build.py 32af599c81e6 bugs/systems/mosquitto/property-check-quadratic/repro/shim-parent.patch
python3 tools/reproduce/mosquitto/build.py 9d6a73f9f720 bugs/systems/mosquitto/property-check-quadratic/repro/shim-fix.patch
# run (the records go to a new directory, not over the recorded ones)
CLIFF_RAW=$HOME/cliffhunter-runs/mosquitto-property-check-quadratic tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/property-check-quadratic/repro/run.py --reps 5'
```

Time: about 8 minutes for the run, plus the builds. Pins the broker to CPUs 16-19 and every client and the driver to CPUs 20-23.

Expect (median of 5): 5,250 / 19,718 publishes per second; publish to PUBACK p50 41 / 39 us, p99 11,248 / 441 us, max 24,180 / 2,809 us; broker CPU 0.84 / 0.48 cores; peak RSS 3.5 / 3.5 MB. `perf`: `mosquitto_property_check_all` 92.50% / 0.61% of the user-space samples. `shim`: CV 9.229 / 5.397 (mean 141.1 / 0.18 us); inner-loop iterations per call average 91,676 (maximum 8,386,560); r = 0.991. In the fix the counted block never runs, and the CV of 5.397 is the linear work that is left, so the block count, not the CV, tells the arms apart.

Standard benchmark: `test/broker/01-connect-575314.py` is the upstream test for this bug (Python and a free port; it sends 1,000 CONNECTs of 5,000 user properties and compares the broker's user CPU with the same CONNECTs without properties). `11-pub-props.py` and the `12-prop-*` tests exercise properties on PUBLISH with a few properties.

## Limits

One machine, one load generator per bug, loopback, closed loop (one request or a fixed number of connections outstanding). The recorded numbers are from GCC 15 (HAProxy and Mosquitto) and clang 19 (nginx); another compiler changes absolute numbers somewhat, and the effects are ratios between two arms built the same way. User-space samples only for the shares; the kernel's share is stated where it matters (P65). The workload sizes (ring sizes, number of locations, number of ranges, number of topics and properties) are chosen to make the cost visible, not to describe typical configurations; each bug's report says which choice does what.
