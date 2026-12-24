---
title: "Examples gallery"
description: "Three ready-made yamlboard report packs on small public datasets (earthquakes, World Bank indicators, Wikipedia pageviews), each opened in one click from yamlboard lite."
---

# Examples gallery

The start page of [yamlboard lite](../concepts/lite.md) offers three report packs. A pack is a small public dataset
(under 1 MB) and the report that reads it. One click opens the data as the source and the report on the *Report*
tab, in your browser: nothing is installed and nothing leaves the tab.

| Pack | Data | Licence | What to try |
|---|---|---|---|
| `earthquakes` | The 6,397 earthquakes of magnitude 4.5 or more in 2024 (USGS) | Public domain | Count by month split by magnitude class; the Map view |
| `world-development` | Five World Bank indicators, 217 economies, 2000 to 2023 | CC BY 4.0 | Life expectancy by year and region; group by income group |
| `wikipedia-pageviews` | Daily views of twelve articles on languages and databases, 2024 (Wikimedia) | CC0 | Views by month and article; remove the *Topic* filter |

Link straight to one with `?example=<pack>` after the lite address, for instance
[`?example=earthquakes`](https://jeanmicheldurand.github.io/yamlboard/?example=earthquakes).

## Run a pack on your own board

Each pack is a folder of `examples/gallery/`: `report.yml`, the data file and a `README.md` that names the source,
the licence, the credit to give and what was changed. The report's SQL reads its file by name, so run the board
from the pack's folder:

```bash
cd examples/gallery/earthquakes
yamlboard run .
```

Or open `report.yml` in the [dev app](../concepts/dev-app.md) and edit it.

## Licences

The data keep their sources' licences, not yamlboard's MIT: read the pack's `README.md` before you redistribute it.
They were read on 2026-12-23 and allow redistribution with the credit each README gives. The NYC taxi trip records
and the GitHub API's star counts are not in the gallery: their terms, as published, did not state that a copy may be
redistributed.

## Add a pack to your own lite site

`yamlboard lite site/ --gallery DIR` copies the packs listed in `DIR/index.json` into the site and shows them on the
start page; it defaults to `examples/gallery` when that folder exists where you run it, and `--gallery ''` builds a
site without a gallery. Each pack needs a folder named after its `id` with `report.yml`, `README.md` and the data
file named in `index.json`; the build stops when one is missing. `examples/gallery/fetch_data.py` rebuilds the three
data files from their sources.
