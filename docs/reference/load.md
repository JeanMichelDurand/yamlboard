---
title: "How many readers one replica holds"
description: "Measured load of one yamlboard replica: response times, CPU and memory from 1 to 60 readers, with and without the result cache, and the script that measures yours."
---

# How many readers one replica holds

On the machine below, one replica held **30 readers who each change the chart every 10 seconds** on average, about 3
changes a second: half the changes showed within 0.6 seconds, cached or not. Past that, waits grow fast. Count the
readers who click at the same moment, not those who have a page open: an open page that nobody touches asks for
nothing, unless its report refreshes itself.

- **For more readers, add replicas rather than CPUs.** A second CPU did not let a replica hold more readers. With
  results in the cache, 30 and 40 readers waited less on one CPU than on two, in three runs of three. The cause was
  not looked into.
- **The page costs more than its query here.** With every result in the cache, a replica on two CPUs still stopped near
  3.5 changes a second. A cache shared between replicas would not lift that limit.
- Memory grew little with the readers: 350 MiB with one, 384 MiB with 60. Your reports' results add to it.

## Results from the cache

The report has five periods to choose from, so after a few changes every result comes from the cache. "95 in 100" is
the time under which 95 changes of 100 were shown. Where three runs were made, the lowest and the highest are given.

One CPU:

| Readers | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|
| 10 | 1.0 | 0.19 s | 0.36 s | 19% | 353 MiB |
| 20 | 2.0 | 0.20 s | 0.37 s | 36% | 355 MiB |
| 30 (three runs) | 2.8 | 0.24 to 0.35 s | 0.60 to 1.05 s | 53 to 61% | 358 to 363 MiB |
| 40 (three runs) | 3.6 to 3.7 | 0.29 to 0.39 s | 0.80 to 1.16 s | 69 to 73% | 366 to 369 MiB |
| 50 | 4.4 | 0.46 s | 2.64 s | 81% | 376 MiB |
| 60 | 5.2 | 0.55 s | 2.29 s | 88% | 378 MiB |

Two CPUs (100% is one CPU):

| Readers | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|
| 1 | 0.1 | 0.23 s | 0.32 s | 3% | 350 MiB |
| 10 | 1.0 | 0.19 s | 0.33 s | 19% | 351 MiB |
| 20 | 2.0 | 0.26 s | 0.68 s | 44% | 355 MiB |
| 30 (three runs) | 2.8 | 0.34 to 0.45 s | 1.09 to 1.64 s | 63 to 65% | 362 to 365 MiB |
| 40 (three runs) | 3.3 to 3.5 | 0.53 to 0.83 s | 3.02 to 4.15 s | 77 to 83% | 369 to 376 MiB |
| 50 | 3.6 | 2.19 s | 7.72 s | 97% | 383 MiB |
| 60 | 3.4 | 5.66 s | 11.45 s | 101% | 384 MiB |

## Every change runs its query

With `--cache-ttl 0`, on a DuckDB table of 1,000,000 rows. DuckDB runs inside the replica, so the query uses the
replica's CPU; a database server would use its own, and add its own time.

| Readers | CPUs | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|---|
| 10 | 1 | 1.0 | 0.25 s | 0.51 s | 25% | 356 MiB |
| 20 | 1 | 2.0 | 0.36 s | 0.83 s | 50% | 363 MiB |
| 30 | 1 | 2.7 | 0.59 s | 2.82 s | 75% | 371 MiB |
| 40 | 1 | 3.2 | 1.50 s | 3.70 s | 93% | 381 MiB |
| 1 | 2 | 0.1 | 0.31 s | 0.34 s | 3% | 354 MiB |
| 10 | 2 | 1.0 | 0.32 s | 0.53 s | 35% | 358 MiB |
| 20 | 2 | 1.9 | 0.40 s | 0.80 s | 70% | 366 MiB |
| 30 | 2 | 2.7 | 0.61 s | 1.87 s | 100% | 373 MiB |
| 40 | 2 | 2.8 | 3.67 s | 5.55 s | 133% | 383 MiB |
| 50 | 2 | 3.2 | 4.79 s | 7.53 s | 131% | 386 MiB |
| 60 | 2 | 3.0 | 8.59 s | 11.90 s | 133% | 394 MiB |

## How it was measured

On 2026-12-30: yamlboard 1.10.0, Streamlit 1.64.0, DuckDB 1.5.6, Python 3.13.18, on a cloud virtual machine with 4 CPUs
(Intel Xeon, 2.60 GHz) and 15 GiB of memory.

- A new `yamlboard run` for each line, held to its CPUs; the simulated readers used the others.
- A reader opens the report, waits (10 seconds on average, at random), changes the period of the chart, waits for the
  page, and again. So a slow board also gets fewer changes.
- Two minutes are measured, once every reader has arrived. The time is from the change to the end of the page's update.
- A change counts only if the page shows the period asked for, with its chart. None failed.

The readers speak to the board by websocket, as a browser does, without drawing the page: add the browser's own time and
the network's. Not measured: dashboards, sign-in, exports, a database server, several replicas together, and a CPU limit
set by Kubernetes, which stops a replica for a moment where this test only kept it on its CPUs.

## Measure yours

From a checkout, on Linux:

```bash
uv run python tests/load/load.py --readers 10 20 30 40 --cpus 1 --duration 120
```

`--think` sets the seconds between two changes, `--rows` the size of the table, `--cache-ttl 0` turns the cache off.
