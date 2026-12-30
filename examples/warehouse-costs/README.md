# Warehouse costs

Three reports and a dashboard on what a data warehouse costs: each day, by service and by warehouse, what was paid while nothing
ran, what grew in a week, and which queries and people cost the most. They run at once on made-up data:

    yamlboard run examples/warehouse-costs

For Snowflake, BigQuery or Databricks: your address in `datasources.yml`, your price in `snippets/price.sql`, and
`snippets/sources-<warehouse>.yml.example` copied over `snippets/sources.yml`. See
[the how-to](../../docs/how-to/warehouse-costs.md).

**Never run on a real Snowflake, BigQuery or Databricks yet.** The queries were run on small tables with the documented columns.

*Who and what costs* shows the SQL people run, and who runs it: `rights: [cost_details]`, which restricts nothing until you copy
`access.yml.example` to `access.yml`, with your sign-in.
