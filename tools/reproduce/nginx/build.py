#!/usr/bin/env python3
"""Build nginx at one commit for a reproduction, in a git worktree of the clone, with the flags every parent/fix pair
shares: clang (19 from Nix, the host's otherwise), -O2 -g -fno-omit-frame-pointer, no PCRE/zlib/crypt dependent modules,
nice 10, J jobs (default 16). The compiler and tools come from tools/reproduce/inenv.sh: Nix when nix-shell is installed,
the host's otherwise (CLIFF_TOOLCHAIN=host or nix chooses).

    build.py plain DEST COMMIT                       worktree DEST at COMMIT, configured and built
    build.py instr PLAIN_DEST INSTR_DEST FILE[=SED]  copy of a plain build whose FILE (a src/ path) is compiled with
                                                     -finstrument-functions and linked with calls_shim.c.  SED is
                                                     OLD=>NEW text replaced once in FILE (the one-line block counter).
"""
import os
import os, re, shutil, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
INENV = os.path.join(HERE, "..", "inenv.sh")
JOBS = int(os.environ.get("J", 16))
REPO = os.environ.get("NGX_REPO", os.path.expanduser(os.environ.get("CLIFF_DATA", "~/.cache/cliffhunter-bugs")) + "/src/nginx")
PKGS = "llvmPackages_19.clang llvmPackages_19.llvm gnumake perl"
CCOPT = ("-O2 -g -fno-omit-frame-pointer -Wno-error -Wno-error=implicit-function-declaration "
         "-Wno-error=implicit-int -Wno-error=int-conversion")
MODS = "--without-http_rewrite_module --without-http_gzip_module --without-http_auth_basic_module"

def nix(cmd, log):
    r = subprocess.run([INENV, PKGS, cmd + f" > {log} 2>&1"])
    if r.returncode: sys.exit(f"build step failed (see {log}): {cmd[:100]}")

def plain(dest, commit):
    if not os.path.isdir(dest):
        subprocess.check_call(["git", "-C", REPO, "worktree", "add", "--detach", dest, commit])
    if os.path.exists(f"{dest}/objs/nginx"): return
    nix(f"cd {dest} && auto/configure --with-cc=clang --with-cc-opt='{CCOPT}' {MODS}", f"{dest}/configure.log")
    nix(f"cd {dest} && nice -n 10 make -j{JOBS}", f"{dest}/make.log")

def instr(src, dest, specs):
    if os.path.exists(dest): shutil.rmtree(dest)
    shutil.copytree(src, dest, symlinks=True)
    if os.path.exists(f"{dest}/.git"): os.remove(f"{dest}/.git")
    mk = open(f"{dest}/objs/Makefile").read()
    done = set()
    for spec in specs:
        f, _, sed = spec.partition("=")
        if sed:
            old, _, new = sed.partition("=>")
            t = open(f"{dest}/{f}").read()
            if old not in t: sys.exit(f"{f}: '{old}' not found")
            open(f"{dest}/{f}", "w").write(t.replace(old, new, 1))
        if f in done: continue
        done.add(f)
        obj = "objs/" + f[:-2] + ".o"
        i = mk.index(obj + ":")
        j = mk.index("$(CC) -c $(CFLAGS)", i)
        mk = mk[:j] + "$(CC) -c $(CFLAGS) -finstrument-functions-after-inlining" + mk[j + len("$(CC) -c $(CFLAGS)"):]
    mk = mk.replace("$(LINK) -o objs/nginx \\", "$(LINK) -o objs/nginx objs/calls_shim.o \\", 1)
    open(f"{dest}/objs/Makefile", "w").write(mk)
    nix(f"cd {dest} && clang -O2 -g -fno-omit-frame-pointer -c {HERE}/calls_shim.c -o objs/calls_shim.o && "
        f"touch {' '.join(sorted(done))} && nice -n 10 make -j{JOBS}", f"{dest}/make-instr.log")

if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "plain": plain(a[1], a[2])
    elif a[0] == "instr": instr(a[1], a[2], a[3:])
    else: sys.exit(__doc__)
