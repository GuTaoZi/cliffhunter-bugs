# memcached autocrawl on Twitter's production cache traces — in Twitter's production cache traces the trigger holds in every measured minute in 16 of 41 stable clusters (23% of the requests); there 1.6.45 walks 466-514 times an hour and #1337 53-54

A follow-up to memcached#1336. A maintainer asked whether the zero wait was hit by a real user and
what the workload is; our reproductions used constructed workloads. This run asks the same question of public
production cache traces: how often does the trigger condition hold, and how many walks per hour (and items checked
per hour) would stock memcached 1.6.45 and PR #1337 do on these request streams? Run on 2026-11-24.

**Answer.** The condition is common in real production request streams. These streams are Twemcache's, so this says
what memcached would do with them, not that a memcached user reported it. We replayed the first 48 hours (or the whole
week) of each of Twitter's 54 production cache clusters into a model of one memcached 1.6.45 instance. 41 clusters'
populations stabilize within the window. In 16 of them, more than 1% of the live TTL'd items have under a minute left
in every measured minute: 22.7% of the traces' requests. The stationary model puts 2 of the other 13 clusters (4 and
5) there too, 28.1% of the requests with them.

What the workload is: a steady write rate with TTLs of 30 s to about an hour, on small populations:
- the TTLs: 30 s (cluster 15); 1 min (31, 32, 35, 38, 39); 4-5 min (1, 12, 13); 2 min with 45 min (23); 15-20 min
  (50); 1 h with 12 h (16); 1-2 h (29); and mixes of 1 min to 6 h (26, 37, 42);
- 3.3k to 2.1M live items per instance;
- in the paper's categories, 11 computation caches, 4 transient-item caches and 1 storage cache.

In those 16 clusters:
- **Walks.** 1.6.45 walks the LRU 466-514 times an hour (every 7 s plus the walk) and #1337 53-54 times (every
  67 s plus the walk).
- **Items checked.** 8.7-9.6x as many with 1.6.45, counting live items only. Counting also the expired items left in
  the LRU (an upper bound) it is 3.7-9.5x.
- **Cost.** At 2M items/s the stock crawler is busy at most 14% of a core (cluster 29, 2.1M items), and under 7% in
  the other 15.

Elsewhere #1337 changes less. For TTLs of hours to days it saves 1.0-5.2x of the walks. With TTLs of 5-30 days a
second branch, which #1337 does not touch, decides the schedule; in cluster 11 it leaves 1.6.45 walking 300 times an
hour.

## Results

One LRU per instance, steady start, R = 2.0M items/s; walks and items checked per hour average the hours after the
warm-up and after the steady start's first hour. "(n/s)": the cluster's TTLs outlast its window (not stable). In
those rows the values in parentheses are the last 6 h of the window from the cold start, and the regime is the
stationary model's. The regime is the most common target bucket over the measured minutes:
- `x=0`: the trigger; the stock wait goes to 0.
- `x=k`: the first bucket passing 1% is k minutes out; the stock wait alternates `60(k-1)` and `60k` s, #1337 holds
  `60(k+1)`.
- "sum never passes 1%": the wait does not move.

Per class: each slab class as its own LRU. "Items in triggered classes" is the share of live items in classes whose
own trigger holds; walks per hour are summed over classes. Items per hour are 1.6.45 over #1337, counting live items;
live plus expired-not-yet-reclaimed.

