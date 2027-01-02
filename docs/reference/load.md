---
title: "Load of one replica: how many readers it holds"
description: "Measured load of one yamlboard replica: response times, CPU and memory from 1 to 200 readers on a report, 1 to 80 on dashboards, and the scripts that measure yours."
---

# How many readers one replica holds

On the machine below, one replica on one CPU held **100 readers who each change the chart every 10 seconds** on average,
9 to 10 changes a second, with results in the cache: half the changes showed within 0.1 seconds, 95 in 100 within 0.4.
With a query for each change, it held 60. Past 150 readers from the cache, or 60 with a query, waits grow fast. Count the readers who click at the same moment,
not those who have a page open: an open page that nobody touches asks for nothing, unless its report refreshes itself.

- **On dashboards of ten charts, it held 60 readers** who each open another one every 10 seconds on average: 95 openings in 100 were on screen within
  0.44 seconds, in each of three runs. See [Dashboards](#dashboards).
- **For more readers, add replicas rather than CPUs.** With results in the cache, a second CPU did not help: 100
  and 150 readers waited longer on two CPUs than on one. The cause was not looked into. It did help when DuckDB ran
  each query inside the replica: 100 readers in place of 60.
- **The page has its own cost**, here about as much CPU as its query. With every result in the cache, a replica still filled one CPU near 17
  changes a second. A cache shared between replicas would not lift that limit.
- Memory: 359 MiB with one reader, 507 MiB with 200, about 0.7 MiB a reader. Your reports' results add to it, and two
  minutes do not show what a day does.

## Results from the cache

The report has five periods to choose from, so after a few changes every result comes from the cache. "95 in 100" is
the time under which 95 changes of 100 were shown. Where three runs were made, the lowest and the highest are given.

One CPU:

| Readers | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|
| 1 | 0.1 | 0.13 s | 0.19 s | 1% | 359 MiB |
| 10 | 1.0 | 0.07 s | 0.11 s | 7% | 367 MiB |
| 30 | 2.9 | 0.08 s | 0.14 s | 19% | 391 MiB |
| 60 (three runs) | 5.5 | 0.06 to 0.07 s | 0.15 to 0.18 s | 28 to 32% | 409 to 410 MiB |
| 100 (three runs) | 9.5 to 9.6 | 0.08 to 0.09 s | 0.24 to 0.36 s | 47 to 54% | 433 to 435 MiB |
| 150 (three runs) | 14.2 to 14.3 | 0.13 to 0.17 s | 0.46 to 0.95 s | 72 to 80% | 467 to 492 MiB |
| 200 | 17.3 | 0.89 s | 3.02 s | 99% | 507 MiB |

Two CPUs (100% is one CPU):

| Readers | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|
| 30 | 2.9 | 0.06 s | 0.11 s | 17% | 391 MiB |
| 60 (three runs) | 5.5 | 0.07 to 0.08 s | 0.19 to 0.22 s | 34% | 409 to 410 MiB |
| 100 (three runs) | 9.5 | 0.12 to 0.13 s | 0.50 to 0.72 s | 61 to 67% | 434 to 441 MiB |
| 150 | 13.6 | 0.50 s | 2.44 s | 93% | 468 MiB |

## Every change runs its query

With `--cache-ttl 0`, on a DuckDB table of 1,000,000 rows. DuckDB runs inside the replica, so the query uses the
replica's CPU; a database server would use its own, and add its own time.

| Readers | CPUs | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|---|
| 10 | 1 | 1.0 | 0.13 s | 0.26 s | 13% | 373 MiB |
| 30 | 1 | 2.8 | 0.15 s | 0.40 s | 36% | 394 MiB |
| 60 | 1 | 5.4 | 0.25 s | 0.64 s | 67% | 416 MiB |
| 100 | 1 | 7.8 | 2.47 s | 4.79 s | 100% | 453 MiB |
| 30 | 2 | 2.9 | 0.12 s | 0.19 s | 39% | 392 MiB |
| 60 | 2 | 5.5 | 0.15 s | 0.29 s | 75% | 414 MiB |
| 100 | 2 | 9.3 | 0.27 s | 0.81 s | 129% | 442 MiB |

## Dashboards

**How fast one opens.** Ten charts of 5 series, results in the cache, one reader, a server with CPU to spare. From the click that picks the dashboard to the
last chart **on screen**, 100 openings:

| | Half | 95 in 100 | The longest |
|---|---|---|---|
| 1.17.0 | 383 ms | 434 ms | 699 ms |
| 1.18.0 | 194 ms | **214 ms** | 270 ms |

The aim was 200 ms for 95 openings in 100: it is missed by 14. The charts below the screen follow: the last of the ten after 393 ms. With 100 series in each chart,
30 openings: half within 355 ms, 95 in 100 within 464. A result that is not in the cache adds its query.

**How many readers.** One CPU, which the whole server shares; 10 charts of 5 series. Every reader opens a dashboard, looks at it, 10 seconds on average, and opens another. The
results are in the cache but on the last line. Three runs a line, the lowest and the highest:

| Readers | Openings a second | Half | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|
| 1 | 0.6 | 0.22 to 0.27 s | 0.27 to 0.32 s | 5 to 6% | 278 to 279 MiB |
| 30 | 3.4 | 0.22 to 0.24 s | 0.28 to 0.30 s | 30 to 32% | 383 to 390 MiB |
| 60 | 6.2 | 0.24 to 0.26 s | 0.29 to 0.44 s | 56 to 59% | 456 to 462 MiB |
| 80 | 7.6 | 0.24 to 0.28 s | 0.59 to 0.61 s | 76 to 79% | 501 to 509 MiB |
| 10, every opening runs its queries | 1.4 | 0.33 to 0.54 s | 0.74 to 0.89 s | 66 to 73% | 356 to 360 MiB |

1.17.0, one run a line: 0.35 and 0.53 s with 30 readers, 47% of the CPU; 0.53 and 1.49 s with 60, 88%.

- **On one CPU, 0.2 seconds is not met, even by a reader alone**: the server then makes and sends the charts on the CPU it does everything else with.
- **Most of the time is the server's.** The last chart on screen had arrived within 0.24 to 0.29 s for 95 openings in 100 with 30 readers; the browser drew it in the few
  hundredths that remain.
- The times are those of one reader, a real Chromium on other CPUs of the machine, which saw 25 to 33 openings a run: 95 in 100 is then the second longest or so, and moves from
  one run to the next. To see that many it opens another dashboard after one second, not ten, which is why one reader makes 0.6 openings a second. The others
  speak by websocket and draw nothing.
- In the last line, each of the ten charts reads 100,000 rows in DuckDB, inside the replica, on the same CPU.

Measured on 2027-01-02, one minute a line once the readers have arrived, on the machine of [A first visit](#a-first-visit). Not measured: more than one CPU for the server, Plotly,
a database server, a real network, a run of hours.

## A dashboard after new data

Six charts on a PostgreSQL table of 10,000,000 rows, opened in a browser: from the address to the last chart drawn. Five openings, each after new data.
See [Read again when the data changes](../how-to/cache.md#read-again-when-the-data-changes).

| | Median | From, to | Queries sent | The next reader |
|---|---|---|---|---|
| Nothing in the cache (`--cache-ttl 0`) | 3.9 s | 3.9 to 3.9 s | 12 | |
| With a `version`, for the first reader after new data | 3.9 s | 3.8 to 3.9 s | 12 | 1.0 s |
| With a `version`, and prepared | 1.0 s | 0.9 to 1.0 s | 0 | 1.0 s |

So a `version` alone does not help the first reader, and preparing takes away the time of these queries. The page was opened once its round had ended: before that, a reader waits for them. The second that remains is the page itself.

The results kept under a version have 64 MB. Full, they took 76 MB of the process with 10,765 results of 200 rows, and 69 MB with 129 results of 20,000 rows (three columns).

On 2027-01-02, one reader, with yamlboard 1.18 in development, Streamlit 1.69.0, PostgreSQL 16 and Chromium on the same cloud machine with 4 CPUs (Intel Xeon). A network between
them adds its own time. The script, which needs a PostgreSQL of its own, is `YAMLBOARD_TEST_PG_URL=… uv run --extra postgres --group browser python tests/load/fresh.py --rows 10000000`.

## What 1.12.0 changed

Until 1.11, Streamlit collected the memory of the whole process after each click, and every other reader waited.
yamlboard now turns that off ([Garbage collection](../concepts/board.md)). The same 1.12.0 with Streamlit's setting on
again, one CPU, results in the cache:

| Readers | Collection after each click | Changes a second | Median | 95 in 100 | CPU used | Memory |
|---|---|---|---|---|---|---|
| 30 | on | 2.8 | 0.24 s | 0.70 s | 54% | 378 MiB |
| 30 | off | 2.9 | 0.08 s | 0.14 s | 19% | 391 MiB |
| 60 (three runs) | on | 5.3 to 5.4 | 0.28 to 0.49 s | 0.70 to 1.17 s | 75 to 86% | 392 to 395 MiB |
| 60 (three runs) | off | 5.5 | 0.06 to 0.07 s | 0.15 to 0.18 s | 28 to 32% | 409 to 410 MiB |
| 100 | on | 6.0 | 5.60 s | 8.54 s | 100% | 441 MiB |
| 100 (three runs) | off | 9.5 to 9.6 | 0.08 to 0.09 s | 0.24 to 0.36 s | 47 to 54% | 433 to 435 MiB |

## A first visit

The figures above are those of a page already open. A browser that has never seen the board first loads Streamlit's page: 145 files, 5.25 MiB.
From the address to the chart, in Chromium, **on a local connection**, results in the cache, medians of 9 visits; of 7 (one chart) and 5 (ten) on 1.17.0:

| Dashboard | 1.17.0 | 1.18.0 |
|---|---|---|
| 1 chart | 1,416 ms | 724 ms |
| 10 charts | 1,765 ms | 1,068 ms |

Streamlit's server held back the end of each small answer until the browser had acknowledged its start: a file of a few bytes took 44 ms,
and takes about 1 ms now that `yamlboard run` sets `TCP_NODELAY`. Streamlit 1.61 to 1.69 were tried, on Linux. The visit after that one, in the same browser, loads nearly
nothing.

**The first visit after a start** took 2.2 s on 1.17.0, as the board then loaded its libraries. It now loads them before it answers: that visit takes 0.9 s, 0.07 of it to compress the files,
and the board answers, its health check too, 1.2 s after the command in place of 0.5. Medians of 3 starts, one chart.

**On a slower network the files weigh more.** `yamlboard run` compresses Streamlit's scripts and styles, once each, however many browsers ask for one at the same time, and
keeps them in memory: under 2 MiB for those of a visit, about 6 for all there are. A proxy that compresses leaves them as they come: tried with nginx 1.24, `gzip on`. Pages, results and downloads are not compressed by this. With a network
**simulated by the browser**, one chart, 2 or 3 visits each:

| Network | 1.17.0's files, 5.25 MiB | Compressed, 1.82 MiB |
|---|---|---|
| 100 Mbit/s, 10 ms | 1.0 s | 0.9 s |
| 20 Mbit/s, 40 ms | 2.9 s | 1.8 s |

Measured on 2027-01-02: Streamlit 1.64.0, Python 3.13.18, a cloud virtual machine with 4 CPUs (Intel Xeon), which ran the browser too. Not measured: a
real network, other browsers, a server on Windows or macOS.

## How it was measured

All but the dashboards and the first visit: on 2026-12-30, yamlboard 1.12.0, Streamlit 1.64.0, DuckDB 1.5.6, Python 3.13.18, on a cloud virtual machine with 4 CPUs
(Intel Xeon, 2.60 GHz) and 15 GiB of memory.

- A new `yamlboard run` for each line, held to its CPUs; the simulated readers used the others.
- A reader opens the report, waits (10 seconds on average, at random), changes the period of the chart, waits for the
  page, and again. So a slow board also gets fewer changes.
- Two minutes are measured, once every reader has arrived. The time is from the change to the end of the page's update.
- A change counts only if the page shows the period asked for, with its chart. None failed.

The readers speak to the board by websocket, as a browser does, without drawing the page: add the browser's own time and
the network's. Not measured: sign-in, exports, a database server, several replicas together, and a CPU limit
set by Kubernetes, which stops a replica for a moment where this test only kept it on its CPUs.

## Measure yours

From a checkout, on Linux:

```bash
uv run python tests/load/load.py --readers 30 60 100 150 --cpus 1 --duration 120
```

`--think` sets the seconds between two changes, `--rows` the size of the table, `--cache-ttl 0` turns the cache off.
`STREAMLIT_RUNNER_POST_SCRIPT_GC=true` before the command measures with Streamlit's own setting.

Dashboards, with Chromium:

```bash
uv run --group browser python tests/load/dashboards.py --readers 1 30 60 --cpus 1 --duration 60
```
