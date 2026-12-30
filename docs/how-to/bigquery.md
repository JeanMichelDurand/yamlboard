---
title: "Use BigQuery with yamlboard"
description: "Connect yamlboard to Google BigQuery: the bigquery extra, a project and dataset URL, service account credentials, no median, and what is not yet tested."
---

# BigQuery

```bash
pip install "yamlboard[bigquery]"                 # sqlalchemy-bigquery
```

The [Docker image](docker.md) leaves this driver out: build one with it,
`docker build --build-arg EXTRAS="bigquery auth" -t yamlboard .`.

```yaml
# reports/datasources.yml
bq: "bigquery://my-project/sales?credentials_path=/secrets/reporting-sa.json"
```

The URL is `project/dataset`: the dataset is where the report SQL's unqualified table names are looked up. Without
`credentials_path`, the Google client finds its credentials as usual (`GOOGLE_APPLICATION_CREDENTIALS`,
`gcloud auth application-default login`, or the machine's service account on Google Cloud).

Give the service account **BigQuery Data Viewer** on the dataset and **BigQuery Job User** on the project, nothing
more. Each report view is a query job, billed by the bytes it reads: partition and cluster the tables reports read,
or add `&maximum_bytes_billed=…` to the URL to cap a query.

What differs:

- **No median.** BigQuery has no exact median aggregate (`PERCENTILE_CONT` is a window function, `APPROX_QUANTILES`
  an estimate). A report that lists `median` (or shows it in its view or an alert) is refused, with the reason in
  `yamlboard validate`; a field that lists no `measures` offers none. `p90` and `p95` are refused too.
- A date grain is a `TIMESTAMP`, truncated in UTC (`TIMESTAMP_TRUNC`, weeks from Monday, another [first day](region.md) is refused), whatever the column's
  type. BigQuery computes in UTC unless a statement names a time zone: there is no session to set.
- A `timestamp` field's filter values are sent as `TIMESTAMP`. BigQuery does not compare a `DATETIME` column with
  them: convert it in the report SQL, `TIMESTAMP(created_at) AS created_at`.
- Names are quoted with backticks when they must be; column names match ignoring case.
- The dev app's table list shows the URL's dataset only.

!!! warning "Not tested on a project yet"
    The BigQuery dialect's SQL is checked as text, parsed by sqlglot, and sent through a mocked connection
    (`tests/test_more_databases.py`); no project has run the test suite. Report what you find on
    [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues).
