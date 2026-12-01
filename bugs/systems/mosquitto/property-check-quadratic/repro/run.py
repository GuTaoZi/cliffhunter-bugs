#!/usr/bin/env python3
"""P68 mosquitto/property-check-quadratic: a v5 packet with many user properties makes the property check quadratic.

    tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/property-check-quadratic/repro/run.py [--reps 3] [--parts runs,perf,shim,connect]'

CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS change the CPUs (broker 16-19, clients 20-23); CLIFF_RAW names a directory for the raw output
instead of the recorded data; --quick writes to /tmp, --secs sets the length of a run.

Parent 32af599c81e6 (v2.0.11 + 30 commits) against the fix 9d6a73f9f720 (9d6a73f9 "Fix CONNECT performance with many
user-properties", released in 2.0.12).  Builds: tools/reproduce/mosquitto/build.py COMMIT, and with the timing shim:
tools/reproduce/mosquitto/shim.py SLUG COMMIT repro/shim-{parent,fix}.patch, then build.py COMMIT repro/shim-{parent,fix}.patch.

Workload: an MQTT v5 publisher sends QoS 1 messages to `props/t`, one at a time, each carrying a number of user properties
drawn (seeded, the same sequence in both arms) from MIX: half carry none, 30% four, 14% thirty-two, 5% 512, 1% 4,096; one
v5 subscriber receives them.  The publish-to-PUBACK time is the client-side latency.  The extra part `connect` is the
upstream test's measurement (test/broker/01-connect-575314.py: 1,000 CONNECTs with 5,000 user properties each, broker CPU): time to CONNACK for a v5 CONNECT with 0, 1,000, 2,500, 5,000 and 7,000 user properties (30 each; the broker refuses a CONNECT over 100,000 bytes).
"""
import json
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../../tools/reproduce/mosquitto"))
import harness as h

PORT = 15521
MIX = [[0, 50], [4, 30], [32, 14], [512, 5], [4096, 1]]
N_CONNECTS = 30
CONF = "port %d\nallow_anonymous true\npersistence false\nmax_connections -1\nlog_dest stderr\nlog_type error\n" % PORT


def workload(run, arm, secs):
    cons = h.client("holder", dict(port=PORT, prefix="cons", topics=[["props/t"]], qos=0, v5=True))
    h.read_until(cons, "READY", 60)
    pub = h.client("pubwin", dict(port=PORT, cid="pub", v5=True, topic="props/t", seed=1, warm=3, secs=secs, window=1,
                                  props_mix=MIX, pvlen=5))
    h.read_until(pub, "START")
    run.window_start(secs)
    pres = h.finish(pub)
    w = run.window_end()
    holders = [h.stop(cons)]
    clients_cpu = round(pres["cpu_s"] + sum(x.get("cpu_s", 0) for x in holders), 2)
    summary = dict(rps=round(pres["messages"] / secs), p50_us=pres["p50_us"], p99_us=pres["p99_us"], max_us=pres["max_us"],
                   broker_cores=w["broker_cores"], broker_peak_rss_mb=w["broker_peak_rss_mb"], clients_cpu_s=clients_cpu)
    return dict(window=w, pub=pres, holders=holders, summary=summary, rps=summary["rps"], p50_us=pres["p50_us"], p90_us=pres["p90_us"],
                p99_us=pres["p99_us"], p999_us=pres["p999_us"], max_us=pres["max_us"], mean_us=pres["mean_us"],
                messages=pres["messages"], clients_cpu_s=clients_cpu, client_peak_rss_mb=max(pres["peak_rss_mb"], *[x.get("peak_rss_mb", 0) for x in holders]),
                **{k: w[k] for k in ("broker_cpu_s", "broker_cores", "broker_peak_rss_mb", "load_before", "own_busy_before", "sib_busy_before",
                                     "sib_busy_window", "own_busy_window", "wall_s", "tag")})


def connect_part(out, plain, a):
    """The upstream test's measurement: CONNECTs with many user properties (13 bytes each: "key", "value"), N_CONNECTS per size,
    arms alternating; the broker refuses a CONNECT over 100,000 bytes, so 7,000 properties (91,000 bytes) is the largest size."""
    sizes = [0, 1000, 2500, 5000, 7000]
    for rep in range(1, a.reps + 1):
        for arm in ("parent", "fix") if rep % 2 else ("fix", "parent"):
            run = h.Run(plain[arm], CONF, PORT, out, f"{arm}-connect-{rep}")
            try:
                rows = []
                for k in sizes:
                    r = h.finish(h.client("connprops", dict(port=PORT, props=k, n=N_CONNECTS)))
                    rows.append(dict(props=k, connect_ms=r["connect_ms"], p50_us=r["p50_us"], cpu_s=r["cpu_s"]))
                cpu = h.cpu_seconds(run.p.pid)
                row = dict(arm=arm, rep=rep, rows=rows, broker_cpu_s=round(cpu, 2), broker_peak_rss_mb=round(h.vm_hwm_mb(run.p.pid), 1), **run.q)
            finally:
                run.close()
            open(f"{out}/connect.jsonl", "a").write(json.dumps(row) + "\n")
            print(arm, rep, [(x["props"], x["connect_ms"]) for x in rows], flush=True)


h.main(dict(slug="property-check-quadratic", parent="32af599c81e6", fix="9d6a73f9f720", sym="mosquitto_property_check_all", port=PORT,
            conf=CONF, rps_label="publishes acknowledged per second", lat_label="publish-to-PUBACK",
            workload=workload, extra={"connect": connect_part}))
