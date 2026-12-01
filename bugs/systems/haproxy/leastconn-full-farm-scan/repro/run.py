#!/usr/bin/env python3
"""P61 haproxy/leastconn-full-farm-scan: leastconn walks all 200 saturated servers for every request.

    tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/leastconn-full-farm-scan/repro/run.py [--reps 3] [--parts runs,perf,shim]'

CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS change the CPUs (0-7, 8-11, 12-15); CLIFF_RAW names a directory for the
raw output instead of the recorded data; --quick writes to /tmp, --secs sets the length of a run.

Parent b88ae180211b against the fix 82cd5c13a55e (82cd5c13a); builds: tools/reproduce/build.sh haproxy COMMIT, and with the
timing shim: tools/reproduce/haproxy_shim.py, then build.sh haproxy COMMIT repro/shim-{parent,fix}.patch.
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../../tools/reproduce"))
import haproxy_bench as hb

SERVERS = "\n".join("    server s%d 127.0.0.1:%d maxconn 2" % (i, hb.ORIGIN_PORT) for i in range(1, 201))
CFG = """global
    nbthread 8
    maxconn 200000
defaults
    mode http
    timeout client 60s
    timeout server 60s
    timeout connect 5s
    timeout queue 60s
frontend fe
    bind 127.0.0.1:15451
    default_backend be
backend be
    balance leastconn
""" + SERVERS + "\n"

hb.main(dict(slug="leastconn-full-farm-scan", parent="b88ae180211b", fix="82cd5c13a55e", cfg=CFG, front_port=15451,
             sym="fwlc_get_next_server",
             wrk=dict(url="http://127.0.0.1:15451/", threads=4, conns=int(os.environ.get("CONNS", 480)))))
