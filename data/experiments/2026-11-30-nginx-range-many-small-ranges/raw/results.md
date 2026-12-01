mode allranges
| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | response KB per request | peak RSS worker MB (max / sum) |
|---|---|---|---|---|---|---|---|---|---|
| parent | 3 | 1,492 (sd 13) | 38,033 (sd 3,375) | 76,982 (sd 11,410) | 78,166 (sd 11,684) | 71.6 | 3.175 | 62.8 | 4.1 / 29.1 |
| fix | 3 | 215,239 (sd 3,601) | 239 (sd 39) | 466 (sd 48) | 3,867 (sd 808) | 78.1 | 0.024 | 64.2 | 47.6 / 303.6 |
load average before runs: 5.60 to 10.05

mode mixed
| arm | runs | requests/s | p50 us | p99 us | max us | server CPU s per run | CPU ms per 1000 req | response KB per request | peak RSS worker MB (max / sum) |
|---|---|---|---|---|---|---|---|---|---|
| parent | 3 | 14,351 (sd 162) | 5,469 (sd 79) | 15,143 (sd 1,887) | 31,467 (sd 6,819) | 72.2 | 0.333 | 64.1 | 3.8 / 28.7 |
| fix | 3 | 215,439 (sd 9,002) | 252 (sd 25) | 466 (sd 8) | 2,069 (sd 931) | 61.0 | 0.019 | 64.2 | 8.3 / 48.4 |
load average before runs: 1.96 to 8.41
