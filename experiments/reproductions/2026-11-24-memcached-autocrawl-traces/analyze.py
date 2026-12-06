"""Per-cluster table and cross-cluster summary for the memcached#1336 trace study, from ttlpop's outputs.

    analyze.py RUN_DIR PLAN STAT_MD OUT_DIR

RUN_DIR holds cN.{summary.json,snap.csv,hourly.csv,curl.err,time.*} per cluster (run_all.sh); PLAN is the run plan
("cluster end_seconds kind est_GB"); STAT_MD is twitter/cache-trace stat/2020Mar.md (for the published mean request
rates and common TTLs, shown for reference). Writes OUT_DIR/clusters.csv, clusters.json, table.md, summary.json.

Per cluster:
- warm-up W: the TTL below which 99% of the window's TTL-seconds (sum over stores of the TTL, a proxy for the share
  of the live population a TTL holds once stable) fall, plus 10 minutes. "Stable" if W leaves at least 6 hours of the
  window to measure (and a steady-start schedule begins at or after W).
- snapshots (one a minute, t >= W): trigger = histo[0] > live_ttl/100 + 1 (the C test at x = 0); share of live TTL'd
  items with under 60 s left; live-weighted mean TTL; the stock rule's target bucket x0 (or none).
- walks and items checked per hour: the whole-instance LRU's steady-start schedule that begins at the first start
  >= W, averaged from an hour after its start to the window end; R = 2.0M items/s (and 0.5M/s as a check); items
  checked counting live items only (lower bound) and live plus expired items not yet reclaimed (upper bound); the
  same for one LRU per slab class (sum over classes).
- steady-state model (for every cluster; the only estimate where the window is too short): from the window's stores
  by TTL bin and their survival to age a (Kaplan-Meier over overwrite/delete, censored at the window end, flat beyond
  the last observed age), a stationary population: N = sum_b lambda_b int_0^T_b S_b, histo[x] = sum_b lambda_b
  int_{T_b-60(x+1)}^{T_b-60x} S_b. Its regime gives walks/hour from the C arithmetic in closed form.
"""
import csv
import json
import math
import os
import re
import sys
from collections import defaultdict

import numpy as np

RATE = 2.0e6


def edge(b):
    return 0.0 if b <= 0 else 1.02 ** b


def parse_stat(path):
    out = {}
    for line in open(path):
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        m = re.match(r"cluster(\d+)$", c[0]) if c else None
        if not m:
            continue
        try:
            rate = float(c[5])
        except ValueError:
            rate = None
        out[int(m.group(1))] = {"rate_kqps": rate, "common_ttl": c[9].rstrip(", "), "ops": c[12] if len(c) > 12 else ""}
    return out


def last_line(path):
    try:
        lines = [l.strip() for l in open(path) if l.strip()]
        return lines[-1] if lines else ""
    except FileNotFoundError:
        return ""


def res(prefix):
    """wall, cpu (user+sys) and peak RSS (MB) per stage, bytes downloaded"""
    out = {}
    for st in ("curl", "zstd", "ttlpop"):
        f = last_line(f"{prefix}.time.{st}").split()
        if len(f) == 4:
            out[st] = {"wall_s": float(f[0]), "cpu_s": float(f[1]) + float(f[2]), "peak_rss_mb": int(f[3]) / 1024}
    m = re.search(r"bytes (\d+)", open(f"{prefix}.curl.err").read()) if os.path.exists(f"{prefix}.curl.err") else None
    out["bytes"] = int(m.group(1)) if m else None
    return out


def warmup_ttl(ttl_bins, q=0.99):
    rows = sorted((T, w * T) for _, w, T, _ in ttl_bins if w > 0)
    tot = sum(x for _, x in rows)
    if tot <= 0:
        return 0.0
    acc = 0.0
    for T, x in rows:
        acc += x
        if acc >= q * tot:
            return T
    return rows[-1][0]


def survival_integrator(km_b, W):
    """KM step function over age bins; returns f(lo, hi) = integral of S(a) da over [lo, hi]."""
    steps = []  # (lower edge of the event bin, S after it)
    S, risk = 1.0, float(W)
    for a in sorted(km_b):
        d, c = km_b[a]
        if risk > 0:
            S *= max(0.0, 1.0 - d / risk)
        risk -= d + c
        steps.append((edge(a), S))

    def integ(lo, hi):
        if hi <= lo:
            return 0.0
        tot, cur, prev_e = 0.0, 1.0, 0.0
        for e, s_after in steps:  # S = cur on [prev_e, e), then s_after
            a, b = max(lo, prev_e), min(hi, e)
            if b > a:
                tot += cur * (b - a)
            cur, prev_e = s_after, e
            if prev_e >= hi:
                break
        a = max(lo, prev_e)
        if hi > a:
            tot += cur * (hi - a)
        return tot

    return integ, (steps[-1][1] if steps else 1.0)