| cluster | window | warm-up | live TTL'd items (one instance) | live-weighted mean TTL | top TTLs by live items | minutes with the trigger | median share under 60 s | regime | walks/h stock | walks/h #1337 | items/h stock/#1337 (live; with expired) | per class: items in triggered classes | per class: walks/h stock / #1337 | per class: items/h stock/#1337 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 48 h | 14min | 4.5e+03 | 4min | 4min 100% | 100% | 24.87% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 8.5x | 100% | 2914 / 337 | 9.6x; 8.5x |
| 2 | 168 h | 4d | 1.17e+06 | 3.4d | 4d 69%, 2d 31%, 6h 0% | 0% | 0.02% | x=50 | 1.3 | 1.3 | 1.0x; 1.0x | 0% | 28 / 27 | 1.0x; 1.0x |
| 3 | 168 h | 7d (n/s) | 2.59e+06 | 7d | 7d 100% | (0%) | (0.00%; model 0.010%) | model: sum never passes 1% | (1.0) | (1.0) | - | 0% | - | - |
| 4 | 48 h | 2d (n/s) | 2.69e+05 | 17h | 1d 75%, 1h 10%, 4h 9% | (100%) | (2.20%; model 2.374%) | model: x=0 | (514.3) | (53.8) | - | 32% | - | - |
| 5 | 48 h | 7d (n/s) | 6.51e+04 | 3.3d | 7d 60%, 5min 17%, 5s 15% | (100%) | (32.24%; model 15.604%) | model: x=0 | (514.3) | (53.8) | - | 100% | - | - |
| 6 | 48 h | 2d (n/s) | 1.11e+06 | 1.7d | 1.9d 13%, 1.9d 12%, 1.8d 10% | (0%) | (0.75%; model 0.785%) | model: x=1 | (97.3) | (28.3) | - | 7% | - | - |
| 7 | 48 h | 2.2h | 5.08e+05 | 1.8h | 1.8h 13%, 1.8h 11%, 2h 11% | 21% | 0.92% | x=1 | 172.5 | 33.1 | 5.2x; 5.2x | 22% | 1005 / 240 | 5.2x; 5.1x |
| 8 | 48 h | 33min | 6.48e+04 | 23min | 23min 100%, 23min 0% | 3% | 0.76% | x=1 | 102.6 | 28.9 | 3.5x; 3.5x | 34% | 4808 / 689 | 6.8x; 6.7x |
| 9 | 48 h | 2.2h | 4.64e+05 | 1.9h | 2h 83%, 2h 1%, 1.9h 1% | 1% | 0.88% | x=1 | 102.4 | 28.7 | 3.6x; 3.5x | 2% | 844 / 234 | 3.6x; 3.6x |
| 10 | 168 h | 2.2h | 4.05e+05 | 2h | 2h 100% | 17% | 0.81% | x=1 | 157.8 | 32.1 | 4.7x; 4.6x | 13% | 433 / 94 | 4.7x; 4.6x |
| 11 | 168 h | 5d | 1.11e+07 | 5d | 5d 100%, 20s 0% | 0% | 0.00% | sum never passes 1% | 300.0 | 50.0 | 6.0x; 6.0x | 0% | 50 / 58 | 0.8x; 0.8x |
| 12 | 48 h | 15min | 5.18e+05 | 5min | 5min 98%, 5min 2% | 100% | 20.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 8.0x | 100% | 11975 / 1302 | 9.6x; 8.0x |
| 13 | 48 h | 15min | 1.26e+05 | 5min | 5min 97%, 5min 3% | 100% | 20.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 8.0x | 100% | 12460 / 1339 | 9.6x; 8.0x |
| 14 | 48 h | 1d | 5.83e+06 | 1d | 1d 100% | 0% | 0.05% | x=18 | 3.5 | 3.3 | 1.1x; 1.1x | 0% | 62 / 57 | 1.1x; 1.1x |
| 15 | 48 h | 11min | 1.26e+05 | 30s | 30s 100%, 31s 0%, 29s 0% | 100% | 100.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 3.7x | 100% | 1543 / 161 | 9.6x; 3.7x |
| 16 | 48 h | 12h | 9.34e+05 | 2.3h | 1h 87%, 12h 13%, 12h 0% | 100% | 1.21% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 9.5x | 76% | 1876 / 290 | 8.8x; 8.7x |
| 17 | 168 h | 5d | 1.88e+06 | 5d | 5d 100% | 0% | 0.00% | sum never passes 1% | 1.0 | 1.0 | 1.0x; 1.0x | 0% | 14 / 14 | 1.0x; 1.0x |
| 18 | 48 h | 5d (n/s) | 2.2e+06 | 19h | 12h 93%, 5d 7%, 12h 0% | (0%) | (0.05%; model 0.048%) | model: x=20 | (3.2) | (3.0) | - | 0% | - | - |
| 19 | 48 h | 8.1h | 9.45e+06 | 7.2h | 7.4h 12%, 7.2h 10%, 7.5h 10% | 0% | 0.22% | x=4 | 17.6 | 12.1 | 1.5x; 1.4x | 0% | 86 / 58 | 1.5x; 1.5x |
| 20 | 168 h | 5d | 3.21e+07 | 5d | 5d 100%, 20s 0% | 0% | 0.01% | sum never passes 1% | 11.1 | 11.1 | 1.0x; 1.0x | 0% | 20 / 20 | 1.0x; 1.0x |
| 21 | 48 h | 2.4h | 5.86e+06 | 2.2h | 2.2h 98%, 15min 2%, 10s 0% | 29% | 0.93% | x=1 | 146.4 | 32.8 | 4.4x; 4.4x | 29% | 146 / 33 | 4.4x; 4.4x |
| 22 | 48 h | 1d | 1.13e+07 | 24h | 1d 100%, 1h 0%, 3h 0% | 0% | 0.09% | x=11 | 6.0 | 5.3 | 1.1x; 1.1x | 0% | 166 / 65 | 1.2x; 1.2x |
| 23 | 48 h | 55min | 1.36e+05 | 5.5min | 2min 86%, 45min 14%, 5s 0% | 100% | 45.30% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 6.7x | 100% | 10245 / 1116 | 9.6x; 6.7x |
| 24 | 48 h | 30d (n/s) | 1.87e+06 | 14d | 14d 93%, 30d 4%, 1d 2% | (0%) | (0.01%; model 0.006%) | model: sum never passes 1% | (2.5) | (2.5) | - | 0% | - | - |
| 25 | 48 h | 30d (n/s) | 2.16e+06 | 30d | 30d 97%, 21d 3%, 1d 0% | (0%) | (0.00%; model 0.003%) | model: sum never passes 1% | (52.8) | (52.8) | - | 0% | - | - |
| 26 | 168 h | 4.2h | 9.96e+03 | 1.9h | 4h 20%, 3.3h 17%, 1min 12% | 100% | 19.23% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 8.8x | 99% | 11752 / 1337 | 9.5x; 8.8x |
| 27 | 48 h | 6505d (n/s) | 4.82e+07 | 2614d | 1d 44%, 6505d 43%, 4h 5% | (0%) | (0.10%; model 0.000%) | model: sum never passes 1% | (6.3) | (5.5) | - | 0% | - | - |
| 28 | 48 h | 1.3d | 3.31e+06 | 1.1d | 1.2d 84%, 3h 16%, 1h 0% | 0% | 0.10% | x=9 | 6.5 | 5.6 | 1.1x; 1.1x | 0% | 130 / 68 | 1.6x; 1.6x |
| 29 | 48 h | 2.2h | 2.09e+06 | 1.3h | 1h 75%, 2h 25% | 100% | 1.33% | under-a-minute (x=0) | 466.3 | 53.1 | 8.7x; 8.6x | 91% | 10550 / 1266 | 9.2x; 9.1x |
| 30 | 48 h | 12h | 7.11e+05 | 11h | 12h 53%, 12h 6%, 11h 6% | 0% | 0.14% | x=6 | 10.0 | 8.0 | 1.3x; 1.2x | 0% | 135 / 109 | 1.2x; 1.2x |
| 31 | 48 h | 11min | 6.86e+04 | 1min | 1min 100%, 1min 0%, 59s 0% | 100% | 100.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 5.0x | 100% | 515 / 54 | 9.6x; 5.0x |
| 32 | 48 h | 11min | 2.15e+05 | 1min | 1min 100%, 1min 0%, 59s 0% | 100% | 100.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 5.0x | 100% | 1508 / 160 | 9.6x; 5.0x |
| 33 | 48 h | 12h | 1.5e+06 | 11h | 12h 11%, 11h 10%, 12h 10% | 0% | 0.10% | x=9 | 6.7 | 5.7 | 1.2x; 1.2x | 0% | 151 / 129 | 1.2x; 1.2x |
| 34 | 48 h | 23h | 3.86e+06 | 11h | 12h 9%, 11h 8%, 11h 8% | 0% | 0.15% | x=6 | 10.2 | 8.1 | 1.3x; 1.3x | 0% | 679 / 445 | 1.3x; 1.3x |
| 35 | 48 h | 11min | 3.31e+03 | 1min | 1min 100% | 100% | 100.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 5.0x | 100% | 9322 / 976 | 9.6x; 5.0x |
| 36 | 48 h | 30d (n/s) | 1.45e+07 | 30d | 30d 100% | (0%) | (0.00%; model 0.002%) | model: sum never passes 1% | (1.0) | (1.0) | - | 0% | - | - |
| 37 | 48 h | 2.2h | 9.91e+04 | 1.4h | 2h 69%, 20s 15%, 5min 12% | 100% | 17.13% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 7.3x | 100% | 14641 / 1554 | 9.6x; 7.3x |
| 38 | 48 h | 11min | 6.88e+04 | 1min | 1min 100%, 1min 0%, 59s 0% | 100% | 100.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 5.0x | 100% | 8188 / 859 | 9.6x; 5.0x |
| 39 | 48 h | 11min | 6.91e+04 | 1min | 1min 100%, 59s 0%, 1min 0% | 100% | 100.00% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 5.0x | 100% | 3087 / 324 | 9.6x; 5.0x |
| 40 | 48 h | 1d | 9.76e+06 | 8.7h | 8h 96%, 1d 4% | 0% | 0.17% | x=5 | 10.7 | 8.5 | 1.3x; 1.3x | 0% | 85 / 74 | 1.3x; 1.3x |
| 41 | 48 h | 1d | 8.11e+06 | 8.7h | 8h 96%, 1d 4% | 0% | 0.17% | x=5 | 10.9 | 8.5 | 1.3x; 1.3x | 0% | 88 / 76 | 1.3x; 1.3x |
| 42 | 48 h | 6.2h | 1.39e+05 | 2.8h | 6h 50%, 10min 44%, 5min 5% | 100% | 6.18% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 9.1x | 76% | 8507 / 1002 | 9.0x; 8.4x |
| 43 | 48 h | 8.2h | 1.51e+07 | 8h | 8h 100% | 0% | 0.17% | x=5 | 11.2 | 8.7 | 1.3x; 1.3x | 0% | 90 / 78 | 1.3x; 1.3x |
| 44 | 48 h | 30d (n/s) | 5.15e+06 | 30d | 30d 100% | (0%) | (0.00%; model 0.002%) | model: sum never passes 1% | (1.0) | (1.0) | - | 0% | - | - |
| 45 | 168 h | 15d (n/s) | 1.56e+07 | 15d | 15d 100% | (0%) | (0.00%; model 0.005%) | model: sum never passes 1% | (1.0) | (1.0) | - | 0% | - | - |
| 46 | 48 h | 12h | 1.98e+07 | 11h | 12h 90%, 1h 10% | 0% | 0.31% | x=3 | 25.7 | 15.5 | 1.7x; 1.6x | 0% | 121 / 90 | 1.8x; 1.8x |
| 47 | 168 h | 2d | 7.55e+05 | 2d | 2d 100% | 0% | 0.03% | x=30 | 2.1 | 2.0 | 1.1x; 1.1x | 0% | 27 / 26 | 1.1x; 1.1x |
| 48 | 48 h | 1d | 2.48e+07 | 1d | 1d 100% | 0% | 0.06% | x=15 | 4.0 | 3.6 | 1.1x; 1.1x | 0% | 70 / 63 | 1.1x; 1.1x |
| 49 | 48 h | 1d | 3.51e+05 | 1d | 1d 100% | 0% | 0.02% | x=52 | 1.0 | 1.0 | 1.0x; 1.0x | 0% | 42 / 40 | 1.0x; 1.0x |
| 50 | 165 h | 30min | 4.78e+04 | 17min | 15min 59%, 20min 37%, 20min 4% | 100% | 4.87% | under-a-minute (x=0) | 514.3 | 53.7 | 9.6x; 9.1x | 100% | 12298 / 1313 | 9.6x; 9.1x |
| 51 | 168 h | 2d | 7.56e+05 | 2d | 2d 100%, 2d 0% | 0% | 0.02% | x=47 | 1.3 | 1.3 | 1.1x; 1.0x | 0% | 11 / 11 | 1.0x; 1.0x |
| 52 | 48 h | 14d (n/s) | 2.87e+07 | 7.8d | 14d 54%, 1d 45%, 12h 1% | (0%) | (0.02%; model 0.009%) | model: sum never passes 1% | (1.3) | (1.3) | - | 0% | - | - |
| 53 | 51 h | 30d (n/s) | 2.77e+06 | 29d | 30d 93%, 21d 7% | (0%) | (0.00%; model 0.002%) | model: sum never passes 1% | (1.0) | (1.0) | - | 0% | - | - |
| 54 | 48 h | 12h | 9.03e+04 | 3.7h | 3.9h 11%, 3.8h 10%, 3.8h 10% | 0% | 0.43% | x=2 | 48.6 | 21.1 | 2.3x; 2.2x | 0% | 363 / 182 | 2.3x; 2.2x |

