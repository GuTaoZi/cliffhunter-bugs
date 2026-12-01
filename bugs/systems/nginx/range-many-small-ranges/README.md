# nginx/range-many-small-ranges

Reproduced, a fixed bug (parent vs fix), not a fit for the user-space step: a Range request with 700 one-byte ranges on a 64 KB file is served as a 1,400-piece multipart response; with 1 request in 10 like that the parent serves 14.4k vs 215.4k req/s, p99 15.1 vs 0.47 ms, server CPU per request 333 vs 19 us (3.2 ms per multi-range request), but 96.8% of its CPU samples are kernel time and the user-space range loops are about 1% of a multi-range request; peak RSS per worker 3.8 vs 8.3 MB

- **Upstream:** fixed upstream in cb9252ae6 (<https://github.com/nginx/nginx/issues/988> <https://github.com/nginx/nginx/commit/cb9252ae6>)
- **Effect:** latency, strong: 14.4k vs 215.4k requests/s, p99 15.1 vs 0.47 ms and server CPU per request 333 vs 19 us when 1 request in 10 has 700 one-byte ranges on a 64 KB file (1,492 vs 215.2k requests/s when all do); 96.8% of the parent's CPU samples are kernel time; peak RSS per worker 3.8 vs 8.3 MB
- **Fit for the per-call timing study:** not a fit: 96.8% of the CPU samples are kernel time; the user-space range loops are about 1% of a multi-range request (the criteria, the commands and the expected numbers of all nine bugs of HAProxy, nginx and Mosquitto: [`docs/new-systems.md`](../../../../docs/new-systems.md))
- **Experiment:** P65, report: [experiments/reproductions/2026-11-30-nginx-range-many-small-ranges/README.md](../../../../experiments/reproductions/2026-11-30-nginx-range-many-small-ranges/README.md)

## Run it

Paths are relative to the kit's root. First the set-up of the top README: the build tools (`tools/reproduce/deps-ubuntu.sh` on Ubuntu or Debian, or Nix) and `tools/reproduce/setup.sh`.

Which CPUs it pins, the numbers to expect, how long it takes and which standard benchmark to try: [`docs/new-systems.md`](../../../../docs/new-systems.md).

**Needs:** build tools (Nix, or the Ubuntu packages of deps-ubuntu.sh: clang, wrk, perf, binutils); a clone of nginx (tools/reproduce/setup.sh nginx); 16 free CPUs (default: nginx 24-31, wrk 32-35, backend 36-39; CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS set others)

**Build:**

```sh
python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py build
```

**Run:**

```sh
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py measure 3 mixed'
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py perf mixed'
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py calls mixed'
tools/reproduce/inenv.sh "wrk perf binutils python3" 'python3 bugs/systems/nginx/range-many-small-ranges/repro/run.py report'
```

**Writes:** data/experiments/2026-11-30-nginx-range-many-small-ranges/raw/ (runs.jsonl, results.md, perf-*, calls-*); CLIFF_RAW=DIR writes there instead of over the recorded data

**Minutes:** 10

**Notes:** pins nginx to CPUs 24-31 and wrk to 32-35 and waits until CPUs 0-15 and 24-39 are under 5% busy; the parent serves only 1,500-14,000 requests per second, so its runs are short in requests; measure, perf and calls take a mode as their last word: mixed (the table) or allranges

## The report

Copied from [`experiments/reproductions/2026-11-30-nginx-range-many-small-ranges/README.md`](../../../../experiments/reproductions/2026-11-30-nginx-range-many-small-ranges/README.md).

### P65 nginx-range-many-small-ranges: a Range request with hundreds of one-byte ranges is served as a multipart response, and nearly all of its cost is kernel time

Reproduced on 2026-11-30 (the web server of the metric-placement collaborators' study, next to P63 and P64). Not one of the 24 mined nginx rows: found by searching nginx's git log for fixes that mention processing overhead (`bugs/systems/nginx/screening.md`). Code: `bugs/systems/nginx/range-many-small-ranges/repro/` (driver `run.py`, Lua load script `range_load.lua`; build script, timing shim and analysis shared in `tools/reproduce/nginx/`); raw data: `data/experiments/2026-11-30-nginx-range-many-small-ranges/raw/`. **Recorded as not a fit** for the pipeline's on-the-CPU-in-user-space criterion: the harm is large and the fix removes it, but 96.8% of the parent's CPU samples are in the kernel.

**The bug.** For a `Range:` header with several ranges, `ngx_http_range_parse()` (`src/http/modules/ngx_http_range_filter_module.c:270` at 7fa941a55, nginx 1.29.5) parses them into an array (`ngx_array_push`, l.373) and accepts the request as multipart (206) as long as the ranges' own bytes do not exceed the file size (`size > content_length`, l.404); the multipart boundary headers are not counted. `ngx_http_range_multipart_header()` then formats a `Content-Range` header for every range (l.561-572) and the body filter emits one header piece and one body piece per range. Seven hundred one-byte ranges of a 64 KB file are accepted and become a response of 1,400 pieces. Fixed upstream by a maintainer in cb9252ae6 (2026-01-13, "Range filter: reasonable limit on multiple ranges"): unless `max_ranges` is set, each range is charged 256 bytes and the file 4,096 (`size += ctx->ranges.nelts * 256; content_length += 4096`, l.414-416 of the fixed file), so on a small file such a request gets 200 with the whole file. The commit message names "suspicious requests with a lot of small ranges that have an increased processing overhead and are susceptible to range based amplification attacks".

**Arms.** Parent 7fa941a55 against the fix cb9252ae6 (both report nginx/1.29.5), built as in P63 (`tools/reproduce/nginx/build.py`: clang 19.1.7, `-O2 -g -fno-omit-frame-pointer`, `nice -n 10 make -j16`). One nginx, 8 workers pinned to CPUs 24-31, `sendfile on`, serving a 65,536-byte static file; `wrk -t4 -c64` on CPUs 32-35 with `range_load.lua`, which sends every 10th request (`mixed`) or every request (`allranges`) with a `Range` header of 700 one-byte ranges (`bytes=0-0,2-2,...,1398-1398`, 5,902 bytes) and plain GETs for the rest. A smoke test shows the two behaviors: the parent answers the 700-range request with 206 `multipart/byteranges` and 64,018 body bytes; the fix answers 200 `text/plain` with the whole 65,536-byte file. Each arm and workload ran 3 times, 15 s each after a 3 s warm-up, arms alternating and the order flipping on odd repetitions. Before each run the driver waits until CPUs 0-15 and CPUs 24-39 (hyper-thread siblings of each other) are each under 5% busy; the readings were at most 3.02% (CPUs 0-15) and 0.96% (CPUs 24-39), and during the 12 runs CPUs 0-15 averaged 0.19% busy (worst single CPU 3.0%); the 1-minute load average read 2.0-10.1 at the gates because it still held the previous run of the same script (`raw/runs.jsonl`: `quiet`, `wrk.cpus0_15_busy_*`). Server CPU is the workers' `utime + stime` over the 15 s window, peak RSS the kernel's `VmHWM` per worker.

**Results** (mean of 3 runs, sd in brackets; `raw/results.md`; latency is the client's, `wrk`, closed loop):

| workload | arm | requests/s | p50 us | p99 us | max us | server CPU, s per 15 s run | server CPU, us per request | response KB per request | peak RSS per worker, MB |
|---|---|---|---|---|---|---|---|---|---|
| mixed (1 request in 10 has 700 ranges) | parent | 14,351 (162) | 5,469 | 15,143 | 31,467 | 72.2 | 333 | 64.1 | 3.8 |
| mixed | fix | 215,439 (9,002) | 252 | 466 | 2,069 | 61.0 | 19 | 64.2 | 8.3 |
| allranges (every request has 700 ranges) | parent | 1,492 (13) | 38,033 | 76,982 | 78,166 | 71.6 | 3,175 | 62.8 | 4.1 |
| allranges | fix | 215,239 (3,601) | 239 | 466 | 3,867 | 78.1 | 24 | 64.2 | 47.6 |

The parent serves 15 times fewer requests per second than the fix when one request in ten carries the ranges, and 144 times fewer when all do; a multi-range request costs the parent about 3.2 ms of CPU. The response size is the same in both arms (about 64 KB per request): at this file size the multipart response is no larger than the file, so the harm is time, not bytes. The fix's peak RSS is higher (47.6 against 4.1 MB per worker in `allranges`): it serves 150 times the requests, and each request's pool probably holds the parsed 700-range array until it ends; not investigated further. The profiling steps add CPU and memory too: the 14 s perf windows used 67.2 and 66.3 s of CPU for the parent (mixed, allranges) against 53.1 and 66.4 s for the fix, peak RSS 3.8 and 4.1 MB against 7.9 and 46.2 MB; the instrumented copies used 48.1 and 47.7 s against 36.7 and 54.2 s in 10 s, peak RSS 4.6 and 3.8 MB against 29.3 and 56.9 MB.

**Where the time goes (perf).** `perf record -F 1999 --call-graph fp -p <the 8 workers>` for 8 s inside a 14 s `wrk` run (`raw/perf-*.txt`). Shares of the user-space samples; the kernel's share of all samples in brackets.

| workload | arm | kernel share | top user-space self-time functions | range functions |
|---|---|---|---|---|
| mixed | parent | **96.8%** | `ngx_palloc_small` 14.0%, `ngx_vslprintf` 6.9%, `__internal_syscall_cancel` 5.8%, `ngx_linux_sendfile_chain` 5.4% | `ngx_http_range_body_filter` on 95.9% of all samples (inclusive, it calls the write path), self 0.05%; `ngx_http_range_parse` self 2.7%; `ngx_http_range_multipart_header` self 0.4% |
| allranges | parent | 96.7% | `ngx_palloc_small` 14.4%, `ngx_vslprintf` 7.2%, `ngx_http_range_multipart_body` 5.9%, `__internal_syscall_cancel` 5.8% | `ngx_http_range_body_filter` inclusive 98.6% |
| mixed | fix | 90.7% | `ngx_http_range_parse` 26.2%, `ngx_http_parse_header_line` 15.5%, `ngx_vslprintf` 3.5% | `ngx_http_range_parse` still parses the 700 ranges, then declines |
| allranges | fix | 62.2% | `ngx_http_range_parse` 49.4%, `ngx_http_parse_header_line` 27.7%, `ngx_array_push` 6.0% | |

A stack through the multipart header code: `ngx_vslprintf <- ngx_sprintf <- ngx_http_range_multipart_header <- ngx_http_charset_header_filter <- ngx_http_static_handler <- ngx_http_core_content_phase <- ngx_http_core_run_phases`. The kernel share is most likely the 1,400 pieces of each response going out as many small `writev` and `sendfile` calls (the user-space top has `ngx_linux_sendfile_chain` and the system-call wrapper); I did not count the system calls.

**Per-call latency (the collaborators' step 2).** Instrumented copies as in P63: `ngx_http_range_filter_module.c` compiled with `-finstrument-functions-after-inlining`, linked with `calls_shim.c`, and two one-line counters made by `build.py`: `calls_bb();` after `range = ngx_array_push(&ctx->ranges);` (the parse loop, l.373) and before `range[i].content_range.len = ngx_sprintf(...)` (the header loop, l.572), 700 each per Range request. `wrk` ran 10 s per arm and workload. Microseconds, `mixed` workload (`raw/calls-*.json`):

| function | arm | calls | mean | CV | p50 | p99 | max | count per call: mean (p50 / p99) | Pearson |
|---|---|---|---|---|---|---|---|---|---|
| `ngx_http_range_body_filter` | parent | 146,834 | 542.18 | 2.93 | 14.34 | 5,637.1 | 12,871.2 | none inside | |
| `ngx_http_range_body_filter` | fix | 2,238,520 | 17.38 | 0.29 | 16.56 | 33.2 | 308.6 | none inside | |
| `ngx_http_range_header_filter` (its callees include the parse and header loops) | parent | 146,834 | 3.21 | 2.85 | 0.20 | 30.8 | 275.8 | 140 (0 / 1,400) | 0.985 (0.999 without the 14 slowest) |
| `ngx_http_range_header_filter` | fix | 2,238,520 | 0.87 | 2.30 | 0.20 | 7.3 | 96.9 | 70 (0 / 700) | 0.985 (0.992) |
| `ngx_http_range_parse` | parent | 14,681 | 6.50 | 0.27 | 6.40 | 8.6 | 87.7 | 700 | |
| `ngx_http_range_multipart_header` | parent | 14,681 | 23.66 | 0.14 | 23.48 | 26.4 | 183.1 | 700 | |

In `allranges` the parent's `ngx_http_range_body_filter` takes 5,194 us on average (CV 0.09, 15,420 calls) against 15.7 us for the fix (2,182,232 calls). So the function with the large and variable latency is `ngx_http_range_body_filter`, whose time is its callees' (the write path, in the kernel), and the counters sit in two loops (callees of `ngx_http_range_header_filter`) that cost about 30 us together per multi-range request (parse 6.5 us, header 23.7 us), of a total of 3.2 ms: about 1% of a multi-range request's CPU is in the user-space loops the counters count. The loop in `ngx_http_range_multipart_body` (l.850), which makes the 1,400 pieces, is inlined into `ngx_http_range_body_filter` and was not counted.

**What the developers looked at.** GitHub issue #988, "multirange request returns 206 and more bytes than full file, instead of 200" (2025-11-19): a 1,024-byte file asked for as N one-byte ranges gives a response of 92,016 bytes; the reporter noted that `ngx_http_range_parse()` compares only the ranges' data with the file size and ignores the boundaries, and that `max_ranges` is a valid mitigation. A commenter argued the 206 is correct under the RFC. the fix's author (2025-12-26): serving a multipart 206 larger than the file is valid, but it raises the question of traffic amplification; RFC 9110 says servers "ought to ignore, coalesce, or reject egregious range requests" and that multipart ranges are not for random access. The commit then adds the processing-overhead argument. What was examined: response size against file size; no CPU measurement or profile appears in the issue.
- Issue: <https://github.com/nginx/nginx/issues/988>
- Fix: <https://github.com/nginx/nginx/commit/cb9252ae6>

**Fit to the pipeline.** Not a fit. On the CPU in user space: no. The CPU is real (3.2 ms per multi-range request, all 8 workers busy) and the profile points at the write path, but 96.8% of the samples are kernel time; perf's top user-space functions are small per-piece helpers (`ngx_palloc_small`, `ngx_vslprintf`, the system-call wrapper), and Pin or Dyninst cannot time the kernel. Per-call variance explained by a count: the instrumented `ngx_http_range_body_filter` has CV 2.9 and a p99 of 5.6 ms against a median of 14 us, but no counter inside it explains that (the explaining branch is "this request has ranges", and the loop that follows is in the callees); the counters we could place explain `ngx_http_range_header_filter` (Pearson 0.985) whose calls average 3 us. Fixed upstream with a parent: yes. Discussion: partial (the issue is about bytes, the CPU argument is only in the commit message). One machine with a standard load generator: yes (`wrk` with a Lua script). Benchmark: `wrk` against a static file, or `nginx-tests` `range.t`; the typical request has no `Range` header and never reaches the loops.

**Limits.** The file size (64 KB) and the range count (700, which fits the default 8 KB header buffer) are chosen to trigger the fix's limit; at a 1 MB file the fix would accept the same request and the two builds would behave alike. System calls were not counted, so the kernel explanation is from the profile, not a trace. Raw files: `runs.jsonl` and `wrk-*.txt` (the measured runs), `results.md`, `perf-*.txt|json`, `calls-*.txt|json` (one per function), `calls-*-sample.tsv`, `calls-*-resources.json`, `env.txt`.

## Files

- [`repro/range_load.lua`](repro/range_load.lua)
- [`repro/run.py`](repro/run.py)
