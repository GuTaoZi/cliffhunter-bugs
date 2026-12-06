// ttlpop: rebuild the live population of items with a TTL from a Twitter cache trace (twitter/cache-trace, CSV
// "timestamp,key,key size,value size,client id,operation,TTL", time-sorted) read on stdin, and replay the autocrawl
// schedule of memcached 1.6.45's lru_maintainer_crawler_check() (items.c:1448-1539) for stock and for PR #1337.
//
// Model of one memcached server (default options, memory unbounded: no evictions):
//  - One of the trace's two instances: keys whose 64-bit hash has top bit == --half (the two instances of a trace have
//    disjoint keys; a hash split is a random split). --half -1 keeps all keys.
//  - set always stores; add stores if the key is not live; replace/cas store if the key is live or was never seen in
//    the window (it may predate the window); append/prepend/incr/decr keep the old exptime; delete unlinks. A store
//    sets exptime = ts + TTL (TTL 0: never expires). get/gets never extend a TTL; an access to an expired item
//    unlinks it (memcached's lazy expiry), as does a store over it.
//  - Expiry as in memcached: live while exptime >= current_time; the crawler's histogram bucket is
//    (exptime - current_time) / 60 for remaining <= 3599 s (crawler.c:247-257).
//  - Slab class from the item size key + value + 59 bytes (48-byte header, 8-byte CAS, key NUL, CRLF; no client
//    flags in the trace), classes of 1.6.45's slabs_init() (96 bytes, factor 1.25, 8-byte aligned, 512 KB max).
//
// Schedule replay (per LRU: the whole instance as one LRU, and each slab class as its own LRU):
//  - a walk starts at a 1 s tick s, checks N items (live + expired-not-yet-reclaimed) and takes D = N / R seconds;
//  - its histogram is taken at tick s + floor(D/2) (the items are visited over the walk), the check runs on the first
//    tick after the walk ends, t_c = floor(s + D) + 1, and the next walk starts on the first tick with
//    current_time > t_c + wait + 5, i.e. t_c + wait + 6 (items.c:1494 and 1522; sub-second walks repeat every
//    wait + 7 s, as in issue #1336's logs: 7 s on stock, 67 s with the fix).
//  - wait update: stock (1.6.45) and patched (#1337) exactly as in the C code, including the available_reclaims == 0
//    branch and the 3600 s cap; low_watermark = possible_reclaims / 100 + 1 with possible_reclaims = live TTL'd items.
//  - expired items left in the LRU ("garbage") are counted per schedule: they accumulate from expiry until the next
//    walk of that schedule, or until an access or a store of the same key unlinks them. Tail pulls by the LRU
//    maintainer are not modelled, so items-checked-with-garbage is an upper bound and live-only a lower bound.
//
// Outputs (--out PREFIX): PREFIX.snap.csv (one row a minute), PREFIX.hourly.csv, PREFIX.walks.csv (whole-instance
// LRU), PREFIX.summary.json.
//
// Build: g++ -O2 -march=native -o ttlpop ttlpop.cc

#include <algorithm>
#include <cinttypes>
#include <functional>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <string_view>
#include <vector>
#include <sys/resource.h>
#include <unistd.h>

static const int NCLS = 64;
static uint32_t cls_size[NCLS];
static int power_largest;

static void slabs_init_sizes() {
    const double factor = 1.25;
    const unsigned chunk_max = 512 * 1024;
    unsigned size = 48 + 48;  // sizeof(item) + settings.chunk_size
    int i = 0;                // POWER_SMALLEST = 1
    while (++i < NCLS - 1) {
        if (size >= chunk_max / factor) break;
        if (size % 8) size += 8 - (size % 8);
        cls_size[i] = size;
        size = (unsigned)(size * factor);
    }
    power_largest = i;
    cls_size[power_largest] = chunk_max;
}

static int slabs_clsid(uint64_t ntotal) {
    int res = 1;
    while (ntotal > cls_size[res]) {
        if (res++ == power_largest) return power_largest;
    }
    return res;
}

// ---------------------------------------------------------------- hash table: key hash -> (exptime, wtime, class)
struct Ent {
    uint64_t k;      // 0 = empty
    uint32_t exp;    // last live second; UINT32_MAX = no TTL
    uint32_t meta;   // bits 0-23 write time, bits 24-29 class, bit 30 gone (unlinked while expired)
};
static const uint32_t NOEXP = 0xFFFFFFFFu;
static const uint32_t GONE = 1u << 30;
static inline uint32_t m_wtime(uint32_t m) { return m & 0xFFFFFFu; }
static inline int m_cls(uint32_t m) { return (m >> 24) & 63; }

