#!/usr/bin/env python3
"""Just enough MQTT 3.1.1 / 5 over raw sockets to drive a Mosquitto broker from Python (a short client, no paho), and the
client roles the reproductions run as separate processes pinned to the client CPUs.

    mqttclient.py ROLE 'JSON-ARGS'        (started by harness.py; prints lines "START <monotonic ns>" / "END <monotonic ns>"
                                           and, last, one JSON line with the role's result, its CPU seconds and peak RSS)

Roles
  holder   open `conns` connections, each subscribed to its own topics, read and count what arrives until SIGTERM
  pubwin   publish QoS 1 with a window of outstanding messages, record publish-to-PUBACK round trips (client-side latency)
  queue    publish N QoS 1 messages in batches and wait for every PUBACK (fills an offline session's queue)
  drain    connect with clean_session=0, receive and acknowledge N QoS 1 messages one by one
  probe    publish QoS 0 to its own topic every `gap_us` and record the time until it arrives back (until SIGTERM)
  connprops   CONNECT (v5) with `props` user properties `n` times, record the time to CONNACK
"""
import array
import json
import os
import random
import resource
import select
import signal
import socket
import struct
import sys
import time


# ---------------------------------------------------------------- wire
def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def utf8(s):
    b = s.encode() if isinstance(s, str) else s
    return struct.pack(">H", len(b)) + b


def packet(first, body):
    return bytes([first]) + varint(len(body)) + body


def user_property(k, v):
    return b"\x26" + utf8(k) + utf8(v)


def connect(cid, clean=True, keepalive=60, v5=False, props=b""):
    body = utf8("MQTT") + bytes([5 if v5 else 4, 0x02 if clean else 0x00]) + struct.pack(">H", keepalive)
    if v5:
        body += varint(len(props)) + props
    return packet(0x10, body + utf8(cid))


def subscribe(mid, topics, qos=0, v5=False):
    body = struct.pack(">H", mid) + (b"\x00" if v5 else b"")
    for t in topics:
        body += utf8(t) + bytes([qos])
    return packet(0x82, body)


def publish(topic, payload, qos=0, mid=1, props=b"", v5=False):
    body = utf8(topic) + (struct.pack(">H", mid) if qos else b"")
    if v5:
        body += varint(len(props)) + props
    return packet(0x30 | (qos << 1), body + payload)


def puback(mid):
    return b"\x40\x02" + struct.pack(">H", mid)


DISCONNECT = b"\xe0\x00"


class Parser:
    """Incremental packet splitter: feed(bytes) -> list of (type, flags, body)."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        buf = self.buf
        buf += data
        out, pos, n = [], 0, len(buf)
        while pos + 2 <= n:
            i, mult, val = pos + 1, 1, 0
            while True:
                if i >= n:
                    i = -1
                    break
                d = buf[i]
                i += 1
                val += (d & 0x7F) * mult
                if not d & 0x80:
                    break
                mult <<= 7
            if i < 0 or i + val > n:
                break
            b0 = buf[pos]
            out.append((b0 >> 4, b0 & 15, bytes(buf[i:i + val])))
            pos = i + val
        if pos:
            del buf[:pos]
        return out


def open_sock(port, host="127.0.0.1"):
    s = socket.create_connection((host, port), 10)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return s


def expect(sock, parser, ptype, timeout=30):
    """Read until a packet of `ptype` arrives; returns (flags, body) and keeps other packets out of the way."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        for t, f, b in parser.feed(sock.recv(65536)):
            if t == ptype:
                return f, b
    raise TimeoutError("no packet of type %d" % ptype)


def do_connect(port, cid, clean=True, keepalive=60, v5=False, props=b""):
    s = open_sock(port)
    p = Parser()
    s.sendall(connect(cid, clean, keepalive, v5, props))
    _, body = expect(s, p, 2)
    if body[1] != 0:
        raise RuntimeError("CONNACK refused: %r" % body)
    return s, p


def pct(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(q / 100.0 * len(sorted_vals)))]


def summarize(ns_list):
    """Round-trip summary in microseconds from a list or array of nanoseconds."""
    if not len(ns_list):
        return {}
    s = sorted(ns_list)
    us = lambda x: round(x / 1000.0, 1)
    return dict(n=len(s), mean_us=us(sum(s) / len(s)), p50_us=us(pct(s, 50)), p90_us=us(pct(s, 90)), p99_us=us(pct(s, 99)),
                p999_us=us(pct(s, 99.9)), max_us=us(s[-1]))