**Summary across clusters** (`raw/summary.json`):
- **Trigger most of the time** (over 50% of minutes): 16 of the 41 stable clusters, 22.7% of the traces' requests.
  Requests are estimated for the week from each window. With clusters 4 and 5 (not stable; the stationary model and
  the window both say the trigger holds) it is 18 clusters and 28.1%. In 5 more stable clusters the trigger holds
  in 1-29% of minutes (7, 8, 9, 10, 21; TTLs of 23 min to 2.2 h; 5.8% of requests).
- **Per slab class** the trigger reaches further. In 7 clusters outside the 16, 2-34% of the live items sit in
  classes whose own trigger holds (4, 6, 7, 8, 9, 10, 21). Summed over classes, 1.6.45 checks 3.6-6.8x the items #1337
  does in 7, 8, 9, 10 and 21.
- **TTLs of 23 min to 4 days** (22 stable clusters at `x >= 1`, and 6 and 18 by the model; 43.7% of requests). The
  stock wait alternates between `60(x-1)` and `60x` s, while #1337's holds at `60(x+1)` s. 1.6.45 over #1337, walks: 1.0-5.2x,
  median 1.3x. The gap is largest for TTLs near 2 h (clusters 7, 9, 10, 21: 102-173 walks/h against 29-33).