struct Table {
    std::vector<Ent> s;
    uint64_t mask = 0, used = 0, peak_used = 0, peak_cap = 0, rebuilds = 0;
    void init(uint64_t cap) { s.assign(cap, Ent{0, 0, 0}); mask = cap - 1; used = 0; peak_cap = std::max(peak_cap, cap); }
    Ent *find(uint64_t k) {
        uint64_t i = k & mask;
        for (;;) {
            Ent &e = s[i];
            if (e.k == k) return &e;
            if (e.k == 0) return nullptr;
            i = (i + 1) & mask;
        }
    }
    Ent *insert_new(uint64_t k) {  // caller ensures absent
        uint64_t i = k & mask;
        while (s[i].k != 0) i = (i + 1) & mask;
        s[i].k = k;
        used++;
        if (used > peak_used) peak_used = used;
        return &s[i];
    }
};

// ---------------------------------------------------------------- global state
static int64_t END_T = 172800;
static double RATES[2] = {2.0e6, 0.5e6};
static int HALF = 0;
static std::string OUT = "out";
static uint64_t CALN;  // calendar length (seconds); expiries at or beyond go to "far"

static Table T;
static std::vector<int32_t> cal_all;     // live items by exptime (whole instance)
static std::vector<int64_t> calttl_all;  // sum of TTLs of those items
static std::vector<int32_t> cal_cls[NCLS];
static int64_t live_ttl_all = 0, live_nottl_all = 0, far_all = 0;
static int64_t live_ttl_cls[NCLS], live_nottl_cls[NCLS];
static int64_t sum_ttl_live = 0;  // sum of TTLs of live TTL'd items

// write-survival tables for the steady-state model: TTL bin x age bin (log bins, ratio 1.02)
static const int NB = 1024;
static inline int lbin(int64_t v) {
    if (v < 1) v = 1;
    int b = (int)std::floor(std::log((double)v) / std::log(1.02));
    return b < NB ? b : NB - 1;
}
static std::vector<uint64_t> km_death, km_cens;  // [NB*NB]
static uint64_t km_writes[NB];
static double km_ttlsum[NB];

// stats
static uint64_t n_lines = 0, n_kept = 0, n_bad = 0;
static uint64_t op_n[12], op_ok[12];
static uint64_t n_unknown_store = 0, n_lazy = 0, n_neg_ttl = 0, n_big_ttl = 0, n_huge_val = 0, n_noexp_store = 0;
static int64_t first_ts = -1, last_ts = -1;
static const char *OPN[12] = {"get", "gets", "set", "add", "replace", "cas", "append", "prepend", "delete", "incr", "decr", "other"};

// ---------------------------------------------------------------- schedules
struct Sched {
    int version = 0;  // 0 stock 1.6.45, 1 patched (#1337)
    double rate = 2e6;
    int pop = -1;     // -1 whole instance, else class id
    uint32_t wait = 0;
    int64_t next_start = 1;
    int state = 0;    // 0 waiting, 1 walking (histogram pending), 2 walking (check pending)
    int64_t eval_tick = 0, check_tick = 0, start_tick = 0;
    int64_t garbage = 0;
    int64_t last_eval = -1;
    int x0 = -1;
    int64_t avail = 0;
    double n_live = 0, n_walk = 0, dur = 0;
    // start: mode 0 = cold start with the trace (memcached's initial state: wait 0, first crawl at once); mode 1 =
    // steady start at tick start_at with the wait at its target for the histogram then (stock 60*x0, patched
    // 60*(x0+1); 3600 if nothing is due within the hour; the cold-start schedule's wait if the running sum never
    // passes 1%, where the wait does not move and so keeps its history)
    int64_t start_at = 1;
    int mode = 0;
    int si = 0;
    size_t cold = 0;
    // hourly accumulators
    uint64_t h_walks = 0;
    double h_lo = 0, h_hi = 0, h_busy = 0;
};
static std::vector<int64_t> STARTS = {0, 3600, 3 * 3600, 6 * 3600, 12 * 3600, 24 * 3600, 36 * 3600};  // [0] = cold
static int NS = 7;
static std::vector<Sched> S_all;   // [(si*2 + version)*2 + rate]
static std::vector<Sched> S_cls;   // [(si*NCLS + class)*2 + version], rate RATES[0]
static inline size_t ia(int si, int v, int r) { return ((size_t)si * 2 + v) * 2 + r; }
static inline size_t ic(int si, int c, int v) { return ((size_t)si * NCLS + c) * 2 + v; }
static FILE *f_snap, *f_hour, *f_walk;