def mono():
    return time.monotonic_ns()


STOP = False


def _term(*_):
    global STOP
    STOP = True


# ---------------------------------------------------------------- roles
def role_holder(a):
    """conns connections; connection j subscribes to topics[j] (a list of topic strings); counts PUBLISH packets."""
    signal.signal(signal.SIGTERM, _term)
    socks, parsers = {}, {}
    for j, topics in enumerate(a["topics"]):
        s, p = do_connect(a["port"], "%s-%d" % (a["prefix"], j), True, a.get("keepalive", 600), a.get("v5", False))
        for i in range(0, len(topics), 200):
            chunk = topics[i:i + 200]
            s.sendall(subscribe(1 + i, chunk, a.get("qos", 0), a.get("v5", False)))
            got = 0
            while got < len(chunk):                     # one SUBACK per SUBSCRIBE packet
                for t, f, b in p.feed(s.recv(65536)):
                    if t == 9:
                        got = len(chunk)
        socks[s.fileno()] = s
        parsers[s.fileno()] = p
    print("READY", flush=True)
    ep = select.epoll()
    for fd in socks:
        ep.register(fd, select.EPOLLIN)
    count = nbytes = 0
    while not STOP:
        for fd, ev in ep.poll(0.2):
            data = socks[fd].recv(1 << 20)
            if not data:
                ep.unregister(fd)
                continue
            nbytes += len(data)
            count += sum(1 for t, f, b in parsers[fd].feed(data) if t == 3)
    return dict(received=count, bytes=nbytes)


def make_props(k, vlen):
    return b"".join(user_property("k%d" % i, "v" * vlen) for i in range(k))


def role_pubwin(a):
    """QoS 1 publisher; window outstanding; topic and user-property count drawn from a seeded generator so that the
    parent and the fix see the same sequence.  Records PUBACK round trips after `warm` seconds, for `secs` seconds."""
    v5 = a.get("v5", False)
    s, p = do_connect(a["port"], a["cid"], True, 600, v5)
    rnd = random.Random(a["seed"])
    payload = b"x" * a.get("payload", 20)
    mix = a.get("props_mix")              # list of [k, weight] user-property counts
    cache = {}

    def build(topic, k):
        key = (topic, k)
        if key not in cache:
            if len(cache) > 20000:
                cache.clear()
            cache[key] = publish(topic, payload, 1, 1, make_props(k, a.get("pvlen", 5)) if k else b"", v5)
        return cache[key]

    ks = [m[0] for m in mix] if mix else [0]
    ws = [m[1] for m in mix] if mix else [1]
    fmt, nt = a["topic"], a.get("ntopics", 1)
    t_warm_end = time.time() + a["warm"]
    t_end = t_warm_end + a["secs"]
    started = False
    rtts, sent, window = array.array("q"), 0, a.get("window", 1)
    buf_ack = 0
    while True:
        now = time.time()
        if now >= t_end:
            break
        if not started and now >= t_warm_end:
            started = True
            print("START %d" % mono(), flush=True)
        topic = fmt % rnd.randrange(nt) if nt > 1 else fmt
        k = rnd.choices(ks, ws)[0]
        pkt = build(topic, k)
        t0 = mono()
        s.sendall(pkt)
        got = 0
        while got < 1:
            for t, f, b in p.feed(s.recv(65536)):
                if t == 4:
                    got += 1
        if started:
            rtts.append(mono() - t0)
            sent += 1
    print("END %d" % mono(), flush=True)
    s.sendall(DISCONNECT)
    out = summarize(rtts)
    out["messages"] = sent
    if a.get("rtt_file"):
        rtts.tofile(open(a["rtt_file"], "wb"))
    return out


def role_subonce(a):
    """Connect with clean_session=0, subscribe at QoS 1 and disconnect: the broker keeps the session and queues for it."""
    s, p = do_connect(a["port"], a["cid"], False, 600)
    s.sendall(subscribe(1, [a["topic"]], 1))
    expect(s, p, 9)
    s.sendall(DISCONNECT)
    s.close()
    return dict(subscribed=a["topic"])