- **TTLs mostly of 5-30 days** (12 clusters: 3, 11, 17, 20, 24, 25, 27, 36, 44, 45, 52, 53; 28.3% of requests; 10 of them
  storage caches). Under 1% of the items with a TTL are due within the hour, so the running sum never passes 1%; the
  wait never moves and keeps whatever its history left. That is the second zero-wait path in #1336, which #1337 does
  not change.
  - From a cold start 7 of them sit at about 1 walk an hour in both versions, and 4 more at 2.5-53 an hour, the same
    or nearly the same in both.
  - Cluster 11 is the exception: 5-day TTLs plus a few 20 s items. At start-up the short items drive the stock wait
    to 0 and #1337's to 60, and both stay there. 1.6.45 then walks 300 times an hour, 11.2M items a walk, 47% of a
    core at 2M items/s. #1337 walks 50 times an hour, 8% of a core.
  - In cluster 20 both froze at the same wait, so the outcome is history, not the fix.
- **Walks per hour** (41 stable clusters, one LRU, steady start, R = 2.0M items/s):

| walks per hour | under 2 | 2-10 | 10-50 | 50-200 | 200-400 | 400 or more | median | mean |
|---|---|---|---|---|---|---|---|---|
| 1.6.45 (clusters) | 4 | 7 | 8 | 5 | 1 | 16 | 103 | 228 |
| #1337 (clusters) | 4 | 11 | 9 | 17 | 0 | 0 | 29 | 29 |

  1.6.45 over #1337, per cluster: walks 1.0-9.6x (median 3.6x); items checked 1.0-9.6x counting live items, 1.0-9.5x
  with expired items (medians 3.6x and 3.5x). Per slab class, summed over classes, the median is 433 walks/h
  against 129.

