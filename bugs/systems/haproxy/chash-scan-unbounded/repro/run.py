#!/usr/bin/env python3
"""P60 haproxy/chash-scan-unbounded: consistent hashing over servers of weight 256 and 1 with maxconn affinity.

    tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/chash-scan-unbounded/repro/run.py [--reps 3] [--parts runs,perf,shim]'

CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS change the CPUs (0-7, 8-11, 12-15); CLIFF_RAW names a directory for the
raw output instead of the recorded data; --quick writes to /tmp, --secs sets the length of a run.

Parent d9550ce4f300 against the fix bb782e2f48fa (bb782e2f4); builds: tools/reproduce/build.sh haproxy COMMIT, and with
the timing shim: tools/reproduce/haproxy_shim.py then build.sh haproxy COMMIT repro/shim-{parent,fix}.patch.
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../../tools/reproduce"))
import haproxy_bench as hb

CFG = """global
    nbthread 8
    maxconn 200000
defaults
    mode http
    timeout client 60s
    timeout server 60s
    timeout connect 5s
frontend fe
    bind 127.0.0.1:15451
    default_backend be
backend be
    balance uri
    hash-type consistent
    hash-preserve-affinity maxconn
    server big 127.0.0.1:%d weight 256 maxconn %d
    server small 127.0.0.1:%d weight 1 maxconn %d
""" % (hb.ORIGIN_PORT, int(os.environ.get("BIG_MAXCONN", 30)), hb.ORIGIN_PORT, int(os.environ.get("SMALL_MAXCONN", 30)))

hb.main(dict(slug="chash-scan-unbounded", parent="d9550ce4f300", fix="bb782e2f48fa", cfg=CFG, front_port=15451,
             sym="chash_get_server_hash",
             wrk=dict(url="http://127.0.0.1:15451/", threads=4, conns=int(os.environ.get("CONNS", 90)),
                      lua=os.path.join(os.path.dirname(os.path.abspath(__file__)), "uris.lua"))))
