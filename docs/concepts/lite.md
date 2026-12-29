---
title: "yamlboard lite"
description: "yamlboard lite runs in your browser tab on DuckDB-WASM: query a CSV, Parquet, JSON or log file with SQL and draft a report. Nothing to install."
---

# yamlboard lite

[Open yamlboard lite](https://jeanmicheldurand.github.io/yamlboard/): the dev app's file side, in a browser tab. Drop
a CSV, JSON, Parquet, Excel, log or DuckDB file in; query it with SQL, chart and pivot it, and draft a report. It runs on
[stlite](https://github.com/whitphx/stlite) (Streamlit on Pyodide) and DuckDB-WASM, **entirely in the browser: the
file never leaves the machine**.

Share a report: the [Share button](../how-to/share-link.md) writes a link with its YAML and filters, no data.

No file at hand? The start page opens one of three [example packs](../how-to/gallery.md): a small public dataset and
its report, in one click.

Build your own copy as a static site, for any static host:

```bash
yamlboard lite site/ --url https://host/path/       # --url: canonical link, sitemap.xml, llms.txt
python -m http.server -d site 8000                  # a browser will not run it from file://
```

It has the *File*, *Query* and *Report* tabs of the [dev app](dev-app.md). What differs:

- **No database server**: a browser cannot open a PostgreSQL connection; a DuckDB file is opened read-only.
  A report that [joins several datasources](../how-to/join-datasources.md) or reads an [API](../how-to/rest-api.md) is
  refused.
- **A copy, not a path**: the page reads its own copy of the file, so *Draft the YAML* asks for the file's path on
  your machine and writes that into the report. One file at a time, no glob.
- **Report tab**: the fields table is read-only (edit `result_columns` in the YAML); no auto-refresh; Excel
  downloads up to 20,000 cells.
- **Browsers**: the report waits for each query inside Python, which takes JSPI (Chrome, Edge). Elsewhere the page
  draws again once per new query: the same report, more slowly.
- **Memory**: the tab holds the file several times over (up to 1 GB per file is accepted); a log of a few hundred
  MB is the practical limit. The first load fetches Streamlit and DuckDB-WASM (about 10 s), then the browser caches
  them.
- **Excel workbooks** stop at 100 MB (1,000 MB once unzipped), whatever the 1 GB above: see
  [Excel workbooks](../how-to/excel.md).
