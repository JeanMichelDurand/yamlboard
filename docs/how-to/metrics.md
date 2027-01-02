---
title: "Prometheus and Datadog: watch the board"
description: "Serve yamlboard's metrics to Prometheus or Datadog's Agent: queries, durations, errors, cache hits per report and datasource, and active sessions. Off by default, on a port of their own, with no reader's name."
---

# Watch the board with Prometheus or Datadog

`yamlboard run` can serve its metrics in the Prometheus text format, which Datadog's Agent reads too. It is off until
you give it a port:

```bash
yamlboard run reports --metrics 9464
curl http://127.0.0.1:9464/metrics
```

`YAMLBOARD_METRICS=9464` does the same, for a container.

## What is counted

| Metric | Type | Labels | What it says |
|---|---|---|---|
| `yamlboard_queries_total` | counter | `report`, `datasource`, `outcome` | Queries sent to a datasource. `outcome` is `ok`, `error`, `cancelled` when its reader no longer waited for it, or `timeout` when the datasource's [`timeout`](query-timeout.md) stopped it. |
| `yamlboard_searches_total` | counter | `report`, `datasource`, `outcome` | Searches in a [list to choose from](search-a-long-list.md), as readers type, with the same outcomes: `timeout` after 5 s. Not in the metrics above and below |
| `yamlboard_query_duration_seconds` | histogram | `report`, `datasource` | The time each took, failed ones included, without the wait for another query on the same DuckDB file |
| `yamlboard_cache_hits_total` | counter | `report`, `datasource` | Results that the [cache](cache.md) served, without a query |
| `yamlboard_version_looks_total` | counter | `version`, `outcome` | Looks at a [version of the data](cache.md#read-again-when-the-data-changes), `ok` or `error`. `version` is the datasource's name, or `datasource/report` for a report's own |
| `yamlboard_version_known` | gauge | `version` | 0 when no recent look says the version, as the query fails or nobody reads its reports |
| `yamlboard_hints_total` | counter | `outcome` | With [`--hints`](cache.md#let-the-job-that-loads-the-data-call): calls that were `accepted`, `refused` for their token, or `invalid`, anything else that came |
| `yamlboard_prepare_rounds_total` | counter | `datasource`, `outcome` | With [`prepare`](cache.md#pages-ready-before-anybody-opens-them): rounds that ended with every page ready (`ok`), or with one that is not (`not_ready`): it failed, or its results are not in memory any more |
| `yamlboard_active_sessions` | gauge | | Browser tabs connected to this board |
| `yamlboard_copy_info` | gauge | `commit` | On a [deployed copy](deploy.md), once a page was opened. Always 1: which commit the board shows |
| `yamlboard_copy_up_to_date` | gauge | | The same: 0 when the storage does not answer, or holds a copy the board did not take |
| `yamlboard_build_info` | gauge | `version` | Always 1: which version runs |

- `report` is the report's `id`, `datasource` its name in `datasources.yml`. A report that [joins several
  datasources](join-datasources.md) counts under each of them, and under `(joined)` for the queries on the joined rows. A
  query for no report of the folder is `(other)`.
- **No label says who reads.** Not a reader's name or email, nor a value they filter on, nor the name of a dashboard,
  which a reader chooses. The [run log](run-log.md) says who read what.
- One page makes several queries: a report's columns are looked up before its chart.
- The figures live in the board's memory: they start again at 0 with it, which `rate()` and `increase()` allow for. A
  report appears with its first query.
- The metrics' names and labels are new in 1.12, and may still change: they are not part of the [compatibility
  promise](../reference/compatibility.md) yet.
- When the [audit trail](audit-trail.md) cannot be written, the reader sees nothing. The query is counted all the same, as it did run on
  the datasource, but a cached result is not.
- `yamlboard alert`, `yamlboard send` and `yamlboard export` are not counted: they end before anything could read them.

## Who can read it

The metrics have no sign-in: whoever reaches the address reads the names of your reports and datasources, and how much
they are used. So:

- They have **a port of their own**. On the board's port, whoever can open the sign-in page could read them.
- `--metrics 9464` listens on **this machine only** (`127.0.0.1`). An agent on the same machine reads it.
- To let another machine read them, name the address: `--metrics 0.0.0.0:9464` is every address of the machine. Then let
  only your monitoring reach that port, with a firewall or a network policy, and never publish it through the board's
  load balancer.

If the port is taken, the board does not start, and says so.

## Docker and Kubernetes

A container's `127.0.0.1` cannot be reached from outside it, so name the address:

```bash
docker run -d -p 8501:8501 -p 127.0.0.1:9464:9464 -e YAMLBOARD_METRICS=0.0.0.0:9464 \
  -v "$PWD/reports:/reports:ro" ghcr.io/jeanmicheldurand/yamlboard
```

On [Kubernetes](kubernetes.md), add the variable and the port to the container, but not to the Service: the Ingress then
has no way to it. Each replica has its own figures, so each pod is read.

```yaml
env:
  - {name: YAMLBOARD_METRICS, value: "0.0.0.0:9464"}
ports:
  - {name: metrics, containerPort: 9464}
```

Other pods of the cluster can still reach it, unless a `NetworkPolicy` lets only the monitoring in.

## Prometheus

```yaml
scrape_configs:
  - job_name: yamlboard
    static_configs:
      - targets: ["127.0.0.1:9464"]
```

Some questions, in PromQL:

```text
# share of the queries that fail, per datasource
sum by (datasource) (rate(yamlboard_queries_total{outcome!~"ok|cancelled"}[15m]))
  / sum by (datasource) (rate(yamlboard_queries_total[15m]))

# the time under which 95% of the queries of each report end
histogram_quantile(0.95, sum by (le, report) (rate(yamlboard_query_duration_seconds_bucket[1h])))

# share of the results that came from the cache
sum(rate(yamlboard_cache_hits_total[1h]))
  / (sum(rate(yamlboard_cache_hits_total[1h])) + sum(rate(yamlboard_queries_total[1h])))
```

## Datadog

The Agent's OpenMetrics check reads the same address. In `conf.d/openmetrics.d/conf.yaml`:

```yaml
instances:
  - openmetrics_endpoint: http://127.0.0.1:9464/metrics
    namespace: yamlboard
    raw_metric_prefix: yamlboard_
    metrics: [".+"]
```

Datadog then names them its own way: `yamlboard.queries.count`, `yamlboard.cache_hits.count`, `yamlboard.active_sessions`,
and `yamlboard.query_duration_seconds.bucket`, `.sum` and `.count`, with the labels as tags. A counter shows from the Agent's
second reading.

Tried on 2026-12-30, on one machine: Prometheus scraping a running board, and one check of Datadog's Agent 7 without an
account, so nothing was seen in Datadog itself.
