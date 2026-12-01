#!/usr/bin/env python3
"""Build the Mosquitto broker at one commit for a reproduction: a git worktree of the clone, the same flags for every
parent/fix pair (-O2 -g -fno-omit-frame-pointer, no TLS, docs, websockets, SRV, cJSON or plugins), nice 10, J jobs (default
16).  The compiler comes from tools/reproduce/inenv.sh: GCC from Nix when nix-shell is installed, the host's otherwise
(CLIFF_TOOLCHAIN=host or nix chooses).  Never `git clean` the clone: a worktree is removed with `git worktree remove`.

    build.py COMMIT [PATCH]    build COMMIT; with PATCH (a `git apply` patch, e.g. a timing shim from shim.py) build the
                               patched tree under another name.  Prints the path of the broker binary.

Layout: $CLIFF_DATA/build/mosquitto-<12-char sha>[+<patch name>]/ (the worktree, built in place; build.log, flags.txt).
"""
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
INENV = os.path.join(HERE, "..", "inenv.sh")
DATA = os.environ.get("CLIFF_DATA", os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs")))
REPO = DATA + "/src/mosquitto"
PKGS = "gcc gnumake pkg-config"
CFLAGS = "-O2 -g -fno-omit-frame-pointer -std=gnu11 -fcommon -Wno-error"
OPTS = ("WITH_TLS=no WITH_TLS_PSK=no WITH_DOCS=no WITH_WEBSOCKETS=no WITH_SRV=no WITH_CJSON=no WITH_PLUGINS=no "
        "WITH_SYSTEMD=no WITH_UUID=no WITH_ADNS=no WITH_STRIP=no WITH_STATIC_LIBRARIES=no WITH_SHARED_LIBRARIES=no "
        "WITH_APPS=no WITH_CLIENTS=no WITH_BRIDGE=yes WITH_PERSISTENCE=yes WITH_SYS_TREE=yes WITH_EPOLL=yes")


def sh(cmd, log):
    r = subprocess.run([INENV, PKGS, f"({cmd}) >> {log} 2>&1"])
    return r.returncode


def build(commit, patch=None, jobs=int(os.environ.get("J", 16))):
    sha = subprocess.check_output(["git", "-C", REPO, "rev-parse", commit + "^{commit}"], text=True).strip()
    name = "mosquitto-" + sha[:12]
    if patch:
        patch = os.path.realpath(patch)
        name += "+" + os.path.basename(patch).rsplit(".", 1)[0]
    dest = f"{DATA}/build/{name}"
    exe = f"{dest}/src/mosquitto"
    if os.path.exists(dest + "/build.ok"):
        return exe
    if not os.path.isdir(dest):
        subprocess.check_call(["git", "-C", REPO, "worktree", "add", "--detach", dest, sha])
    log = dest + "/build.log"
    if patch:
        subprocess.check_call(["git", "-C", dest, "apply", patch])
        open(dest + "/patch.txt", "w").write(hashlib.sha256(open(patch, "rb").read()).hexdigest() + "  " + patch + "\n")
    open(log, "a").write(f"commit={sha} date={subprocess.check_output(['date', '-Is'], text=True).strip()}\n")
    env = f"export CFLAGS='{CFLAGS}'"
    cmd = f"cd {dest} && {env} && gcc --version | head -1 && nice -n 10 make -j{jobs} -C src {OPTS} V=1 mosquitto"
    if sh(cmd, log):
        print(open(log).read()[-3000:], file=sys.stderr)
        sys.exit(f"build failed: {log}")
    open(dest + "/flags.txt", "w").write(f"CFLAGS={CFLAGS}\nOPTS={OPTS}\nnice 10, -j{jobs}\n")
    open(dest + "/build.ok", "w").close()
    return exe


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