def role_queue(a):
    """Publish N QoS 1 messages (batches of `batch` outstanding) and wait for all PUBACKs."""
    s, p = do_connect(a["port"], a["cid"], True, 600)
    payload = b"q" * a.get("payload", 100)
    n, batch, sent, acked = a["n"], a.get("batch", 500), 0, 0
    t0 = time.time()
    while acked < n:
        m = min(batch, n - sent)
        if m:
            s.sendall(b"".join(publish(a["topic"], payload, 1, 1 + ((sent + i) % 60000)) for i in range(m)))
            sent += m
        while acked < sent:
            acked += sum(1 for t, f, b in p.feed(s.recv(65536)) if t == 4)
    s.sendall(DISCONNECT)
    return dict(queued=n, queue_s=round(time.time() - t0, 2))


def role_drain(a):
    """Reconnect with clean_session=0, receive N QoS 1 messages and acknowledge each as it arrives (as a client library does)."""
    s = open_sock(a["port"])
    p = Parser()
    print("START %d" % mono(), flush=True)
    s.sendall(connect(a["cid"], False, 600))
    got, n, work = 0, a["n"], a.get("work_us", 0) * 1000
    perf = time.perf_counter_ns
    while got < n:
        data = s.recv(1 << 20)
        if not data:
            raise RuntimeError("closed after %d" % got)
        for t, f, b in p.feed(data):
            if t == 3:
                tl = (b[0] << 8) | b[1]
                mid = b[2 + tl:4 + tl]
                if work:                                  # the application's own work on the message, then the acknowledgement
                    end = perf() + work
                    while perf() < end:
                        pass
                s.sendall(b"\x40\x02" + mid)
                got += 1
    print("END %d" % mono(), flush=True)
    s.sendall(DISCONNECT)
    return dict(received=got, work_us=a.get("work_us", 0))


def role_probe(a):
    """A client that publishes to a topic it is subscribed to and measures the time to get its own message back."""
    signal.signal(signal.SIGTERM, _term)
    s, p = do_connect(a["port"], a["cid"], True, 600)
    s.sendall(subscribe(1, [a["topic"]], 0))
    expect(s, p, 9)
    pkt = publish(a["topic"], b"p" * 16, 0)
    samples = array.array("q")           # pairs: send time, round trip
    print("READY", flush=True)
    gap = a.get("gap_us", 1000) / 1e6
    while not STOP:
        t0 = mono()
        s.sendall(pkt)
        got = False
        while not got and not STOP:
            r, _, _ = select.select([s], [], [], 2.0)
            if not r:
                break
            for t, f, b in p.feed(s.recv(65536)):
                if t == 3:
                    got = True
        samples.append(t0)
        samples.append(mono() - t0)
        time.sleep(gap)
    if a.get("samples_file"):
        samples.tofile(open(a["samples_file"], "wb"))
    return dict(samples=len(samples) // 2)


def role_connprops(a):
    """MQTT v5 CONNECT with `props` user properties, `n` times; time from sending the CONNECT to the CONNACK."""
    props = user_property("key", "value") * a["props"]            # 13 bytes each, as in the upstream test
    out = []
    for i in range(a["n"]):
        s = open_sock(a["port"])
        p = Parser()
        t0 = mono()
        s.sendall(connect("cp-%d-%d" % (os.getpid(), i), True, 60, True, props))
        expect(s, p, 2, 120)
        out.append(mono() - t0)
        s.close()
    r = summarize(out)
    r["props"] = a["props"]
    r["connect_ms"] = [round(x / 1e6, 2) for x in out]
    return r


ROLES = {k[5:]: v for k, v in globals().items() if k.startswith("role_")}

if __name__ == "__main__":
    role = sys.argv[1]
    args = json.load(open(sys.argv[2][1:])) if sys.argv[2].startswith("@") else json.loads(sys.argv[2])
    res = ROLES[role](args)
    ru = resource.getrusage(resource.RUSAGE_SELF)
    res.update(role=role, cpu_s=round(ru.ru_utime + ru.ru_stime, 2), peak_rss_mb=round(ru.ru_maxrss / 1024.0, 1))
    print(json.dumps(res), flush=True)
