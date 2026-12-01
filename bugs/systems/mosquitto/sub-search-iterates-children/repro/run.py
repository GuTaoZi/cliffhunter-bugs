#!/usr/bin/env python3
"""P67 mosquitto/sub-search-iterates-children: publishing to one of many subscribed topics walks every child of the topic level.

    tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/sub-search-iterates-children/repro/run.py [--reps 3] [--parts runs,perf,shim]'

CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS change the CPUs (broker 16-19, clients 20-23); CLIFF_RAW names a directory for the raw output
instead of the recorded data; --quick writes to /tmp, --secs sets the length of a run.

Parent 5be83ec1d70c (v1.5.5 + 294 commits) against the fix 89f51aa54a78 (89f51aa5 "Search sub topics, don't iterate (where
possible)", first released in 1.6).  Builds: tools/reproduce/mosquitto/build.py COMMIT, and with the timing shim:
tools/reproduce/mosquitto/shim.py SLUG COMMIT repro/shim-{parent,fix}.patch, then build.py COMMIT repro/shim-{parent,fix}.patch.

Workload (the issue #216 shape, with the subscriptions on a few connections so that the poll loop, which is O(connections)
in both arms, does not hide the topic search): SUBS topics `dev/<k>/telemetry/temp`, spread over CONNS subscriber
connections; one publisher sends QoS 1 messages to a random one of them (same seeded sequence in both arms), one at a time;
its publish-to-PUBACK time is the client-side latency.
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../../tools/reproduce/mosquitto"))
import harness as h

PORT = 15511
SUBS, CONNS = int(os.environ.get("SUBS", 10000)), int(os.environ.get("CONNS", 10))
CONF = "port %d\nallow_anonymous true\npersistence false\nmax_connections -1\nlog_dest stderr\nlog_type error\n" % PORT


def workload(run, arm, secs):
    topics = [["dev/%d/telemetry/temp" % k for k in range(j, SUBS, CONNS)] for j in range(CONNS)]
    hold = [h.client("holder", dict(port=PORT, prefix="h%d" % i, topics=topics[i::2], qos=0)) for i in range(2)]
    for p in hold:
        h.read_until(p, "READY", 600)
    pub = h.client("pubwin", dict(port=PORT, cid="pub", topic="dev/%d/telemetry/temp", ntopics=SUBS, seed=1, warm=3, secs=secs,
                                  window=1))
    h.read_until(pub, "START")
    run.window_start(secs)
    pres = h.finish(pub)
    w = run.window_end()
    holders = [h.stop(p) for p in hold]
    clients_cpu = round(pres["cpu_s"] + sum(x.get("cpu_s", 0) for x in holders), 2)
    summary = dict(rps=round(pres["messages"] / secs), p50_us=pres["p50_us"], p99_us=pres["p99_us"], max_us=pres["max_us"],
                   broker_cores=w["broker_cores"], broker_peak_rss_mb=w["broker_peak_rss_mb"], clients_cpu_s=clients_cpu)
    return dict(window=w, pub=pres, holders=holders, summary=summary, rps=summary["rps"], p50_us=pres["p50_us"], p90_us=pres["p90_us"],
                p99_us=pres["p99_us"], p999_us=pres["p999_us"], max_us=pres["max_us"], mean_us=pres["mean_us"],
                messages=pres["messages"], clients_cpu_s=clients_cpu, client_peak_rss_mb=max(pres["peak_rss_mb"], *[x.get("peak_rss_mb", 0) for x in holders]),
                **{k: w[k] for k in ("broker_cpu_s", "broker_cores", "broker_peak_rss_mb", "load_before", "own_busy_before", "sib_busy_before",
                                     "sib_busy_window", "own_busy_window", "wall_s", "tag")})


h.main(dict(slug="sub-search-iterates-children", parent="5be83ec1d70c", fix="89f51aa54a78", sym="sub__search", also=("__strcmp",), port=PORT, conf=CONF,
            rps_label="publishes acknowledged per second", lat_label="publish-to-PUBACK",
            workload=workload))
