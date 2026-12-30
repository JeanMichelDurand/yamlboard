---
title: "dbt runs: failures, run times and slowest models"
description: "Ready-made yamlboard reports on dbt runs: failures and since when, run times, slowest models, models slower than usual and the lineage graph, from dbt's run_results.json and manifest.json."
---

# Follow your dbt runs

[`examples/dbt-runs`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/dbt-runs) holds four reports and a dashboard.
They read the files dbt writes after each run, with DuckDB: they work on any warehouse, need no dbt package and never connect to it.

| Report | What it answers |
|---|---|
| Failures and warnings | What did not end well the last time it ran, since when, how many runs in a row, and what dbt said |
| Runs | How long each run took and how it ended |
| Time per model | The slowest models, how one grows over time, and which took longer than usual |
| What depends on what | The [graph](../concepts/views.md#graphs) of the project, coloured by how each model last ended: what a failure keeps from being built |

Try them first on made-up data, from a checkout of yamlboard:

```bash
yamlboard run examples/dbt-runs
```

## On your own runs

**1. Keep each run's results.** dbt writes `target/run_results.json` again at each command, so copy it after each one, also when dbt
failed. In the script or the scheduler that runs dbt:

```bash
dbt build; status=$?
mkdir -p dbt_history && cp target/run_results.json "dbt_history/$(date -u +%Y%m%dT%H%M%S).json"
exit $status
```

If dbt runs in a container that is thrown away, copy the file to a place that stays: a shared folder or a bucket.

**2. Read them.** Copy the pack, then the two files that read dbt's:

```bash
cp -r examples/dbt-runs dbt-board
cp dbt-board/from_dbt/*.sql dbt-board/snippets/
```

Write your paths in `dbt-board/snippets/results.sql` (the folder of step 1) and `dbt-board/snippets/lineage.sql` (`target/manifest.json`).
A path starts where you start yamlboard; a full path avoids the doubt.

**3. Check, then open.**

```bash
yamlboard check dbt-board
yamlboard run dbt-board
```

!!! warning "What dbt says can hold your data"
    A message can quote a value or a piece of SQL. Set your [sign-in](../concepts/sign-in.md) before anyone else can reach the board.

## What the figures are

- **A run's time** is the whole run's, start to end. Models run side by side, so their times add up to more.
- **Usual** is the median of the 20 runs before, once there are five. **Slower** is half as much again, and five seconds at least.
  Both are in `models.yml`, to change.
- **Each target apart.** A model that fails in `dev` and passes in `prod` is two lines. dbt gives the target only when the
  command names one (`--target prod`): without it, the reports say *(default)*.
- **Left out**: `compile`, `docs generate` and the like, which build nothing. A file kept twice counts once.
- **A run that stops before its first model**, on a mistake in the project, has no result to show: it is missing from *Runs*.
- **A model you removed** stays in *Failures and warnings* if its last result was a failure, until the file that holds it goes.
- *Rows written* depends on the adapter, and no adapter gives it for a view.
- `dbt source freshness` is not read.

Keep as many files as you want to look back on. DuckDB reads them all at each query: a year of daily runs of 300 models, 340 MB, took
about a second (4 cores, 2026-12-30). With a longer history, set a [`cache`](cache.md) on the datasource.

## What was tested

The reports run on the files of dbt Core 1.12 and 1.8 with DuckDB: runs that passed, a failing test, a warning, a model in error and
the ones skipped after it. dbt 2.0 writes the same format, but only the files of runs that failed at once were read, since its
database driver could not be downloaded here. Not tested: another adapter, dbt Cloud, a project of thousands of models.
