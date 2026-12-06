#!/usr/bin/env bash
# usage: TTLPOP=/path/ttlpop run_all.sh PLAN OUTDIR K
# PLAN lines: "cluster end_seconds kind(48h|week) est_GB"; runs K clusters at a time, logs memory and disk every 2 min.
set -u
plan=$1; out=$2; K=$3; here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"
( while true; do echo "$(date +%T) $(free -g | awk 'NR==2{print "mem_used_g",$3,"avail_g",$7}') $(df -BG / | awk 'NR==2{print "disk_free",$4}')" >> "$out/monitor.log"; sleep 120; done ) &
mon=$!
date +%s > "$out/start.txt"
awk '{print $1, $2, $3}' "$plan" | xargs -P "$K" -L 1 bash -c '
  c=$0; end=$1; kind=$2
  if [ "$kind" = week ]; then st=1,3,6,12,24,36,48,72,96,120,144; else st=1,3,6,12,24,36; fi
  "'"$here"'/run_cluster.sh" "$c" "$end" "'"$out"'" --half 0 --starts "$st"'
date +%s > "$out/end.txt"
kill $mon
