#!/usr/bin/env python3
"""Make the per-call timing shim for one Mosquitto function, as a patch for tools/reproduce/mosquitto/build.py.

    tools/reproduce/mosquitto/shim.py SLUG COMMIT OUT.patch

The shim wraps the symptom function of a reproduced bug: it reads the time stamp counter on entry and on return (callees
included) and keeps one record per call: the cycles, a count that the patch bumps at the loop line (`cnt`, the block the
bug is about) and a second count (`cnt2`, the outer loop or the amount of work the call was given).  Both counts are
differences of running totals taken on entry and on return, so a recursive function (sub__search) counts its callees too.
The broker is single threaded, so plain globals do.  The records (4 Mi at most, the rest counted as dropped) are written
to $CLIFF_SHIM_OUT when the broker exits (SIGTERM ends its main loop and main() returns, which runs the destructor).  It
only observes: no program state changes.  It stands in for Pin or Dyninst on a machine without root.
COMMIT is the arm's commit; the marker lines are looked up in the function's own text, so one table serves both arms.
"""
import difflib
import os
import re
import subprocess
import sys

REPO = os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs")) + "/src/mosquitto"
# slug: file, function, lines after which `cliff_cnt++` goes, lines after which `cliff_cnt2++` goes
BUGS = {
    "message-write-walks-queue": ("src/database.c", "db__message_write", ["while(tail){"], []),
    "sub-search-iterates-children": ("src/subs.c", "sub__search",
                                     ["sr = set_retain;",
                                      "HASH_FIND(hh, subhier->children, tokens->topic, tokens->topic_len, branch);",
                                      'HASH_FIND(hh, subhier->children, "+", 1, branch);',
                                      'HASH_FIND(hh, subhier->children, "#", 1, branch);'], []),
    "property-check-quadratic": ("lib/property_mosq.c", "mosquitto_property_check_all", ["tail = tail->next;"], ["p = p->next;"]),
}

SHIM = r'''
/* ---- cliff shim: per-call timing of one function (instrumentation only; tools/reproduce/mosquitto/shim.py) ---- */
#include <stdlib.h>
#include <stdio.h>
#include <time.h>
#define CLIFF_MAXN (1U << 22)
struct cliff_rec { unsigned int cyc; unsigned int cnt; unsigned int cnt2; };
static struct cliff_rec *cliff_buf;
static unsigned int cliff_n, cliff_drop;
static unsigned long long cliff_cnt, cliff_cnt2, cliff_t0, cliff_c0;
static inline unsigned long long cliff_tsc(void) { unsigned int lo, hi; __asm__ __volatile__("rdtsc" : "=a"(lo), "=d"(hi)); return ((unsigned long long)hi << 32) | lo; }
static unsigned long long cliff_ns(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec * 1000000000ULL + ts.tv_nsec; }
static void __attribute__((constructor)) cliff_init(void) { cliff_t0 = cliff_ns(); cliff_c0 = cliff_tsc(); cliff_buf = malloc(CLIFF_MAXN * sizeof(struct cliff_rec)); }
static void __attribute__((destructor)) cliff_dump(void)
{
	const char *fn = getenv("CLIFF_SHIM_OUT"); FILE *f; double ghz; unsigned int hdr[2];
	if (!fn || !cliff_buf || !(f = fopen(fn, "wb"))) return;
	ghz = (double)(cliff_tsc() - cliff_c0) / (double)(cliff_ns() - cliff_t0);
	hdr[0] = cliff_n; hdr[1] = cliff_drop;
	fwrite(&ghz, sizeof ghz, 1, f); fwrite(hdr, sizeof hdr, 1, f); fwrite(cliff_buf, sizeof(struct cliff_rec), cliff_n, f);
	fclose(f);
}
#define CLIFF_ENTER() unsigned long long cliff_s = cliff_tsc(), cliff_k = cliff_cnt, cliff_k2 = cliff_cnt2
#define CLIFF_LEAVE() do { unsigned long long cliff_d = cliff_tsc() - cliff_s, cliff_a = cliff_cnt - cliff_k, cliff_b = cliff_cnt2 - cliff_k2; \
	if (cliff_buf && cliff_n < CLIFF_MAXN) { struct cliff_rec *r_ = &cliff_buf[cliff_n++]; \
		r_->cyc = cliff_d > 0xffffffffULL ? 0xffffffffU : (unsigned int)cliff_d; \
		r_->cnt = cliff_a > 0xffffffffULL ? 0xffffffffU : (unsigned int)cliff_a; \
		r_->cnt2 = cliff_b > 0xffffffffULL ? 0xffffffffU : (unsigned int)cliff_b; } else cliff_drop++; } while (0)
'''


def make(slug, commit):
    path, fn, marks, marks2 = BUGS[slug]
    src = subprocess.check_output(["git", "-C", REPO, "show", f"{commit}:{path}"], text=True)
    m = re.search(r"^((?:static\s+)?[\w \t\*]*?)\b%s\s*\(([^)]*)\)\s*\n\{" % re.escape(fn), src, re.M)
    assert m, (slug, "function not found")
    head, params = m.group(1), " ".join(m.group(2).split())
    end = src.index("\n}\n", m.start()) + 3
    body = src[m.start():end]
    args = ", ".join(re.search(r"(\w+)\s*(\[\])?$", p.strip()).group(1) for p in params.split(","))
    ret = head.replace("static", "").strip()
    found = [x for x in marks if x in body]
    assert found, (slug, "no marker found in " + fn)
    for x in found:
        body = body.replace(x, x + " cliff_cnt++;")
    for x in marks2:
        assert x in body, (slug, x)
        body = body.replace(x, x + " cliff_cnt2++;")
    body = body.replace(f"{fn}(", f"{fn}_impl(", 1)
    decl = f"{head}{fn}({params});\n"
    wrapper = (f"\n{head}{fn}({params})\n{{\n\t{ret} r;\n\tCLIFF_ENTER();\n\tr = {fn}_impl({args});\n\tCLIFF_LEAVE();\n\treturn r;\n}}\n")
    # the wrapper keeps the original's name, so recursion and outside callers go through it; the body is {fn}_impl
    new = src[:m.start()] + SHIM + "\n" + decl + "\n" + body + wrapper + src[end:]
    return "".join(difflib.unified_diff(src.splitlines(True), new.splitlines(True), f"a/{path}", f"b/{path}", n=3))


if __name__ == "__main__":
    slug, commit, out = sys.argv[1:4]
    open(out, "w").write(make(slug, commit))
    print(out)