## Data

**Twitter's cache traces** (github.com/twitter/cache-trace; Juncheng Yang, Yao Yue, Rashmi Vinayak, "A large scale
analysis of hundreds of in-memory cache clusters at Twitter", OSDI 2020). 54 Twemcache clusters, March 2020, one week
each. Each cluster's trace holds every request to two of its instances: the paper (section 3.1) says the traces are
unsampled and "barring cache failures, the two instances have no overlapping keys". Each row is
`timestamp,anonymized key,key size,value size,client id,operation,TTL`, with the timestamp in seconds from 0 and the
TTL in seconds (0 for requests that are not writes). The README licenses the data and documentation under CC-BY 4.0,
which allows research use with attribution. We streamed the traces from CMU PDL
(`https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source/clusterN.sort.zst`: one time-sorted zstd file
per cluster, 1.0-111 GB, 1,981 GB in all; SNIA IOTTA hosts a copy). Nothing of the traces is stored: each file goes
through `curl | zstd -dc | ttlpop` once, and we stop reading at the end of the window.

What the data showed about TTLs, from probes of seven clusters and the runs: stores (set, add, replace, cas) always
carry a TTL; TTLs jitter by plus or minus 1 s around the configured values (29/30/31); incr, decr, delete and get
carry 0; append and prepend carry a TTL, which memcached ignores.

