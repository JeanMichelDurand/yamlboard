# dbt runs

Four reports and a dashboard on your dbt runs: what failed and since when, how long the runs take, the slowest models and
those slower than usual, and a graph of what depends on what. They run at once on made-up data:

    yamlboard run examples/dbt-runs

For your own runs, keep the `run_results.json` of each run in a folder, copy the two files of `from_dbt/` over those of
`snippets/`, and write your paths in them. No dbt package, no table in the warehouse:
[the how-to](../../docs/how-to/dbt-runs.md).

What dbt says of a failure can quote a value of your data. Restrict the board before others can reach it:
`rights: [data]` in a report keeps it to the holders of `data` in [`access.yml`](../../docs/concepts/sign-in.md).