static inline int64_t pop_live_ttl(int p) { return p < 0 ? live_ttl_all : live_ttl_cls[p]; }
static inline int64_t pop_live_nottl(int p) { return p < 0 ? live_nottl_all : live_nottl_cls[p]; }

// histogram of remaining time at tick u: h[x] = live items with exptime in [u + 60x, u + 60x + 59]
// returns x0 = first x whose running sum passes low (or -1), avail = running sum at loop exit
static void crawler_hist(int p, int64_t u, int64_t low, int *x0, int64_t *avail, int64_t *h_out) {
    const std::vector<int32_t> *cal = p < 0 ? nullptr : &cal_cls[p];
    int64_t run = 0;
    *x0 = -1;
    for (int x = 0; x < 60; x++) {
        int64_t hx = 0;
        int64_t a = u + 60 * x, b = a + 60;
        if (p < 0) {
            for (int64_t e = a; e < b && e < (int64_t)CALN; e++) hx += cal_all[e];
        } else if (!cal->empty()) {
            for (int64_t e = a; e < b && e < (int64_t)CALN; e++) hx += (*cal)[e];
        }
        if (h_out) h_out[x] = hx;
        run += hx;
        if (*x0 < 0 && run > low) {
            *x0 = x;
            if (!h_out) { *avail = run; return; }
        }
    }
    *avail = run;
}

static void sched_tick(std::vector<Sched> &V, size_t idx, int64_t u) {
    Sched &s = V[idx];
    if (u < s.start_at) return;
    if (u == s.start_at && s.mode == 1) {
        int64_t n = pop_live_ttl(s.pop);
        int x0;
        int64_t avail;
        if (n == 0) { x0 = -1; avail = 0; }
        else crawler_hist(s.pop, u, n / 100 + 1, &x0, &avail, nullptr);
        if (x0 >= 0) s.wait = s.version == 0 ? 60u * (uint32_t)x0 : 60u * (uint32_t)(x0 + 1);
        else if (avail == 0) s.wait = 3600;
        else s.wait = V[s.cold].wait;
        s.garbage = 0;
        s.last_eval = u;
        s.next_start = u;
        s.state = 0;
    }
    if (s.state == 0 && u >= s.next_start) {
        s.start_tick = u;
        s.n_live = (double)(pop_live_ttl(s.pop) + pop_live_nottl(s.pop));
        s.n_walk = s.n_live + (double)s.garbage;
        s.dur = s.n_walk / s.rate;
        s.eval_tick = u + (int64_t)std::floor(s.dur / 2);
        s.check_tick = (int64_t)std::floor((double)u + s.dur) + 1;
        s.state = 1;
        if (s.n_walk > 0) {
            s.h_walks++;
            s.h_lo += s.n_live;
            s.h_hi += s.n_walk;
            s.h_busy += s.dur;
        }
    }
    if (s.state == 1 && u >= s.eval_tick) {
        int64_t n = pop_live_ttl(s.pop);
        int64_t low = n / 100 + 1;
        if (n == 0) { s.x0 = -1; s.avail = 0; }
        else crawler_hist(s.pop, u, low, &s.x0, &s.avail, nullptr);
        s.garbage = 0;
        s.last_eval = u;
        s.state = 2;
    }
    if (s.state == 2 && u >= s.check_tick) {
        uint32_t &w = s.wait;
        if (s.x0 >= 0) {
            uint32_t x = (uint32_t)s.x0;
            if (s.version == 0) {
                if (w < x * 60) w += 60;
                else if (w >= 60) w -= 60;
            } else {
                uint32_t tgt = (x + 1) * 60;
                if (w < tgt) w += 60;
                else if (w > tgt) w -= 60;
            }
        }
        if (s.avail == 0) w += 60;
        if (w > 3600) w = 3600;
        s.next_start = u + w + 6;
        s.state = 0;
        if (s.pop < 0 && s.si == 0 && s.n_walk > 0)
            fprintf(f_walk, "%d,%.0f,%" PRId64 ",%.0f,%.0f,%.3f,%d,%d,%u\n", s.version, s.rate, s.start_tick, s.n_live,
                    s.n_walk - s.n_live, s.dur, s.x0, s.avail == 0 ? 1 : 0, w);
    }
}

