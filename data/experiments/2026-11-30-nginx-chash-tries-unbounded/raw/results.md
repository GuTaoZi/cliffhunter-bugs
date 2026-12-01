mode alldown
| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | peak RSS worker MB (max / sum) | non-2xx |
|---|---|---|---|---|---|---|---|---|---|
| parent | 3 | 2,859 (sd 71) | 20,343 (sd 1,232) | 87,593 (sd 18,880) | 120,624 (sd 45,778) | 114.0 | 2.654 | 7.3 / 58.3 | 128881 |
| fix | 3 | 660,759 (sd 656) | 75 (sd 0) | 119 (sd 2) | 19,730 (sd 25,139) | 71.9 | 0.007 | 7.3 / 58.3 | 29931942 |
load average before runs: 5.94 to 7.22

mode mixed
| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | peak RSS worker MB (max / sum) | non-2xx |
|---|---|---|---|---|---|---|---|---|---|
| parent | 3 | 227,907 (sd 148) | 270 (sd 0) | 496 (sd 1) | 2,428 (sd 1,304) | 102.1 | 0.030 | 7.5 / 59.2 | 0 |
| fix | 3 | 243,591 (sd 708) | 258 (sd 1) | 336 (sd 8) | 2,630 (sd 1,572) | 44.0 | 0.012 | 7.5 / 59.0 | 0 |
load average before runs: 4.10 to 8.57

mode mixed500
| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | peak RSS worker MB (max / sum) | non-2xx |
|---|---|---|---|---|---|---|---|---|---|
| parent | 3 | 63,974 (sd 175) | 961 (sd 4) | 2,129 (sd 39) | 5,085 (sd 372) | 113.8 | 0.118 | 23.1 / 184.3 | 0 |
| fix | 3 | 244,338 (sd 534) | 257 (sd 0) | 329 (sd 2) | 2,618 (sd 1,846) | 44.2 | 0.012 | 23.1 / 184.1 | 0 |
load average before runs: 7.40 to 8.15

mode typical
| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | peak RSS worker MB (max / sum) | non-2xx |
|---|---|---|---|---|---|---|---|---|---|
| parent | 3 | 242,034 (sd 179) | 259 (sd 0) | 394 (sd 6) | 1,572 (sd 42) | 42.4 | 0.012 | 3.7 / 28.1 | 0 |
| fix | 3 | 242,151 (sd 245) | 259 (sd 0) | 394 (sd 11) | 1,882 (sd 349) | 42.4 | 0.012 | 3.7 / 28.2 | 0 |
load average before runs: 4.62 to 8.27
