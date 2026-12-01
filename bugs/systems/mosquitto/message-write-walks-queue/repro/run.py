#!/usr/bin/env python3
"""P66 mosquitto/message-write-walks-queue: the broker walks a client's whole message list on every main-loop iteration.

    tools/reproduce/inenv.sh "perf" 'python3 bugs/systems/mosquitto/message-write-walks-queue/repro/run.py [--reps 3] [--parts runs,perf,shim]'

CLIFF_SUT_CPUS and CLIFF_LOAD_CPUS change the CPUs (broker 16-19, clients 20-23); CLIFF_RAW names a directory for the raw output
instead of the recorded data; --quick writes to /tmp, --secs sets the length of a run.

Parent 62402f7b60c1 (v1.4.7 + 89 commits) against the fix 44f23252a0d6 (44f23252 "Improve performance with lots of queued
message", PR #141, first released in 1.5).  Builds: tools/reproduce/mosquitto/build.py COMMIT, and with the timing shim:
tools/reproduce/mosquitto/shim.py SLUG COMMIT repro/shim-{parent,fix}.patch, then build.py COMMIT repro/shim-{parent,fix}.patch.

Workload (the PR's test, with other clients connected as on a real broker): a consumer with clean_session=0 subscribes to
`q/t` at QoS 1 and disconnects; a producer sends QUEUED QoS 1 messages to `q/t` (the broker queues them for the consumer);
IDLE other clients stay connected; the consumer reconnects and receives all messages, acknowledging each one
after about WORK_US = 50 microseconds of its own work
(a client library's on_message handler takes about that long; the default max_inflight_messages of 20 applies).  The measured window is the drain.  Client-side latency is the round
trip of a probe client that publishes to its own topic and waits to receive it, every millisecond during the drain.
"""
import array
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../../tools/reproduce/mosquitto"))
import harness as h
import mqttclient as mc

PORT = 15501
QUEUED, IDLE, WORK_US = int(os.environ.get("QUEUED", 25000)), int(os.environ.get("IDLE", 20)), int(os.environ.get("WORK_US", 50))
CONF = ("port %d\nallow_anonymous true\npersistence false\nmax_queued_messages %d\nlog_dest stderr\nlog_type error\n"
        % (PORT, QUEUED + 1000))


def workload(run, arm, secs):
    tmp = "/tmp/mq-a-%s-%d" % (os.path.basename(run.conf), os.getpid())
    idle = h.client("holder", dict(port=PORT, prefix="idle", topics=[["idle/%d" % i] for i in range(IDLE)], qos=0))
    h.read_until(idle, "READY", 120)
    h.finish(h.client("subonce", dict(port=PORT, cid="drain", topic="q/t")))
    q = h.finish(h.client("queue", dict(port=PORT, cid="producer", topic="q/t", n=QUEUED, payload=100)))
    probe = h.client("probe", dict(port=PORT, cid="probe", topic="probe/t", gap_us=1000, samples_file=tmp + ".probe"))
    h.read_until(probe, "READY", 60)
    drain = h.client("drain", dict(port=PORT, cid="drain", n=QUEUED, work_us=WORK_US))
    h.read_until(drain, "START")
    run.window_start()
    dres = h.finish(drain)
    w = run.window_end()
    pres = h.stop(probe)
    holders = [h.stop(idle)]
    t0, t1 = dres["marks"]["START"], dres["marks"]["END"]
    samples = array.array("q")
    samples.frombytes(open(tmp + ".probe", "rb").read())
    rtt = [samples[i + 1] for i in range(0, len(samples), 2) if t0 <= samples[i] <= t1]
    ps = mc.summarize(rtt)
    drain_s = (t1 - t0) / 1e9
    clients_cpu = round(dres["cpu_s"] + pres["cpu_s"] + q["cpu_s"] + sum(x.get("cpu_s", 0) for x in holders), 2)
    os.remove(tmp + ".probe")
    summary = dict(drain_s=round(drain_s, 2), rps=round(QUEUED / drain_s), p50_us=ps["p50_us"], p99_us=ps["p99_us"], max_us=ps["max_us"],
                   broker_cores=w["broker_cores"], broker_peak_rss_mb=w["broker_peak_rss_mb"], clients_cpu_s=clients_cpu)
    return dict(window=w, drain=dres, probe=pres, queue=q, summary=summary, rps=summary["rps"], drain_s=summary["drain_s"], p50_us=ps["p50_us"],
                p90_us=ps["p90_us"], p99_us=ps["p99_us"], p999_us=ps["p999_us"], max_us=ps["max_us"], mean_us=ps["mean_us"],
                probe_samples=ps["n"], messages=QUEUED, clients_cpu_s=clients_cpu,
                client_peak_rss_mb=max(dres["peak_rss_mb"], pres["peak_rss_mb"], q["peak_rss_mb"]),
                **{k: w[k] for k in ("broker_cpu_s", "broker_cores", "broker_peak_rss_mb", "load_before", "own_busy_before", "sib_busy_before",
                                     "sib_busy_window", "own_busy_window", "wall_s", "tag")})


h.main(dict(slug="message-write-walks-queue", parent="62402f7b60c1", fix="44f23252a0d6", sym="db__message_write", port=PORT, conf=CONF,
            rps_label="messages drained per second", lat_label="probe round trip",
            workload=workload))
