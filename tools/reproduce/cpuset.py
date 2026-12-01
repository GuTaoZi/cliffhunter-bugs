"""CPU sets of the HAProxy, nginx and Mosquitto reproductions, from the environment.

The recorded runs pin the program under test, its load generator and its backend to fixed CPUs of a 48-CPU machine
(each harness names its defaults). On another machine set, before the run:

    CLIFF_SUT_CPUS      the program under test (HAProxy, the nginx proxy, the Mosquitto broker), e.g. 0-7
    CLIFF_LOAD_CPUS     the load generator (wrk, or the MQTT clients and the driver), e.g. 8-11
    CLIFF_BACKEND_CPUS  the backend (the HAProxy origin, the nginx backend), e.g. 12-15

Before each measured run a harness waits until its CPUs and their hyper-thread siblings (read from
/sys/devices/system/cpu/cpuN/topology/thread_siblings_list) are quiet, so that another job does not blur the numbers.
"""
import os
import sys


def parse(spec):
    """'0-3,8' -> [0, 1, 2, 3, 8]"""
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return sorted(set(out))


def get(var, default):
    """The CPU list in environment variable `var`, or `default`."""
    return os.environ.get(var) or default


def check(*pairs):
    """Exit with a clear message when a CPU list, given as (variable name, list) pairs, names a CPU this machine does not have."""
    online = set(parse(open("/sys/devices/system/cpu/online").read().strip()))
    for var, spec in pairs:
        missing = [c for c in parse(spec) if c not in online]
        if missing:
            sys.exit("%s=%s: CPUs %s do not exist here (CPUs: %s). Set %s, and the other CLIFF_*_CPUS variables, to CPUs this machine has."
                     % (var, spec, ",".join(map(str, missing)), ",".join(map(str, sorted(online))), var))


def siblings(cpus):
    """The hyper-thread siblings of `cpus` that are not themselves in `cpus` (empty without SMT)."""
    sib = set()
    for c in cpus:
        try:
            sib.update(parse(open("/sys/devices/system/cpu/cpu%d/topology/thread_siblings_list" % c).read().strip()))
        except OSError:
            pass
    return sorted(sib - set(cpus))