def steady_state(summ, window_s):
    km = defaultdict(dict)
    for b, a, d, c in summ["km"]:
        km[b][a] = (d, c)
    H = np.zeros(60)
    N = 0.0
    by_ttl = []
    for b, w, T, _ in summ["ttl_bins"]:
        if w <= 0 or T <= 0:
            continue
        lam = w / window_s
        integ, s_end = survival_integrator(km.get(b, {}), w)
        n_b = lam * integ(0.0, T)
        N += n_b
        by_ttl.append((T, n_b))
        for x in range(60):
            hi, lo = T - 60 * x, T - 60 * (x + 1)
            if hi <= 0:
                break
            H[x] += lam * integ(max(0.0, lo), hi)
    if N <= 0:
        return None
    cum = np.cumsum(H)
    low = N / 100 + 1
    x0 = int(np.argmax(cum > low)) if (cum > low).any() else -1
    by_ttl.sort()
    mean_ttl = sum(T * n for T, n in by_ttl) / N
    return {"n": N, "share_u60": H[0] / N, "hour_share": cum[-1] / N, "x0": x0, "avail_zero": bool(cum[-1] == 0),
            "mean_ttl_live": mean_ttl}


def regime_walks(x0, avail_zero, n, rate=RATE):
    """steady-state walks/hour of one LRU (stock, patched) from the C arithmetic; None for the frozen regime"""
    d = n / rate
    p_fix = lambda wait: math.floor(d) + 1 + wait + 6
    if avail_zero:
        return 3600 / p_fix(3600), 3600 / p_fix(3600)
    if x0 < 0:
        return None
    if x0 == 0:
        stock = 3600 / p_fix(0)
    else:
        stock = 7200 / (p_fix(60 * (x0 - 1)) + p_fix(60 * x0))
    return stock, 3600 / p_fix(60 * (x0 + 1))


def load_snap(path, t_from):
    rows = []
    with open(path) as f:
        r = csv.reader(f)
        head = next(r)
        for row in r:
            t = int(row[0])
            if t < t_from:
                continue
            rows.append(row)
    return head, rows


