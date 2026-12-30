# Which reports are read

Reports and a dashboard on the use of your own board, read from its run log with DuckDB: readings and readers per report and per
week, reports nobody opened, the slowest ones, failures.

    # from the directory that holds your logs/ and reports/
    yamlboard run examples/usage --log-dir logs-usage --server.port 8502

There is no sample data: without a log, each report says which files it looked for. Your paths go in `snippets/log_files.sql` and
`snippets/report_files.sql`.

A reading is one person on one day. The log has no session, so visits cannot be counted. No report shows who reads, but
`usage_readers.yml`, which is switched off. Copy `access.yml.example` to `access.yml` and set your sign-in before anyone else can
reach this board.

What is counted, several replicas, logs on standard output, and what the log cannot tell: [the how-to](../../docs/how-to/usage.md).
