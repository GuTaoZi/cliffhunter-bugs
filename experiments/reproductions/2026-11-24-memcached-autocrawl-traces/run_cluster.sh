#!/usr/bin/env bash
# Stream one Twitter cluster trace from CMU PDL through zstd into ttlpop, keeping nothing of the trace on disk.
# usage: run_cluster.sh CLUSTER END_SECONDS OUTDIR [ttlpop args...]   (needs TTLPOP=/path/to/ttlpop)
# Writes OUTDIR/cCLUSTER.{snap.csv,hourly.csv,walks.csv,summary.json,log} and per-stage time/CPU/peak-RSS files.
set -u
c=$1; end=$2; out=$3; shift 3
url=https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source/cluster$c.sort.zst
mkdir -p "$out"; pre=$out/c$c
t0=$(date +%s)
/usr/bin/env time -f '%e %U %S %M' -o "$pre.time.curl" \
    curl -sS --speed-limit 200000 --speed-time 180 -w '%{stderr}bytes %{size_download} speed %{speed_download} http %{http_code}\n' "$url" 2> "$pre.curl.err" \
  | /usr/bin/env time -f '%e %U %S %M' -o "$pre.time.zstd" zstd -dc 2> "$pre.zstd.err" \
  | /usr/bin/env time -f '%e %U %S %M' -o "$pre.time.ttlpop" "$TTLPOP" --end "$end" --out "$pre" "$@" 2> "$pre.log"
echo "$c $end $(( $(date +%s) - t0 ))" >> "$out/done.txt"