def analyze_cluster(c, end, kind, run, stat):
    pre = f"{run}/c{c}"
    summ = json.load(open(f"{pre}.summary.json"))
    window = summ["stop"]
    T99 = warmup_ttl(summ["ttl_bins"])
    W = int(math.ceil((T99 + 600) / 60.0) * 60)
    starts = [1, 3, 6, 12, 24, 36] + ([48, 72, 96, 120, 144] if kind == "week" else [])
    s_b = next((s for s in starts if s * 3600 >= W), None)
    stable = (W + 6 * 3600 <= window) and s_b is not None and (s_b + 1) * 3600 + 6 * 3600 <= window
    t_from = W if W + 3600 <= window else max(0, window - 6 * 3600)   # not stable: last 6 h, for reference
    head, rows = load_snap(f"{pre}.snap.csv", t_from)
    ih = head.index("h0")
    n = np.array([float(r[1]) for r in rows])
    n0 = np.array([float(r[2]) for r in rows])
    h0 = np.array([float(r[ih]) for r in rows])
    x0 = np.array([int(r[4]) for r in rows])
    hm = np.array([float(r[5]) for r in rows])
    mttl = np.array([float(r[6]) for r in rows])
    items_trig = np.array([float(r[9]) for r in rows])
    ok = n > 0
    trig = (h0 > np.floor(n / 100) + 1) & ok
    share = np.where(ok, h0 / np.maximum(n, 1), 0)
    reg = {"x0=0": float(np.mean((x0 == 0) & ok)), "x0>=1": float(np.mean((x0 >= 1) & ok)),
           "frozen": float(np.mean((x0 < 0) & (hm > 0) & ok)), "none_due": float(np.mean(((x0 < 0) & (hm == 0)) | ~ok))}
    x0_pos = x0[(x0 >= 0) & ok]
    out = {
        "cluster": c, "kind": kind, "window_h": window / 3600, "complete": summ["complete"], "T99_s": T99, "warmup_s": W,
        "stable": stable, "steady_start_h": s_b, "snapshots": int(len(rows)),
        "requests_window": summ["lines"], "requests_week_est": summ["lines"] * 604800 / window,
        "trigger_frac": float(np.mean(trig)) if len(rows) else None,
        "share_u60_median": float(np.median(share)) if len(rows) else None,
        "share_u60_mean": float(np.mean(share)) if len(rows) else None,
        "share_u60_p10_p90": [float(np.percentile(share, 10)), float(np.percentile(share, 90))] if len(rows) else None,
        "mean_ttl_live_s": float(np.sum(mttl * n) / max(np.sum(n), 1)),
        "live_ttl_mean": float(np.mean(n)) if len(rows) else 0, "live_nottl_mean": float(np.mean(n0)) if len(rows) else 0,
        "regime": reg, "x0_median": float(np.median(x0_pos)) if len(x0_pos) else None,
        "cls_trigger_item_share": float(np.sum(items_trig) / max(np.sum(n), 1)),
        "stat": stat.get(c, {}),
        "ops": {k: v for k, v in summ["ops"].items() if v[0]},
        "unknown_key_stores": summ["unknown_key_stores"], "ttl_over_30d": summ["ttl_over_30d"],
        "resources": res(pre),
        "ttlpop_rusage": summ["rusage"], "table_peak": summ["table"],
    }
    # live-weighted TTL mix at the window end (top 3 TTL bins by live items)
    tb = sorted(((live, T) for _, w, T, live in summ["ttl_bins"] if live > 0), reverse=True)
    tot_live = sum(l for l, _ in tb) or 1
    out["top_live_ttls"] = [[round(T), l / tot_live] for l, T in tb[:3]]
    # walks and items checked per hour
    hrs = defaultdict(lambda: defaultdict(list))
    for r in csv.DictReader(open(f"{pre}.hourly.csv")):
        key = (r["model"], int(r["start_h"]), int(r["version"]), float(r["rate"]))
        hrs[key]["hour"].append(int(r["hour"]))
        for k in ("walks", "checked_live", "checked_with_garbage", "busy_s", "n_items"):
            hrs[key][k].append(float(r[k]))
    sh = s_b if s_b is not None else 0   # not stable: the cold-start schedule over the last 6 h, for reference
    first_h = sh + 1 if s_b is not None else int(window // 3600) - 6

    def agg(model, start_h, version, rate):
        d = hrs.get((model, start_h, version, rate))
        if not d:
            return None
        idx = [i for i, h in enumerate(d["hour"]) if h >= first_h]
        if not idx:
            return None
        m = lambda k: float(np.mean([d[k][i] for i in idx]))
        return {"walks_h": m("walks"), "checked_live_h": m("checked_live"), "checked_garb_h": m("checked_with_garbage"),
                "busy_frac": m("busy_s") / 3600, "hours": len(idx)}

    out["walks"] = {}
    for model in ("all", "cls"):
        for rate in ((RATE, 0.5e6) if model == "all" else (RATE,)):
            for start_h, tag in ((sh, "steady"), (0, "cold")):
                k = f"{model}_{tag}_{rate / 1e6:g}M"
                s0, s1 = agg(model, start_h, 0, rate), agg(model, start_h, 1, rate)
                if s0 and s1:
                    out["walks"][k] = {"stock": s0, "patched": s1,
                                       "walks_ratio": s0["walks_h"] / max(s1["walks_h"], 1e-9),
                                       "items_ratio_live": s0["checked_live_h"] / max(s1["checked_live_h"], 1e-9),
                                       "items_ratio_garb": s0["checked_garb_h"] / max(s1["checked_garb_h"], 1e-9)}
    ss = steady_state(summ, window)
    if ss:
        rw = regime_walks(ss["x0"], ss["avail_zero"], ss["n"])
        ss["walks_h"] = rw
        ss["frozen_range"] = None if rw else [3600 / (math.floor(ss["n"] / RATE) + 1 + 3600 + 6),
                                              3600 / (math.floor(ss["n"] / RATE) + 1 + 6)]
    out["model"] = ss
    return out


def regime_label(r):
    reg = r["regime"]
    k = max(reg, key=reg.get)
    return {"x0=0": "under-a-minute (x=0)", "x0>=1": f"x={r['x0_median']:.0f}" if r["x0_median"] is not None else "x>=1",
            "frozen": "sum never passes 1%", "none_due": "nothing due within 1 h"}[k]


def fmt_ttl(s):
    if s is None:
        return "-"
    for u, d in (("d", 86400), ("h", 3600), ("min", 60)):
        if s >= d:
            v = s / d
            return f"{v:.1f}{u}" if v < 10 and abs(v - round(v)) > 0.05 else f"{round(v)}{u}"
    return f"{round(s)}s"


def main():
    run, plan, statf, outd = sys.argv[1:5]
    os.makedirs(outd, exist_ok=True)
    stat = parse_stat(statf)
    res_all = []
    for line in open(plan):
        c, end, kind, _ = line.split()
        c = int(c)
        if not os.path.exists(f"{run}/c{c}.summary.json"):
            print(f"missing c{c}", file=sys.stderr)
            continue
        res_all.append(analyze_cluster(c, int(end), kind, run, stat))
    res_all.sort(key=lambda r: r["cluster"])
    json.dump(res_all, open(f"{outd}/clusters.json", "w"), indent=1, default=float)
    # flat CSV
    cols = ["cluster", "kind", "window_h", "stable", "warmup_s", "steady_start_h", "snapshots", "requests_window",
            "requests_week_est", "trigger_frac", "share_u60_median", "mean_ttl_live_s", "live_ttl_mean",
            "cls_trigger_item_share"]
    with open(f"{outd}/clusters.csv", "w") as f:
        w = csv.writer(f)
        w.writerow(cols + ["regime", "walks_stock", "walks_patched", "items_ratio_live", "items_ratio_garb",
                           "busy_stock", "cls_walks_stock", "cls_walks_patched", "cls_items_ratio_live",
                           "cls_items_ratio_garb", "model_x0", "model_share_u60", "model_hour_share",
                           "model_walks_stock", "model_walks_patched", "bytes", "cpu_s", "peak_rss_mb"])
        for r in res_all:
            a = r["walks"].get("all_steady_2M") or {}
            k = r["walks"].get("cls_steady_2M") or {}
            m = r["model"] or {}
            rs = r["resources"]
            cpu = sum(rs[s]["cpu_s"] for s in ("curl", "zstd", "ttlpop") if s in rs)
            peak = max((rs[s]["peak_rss_mb"] for s in ("curl", "zstd", "ttlpop") if s in rs), default=0)
            w.writerow([r[c] for c in cols] + [regime_label(r),
                        a.get("stock", {}).get("walks_h"), a.get("patched", {}).get("walks_h"),
                        a.get("items_ratio_live"), a.get("items_ratio_garb"), a.get("stock", {}).get("busy_frac"),
                        k.get("stock", {}).get("walks_h"), k.get("patched", {}).get("walks_h"),
                        k.get("items_ratio_live"), k.get("items_ratio_garb"),
                        m.get("x0"), m.get("share_u60"), m.get("hour_share"),
                        (m.get("walks_h") or [None, None])[0], (m.get("walks_h") or [None, None])[1],
                        rs.get("bytes"), cpu, peak])
    report(res_all, outd)
    print(f"wrote {len(res_all)} clusters to {outd}")


def q(v, ps=(0, 25, 50, 75, 100)):
    v = [x for x in v if x is not None]
    return [float(np.percentile(v, p)) for p in ps] if v else None


def report(res_all, outd):
    tot_req = sum(r["requests_week_est"] for r in res_all)
    stable = [r for r in res_all if r["stable"]]
    unstable = [r for r in res_all if not r["stable"]]
    def share_req(rs):
        return sum(r["requests_week_est"] for r in rs) / tot_req
    trig50 = [r for r in stable if r["trigger_frac"] > 0.5]
    trig_any = [r for r in stable if r["trigger_frac"] > 0]
    # not-stable clusters: the stationary model's share under a minute decides the trigger
    trig_model_unstable = [r for r in unstable if r["model"] and r["model"]["share_u60"] * r["model"]["n"] > r["model"]["n"] / 100 + 1]
    def walks(rs, key="all_steady_2M"):
        a = [r["walks"].get(key) for r in rs]
        return [x for x in a if x]
    w = walks(stable)
    wc = walks(stable, "cls_steady_2M")
    dom = defaultdict(list)
    for r in res_all:
        reg = r["regime"]
        dom[max(reg, key=reg.get) if r["stable"] else "not stable"].append(r["cluster"])
    mreg = defaultdict(list)
    for r in res_all:
        m = r["model"]
        if not m:
            mreg["no model"].append(r["cluster"]); continue
        k = "nothing due in 1 h" if m["avail_zero"] else ("x=0" if m["x0"] == 0 else ("x>=1" if m["x0"] > 0 else "sum never passes 1%"))
        mreg[k].append(r["cluster"])
    summ = {
        "clusters": len(res_all), "stable": len(stable), "not_stable": [r["cluster"] for r in unstable],
        "requests_week_est_total": tot_req,
        "trigger_gt50": {"clusters": [r["cluster"] for r in trig50], "request_share": share_req(trig50)},
        "trigger_any": {"clusters": [r["cluster"] for r in trig_any], "request_share": share_req(trig_any)},
        "trigger_model_not_stable": [r["cluster"] for r in trig_model_unstable],
        "dominant_regime_stable": {k: v for k, v in dom.items()},
        "model_regime_all": {k: v for k, v in mreg.items()},
        "walks_h_stable_all_lru": {"stock_q": q([x["stock"]["walks_h"] for x in w]), "patched_q": q([x["patched"]["walks_h"] for x in w]),
                                   "ratio_q": q([x["walks_ratio"] for x in w]), "items_ratio_live_q": q([x["items_ratio_live"] for x in w]),
                                   "items_ratio_garb_q": q([x["items_ratio_garb"] for x in w])},
        "walks_h_stable_per_class": {"stock_q": q([x["stock"]["walks_h"] for x in wc]), "patched_q": q([x["patched"]["walks_h"] for x in wc]),
                                     "items_ratio_live_q": q([x["items_ratio_live"] for x in wc]),
                                     "items_ratio_garb_q": q([x["items_ratio_garb"] for x in wc])},
        "bytes_downloaded_runs": sum(r["resources"].get("bytes") or 0 for r in res_all),
        "cpu_s_runs": sum(sum(r["resources"][s]["cpu_s"] for s in ("curl", "zstd", "ttlpop") if s in r["resources"]) for r in res_all),
        "peak_rss_mb_max": max(max((r["resources"][s]["peak_rss_mb"] for s in ("curl", "zstd", "ttlpop") if s in r["resources"]), default=0) for r in res_all),
    }
    json.dump(summ, open(f"{outd}/summary.json", "w"), indent=1, default=float)
    # markdown table
    L = ["| cluster | window | warm-up | live TTL'd items (one instance) | live-weighted mean TTL | top TTLs by live items | "
         "minutes with the trigger | median share under 60 s | regime | walks/h stock | walks/h #1337 | items/h stock/#1337 (live; with expired) | "
         "per class: items in triggered classes | per class: walks/h stock / #1337 | per class: items/h stock/#1337 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res_all:
        a = r["walks"].get("all_steady_2M")
        k = r["walks"].get("cls_steady_2M")
        st = r["stable"]
        tops = ", ".join(f"{fmt_ttl(T)} {f * 100:.0f}%" for T, f in r["top_live_ttls"])
        mark = "" if st else " (n/s)"
        m = r["model"] or {}
        reg = regime_label(r) if st else ("model: " + ("nothing due in 1 h" if m.get("avail_zero") else ("x=0" if m.get("x0") == 0 else (f"x={m.get('x0')}" if (m.get("x0") or -1) > 0 else "sum never passes 1%"))))
        f2 = lambda v, d=1: "-" if v is None else f"{v:.{d}f}"
        L.append("| " + " | ".join([
            str(r["cluster"]), f"{r['window_h']:.0f} h", fmt_ttl(r["warmup_s"]) + mark,
            f"{r['live_ttl_mean']:.3g}", fmt_ttl(r["mean_ttl_live_s"]), tops,
            f"{r['trigger_frac'] * 100:.0f}%" if st else f"({r['trigger_frac'] * 100:.0f}%)",
            f"{r['share_u60_median'] * 100:.2f}%" if st else f"({r['share_u60_median'] * 100:.2f}%; model {m.get('share_u60', 0) * 100:.3f}%)",
            reg,
            f2(a and a["stock"]["walks_h"]) if st else f"({f2(a and a['stock']['walks_h'])})",
            f2(a and a["patched"]["walks_h"]) if st else f"({f2(a and a['patched']['walks_h'])})",
            (f"{a['items_ratio_live']:.1f}x; {a['items_ratio_garb']:.1f}x" if a else "-") if st else "-",
            f"{r['cls_trigger_item_share'] * 100:.0f}%",
            (f"{k['stock']['walks_h']:.0f} / {k['patched']['walks_h']:.0f}" if k else "-") if st else "-",
            (f"{k['items_ratio_live']:.1f}x; {k['items_ratio_garb']:.1f}x" if k else "-") if st else "-",
        ]) + " |")
    open(f"{outd}/table.md", "w").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