// ---------------------------------------------------------------- population updates
static inline void cal_add(int cls, uint32_t exp, int64_t ttl, int d) {
    if (exp == NOEXP) {
        live_nottl_all += d;
        live_nottl_cls[cls] += d;
        return;
    }
    live_ttl_all += d;
    live_ttl_cls[cls] += d;
    sum_ttl_live += d * ttl;
    if (exp < CALN) {
        cal_all[exp] += d;
        calttl_all[exp] += d * ttl;
        if (cal_cls[cls].empty()) cal_cls[cls].assign(CALN, 0);
        cal_cls[cls][exp] += d;
    } else {
        far_all += d;
    }
}

// an expired, still-linked item is unlinked by an access at time ts
static inline void lazy_unlink(Ent *e) {
    int c = m_cls(e->meta);
    for (auto &s : S_all) if (s.last_eval <= (int64_t)e->exp) s.garbage--;
    for (int si = 0; si < NS; si++)
        for (int v = 0; v < 2; v++) {
            Sched &s = S_cls[ic(si, c, v)];
            if (s.last_eval <= (int64_t)e->exp) s.garbage--;
        }
    e->meta |= GONE;
    n_lazy++;
}

static inline void km_death_rec(Ent *e, int64_t ts) {
    if (e->exp == NOEXP) return;
    int64_t w = m_wtime(e->meta);
    int64_t ttl = (int64_t)e->exp - w;
    km_death[(size_t)lbin(ttl) * NB + lbin(ts - w)]++;
}

static void rebuild(uint64_t want_cap, int64_t now) {
    Table N;
    N.peak_used = T.peak_used; N.peak_cap = T.peak_cap; N.rebuilds = T.rebuilds + 1;
    N.init(want_cap);
    for (auto &e : T.s) {
        if (e.k == 0) continue;
        if (e.meta & GONE) continue;
        if (e.exp != NOEXP && (int64_t)e.exp < now) {
            // expired and never accessed: drop from the table; the schedules' garbage counters already hold it, and
            // no later access can unlink it any more (an upper bound on garbage by at most these items)
            continue;
        }
        Ent *d = N.insert_new(e.k);
        d->exp = e.exp;
        d->meta = e.meta;
    }
    N.peak_used = std::max(N.peak_used, T.peak_used);
    T = std::move(N);
}

static void maybe_grow(int64_t now) {
    if ((double)T.used < 0.72 * (double)(T.mask + 1)) return;
    int64_t live = live_ttl_all + live_nottl_all;
    uint64_t cap = T.mask + 1;
    if ((double)live < 0.45 * (double)cap) {
        rebuild(cap, now);  // mostly dead entries: purge in place size
    } else {
        rebuild(cap * 2, now);
    }
}

// ---------------------------------------------------------------- ticks, snapshots, hours
static int64_t cur_t = 0;
static int64_t h_out[60];

static void snapshot(int64_t u) {
    int x0;
    int64_t avail;
    int64_t n = live_ttl_all;
    int64_t low = n / 100 + 1;
    crawler_hist(-1, u, low, &x0, &avail, h_out);
    int64_t ncls = 0, ntrig = 0, items_trig = 0;
    for (int c = 1; c <= power_largest; c++) {
        int64_t nc = live_ttl_cls[c];
        if (nc <= 0) continue;
        ncls++;
        int64_t h0 = 0;
        if (!cal_cls[c].empty())
            for (int64_t e = u; e < u + 60 && e < (int64_t)CALN; e++) h0 += cal_cls[c][e];
        if (h0 > nc / 100 + 1) { ntrig++; items_trig += nc; }
    }
    fprintf(f_snap, "%" PRId64 ",%" PRId64 ",%" PRId64 ",%" PRId64 ",%d,%" PRId64 ",%.1f,%" PRId64 ",%" PRId64 ",%" PRId64,
            u, n, live_nottl_all, far_all, x0, avail, n ? (double)sum_ttl_live / (double)n : 0.0, ncls, ntrig, items_trig);
    for (int x = 0; x < 60; x++) fprintf(f_snap, ",%" PRId64, h_out[x]);
    fputc('\n', f_snap);
}

