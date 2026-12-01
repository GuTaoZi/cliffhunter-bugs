# nginx/locations-insertion-sort

Reproduced, a fixed bug (parent vs fix), partial fit: nginx -t on 34,000 locations in 129 servers takes 6.12 vs 0.16 s (38x; CPU 6.09 vs 0.15 s, peak RSS 170 MB in both) because ngx_queue_sort is an insertion sort; per-call CV 11.05 over 129 calls and the step count explains the latency (Pearson 0.999), but the top self-time functions are its two callbacks (57% and 40%) and there is no load generator

- **Upstream:** fixed upstream in c93cb45ae (<https://mailman.nginx.org/pipermail/nginx-devel/2023-September/NUL3Y2FPPFSHMPTFTL65KXSXNTX3NQMK.html> <https://github.com/nginx/nginx/commit/c93cb45ae>)
- **Effect:** cpu, strong: nginx -t on 34,000 locations: 6.12 vs 0.16 s wall (38x), 6.09 vs 0.15 s CPU; peak RSS 170 MB both
- **Fit for the per-call timing study:** partial fit: the sort has the variance (CV 11.05 over 129 calls) and its step count explains it (r = 0.999), but self time sits in its two comparison callbacks (`ngx_queue_sort` itself is 1.4%) and the workload is `nginx -t`, with no load generator (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P64, report: [experiments/reproductions/2026-11-30-nginx-locations-insertion-sort/README.md](../../../../experiments/reproductions/2026-11-30-nginx-locations-insertion-sort/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh: clang, perf, binutils); a clone of nginx (tools/reproduce/setup.sh nginx); one free CPU (24; CLIFF_SUT_CPUS sets another)

**Build:**

```sh
python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py build
```

**Run:**

```sh
tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py measure 3'
tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py perf'
tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py calls'
tools/reproduce/inenv.sh "perf binutils python3" 'python3 bugs/systems/nginx/locations-insertion-sort/repro/run.py report'
```

**Writes:** data/experiments/2026-11-30-nginx-locations-insertion-sort/raw/ (runs.jsonl, results.md, perf-*, calls-*); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 3

**Notes:** configuration time: the workload is nginx -t on a generated 34,000-location configuration, no load generator; the parent takes about 6 s per run

## The report

Copied from [`experiments/reproductions/2026-11-30-nginx-locations-insertion-sort/README.md`](../../../../experiments/reproductions/2026-11-30-nginx-locations-insertion-sort/README.md).

### P64 nginx-locations-insertion-sort: nginx sorts every server's location list with an insertion sort while it reads the configuration, 6.1 s for 34,000 locations

Reproduced on 2026-11-30 (the web server of the metric-placement collaborators' study, next to P63). Not one of the 24 mined nginx rows: found by searching nginx's git log and changelog for CPU and complexity fixes (`bugs/systems/nginx/screening.md` lists every candidate, kept or rejected, with the reason). Code: `bugs/systems/nginx/locations-insertion-sort/repro/` (driver `run.py`; build script, timing shim and analysis shared in `tools/reproduce/nginx/`); raw data: `data/experiments/2026-11-30-nginx-locations-insertion-sort/raw/`. This is a configuration-time bug: there is no load generator, and the fit to the pipeline is partial (see **Fit**).

**The bug.** `ngx_queue_sort()` (`src/core/ngx_queue.c:51` at 284a0c737, nginx 1.25.3) was a stable insertion sort: for each element it walks back through the part already sorted until the element fits (`do { if (cmp(prev, q) <= 0) break; prev = ngx_queue_prev(prev); } while (prev != sentinel)`, l.69-76), n*n/4 steps for a list in random order. `ngx_http_init_locations()` calls it with `ngx_http_cmp_locations` on the location list of every `server` block and of every location that has nested ones (`src/http/ngx_http.c:689`), so at every start and every reload the master spends n*n/4 file-name comparisons per list. Fixed upstream by a maintainer in c93cb45ae (2023-10-18, "Core: changed ngx_queue_sort() to use merge sort"): a recursive merge sort, O(n log n); the commit message gives "a test configuration with 20k locations total startup time is reduced from 8 seconds to 0.9 seconds".

**Arms.** Parent 284a0c737 against the fix c93cb45ae (both nginx/1.25.3), built as in P63 (`tools/reproduce/nginx/build.py`: clang 19.1.7, `-O2 -g -fno-omit-frame-pointer`, same configure flags, `nice -n 10 make -j16`). The workload is `nginx -t` (read the configuration, test it, exit) on a generated configuration (`run.py`, seed 7): 129 `server` blocks that share one `listen`, with 20,000, 5,000, 2,000, 1,000 (twice), 500 (4 times), 100 (20 times) and 10 (100 times) locations, 34,000 in all, each location a random 12-digit hexadecimal name under `/api/v1/resources/`, written in random order. One CPU: `taskset -c 24`; wall, user and system CPU and peak RSS from `/usr/bin/env time`. One warm-up run, then 3 runs per arm, alternating, the order flipping on odd repetitions. Before each run the driver waits until CPUs 0-15 and CPUs 24-39 (hyper-thread siblings of each other) are each under 5% busy: the readings were at most 0.65% and 0.46%, and CPUs 0-15 averaged 1.2% busy during the runs (the worst single CPU, 35%, was during a 0.16 s run; `raw/runs.jsonl`); the 1-minute load average read 4.3-7.2 at the gates because it still held the previous run of the same script. All six runs reported "test is successful".

**Results** (mean of 3 runs, `raw/results.md`):

| `nginx -t` on 34,000 locations | parent | fix | parent / fix |
|---|---|---|---|
| wall time | 6.12 s (sd 0.03) | 0.16 s (sd 0.01) | 38 |
| user CPU | 6.04 s | 0.11 s | 55 |
| system CPU | 0.05 s | 0.04 s | 1.3 |
| total CPU | 6.09 s | 0.15 s | 41 |
| peak RSS | 170 MB | 170 MB | 1.0 |

The reporter's own table (below) has 4.5 s against 0.21 s at 34,000 locations on another machine and configuration; the scale matches. The profiling steps cost the same CPU and memory (perf: parent 6.15 s, 170 MB; fix 0.16 s, 170 MB; instrumented copies: 6.10 s, 170 MB and 0.16 s, 172 MB).

**Where the time goes (perf).** `perf record -F 2999 --call-graph fp` around one `nginx -t` per arm (`raw/perf-*.txt`); shares of the user-space samples. Parent (18,540 samples, 98.9% user space): `ngx_filename_cmp` 57.0%, `ngx_http_cmp_locations` 39.9%, `ngx_queue_sort` 1.4%, `ngx_http_merge_locations` 0.4%; `ngx_queue_sort` is on the stack of 96.5% of all samples. The symptom's call stack: `ngx_filename_cmp <- ngx_http_cmp_locations <- ngx_queue_sort <- ngx_http_init_locations <- ngx_http_block <- ngx_conf_handler <- ngx_conf_parse`. Fix (511 samples, 68.1% user space): `ngx_http_merge_locations` 14.9%, `ngx_filename_cmp` 9.5%, `ngx_http_core_merge_loc_conf` 5.5%, `ngx_http_proxy_merge_loc_conf` 4.6%; `ngx_queue_sort` is on 8.4% of all samples.

**Per-call latency (the collaborators' step 2).** The instrumented copies have `src/core/ngx_queue.c` compiled with `-finstrument-functions-after-inlining` and linked with `tools/reproduce/nginx/calls_shim.c`; `build.py` adds one line to each tree for the count: `calls_bb();` after `prev = ngx_queue_prev(prev);` in the parent (one per step back) and before `if (cmp(q1, q2) <= 0)` in `ngx_queue_merge` in the fix (one per comparison). Calls are the outermost ones (the fix's sort is recursive; the 129 outermost calls are one per `server`). Microseconds:

| arm | calls | mean | CV | p50 | p99 | max | steps per call: mean (p50 / p99 / max) | Pearson | ns per step |
|---|---|---|---|---|---|---|---|---|---|
| parent | 129 | 46,334.55 | 11.05 | 1.99 | 112,179.7 | 5,839,428.9 | 830,011 (25 / 6,221,541 / 99,058,412) | 0.999 | 58.8 |
| fix | 129 | 127.79 | 8.34 | 1.42 | 2,173.2 | 11,972.5 | 2,959 (23 / 55,258 / 261,037) | 0.999 | 45.5 |

The calls vary because the servers differ in size. In the parent one call, the 20,000-location server, took 5.84 s, 97.7% of all sort time, with 99,058,412 steps (n*n/4 is 100,000,000); the next took 112 ms (5,000 locations, 6.2 million steps), then 14.3 ms (2,000 locations), 3.5 ms and 3.2 ms (the two 1,000-location servers) and 0.9 ms (a 500-location server). In the fix the largest call took 12.0 ms with 261,037 comparisons. The small lists are the control inside the same table: calls with under 2,000 steps cost 1.93 us at the median in the parent (100 calls, p99 2.7 us) and 1.40 us in the fix (120 calls). The count explains the slow calls linearly (Pearson 0.999, 58.8 ns per step in the parent, 45.5 per comparison in the fix); the rank correlation is only 0.57-0.61 because 100 of the 129 calls are tiny and noisy.

**The count that explains the slow calls.** The inner loop's step back, `prev = ngx_queue_prev(prev)` (`src/core/ngx_queue.c:74` of the parent), executed n*n/4 times per call on a list in random order, and the comparison it repeats (`cmp(prev, q)`, l.70). Insertion sort is linear on a list already in order, so a configuration that writes its locations in sorted order does not show the cost; this one is the average case.

**What the developers looked at.** nginx-devel, 2023-09-22, a user, "[PATCH] Improve performance when starting nginx with a lot of locations": his team's configuration has a very large number of locations and starting nginx with it takes an unacceptable time; investigating, they found the root cause in the sorting of the location list, an insertion sort that is O(n^2); he replaced it with a merge sort and measured startup time against the number of locations with micro-benchmarks (2,000 locations: 0.033 s before, 0.018 s after; 34,000: 4.54 against 0.21 s; 100,000: 8.26 against 0.70 s). a maintainer committed his own merge sort on 2023-10-18 ("Prodded by a user", with that thread's link) and measured a 20,000-location configuration: 8 s against 0.9 s. What was examined: wall-clock start-up time against n and the algorithm's complexity; the thread's text names no profile.
- Thread: <https://mailman.nginx.org/pipermail/nginx-devel/2023-September/NUL3Y2FPPFSHMPTFTL65KXSXNTX3NQMK.html>
- Fix: <https://github.com/nginx/nginx/commit/c93cb45ae>

**Fit to the pipeline.** Partial. On the CPU in user space: yes (98.9% of samples). Per-call variance explained by a count: yes for `ngx_queue_sort` (CV 11.05, Pearson 0.999), but only because the servers differ in size, and with 129 calls. The step-1 problem: the top self-time functions are the two comparison callbacks, `ngx_filename_cmp` (57%) and `ngx_http_cmp_locations` (40%), each called about 10^8 times (the inner loop runs 107 million steps in this configuration) at tens of nanoseconds a call; `ngx_queue_sort` itself is 1.4% self time, 96.5% inclusive. The pipeline picks functions by self time, so it would time the callbacks, whose per-call latency is nearly uniform (not measured here: 10^8 calls would be a 2.4 GB log with this shim), and the function with the variance is one level above the ones it picks. Fixed upstream with a parent: yes. Discussion: yes (nginx-devel thread with a benchmark table, commit message). One machine: yes, but no load generator. Benchmark: a steady `wrk` or `h2load` run never sorts locations, and `nginx-tests` start nginx on lists of a few locations, where a call costs 1.4-1.9 us in both builds; the only workload that exercises the bug is this one (a generated configuration and `nginx -t`, or `nginx -s reload`), so a "does the benchmark recommend the bug's placements" check on a request-path benchmark will say no for the right reason.

**Limits.** The sizes are chosen for the demonstration (configurations of 20,000 or more locations are rare; the reporter had one); random order is the average case for insertion sort; the timing shim was not run on the callbacks; one configuration shape. Raw files: `runs.jsonl` (the measured runs), `results.md`, `perf-*.txt|json`, `calls-*.txt|json`, `calls-*-sample.tsv` (all 129 calls of each arm), `calls-*-resources.json`, `env.txt`.

## Files

- [`repro/run.py`](repro/run.py)
