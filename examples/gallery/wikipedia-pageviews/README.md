# Wikipedia pageviews, languages and databases

`report.yml` reports on `pageviews_2024.csv`: the daily human views of twelve English Wikipedia articles, 2024, one
row per article and day (4,392 rows).

- **Source**: Wikimedia Pageviews API, <https://wikimedia.org/api/rest_v1/metrics/pageviews/> (`en.wikipedia`,
  access `all-access`, agent `user`, granularity `daily`).
- **Licence**: CC0, "All Analytics datasets are available under the Creative Commons CC0 dedication"
  (<https://dumps.wikimedia.org/other/pageviews/readme.html>, read 2026-12-23): no restriction on reuse or
  redistribution; crediting Wikimedia is courteous.
- **Changes**: twelve articles picked and labelled with a topic (Language, Database, Data engine); a day with no
  views returned by the API is written as 0.
- **Rebuild**: `uv run python examples/gallery/fetch_data.py wikipedia-pageviews`.
- **Run it on a board**: from this folder, `yamlboard run .`.