static void hour_flush(int64_t u) {
    int64_t hr = u / 3600 - 1;
    for (auto &s : S_all) {
        if (u <= s.start_at) continue;
        fprintf(f_hour, "%" PRId64 ",all,%" PRId64 ",%d,%.0f,%" PRIu64 ",%.0f,%.0f,%.1f,%u,%" PRId64 "\n", hr, STARTS[s.si] / 3600,
                s.version, s.rate, s.h_walks, s.h_lo, s.h_hi, s.h_busy, s.wait, live_ttl_all + live_nottl_all);
        s.h_walks = 0; s.h_lo = s.h_hi = s.h_busy = 0;
    }
    for (int si = 0; si < NS; si++) {
        if (u <= STARTS[si]) continue;
        for (int v = 0; v < 2; v++) {
            uint64_t w = 0; double lo = 0, hi = 0, busy = 0, wmax = 0;
            for (int c = 1; c <= power_largest; c++) {
                Sched &s = S_cls[ic(si, c, v)];
                w += s.h_walks; lo += s.h_lo; hi += s.h_hi; busy += s.h_busy;
                if (s.h_busy > wmax) wmax = s.h_busy;
                s.h_walks = 0; s.h_lo = s.h_hi = s.h_busy = 0;
            }
            fprintf(f_hour, "%" PRId64 ",cls,%" PRId64 ",%d,%.0f,%" PRIu64 ",%.0f,%.0f,%.1f,%.1f,%" PRId64 "\n", hr, STARTS[si] / 3600, v,
                    RATES[0], w, lo, hi, busy, wmax, live_ttl_all + live_nottl_all);
        }
    }
    fflush(f_hour);
}

static void advance_to(int64_t t) {
    while (cur_t < t) {
        int64_t u = ++cur_t;
        int64_t e = u - 1;  // items whose last live second was u-1 expire now
        if (e < (int64_t)CALN) {
            int32_t n = cal_all[e];
            if (n) {
                live_ttl_all -= n;
                sum_ttl_live -= calttl_all[e];
                for (auto &s : S_all) s.garbage += n;
                for (int c = 1; c <= power_largest; c++) {
                    if (cal_cls[c].empty()) continue;
                    int32_t nc = cal_cls[c][e];
                    if (!nc) continue;
                    live_ttl_cls[c] -= nc;
                    for (int si = 0; si < NS; si++) {
                        S_cls[ic(si, c, 0)].garbage += nc;
                        S_cls[ic(si, c, 1)].garbage += nc;
                    }
                }
            }
        }
        for (size_t i = 0; i < S_all.size(); i++) sched_tick(S_all, i, u);
        for (int si = 0; si < NS; si++)
            for (int c = 1; c <= power_largest; c++) {
                sched_tick(S_cls, ic(si, c, 0), u);
                sched_tick(S_cls, ic(si, c, 1), u);
            }
        if (u % 60 == 0) snapshot(u);
        if (u % 3600 == 0) {
            hour_flush(u);
            fprintf(stderr, "hour %" PRId64 " lines %" PRIu64 " kept %" PRIu64 " live_ttl %" PRId64 " table %" PRIu64 "/%" PRIu64 "\n",
                    u / 3600, n_lines, n_kept, live_ttl_all, T.used, T.mask + 1);
            // purge expired entries once an hour when they are a third of the table
            int64_t live = live_ttl_all + live_nottl_all;
            if ((double)T.used > 1.5 * (double)live + 65536) {
                uint64_t cap = 1 << 16;
                while ((double)cap * 0.5 < (double)live) cap <<= 1;
                if (cap < (T.mask + 1)) rebuild(cap, u); else rebuild(T.mask + 1, u);
            }
        }
    }
}

// ---------------------------------------------------------------- request handling
enum { OP_GET, OP_GETS, OP_SET, OP_ADD, OP_REPLACE, OP_CAS, OP_APPEND, OP_PREPEND, OP_DELETE, OP_INCR, OP_DECR, OP_OTHER };

static inline int parse_op(const char *p, size_t n) {
    switch (n) {
        case 3:
            if (!memcmp(p, "get", 3)) return OP_GET;
            if (!memcmp(p, "set", 3)) return OP_SET;
            if (!memcmp(p, "add", 3)) return OP_ADD;
            if (!memcmp(p, "cas", 3)) return OP_CAS;
            break;
        case 4:
            if (!memcmp(p, "gets", 4)) return OP_GETS;
            if (!memcmp(p, "incr", 4)) return OP_INCR;
            if (!memcmp(p, "decr", 4)) return OP_DECR;
            break;
        case 6:
            if (!memcmp(p, "append", 6)) return OP_APPEND;
            if (!memcmp(p, "delete", 6)) return OP_DELETE;
            break;
        case 7:
            if (!memcmp(p, "replace", 7)) return OP_REPLACE;
            if (!memcmp(p, "prepend", 7)) return OP_PREPEND;
            break;
    }
    return OP_OTHER;
}

