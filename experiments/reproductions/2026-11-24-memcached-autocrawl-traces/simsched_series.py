"""Replay of lru_maintainer_crawler_check's wait arithmetic (memcached 1.6.45 items.c:1448-1539, and PR #1337) on a
time series of the live population's time-to-expiry histogram: a generalization of
the replay used in memcached#1336, which builds its histogram from a synthetic stream.

Input: a ttlpop snapshot file (one row a minute: t, live TTL'd items n_ttl, live items without a TTL, ..., and h0..h59,
the live items with 0-59 s, 60-119 s, ... 3540-3599 s left). Between two rows the histogram is shifted by linear
interpolation (items move down a bucket as time passes); items written in between are not added.

One LRU. A walk starting at tick s checks N = n_ttl + n_nottl items and takes D = N / R s; its histogram is taken at
s + floor(D/2), the check runs on the first tick after the walk ends (t_c = floor(s + D) + 1), and the next walk
starts at t_c + wait + 6 (the first tick with current_time > t_c + wait + 5; simsched.py used t + D + wait + 5).
Expired items still in the LRU are not counted (see ttlpop for that bound).

    simsched_series.py SNAP_CSV [R=2e6] [FROM_S=0]   -> walks/hour and items checked/hour after FROM_S, both versions
"""
import csv
import math
import sys


def load(path):
    rows = []
    with open(path) as f:
        r = csv.reader(f)
        head = next(r)
        ih = head.index("h0")
        for row in r:
            t = int(row[0])
            n = int(row[1])
            n0 = int(row[2])
            h = [int(v) for v in row[ih:ih + 60]]
            rows.append((t, n, n0, h))
    return rows


class Series:
    def __init__(self, rows):
        self.rows = rows
        self.t0 = rows[0][0]

    def at(self, t):
        """(n_ttl, n_all, h[60]) at tick t, from the row at or before t shifted by d = t - row time."""
        i = min(max(0, (t - self.t0) // 60), len(self.rows) - 1)
        tm, n, n0, h = self.rows[i]
        d = max(0, min(59, t - tm))
        if d == 0:
            return n, n + n0, h
        f = d / 60.0
        hs = [h[x] * (1 - f) + (h[x + 1] if x < 59 else h[59]) * f for x in range(60)]
        gone = h[0] * f                      # items of bucket 0 that expired in the d seconds
        if i + 1 < len(self.rows):           # live counts: interpolate toward the next row
            n1, n01 = self.rows[i + 1][1], self.rows[i + 1][2]
            n = n + (n1 - n) * f
            n0 = n0 + (n01 - n0) * f
        else:
            n = n - gone
        return n, n + n0, hs


def run(series, patched, rate, t_end):
    t, wait, walks = series.t0, 0, []
    while t < t_end:
        _, nall, _ = series.at(t)
        dur = nall / rate
        te = t + math.floor(dur / 2)
        n, _, h = series.at(te)
        walks.append((t, nall))
        low, avail, x0 = int(n) // 100 + 1, 0.0, -1
        for x in range(60):
            avail += h[x]
            if avail > low:
                x0 = x
                break
        if x0 >= 0:
            if patched:
                tgt = (x0 + 1) * 60
                if wait < tgt:
                    wait += 60
                elif wait > tgt:
                    wait -= 60
            else:
                if wait < x0 * 60:
                    wait += 60
                elif wait >= 60:
                    wait -= 60
        if avail == 0:
            wait += 60
        wait = min(wait, 3600)
        tc = math.floor(t + dur) + 1
        t = tc + wait + 6
    return walks


def main():
    path = sys.argv[1]
    rate = float(sys.argv[2]) if len(sys.argv) > 2 else 2e6
    t_from = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    s = Series(load(path))
    t_end = s.rows[-1][0]
    hours = (t_end - t_from) / 3600
    for name, p in (("stock", False), ("patched", True)):
        w = [x for x in run(s, p, rate, t_end) if x[0] >= t_from]
        print(f"{name}: {len(w) / hours:.1f} walks/h, {sum(x[1] for x in w) / hours:.4g} items checked/h "
              f"over {hours:.1f} h from t={t_from}")


if __name__ == "__main__":
    main()
