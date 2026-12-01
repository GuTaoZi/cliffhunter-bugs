#!/usr/bin/env python3
"""Make the per-call timing shim for one HAProxy function, as a patch for tools/reproduce/build.sh.

    tools/reproduce/haproxy_shim.py SLUG COMMIT OUT.patch

The shim wraps the symptom function of a reproduced bug: it reads the time stamp counter on entry and on return
(callees included), and a thread-local counter that the patch increments once per loop round (or per visited
element), and keeps one (cycles, count) record per call in a per-thread buffer of 4 Mi records. When the file $CLIFF_SHIM_OUT.go appears it writes
the buffers to $CLIFF_SHIM_OUT (haproxy_bench.read_shim reads them). It only observes: no program state changes.
It stands in for Pin or Dyninst on a machine without root (XRay logs time stamps but cannot carry a count).
COMMIT is the arm's commit; the loop-round line is found in the function's own text, so one table serves both arms.
"""
import subprocess
import sys
import difflib
import os

REPO = os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs")) + "/src/haproxy"
# slug: file, function, return type, parameter list, call arguments, the statement after which the counter is bumped
BUGS = {
    "chash-scan-unbounded": ("src/lb_chash.c", "chash_get_server_hash", "struct server *",
                             "struct proxy *p, unsigned int hash, const struct server *avoid", "p, hash, avoid",
                             "next = eb32_next(next);"),
    "leastconn-full-farm-scan": ("src/lb_fwlc.c", "fwlc_get_next_server", "struct server *",
                                 "struct proxy *p, struct server *srvtoavoid", "p, srvtoavoid",
                                 "s = eb32_entry(node, struct server, lb_node);"),
    "stick-table-expiry-spin": ("src/stick_table.c", "process_table_expire", "struct task *",
                                "struct task *task, void *context, unsigned int state", "task, context, state",
                                "to_visit -= 1 + 3 * updt_locked;"),
}

SHIM = r'''
/* ---- cliff shim: per-call timing of one function (instrumentation only; tools/reproduce/haproxy_shim.py) ---- */
#include <stdlib.h>
#include <stdio.h>
#include <time.h>
#include <pthread.h>
#include <unistd.h>
#define CLIFF_MAXN (1U << 22)
struct cliff_rec { unsigned int cyc; unsigned int cnt; };
static struct cliff_rec *cliff_buf[MAX_THREADS];
static unsigned int cliff_n[MAX_THREADS], cliff_drop[MAX_THREADS];
static __thread unsigned int cliff_cnt;
static unsigned long long cliff_t0, cliff_c0;
static inline unsigned long long cliff_tsc(void) { unsigned int lo, hi; __asm__ __volatile__("rdtsc" : "=a"(lo), "=d"(hi)); return ((unsigned long long)hi << 32) | lo; }
static unsigned long long cliff_ns(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec * 1000000000ULL + ts.tv_nsec; }
static void cliff_dump(void)
{
	const char *fn = getenv("CLIFF_SHIM_OUT"); FILE *f; double ghz; int i;
	if (!fn || !(f = fopen(fn, "wb"))) return;
	ghz = (double)(cliff_tsc() - cliff_c0) / (double)(cliff_ns() - cliff_t0);
	fwrite(&ghz, sizeof ghz, 1, f);
	for (i = 0; i < MAX_THREADS; i++) {
		unsigned int hdr[3] = { i, cliff_n[i], cliff_drop[i] };
		if (!cliff_n[i] && !cliff_drop[i]) continue;
		fwrite(hdr, sizeof hdr, 1, f); fwrite(cliff_buf[i], sizeof(struct cliff_rec), cliff_n[i], f);
	}
	fclose(f);
}
/* HAProxy leaves through _exit() on SIGTERM, so a helper thread writes the file when "$CLIFF_SHIM_OUT.go" appears */
static void *cliff_watch(void *a)
{
	char go[512]; const char *fn = getenv("CLIFF_SHIM_OUT");
	if (!fn) return a;
	snprintf(go, sizeof go, "%s.go", fn);
	for (;;) { usleep(100000); if (access(go, F_OK) == 0) { unlink(go); cliff_dump(); } }
}
static void __attribute__((constructor)) cliff_init(void) { pthread_t t; cliff_t0 = cliff_ns(); cliff_c0 = cliff_tsc(); pthread_create(&t, NULL, cliff_watch, NULL); }
#define CLIFF_ENTER() unsigned long long cliff_s = cliff_tsc(); cliff_cnt = 0
#define CLIFF_LEAVE() do { unsigned long long cliff_d = cliff_tsc() - cliff_s; unsigned int cliff_t = tid; \
	if (!cliff_buf[cliff_t]) cliff_buf[cliff_t] = malloc(CLIFF_MAXN * sizeof(struct cliff_rec)); \
	if (cliff_buf[cliff_t] && cliff_n[cliff_t] < CLIFF_MAXN) { \
		cliff_buf[cliff_t][cliff_n[cliff_t]].cyc = cliff_d > 0xffffffffULL ? 0xffffffffU : (unsigned int)cliff_d; \
		cliff_buf[cliff_t][cliff_n[cliff_t]++].cnt = cliff_cnt; } else cliff_drop[cliff_t]++; } while (0)
'''


def make(slug, commit):
    path, fn, ret, params, args, marker = BUGS[slug]
    src = subprocess.check_output(["git", "-C", REPO, "show", f"{commit}:{path}"], text=True)
    sig = f"{ret}{fn}({params})\n{{"
    at = src.index(sig)
    end = src.index("\n}\n", at) + 3
    body = src[at:end]
    assert body.count(marker) >= 1, (slug, "marker not found")
    body = body.replace(marker, marker + " cliff_cnt++;")
    body = body.replace(f"{ret}{fn}(", f"{ret}{fn}_impl(", 1)
    wrapper = (f"\n{ret}{fn}({params})\n{{\n\t{ret}r;\n\tCLIFF_ENTER();\n\tr = {fn}_impl({args});\n"
               f"\tCLIFF_LEAVE();\n\treturn r;\n}}\n")
    new = src[:at] + SHIM + "\n" + body + wrapper + src[end:]
    return "".join(difflib.unified_diff(src.splitlines(True), new.splitlines(True), f"a/{path}", f"b/{path}", n=3))


if __name__ == "__main__":
    slug, commit, out = sys.argv[1:4]
    open(out, "w").write(make(slug, commit))
    print(out)
