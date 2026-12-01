#!/usr/bin/env python3
"""P62 haproxy/stick-table-expiry-spin: expired but referenced stick-table entries are visited over and over.

    tools/reproduce/inenv.sh "perf wrk" 'python3 bugs/systems/haproxy/stick-table-expiry-spin/repro/run.py [--reps 3] [--parts runs,perf,shim]'

CLIFF_SUT_CPUS, CLIFF_LOAD_CPUS and CLIFF_BACKEND_CPUS change the CPUs (0-7, 8-11, 12-15); CLIFF_RAW names a directory for the
raw output instead of the recorded data; --quick writes to /tmp, --secs sets the length of a run.

Parent 997d217deecd against the fix 993c09438ba9 (993c09438); builds: tools/reproduce/build.sh haproxy COMMIT, and with the
timing shim: tools/reproduce/haproxy_shim.py, then build.sh haproxy COMMIT repro/shim-{parent,fix}.patch.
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
    timeout client 120s
    timeout server 60s
    timeout connect 5s
backend st
    stick-table type integer size 100k expire 1s store conn_cur
frontend track
    bind 127.0.0.1:15452
    tcp-request connection track-sc0 src_port table st
    default_backend be
frontend fe
    bind 127.0.0.1:15451
    default_backend be
backend be
    server o 127.0.0.1:%d
""" % hb.ORIGIN_PORT

hb.main(dict(slug="stick-table-expiry-spin", parent="997d217deecd", fix="993c09438ba9", cfg=CFG, front_port=15451,
             sym="process_table_expire", holders=int(os.environ.get("HOLDERS", 2000)), holder_port=15452, pre_sleep=4,
             wrk=dict(url="http://127.0.0.1:15451/", threads=2, conns=32)))