static inline uint64_t hash_key(const char *p, size_t n) {
    uint64_t h = std::_Hash_bytes(p, n, 0xc70f6907u);
    h ^= h >> 29; h *= 0xbf58476d1ce4e5b9ull; h ^= h >> 32;
    return h ? h : 1;
}

static void store(Ent *e, uint64_t k, int64_t ts, int64_t ttl, int cls) {
    if (e) {
        if (!(e->meta & GONE)) {
            if (e->exp == NOEXP || (int64_t)e->exp >= ts) {  // live: replaced
                km_death_rec(e, ts);
                cal_add(m_cls(e->meta), e->exp, e->exp == NOEXP ? 0 : (int64_t)e->exp - m_wtime(e->meta), -1);
            } else {
                lazy_unlink(e);
            }
        }
    } else {
        maybe_grow(ts);
        e = T.insert_new(k);
    }
    uint32_t exp;
    if (ttl == 0) { exp = NOEXP; n_noexp_store++; }
    else exp = (uint32_t)(ts + ttl);
    e->exp = exp;
    e->meta = (uint32_t)(ts & 0xFFFFFF) | ((uint32_t)cls << 24);
    cal_add(cls, exp, ttl, +1);
    if (exp != NOEXP) {
        int b = lbin(ttl);
        km_writes[b]++;
        km_ttlsum[b] += (double)ttl;
    }
}

static inline bool is_live(Ent *e, int64_t ts) {
    return e && !(e->meta & GONE) && (e->exp == NOEXP || (int64_t)e->exp >= ts);
}

static void handle(int64_t ts, const char *key, size_t klen, int64_t ksize, int64_t vsize, int op, int64_t ttl) {
    uint64_t k = hash_key(key, klen);
    if (HALF >= 0 && (int)(k >> 63) != HALF) return;
    n_kept++;
    op_n[op]++;
    Ent *e = T.find(k);
    bool live = is_live(e, ts);
    bool expired_linked = e && !(e->meta & GONE) && !live;
    if (op == OP_SET || op == OP_ADD || op == OP_REPLACE || op == OP_CAS) {
        if (ttl < 0) { n_neg_ttl++; if (expired_linked) lazy_unlink(e); return; }
        if (ttl > 30 * 86400) n_big_ttl++;
        bool ok;
        if (op == OP_SET) ok = true;
        else if (op == OP_ADD) ok = !live;
        else { ok = live || !e; if (!e) n_unknown_store++; }
        if (!ok) { if (expired_linked) lazy_unlink(e); return; }
        int64_t ntotal = ksize + vsize + 59;
        if (ntotal > 1024 * 1024) n_huge_val++;
        op_ok[op]++;
        store(e, k, ts, ttl, slabs_clsid((uint64_t)std::max<int64_t>(ntotal, 1)));
        return;
    }
    if (op == OP_DELETE) {
        if (live) {
            km_death_rec(e, ts);
            cal_add(m_cls(e->meta), e->exp, e->exp == NOEXP ? 0 : (int64_t)e->exp - m_wtime(e->meta), -1);
            e->meta |= GONE;  // unlinked: no longer counted anywhere
            op_ok[op]++;
        } else if (expired_linked) {
            lazy_unlink(e);
        }
        return;
    }
    // get, gets, append, prepend, incr, decr: no change to exptime; an expired item is unlinked on access
    if (live) op_ok[op]++;
    else if (expired_linked) lazy_unlink(e);
}

// ---------------------------------------------------------------- main
static inline int64_t p_int(const char *a, const char *b, bool *ok) {
    bool neg = false;
    if (a < b && *a == '-') { neg = true; a++; }
    if (a >= b) { *ok = false; return 0; }
    int64_t v = 0;
    for (; a < b; a++) {
        if (*a < '0' || *a > '9') { *ok = false; return 0; }
        v = v * 10 + (*a - '0');
    }
    return neg ? -v : v;
}

