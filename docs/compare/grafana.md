---
title: "Grafana and yamlboard compared"
description: "Grafana watches metrics, logs and traces and also reads SQL databases; yamlboard serves business reports in SQL and YAML. How they differ and when to choose which."
---

# yamlboard and Grafana

[Grafana](https://github.com/grafana/grafana/blob/main/README.md) is "the open-source platform for monitoring and observability": metrics, logs and traces, on dashboards that
refresh, with alerts. It reads [SQL databases](https://github.com/grafana/grafana/blob/main/docs/sources/datasources/_index.md) too, so people also use it for business figures.
yamlboard is made for those figures only.

Read on 2026-12-30, in its public repository: each statement links the file it comes from. Tools change: check before you decide.

| | yamlboard | Grafana |
|---|---|---|
| Made for | Reports on tables: sales, tickets, costs | [Metrics, logs and traces](https://github.com/grafana/grafana/blob/main/docs/sources/introduction/_index.md), wherever they are stored |
| What you write | A YAML file per report | Panels in its interface. Dashboards can also be [code](https://github.com/grafana/grafana/blob/main/docs/sources/as-code/_index.md), and [Git Sync](https://github.com/grafana/grafana/blob/main/docs/sources/as-code/git-sync/_index.md) stores them as JSON files in Git |
| What a reader changes | Filters, groups, grain, measures, chart or pivot, as the YAML allows | The dashboard's [variables](https://github.com/grafana/grafana/blob/main/docs/sources/visualizations/dashboards/variables/_index.md). A control lets them [add filters and groups](https://github.com/grafana/grafana/blob/main/docs/sources/visualizations/dashboards/build-dashboards/filter-group-by/index.md): its docs list grouping for Prometheus and Loki, no SQL database |
| Row-level access | [`access.yml`](../concepts/row-level-security.md), for every database | [Label-based access](https://github.com/grafana/grafana/blob/main/docs/sources/administration/data-source-management/teamlbac/_index.md), in Enterprise and Cloud, for Loki, Prometheus and Tempo; the page lists no SQL database |
| Reports by email | [In the package](../how-to/send-dashboards.md), as tables, each reader with their own rows | [PDF or CSV on a schedule](https://github.com/grafana/grafana/blob/main/docs/sources/visualizations/dashboards/create-reports/_index.md), in Enterprise and Cloud |
| Live monitoring | No: a page runs its queries when a reader opens or changes it | Its main job, with [alerting](https://github.com/grafana/grafana/blob/main/README.md) to Slack, PagerDuty and others |
| Licence | MIT | [AGPL 3.0](https://github.com/grafana/grafana/blob/main/README.md#license), and a commercial Enterprise edition |

## Choose Grafana when

- You watch systems: metrics that arrive every few seconds, logs, traces, on-call alerts.
- You need one screen that mixes Prometheus, Loki and a database.
- You already run Grafana, and a few SQL panels answer the question.

## Choose yamlboard when

- Readers want a pivot, a total by region and an Excel file rather than a live graph.
- Each reader must see only their own rows of a SQL table.
- A report must be a short text that a colleague can review.

They work together: yamlboard can [serve its own metrics](../how-to/metrics.md) to Prometheus, for a Grafana dashboard.
