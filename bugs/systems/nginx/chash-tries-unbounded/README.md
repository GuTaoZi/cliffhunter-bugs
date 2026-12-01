# nginx/chash-tries-unbounded

Reproduced, a fixed bug (parent vs fix): hash $key consistent walks the ring one point per try with no limit; with one live server of weight 1 among 16 down servers of weight 100 a call averages 1,585 tries (CV 2.2, rank correlation 0.998) and ngx_http_upstream_get_chash_peer is 81% of the user-space samples; server CPU per request 30 vs 12 us, p99 496 vs 336 us; on a ring 5x larger 64.0k vs 244.3k req/s and p99 2.1 vs 0.33 ms; with no live server 2.65 ms of CPU per request and 2.9k vs 660.8k req/s; the 4-live-server control is identical; peak RSS equal

- **Upstream:** fixed upstream in a10ec2db91b4 (<https://trac.nginx.org/nginx/ticket/1030> <https://github.com/nginx/nginx/commit/a10ec2db91b4>)
- **Effect:** latency, strong: server CPU per request 30 vs 12 us (1 live server of 17), 118 vs 12 us (ring 5x larger), 2,654 vs 7 us (no live server); 64.0k vs 244.3k requests/s and p99 2.1 vs 0.33 ms on the larger ring; 4-live-server control identical; peak RSS equal
- **Fit for the per-call timing study:** fit: `ngx_http_upstream_get_chash_peer` is 81% of user-space samples, its per-call CV is 2.2, and the ring tries per call explain the slow calls (rank r = 0.998); with no live server every call is equally long (CV 0.06) (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P63, report: [experiments/reproductions/2026-11-30-nginx-chash-tries-unbounded/README.md](../../../../experiments/reproductions/2026-11-30-nginx-chash-tries-unbounded/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh: clang, wrk, perf, binutils); a clone of nginx (tools/reproduce/setup.sh nginx); 16 free CPUs (default: nginx 24-31, wrk 32-35, backend 36-39; CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS set others)

**Build:**

```sh
python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py build
```

**Run:**

```sh
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py measure 3 mixed'
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py perf mixed'
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py calls mixed'
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/chash-tries-unbounded/repro/run.py report'
```

**Writes:** data/experiments/2026-11-30-nginx-chash-tries-unbounded/raw/ (runs.jsonl, results.md, perf-*, calls-*); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 15

**Notes:** pins nginx to CPUs 24-31, wrk to 32-35, the backend to 36-39 and waits until CPUs 0-15 and 24-39 are under 5% busy; the timing copies are built by tools/reproduce/nginx/build.py; measure, perf and calls take a mode as their last word: mixed (the table), mixed500, alldown or typical (the control); the table is mixed

## The report

Copied from [`experiments/reproductions/2026-11-30-nginx-chash-tries-unbounded/README.md`](../../../../experiments/reproductions/2026-11-30-nginx-chash-tries-unbounded/README.md).

### P63 nginx-chash-tries-unbounded: a consistent-hash upstream with most servers down walks its hash ring one point per try, with no limit

Reproduced on 2026-11-30 (nginx is a web server, the other new kind of system for the metric-placement collaborators' study next to HAProxy's proxy, P60-P62). Mined row `nginx/chash-tries-unbounded` of `data/design/finder-v2/bugs-nondecision/bugs.tsv` (confidence high). Code: `bugs/systems/nginx/chash-tries-unbounded/repro/` (driver `run.py`; the build script, the per-call timing shim and the analysis are shared with the other nginx records in `tools/reproduce/nginx/`); raw data: `data/experiments/2026-11-30-nginx-chash-tries-unbounded/raw/`. Every nginx candidate that was screened, kept or rejected, with the reason: `bugs/systems/nginx/screening.md`.

**The bug.** `hash KEY consistent;` in an `upstream` block puts 160 points per unit of server weight on a ring (`ngx_http_upstream_init_chash`, `src/http/modules/ngx_http_upstream_hash_module.c:362` at 3a2ca3454). For each request `ngx_http_upstream_get_chash_peer()` (l.487) finds the first point at or after the key's hash, takes that point's server name (l.516), scans the whole peer list for a usable peer of that name (l.521-575: not `down`, not already tried, under `max_fails`, under `max_conns`), and if there is none moves on to the next point (`hp->hash++; hp->tries++`, l.577-578). The only exit without a server is `hp->tries >= points->number` (l.580), so one call can visit every point of the ring, and each visit costs one scan of the peer list. With large weights and most servers unavailable, one request spends hundreds of thousands of tries on the worker's CPU. Fixed upstream by a maintainer in a10ec2db9 (2017-10-05, nginx 1.13.6): at most 20 tries, then the round-robin chooser (`hp->tries > 20`, l.506 and l.585 of the fixed file), "in line with what we do for other hash balancing methods"; the price is a less even spread when no server is found in 20 tries.

**Arms.** Parent 3a2ca3454 against the fix a10ec2db9 (both report nginx/1.13.6), built by `tools/reproduce/nginx/build.py` in `git worktree`s of the shared clone: clang 19.1.7, `-O2 -g -fno-omit-frame-pointer`, `--without-http_rewrite_module --without-http_gzip_module --without-http_auth_basic_module`, `nice -n 10 make -j16`. The proxy runs 8 workers pinned to CPUs 24-31 and sends every request to one backend nginx (2 workers on CPUs 36-39, a static 23-byte file) over loopback with `keepalive 64`; `wrk -t4 -c64` runs on CPUs 32-35. Each arm and workload ran 3 times, 15 s each after a 3 s warm-up; the arms alternate within a repetition and the order flips on odd repetitions. Before each run the driver waits until CPUs 0-15 and CPUs 24-39 (hyper-thread siblings of each other) are each under 5% busy; the readings before the 24 runs were at most 1.15% (CPUs 0-15) and 1.96% (CPUs 24-39), and during the runs CPUs 0-15 averaged 0.49% busy (worst single CPU 8.4%); both are in `raw/runs.jsonl` (`quiet`, `wrk.cpus0_15_busy_*`); the 1-minute load average read 4.1-8.6 at those gates because it still held the previous run of the same script. Server CPU is the workers' `utime + stime` from `/proc` over the 15 s window; peak RSS is the kernel's `VmHWM` per worker. Earlier passes of the same script, gated only on the 1-minute load average being under 4 and taken while another job may have been measuring on the sibling CPUs (the `mixed` runs at 15:34-15:38, and a partial pass at 17:44-18:08 with `mixed500`, `alldown` and the profiling steps), are kept in `raw/first-run-shared-cores/`; they agree with the re-run within 1% on requests per second and server CPU except for the parent in `mixed` (207.6k against 227.9k requests/s, p50 291-304 against 270 us, CPU 103.1-103.2 against 102.1 s), the one pair taken while the sibling CPUs were busy; the tables below are the quiet-gated re-run.

**Workloads.** One upstream `hash $request_id consistent;` (a new key for every request, so every point of the ring is a possible start) with 16 servers marked `down` and, except in `alldown`, one live server of weight 1 (`raw/proxy-*.conf`). A `down` server is a configuration flag, so no timing of failures is involved; a server marked failed by `max_fails` is skipped by the same test.
- `mixed`: down servers of weight 100. The ring has 256,160 points, 160 of them the live server's, so a call needs 1,601 tries on average.
- `mixed500`: down servers of weight 500. 1,280,160 points, 8,001 tries on average.
- `alldown`: the 16 down servers only. Every call walks all 256,000 points and ends in `NGX_BUSY` (a 502): the situation of the ticket.
- `typical` (control): 4 live servers of weight 1, none down. 640 points.

**Results** (mean of 3 runs, sd in brackets; `raw/results.md`, per-run lines in `raw/runs.jsonl`; latency is the client's, from `wrk`, closed loop):

| workload | arm | requests/s | p50 us | p99 us | max us | server CPU, s per 15 s run | server CPU, us per request | peak RSS per worker, MB |
|---|---|---|---|---|---|---|---|---|
| typical | parent | 242,034 (179) | 259 | 394 | 1,572 | 42.4 | 12 | 3.7 |
| typical | fix | 242,151 (245) | 259 | 394 | 1,882 | 42.4 | 12 | 3.7 |
| mixed | parent | 227,907 (148) | 270 | 496 | 2,428 | 102.1 | 30 | 7.5 |
| mixed | fix | 243,591 (708) | 258 | 336 | 2,630 | 44.0 | 12 | 7.5 |
| mixed500 | parent | 63,974 (175) | 961 | 2,129 | 5,085 | 113.8 | 118 | 23.1 |
| mixed500 | fix | 244,338 (534) | 257 | 329 | 2,618 | 44.2 | 12 | 23.1 |
| alldown | parent | 2,859 (71) | 20,343 | 87,593 | 120,624 | 114.0 | 2,654 | 7.3 |
| alldown | fix | 660,759 (656) | 75 | 119 | 19,730 | 71.9 | 7 | 7.3 |

With four live servers and a small ring the two builds are the same (the control). With one live server among sixteen down ones the parent spends 2.5 times the CPU per request and the client's p99 is 1.5 times higher; at a ring five times larger it spends ten times the CPU per request, serves a quarter of the requests per second and its p99 is 6.5 times higher; with no live server a request costs 2.65 ms of CPU and a worker serves about 360 requests per second, where the fix refuses 660,000 per second (all 502 in both arms: the non-2xx column of `raw/results.md`, summed over the 3 runs, is 128,881 for the parent and 29.9 million for the fix). In `mixed` and `mixed500` both arms send every request to the one live server, so the harm is cost, not destination. The fix arms are limited by `wrk` and the backend (about 2.9 of the proxy's 8 cores busy), so the throughput ratios understate the proxy's own headroom: at 12 us against 118 us per request, 8 workers can serve about 670,000 against 68,000 requests per second. Peak RSS is equal in every pair (the ring, 20 MB at `mixed500`, is built before the workers fork). The profiling steps below add CPU and memory too: the 14 s perf windows used 95.2, 106.3, 101.0 and 39.8 s of CPU for the parent (mixed, mixed500, alldown, typical) against 40.7, 41.1, 66.2 and 39.8 s for the fix, with the same peak RSS as above; the instrumented copies used 66.2, 75.9 and 75.3 s (parent) against 29.6, 29.6 and 48.0 s (fix) in 10 s, and their peak RSS of 105 MB (581 MB at `mixed500`) is the timing shim's record buffer (24 bytes per call, filled by the ring's start-up sort and inherited by the workers), not nginx.

**Where the time goes (perf).** `perf record -F 1999 --call-graph fp -p <the 8 workers>` for 8 s inside a 14 s `wrk` run, each arm and workload (`raw/perf-*.txt`). Shares below are of the user-space samples; the kernel's share of all samples is in brackets (the pipeline works on user space; the kernel part is the socket calls).

| workload | parent: top self-time function | parent: next | fix: `ngx_http_upstream_get_chash_peer` | fix: top |
|---|---|---|---|---|
| typical | `ngx_http_parse_header_line` 11.9% | `ngx_hash_find` 6.3%; `get_chash_peer` 0.72% (0.14% of all samples) | 0.78% | `ngx_http_parse_header_line` 11.9% |
| mixed (kernel 31.6%) | **`ngx_http_upstream_get_chash_peer` 81.1%** (55.5% of all samples) | `__strncmp_evex` 7.1% | 9.3% (kernel 78.4%) | `ngx_http_parse_header_line` 10.1% |
| mixed500 (kernel 10.5%) | **`ngx_http_upstream_get_chash_peer` 87.9%** (78.6% of all) | `__strncmp_evex` 8.3% | 9.8% | `ngx_http_parse_header_line` 9.8% |
| alldown (kernel 0.5%) | **`ngx_http_upstream_get_chash_peer` 99.8%** (99.3% of all) | `ngx_vslprintf` 0.02% | 12.0% (kernel 76.0%) | `get_chash_peer` 12.0% |

The symptom's call stack, the same in every profile: `ngx_http_upstream_get_chash_peer <- ngx_http_upstream_get_keepalive_peer <- ngx_event_connect_peer <- ngx_http_upstream_connect <- ngx_http_upstream_init_request <- ngx_http_read_client_request_body <- ngx_http_proxy_handler`. The `strncmp` samples are the name comparison inside the same loop (l.541-543), so about 89% of the user-space time in `mixed` (81.1% + 7.1% + 1.0% for `strncmp@plt`) is the walk.

**Per-call latency (the collaborators' step 2).** The instrumented copies are the same trees with `src/http/modules/ngx_http_upstream_hash_module.c` compiled with `-finstrument-functions-after-inlining` and linked with `tools/reproduce/nginx/calls_shim.c`, which logs the TSC ticks from entry to return of every call of the functions in that file (callees included), plus a counter that `build.py` makes by adding one line, `calls_bb();`, at the top of the ring loop (l.516) in both trees. `wrk` ran 10 s per arm and workload; calls are those of the 8 workers (`raw/calls-*.json`, a 20,000-call sample of each in `raw/calls-*-sample.tsv`). Latency in microseconds for `ngx_http_upstream_get_chash_peer`:

| workload | arm | calls | mean | CV | p50 | p99 | max | tries per call: mean (p50 / p99 / max) |
|---|---|---|---|---|---|---|---|---|
| mixed | parent | 1,849,287 | 28.18 | 2.21 (1.68 without the 184 slowest) | 18.55 | 118.5 | 7,054.9 | 1,585 (1,070 / 6,834 / 9,284) |
| mixed | fix | 2,453,164 | 0.58 | 1.01 | 0.44 | 3.8 | 54.7 | 20.9 (21 / 21 / 21) |
| mixed500 | parent | 568,753 | 124.42 | 0.98 | 84.05 | 534.2 | 3,097.1 | 7,930 (5,352 / 34,009 / 46,650) |
| mixed500 | fix | 2,453,324 | 0.61 | 0.99 | 0.47 | 4.0 | 46.1 | 21.0 (21 / 21 / 21) |
| alldown | parent | 27,961 | 2,689.41 | 0.06 | 2,682.72 | 2,728.7 | 11,474.4 | 255,988 (always) |
| alldown | fix | 6,693,264 | 0.34 | 0.86 | 0.29 | 2.3 | 24.7 | 21.0 (21 / 21 / 21) |

The counter is a function call, so an instrumented try costs about 1.7 times a plain one (perf puts a plain `mixed` call at about 17 us on average, the instrumented 28 us): the shape (CV, correlation) carries over, the absolute times do not.

**The count that explains the slow calls.** It is the number of passes of the ring loop, `hp->hash++; hp->tries++` (l.577-578 of the parent; one more scan of the peer list per pass), which also decides the exit (l.580). Median latency by decile of that count (deciles 1, 3, 5, 7, 9 and 10), from the samples (`raw/calls-parent-*-sample.tsv`):

| mixed: median tries | median us | ns per try | | mixed500: median tries | median us | ns per try |
|---|---|---|---|---|---|---|
| 83 | 1.53 | 18.4 | | 417 | 6.64 | 15.9 |
| 451 | 7.83 | 17.4 | | 2,246 | 35.20 | 15.7 |
| 930 | 16.08 | 17.3 | | 4,612 | 72.51 | 15.7 |
| 1,703 | 29.27 | 17.2 | | 8,458 | 132.72 | 15.7 |
| 3,126 | 53.74 | 17.2 | | 15,671 | 245.30 | 15.7 |
| 4,733 | 81.09 | 17.1 | | 24,026 | 376.16 | 15.7 |

Latency is a straight line in the count at 15.7 (`mixed500`) to 17.2 ns per try (`mixed`); the rank correlation is 0.998 and 1.000, the Pearson correlation 0.996 in `mixed500` and 0.44 in `mixed` (0.57 without the 184 slowest calls; 0.996 in the first, shorter run of the same step). In `mixed` a thin tail of calls takes far longer than its count predicts (the maximum, 7.05 ms, is for at most 9,284 tries: preemptions and interrupts on the pinned CPUs); the tail pulls the linear correlation down and leaves the ranks and the deciles alone. In the fix the count is the cap plus one (21) for nearly every call, so it explains nothing (Pearson 0.02-0.05), and the CV of about 1 at half a microsecond per call is timer and cache noise, not the bug. In `alldown` every parent call makes the same 255,988 tries, so there is no variance to explain (CV 0.06): the bug is on the CPU and the top of the profile, but the third step would not select it.

**What the developers looked at.** Ticket #1030, "100% CPU with hash consistent balancing method without live upstreams" (reported 2016-07-20, nginx 1.11.1): the reporter had an upstream of 4 servers of weight 100 at 10,000-60,000 requests per second; when the backends were all considered unavailable ("no live upstreams while connecting to upstream" in the error log) all workers went to 100% CPU and responses took minutes, and adding a weight-1 server did not help. One maintainer read the code: such a configuration gives a large number of points, every point is tried when all servers fail, and there is no limit; he suggested an early return. Another maintainer answered that resetting the failure counters would only hide the problem (that code was being considered for removal, and a `down` flag on every server would still trigger it) and proposed limiting the tries as the other hash methods do, accepting a less even spread; the patch he posted in comment 4 is dated 2016-09-21, and it was committed as a10ec2db9 on 2017-10-05 for 1.13.6. The reporter gave CPU and the error log; the maintainers worked from the code and the ring size, no profile. The 1.13.6 changelog entry: "nginx hogged CPU when using the "hash ... consistent" directive in the upstream block if large weights were used and all or most of the servers were unavailable."
- Ticket: <https://trac.nginx.org/nginx/ticket/1030>
- Fix: <https://github.com/nginx/nginx/commit/a10ec2db91b4> (also changes the stream module's copy of the code)
- Changelog: nginx 1.13.6, <https://nginx.org/en/CHANGES>

**Fit to the pipeline.** On the CPU in user space: yes (81-99.8% of user-space samples in the three bug workloads). Per-call variance explained by a count: yes where some servers are alive (`mixed`: CV 1.7-2.2, `mixed500`: CV 0.98, the count is the ring loop's passes), no where none is (`alldown`: CV 0.06). Fixed upstream with a parent: yes. Discussion: yes (ticket, commit message, changelog). One machine with a standard load generator: yes (`wrk`, 17 upstream entries, one small backend). Benchmark: nginx's own test suite (`nginx-tests`, `upstream_hash.t` covers `hash ... consistent`) or `wrk` against a `hash` upstream; with a typical ring (the `typical` control) `ngx_http_upstream_get_chash_peer` is 0.72% of the user-space samples and not among the top four, so a placement recommended from a benchmark's own profile will not land on this loop unless the benchmark's upstream has a large ring and unavailable servers.

**Limits.** One machine; `down` flags rather than servers that fail at run time (same test in the loop); HTTP only; the ring sizes are chosen to make the cost visible (weights of 100 and 500 are the ticket's order of magnitude, not a survey of real configurations); the fix's round-robin fallback changes which servers get requests when several are alive, which this record does not measure; the instrumented copies' times are inflated by the counter call (see above). Raw files: `runs.jsonl` and `wrk-*.txt` (the measured runs), `results.md`, `perf-*.txt|json`, `calls-*.txt|json`, `calls-*-sample.tsv`, `calls-*-resources.json`, `proxy-*.conf`, `backend.conf`, `env.txt`, `first-run-shared-cores/`.

## Files

- [`repro/run.py`](repro/run.py)