int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--end" && i + 1 < argc) END_T = atoll(argv[++i]);
        else if (a == "--rate" && i + 1 < argc) RATES[0] = atof(argv[++i]);
        else if (a == "--rate2" && i + 1 < argc) RATES[1] = atof(argv[++i]);
        else if (a == "--half" && i + 1 < argc) HALF = atoi(argv[++i]);
        else if (a == "--out" && i + 1 < argc) OUT = argv[++i];
        else if (a == "--starts" && i + 1 < argc) {  // steady-start hours, comma-separated
            STARTS.assign(1, 0);
            for (char *t = strtok(argv[++i], ","); t; t = strtok(nullptr, ",")) STARTS.push_back((int64_t)(atof(t) * 3600));
        }
        else { fprintf(stderr, "usage: ttlpop --end S [--rate R --rate2 R2 --half 0|1|-1] --out PREFIX < trace.csv\n"); return 2; }
    }
    slabs_init_sizes();
    CALN = (uint64_t)END_T + 3600 + 120;
    cal_all.assign(CALN, 0);
    calttl_all.assign(CALN, 0);
    km_death.assign((size_t)NB * NB, 0);
    km_cens.assign((size_t)NB * NB, 0);
    T.init(1 << 20);
    NS = (int)STARTS.size();
    S_all.resize((size_t)NS * 4);
    S_cls.resize((size_t)NS * NCLS * 2);
    for (int si = 0; si < NS; si++)
        for (int v = 0; v < 2; v++) {
            for (int r = 0; r < 2; r++) {
                Sched &s = S_all[ia(si, v, r)];
                s.version = v; s.rate = RATES[r]; s.pop = -1; s.si = si; s.cold = ia(0, v, r);
                s.mode = si ? 1 : 0; s.start_at = si ? STARTS[si] : 1;
            }
            for (int c = 0; c < NCLS; c++) {
                Sched &s = S_cls[ic(si, c, v)];
                s.version = v; s.rate = RATES[0]; s.pop = c; s.si = si; s.cold = ic(0, c, v);
                s.mode = si ? 1 : 0; s.start_at = si ? STARTS[si] : 1;
            }
        }
    f_snap = fopen((OUT + ".snap.csv").c_str(), "w");
    f_hour = fopen((OUT + ".hourly.csv").c_str(), "w");
    f_walk = fopen((OUT + ".walks.csv").c_str(), "w");
    fprintf(f_snap, "t,n_ttl,n_nottl,n_far,x0,hour_mass,mean_ttl,ncls,ncls_trig,items_trig");
    for (int x = 0; x < 60; x++) fprintf(f_snap, ",h%d", x);
    fputc('\n', f_snap);
    fprintf(f_hour, "hour,model,start_h,version,rate,walks,checked_live,checked_with_garbage,busy_s,wait_or_maxbusy,n_items\n");
    fprintf(f_walk, "version,rate,start,n_live,n_garbage,dur_s,x0,avail_zero,wait_after\n");

    const size_t BUF = 1 << 26;
    std::vector<char> buf(BUF + 1);
    size_t have = 0;
    bool done = false, eof = false;
    while (!done && !eof) {
        ssize_t r = read(0, buf.data() + have, BUF - have);
        if (r <= 0) { eof = true; if (have == 0) break; }
        else have += (size_t)r;
        char *p = buf.data(), *end = buf.data() + have;
        for (;;) {
            char *nl = (char *)memchr(p, '\n', end - p);
            if (!nl) { if (eof && p < end) nl = end; else break; }
            n_lines++;
            // split 7 fields
            const char *f[8];
            int nf = 0;
            f[nf++] = p;
            for (char *q = p; q < nl && nf < 8; q++) if (*q == ',') f[nf++] = q + 1;
            if (nf != 7) { n_bad++; p = nl + 1; if (p >= end) break; continue; }
            bool ok = true;
            int64_t ts = p_int(f[0], f[1] - 1, &ok);
            int64_t ksz = p_int(f[2], f[3] - 1, &ok);
            int64_t vsz = p_int(f[3], f[4] - 1, &ok);
            const char *opend = f[6] - 1;
            int op = parse_op(f[5], opend - f[5]);
            const char *te = nl;
            if (te > f[6] && te[-1] == '\r') te--;
            int64_t ttl = p_int(f[6], te, &ok);
            if (!ok || op == OP_OTHER) { n_bad++; p = nl + 1; if (p >= end) break; continue; }
            if (ts >= END_T) { done = true; break; }
            if (first_ts < 0) first_ts = ts;
            last_ts = ts;
            if (ts > cur_t) advance_to(ts);
            handle(ts, f[1], (size_t)(f[2] - 1 - f[1]), ksz, vsz, op, ttl);
            p = nl + 1;
            if (p >= end) break;
        }
        size_t rem = (p < end) ? (size_t)(end - p) : 0;
        if (done) break;
        memmove(buf.data(), p, rem);
        have = rem;
        if (eof) break;
    }
    bool complete = done;  // reached the window end inside the trace
    int64_t stop = complete ? END_T : last_ts + 1;
    advance_to(stop);

    // censoring at the window end, live TTL histogram
    std::vector<uint64_t> live_by_ttlbin(NB, 0);
    for (auto &e : T.s) {
        if (e.k == 0 || (e.meta & GONE) || e.exp == NOEXP) continue;
        if ((int64_t)e.exp < stop) continue;
        int64_t w = m_wtime(e.meta);
        int64_t ttl = (int64_t)e.exp - w;
        km_cens[(size_t)lbin(ttl) * NB + lbin(stop - w)]++;
        live_by_ttlbin[lbin(ttl)]++;
    }
    fclose(f_snap); fclose(f_walk); fclose(f_hour);

    struct rusage ru;
    getrusage(RUSAGE_SELF, &ru);
    FILE *js = fopen((OUT + ".summary.json").c_str(), "w");
    fprintf(js, "{\"end\":%" PRId64 ",\"stop\":%" PRId64 ",\"complete\":%s,\"half\":%d,\"rates\":[%.0f,%.0f],", END_T, stop,
            complete ? "true" : "false", HALF, RATES[0], RATES[1]);
    fprintf(js, "\"lines\":%" PRIu64 ",\"kept\":%" PRIu64 ",\"bad\":%" PRIu64 ",\"first_ts\":%" PRId64 ",\"last_ts\":%" PRId64 ",",
            n_lines, n_kept, n_bad, first_ts, last_ts);
    fprintf(js, "\"ops\":{");
    for (int o = 0; o < 12; o++) fprintf(js, "%s\"%s\":[%" PRIu64 ",%" PRIu64 "]", o ? "," : "", OPN[o], op_n[o], op_ok[o]);
    fprintf(js, "},\"unknown_key_stores\":%" PRIu64 ",\"lazy_unlinks\":%" PRIu64 ",\"neg_ttl\":%" PRIu64 ",\"ttl_over_30d\":%" PRIu64
                ",\"items_over_1mb\":%" PRIu64 ",\"noexp_stores\":%" PRIu64 ",",
            n_unknown_store, n_lazy, n_neg_ttl, n_big_ttl, n_huge_val, n_noexp_store);
    fprintf(js, "\"live_end\":{\"ttl\":%" PRId64 ",\"nottl\":%" PRId64 ",\"far\":%" PRId64 "},", live_ttl_all, live_nottl_all, far_all);
    fprintf(js, "\"live_by_class\":{");
    bool first = true;
    for (int c = 1; c <= power_largest; c++)
        if (live_ttl_cls[c] || live_nottl_cls[c]) {
            fprintf(js, "%s\"%d\":[%u,%" PRId64 ",%" PRId64 "]", first ? "" : ",", c, cls_size[c], live_ttl_cls[c], live_nottl_cls[c]);
            first = false;
        }
    fprintf(js, "},\"table\":{\"peak_used\":%" PRIu64 ",\"peak_cap\":%" PRIu64 ",\"rebuilds\":%" PRIu64 "},", T.peak_used, T.peak_cap,
            T.rebuilds);
    fprintf(js, "\"ttl_bins\":[");
    first = true;
    for (int b = 0; b < NB; b++)
        if (km_writes[b] || live_by_ttlbin[b]) {
            fprintf(js, "%s[%d,%" PRIu64 ",%.1f,%" PRIu64 "]", first ? "" : ",", b, km_writes[b], km_writes[b] ? km_ttlsum[b] / km_writes[b] : 0.0,
                    live_by_ttlbin[b]);
            first = false;
        }
    fprintf(js, "],\"km\":[");
    first = true;
    for (int b = 0; b < NB; b++)
        for (int a = 0; a < NB; a++) {
            uint64_t d = km_death[(size_t)b * NB + a], c = km_cens[(size_t)b * NB + a];
            if (d || c) { fprintf(js, "%s[%d,%d,%" PRIu64 ",%" PRIu64 "]", first ? "" : ",", b, a, d, c); first = false; }
        }
    fprintf(js, "],\"rusage\":{\"user_s\":%.2f,\"sys_s\":%.2f,\"maxrss_kb\":%ld}}\n", ru.ru_utime.tv_sec + ru.ru_utime.tv_usec / 1e6,
            ru.ru_stime.tv_sec + ru.ru_stime.tv_usec / 1e6, ru.ru_maxrss);
    fclose(js);
    return 0;
}