**Other public traces with TTLs.** Meta's CacheLib key-value cache trace `kvcache/202401`
(`s3://cachelib-workload-sharing/pub/kvcache/202401/`, five CSV files of about 10.4 GB): 5 days of one cluster of
8,000 hosts, at a traffic factor of 1/125 of one host. Its columns are
`op_time,key,key_size,op,op_count,size,cache_hits,ttl,usecase,sub_usecase`; SET and SET_LEASE rows carry TTLs in
seconds (240 s to 2 days in the first 1,000 rows). We did not analyze it. The older `kvcache/202206` trace has no TTL
column (`key,op,size,op_count,key_size`).

## Method

**Population** (`ttlpop.cc`). One memcached 1.6.45 server with default options and unbounded memory, serving one of
the trace's two instances. We keep the keys whose 64-bit hash has its top bit clear: a random half, which matches the
two instances' disjoint key sets in distribution. The model follows memcached's semantics:
- `set` always stores. `add` stores when the key is not live. `replace` and `cas` store when the key is live or was
  never seen in the window (it may predate the window).
- `append`, `prepend`, `incr` and `decr` keep the old expiry. `delete` unlinks the item.
- A store sets the expiry to timestamp + TTL. A get never extends a TTL.
- An item is live while expiry >= current time, as in memcached. An access or a store to an expired item unlinks it
  (lazy expiry).
- Slab class: from the item size, key + value + 59 bytes (48-byte header, 8-byte CAS, key NUL, CRLF; the trace has no
  client flags), with 1.6.45's default classes (96 bytes, factor 1.25, 8-byte aligned, 512 KB at most).

Live items are kept in an expiry calendar (a count per expiry second, for the instance and per slab class). This gives
the crawler's histogram (`histo[x]` = live items with `60x` to `60x+59` s left, `crawler.c:247-257`) exactly at any
second.

