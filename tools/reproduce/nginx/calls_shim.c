/* Per-call timing for chosen translation units of nginx, a stand-in for the "time every call, entry to return,
 * callees included" step of a Pin/Dyninst pipeline.  Link it into a build whose chosen .c files are compiled with
 * -finstrument-functions.  Each call of an instrumented function appends (function offset, TSC ticks, count of
 * calls_bb() made inside it).  calls_bb() is a hand-placed basic-block counter (one source line), standing in for
 * the pipeline's block counters.  The log is written at exit to $CALLS_OUT.<pid>. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <pthread.h>
#include <x86intrin.h>

#define NO_INSTR __attribute__((no_instrument_function))
extern char __executable_start;

struct hdr { uint64_t magic, base; double hz; uint64_t n, dropped; };
struct rec { uint64_t fn_off; uint32_t bb, depth; uint64_t ticks; };
struct frame { void *fn; uint64_t t0; uint64_t bb0; };

static struct rec *recs; static uint64_t nrec, cap, dropped;
static struct frame stack[512]; static int depth;
static uint64_t bbcount;
static char *outpath;   /* nginx workers clear the environment, so keep our own copy of $CALLS_OUT */
static uint64_t t_start_tsc; static struct timespec t_start_ts;
#define MAXREC (1ull << 26)

NO_INSTR static double now_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
NO_INSTR void calls_bb(void) { bbcount++; }

NO_INSTR static void reset_child(void) { nrec = 0; dropped = 0; depth = 0; bbcount = 0;
    t_start_tsc = __rdtsc(); clock_gettime(CLOCK_MONOTONIC, &t_start_ts); }

NO_INSTR static void dump(void) {
    const char *p = outpath; char path[512]; FILE *f;
    fprintf(stderr, "calls_shim: pid %d records %llu dropped %llu out %s\n", (int) getpid(), (unsigned long long) nrec, (unsigned long long) dropped, p ? p : "(unset)");
    if (!p || !nrec) return;
    snprintf(path, sizeof path, "%s.%d", p, (int) getpid());
    f = fopen(path, "wb"); if (!f) return;
    struct timespec t1; clock_gettime(CLOCK_MONOTONIC, &t1);
    double dt = (t1.tv_sec - t_start_ts.tv_sec) + (t1.tv_nsec - t_start_ts.tv_nsec) * 1e-9;
    struct hdr h = { 0x43414c4c53303031ull, (uint64_t) (uintptr_t) &__executable_start,
                     (double) (__rdtsc() - t_start_tsc) / dt, nrec, dropped };
    fwrite(&h, sizeof h, 1, f); fwrite(recs, sizeof *recs, nrec, f); fclose(f);
}

__attribute__((constructor)) NO_INSTR static void init(void) {
    cap = 1 << 20; recs = malloc(cap * sizeof *recs);
    if (getenv("CALLS_OUT")) outpath = strdup(getenv("CALLS_OUT"));
    reset_child(); atexit(dump); pthread_atfork(NULL, NULL, reset_child);
}

NO_INSTR void __cyg_profile_func_enter(void *fn, void *cs) {
    (void) cs;
    if (depth < 512) { stack[depth].fn = fn; stack[depth].bb0 = bbcount; stack[depth].t0 = __rdtsc(); }
    depth++;
}

NO_INSTR void __cyg_profile_func_exit(void *fn, void *cs) {
    uint64_t t1 = __rdtsc(); (void) cs; (void) fn;
    if (depth <= 0) return;
    depth--;
    if (depth >= 512) return;
    if (nrec == cap) {
        if (cap >= MAXREC) { dropped++; return; }
        cap *= 2; recs = realloc(recs, cap * sizeof *recs);
    }
    struct rec *r = &recs[nrec++];
    r->fn_off = (uint64_t) ((char *) stack[depth].fn - &__executable_start);
    r->bb = (uint32_t) (bbcount - stack[depth].bb0); r->depth = depth; r->ticks = t1 - stack[depth].t0;
}