**Snapshots.** Once a minute: live TTL'd items, the share with under 60 s left, the live-weighted mean TTL, and the
trigger, `histo[0] > live/100 + 1`. That last test is the C code's check at `x = 0` with `low_watermark =
possible_reclaims / 100 + 1`. A snapshot also records the stock rule's target bucket: the first `x` whose running sum
passes the watermark, or none. The same is recorded per slab class: the items in classes whose own trigger holds.

**Warm-up**, per cluster. We take the TTL below which 99% of the window's TTL-seconds fall (the sum over stores of the
TTL; this is the share of the stable population each TTL would hold if nothing were overwritten) and add 10 minutes.
A cluster is stable when that leaves at least 6 hours of the window to measure. Windows: the first 48 hours, or the
whole week for the 12 clusters whose TTLs are 1.2-6 days (a week can stabilize them) or whose files are under 5 GB.

**Schedule replay** (in `ttlpop`, online, per LRU; `simsched_series.py` replays the same arithmetic from the
per-minute histograms as a check):
- A walk starting at tick `s` checks `N` items and takes `D = N / R` seconds.
- `R` = 2.0M items/s. A single-class calibration run measured 14 walks of 28.8M items in 300 s at `next_run=5`, so about 14 s a walk. We also ran
  0.5M items/s as a check.
- The histogram is taken at `s + floor(D/2)` (items are visited over the walk). The check runs on the first tick after
  the walk ends, `t_c = floor(s + D) + 1`. The next walk starts on the first tick with `current_time > t_c + wait + 5`
  (`items.c:1494` and `1522`), that is at `t_c + wait + 6`. Sub-second walks therefore repeat every `wait + 7` s, as
  in #1336's logs (7 s on 1.6.45, 67 s with the fix). `repro/simsched.py` used `t + D + wait + 5`.
- The wait is updated exactly as in the two versions of `lru_maintainer_crawler_check()`. Stock: toward `60x`, and it
  steps down only while `>= 60`. #1337: toward `60(x+1)`, held at the target. Both keep the
  `available_reclaims == 0` branch (+60) and the 3600 s cap. When the running sum never passes 1% but is not 0, the
  wait does not move.
- Items checked: the live items, plus the expired items still in the LRU since that schedule's last walk. An access or
  a store of the key unlinks such an item. The maintainer's tail pulls are not modeled, so the count with expired
  items is an upper bound and the live-only count a lower bound.
- Two LRU models. The whole instance as one LRU, and one LRU per slab class, each with its own wait and
  `D = N_class / R` (classes walked independently).
- Two starts. A cold start with the trace (memcached's initial state: wait 0, first walk at once). Steady starts at
  1, 3, 6, 12, 24, 36 h (and 48-144 h in week windows), each with the wait set to its target for the histogram at that
  moment: stock `60x`; #1337 `60(x+1)`; 3600 if nothing is due within the hour. If the running sum never passes 1%,
  the wait keeps the cold-start schedule's value, since in that branch it never moves and so keeps its history.
  Walks per hour are averaged from an hour after the first steady start at or after the warm-up to the end of the
  window.

**Stationary model**, for every cluster, and the only estimate where the window is too short for the TTLs. From the
window's stores by TTL bin (rate `lambda_b`) and their survival to age `a` (`S_b`: Kaplan-Meier over overwrite and
delete, censored at the window end, flat beyond the last observed age), a population at equilibrium has
`N = sum_b lambda_b int_0^T_b S_b` and `histo[x] = sum_b lambda_b int_{T_b-60(x+1)}^{T_b-60x} S_b`. Its target
bucket gives walks per hour from the C arithmetic in closed form.

## Checks

- Synthetic traces (`scratch test/`), 1,000 sets/s of new keys:
  - TTL 120 s: 514 walks/h on 1.6.45 against 54 with #1337 (every 7 s against every 67 s, as in #1336's logs).
  - TTL 7200 s: 90 against 27.7, as derived by hand (the stock wait alternates 0 and 60 s; the fix holds 120 s).
  - 99.5% of stores with a 1e6 s TTL and 0.5% with 600 s: under 1% of items are due within the hour, so the wait stays
    at 0 in both versions (329 walks/h each, with D growing as the population does).
- The Python replay from the per-minute histograms agrees with the online replay. Cluster 10, cold start, hours
  30-47: 98.6 and 28.4 walks/h against 98.4 and 28.4.
- **The other instance.** Keeping the other half of the keys reproduces the numbers in all five clusters tried
  (10, 26, 45, 50, 53; `raw/instance-check-*`). For example, cluster 10: trigger in 17% of minutes, 0.81% under 60 s,
  157.8/32.1 against 158.9/32.2 walks/h.
- **The stationary model against the measured windows.** For all 41 stable clusters the model's regime gives the
  same trigger answer as the majority of measured minutes. No stable cluster's share under 60 s differs from the
  measured median by more than 30%.
- **Cold and steady starts** give the same walks per hour for stable clusters (median difference 0; at most 18%,
  cluster 48). The exception is the branch where the wait never moves, which keeps the cold start's value by
  construction.
- **Walk speed.** At 0.5M items/s instead of 2.0M, 1.6.45 still walks 336-514 times an hour in the 16 trigger
  clusters (the largest populations walk longer).
- **Trace integrity.** No transfer failed: every curl ended with its broken pipe (23) at the window end, or read the
  whole file. Two traces are shorter than our window: cluster 50 ends at 6.86 days, cluster 53 at 51 h.

## Limits

- **Twemcache, not memcached.** The traces come from Twemcache, which has no LRU crawler. This is what memcached
  1.6.45 with default options would do with the same request stream. Such deployments exist only to the extent that
  memcached users set TTLs like these.
- **Window and warm-up.** We used the first 48 h for 42 clusters and the whole week for 12, with a per-cluster
  warm-up of 14 min to 1.3 days. 13 clusters' TTLs outlast their window; for them the regime comes from the stationary
  model, which has no diurnal cycle.
- **One instance.** A random half of the keys stands for one of the two traced instances. Twitter's clusters run 20
  to thousands of instances, and the traced ones hold 3.3k-48M live TTL'd items here.
  - The trigger depends only on the TTL mix.
  - The cost scales with items: `D = N / R`, so at large N the stock period approaches `7 + D` s and #1337's
    `67 + D` s, and the ratio shrinks (the calibration run: 28.8M items, about 3x).
  - A memcached server holding a larger share of such a cluster's keys would check proportionally more items per walk.
- **LRUs.** We modeled one LRU per instance, or one per slab class with independent schedules and walk times. Two
  departures from memcached:
  - memcached 1.6 schedules HOT, WARM and COLD of each class separately. COLD holds the older items, so with one TTL
    its share under a minute is higher than its class's and HOT's lower; the trigger per sub-LRU can differ from
    ours.
  - LRUs walked in one crawl share the crawler thread.
- **Memory unbounded.** No evictions, so long-TTL items accumulate (48M in cluster 27). A real server's limit would
  evict some first, which lowers the denominator and so raises the share under a minute. The trigger clusters' TTLs
  are short and their populations small, so eviction would not remove them from the list.
- **TTL semantics.**
  - TTLs over 30 days are taken as relative times. memcached reads them as absolute Unix times: in cluster 27, 43% of
    the live items (92.7M stores) carry TTLs of about 6,505 days, which memcached would take as a time in 1987,
    expiring them at once.
  - `replace` and `cas` on keys not seen in the window count as stores (at most 100k, cluster 52).
- **Expired items.** The maintainer's tail pulls are not modeled. Items checked are given as bounds (live only;
  live plus expired items not yet reclaimed). With a single TTL the tail pulls reclaim most expired items first (the report's single-TTL run),
  so the live-only ratio is the closer one there.
- **Walk speed.** `R` comes from a single-class calibration run on this machine (Xeon 6521P); slower walks raise `D` and lower
  both walk counts.

## Resources

- **Downloads: 742.6 GB in all.**
  - 731.6 GB for the 54 runs (37% of the 1,981 GB of traces; the windows stop the streams).
  - 7.8 GB for the instance check.
  - 3.2 GB of probes and tests (`raw/probe-downloads.log`).
- **CPU.**
  - The pass: 21,722 CPU-seconds, about 6.0 core-hours (16,243 s user, 5,479 s system). By stage: ttlpop 12,562 s,
    zstd 7,414 s, curl 1,743 s.
  - Wall time 1 h 45 min (14:04-15:50, 8 clusters at a time). It was network-bound at about 116 MB/s from CMU;
    ttlpop used 20-35% of a core per stream.
  - The instance check took 308 CPU-seconds and the analysis 2.6 s.
- **Memory.** Peak RSS per process: ttlpop 4.2 GB (cluster 27), zstd 133 MB, curl 15 MB. The machine's available
  memory stayed at or above 112 of 125 GB (`raw/monitor.log`).
- **Disk.** Free disk stayed at 610-611 GB; no trace data was stored. Per-minute histograms and walk logs (120 MB)
  are not included here.

## Raw outputs (`raw/`)

- `table.md`, `clusters.csv`, `clusters.json` (per cluster, with resources and bytes) and `summary.json`.
- `runs/cN.{summary.json,hourly.csv,snap.csv}.gz` (snapshots trimmed to the columns `analyze.py` reads) and
  `runs/cN.{time,curl}` (stage CPU and peak RSS; bytes downloaded).
- `instance-check-*`, `plan*.txt`, `pass.time`, `monitor.log` and `probe-downloads.log`.
- `analyze.py` run on the gunzipped `runs/` reproduces `table.md` exactly. The resource columns come from the
  per-stage `time` files (`runs/cN.time`).

## Commands

```
cd experiments/reproductions/2026-11-24-memcached-autocrawl-traces
g++ -O2 -o ttlpop ttlpop.cc
# plan: "cluster end_seconds 48h|week est_GB" per line (raw/plan.txt)
TTLPOP=$PWD/ttlpop ./run_all.sh plan.txt OUT 8        # streams every cluster: curl | zstd -dc | ttlpop
python3 analyze.py OUT plan.txt stat2020Mar.md RAW    # per-cluster table, summary, clusters.csv/json
python3 simsched_series.py OUT/c10.snap.csv 2e6 108000  # replay from the per-minute histograms
```

`stat2020Mar.md` is `stat/2020Mar.md` of twitter/cache-trace (published per-cluster statistics, for reference).
