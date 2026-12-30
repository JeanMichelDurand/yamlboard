# The chart library of an HTML export

`html_file.py` writes these files inside each exported page, which asks nothing of any host. `library.json` has their
versions and SHA-256, which `tests/test_html_export.py` checks, and which the releases' lists of components take
(`packaging/bundled.py`). `LICENSES.txt` goes in each page with them.

| File | From npm | Changed |
|---|---|---|
| `vega.min.js` | `vega`, `build/vega.min.js` | no |
| `vega-lite.min.js` | `vega-lite`, `build/vega-lite.min.js` | its source map's line removed |
| `vega-interpreter.js` | `vega-interpreter`, `build/vega-interpreter.js` | its `import` and `export` lines, to run as a plain script; its source map's line |

`LICENSES.txt` has the notice of each part that these files hold, from its own package. A new version may hold others. To find
them: the packages that esbuild's `metafile` lists when it bundles `vega`, what the file of `d3-delaunay` holds, and the
comments of the sources of Vega and Vega-Lite (`adapted`, `based on`, `ported`, `licence`), which their builds partly drop.

To update: take the files with `npm pack NAME@VERSION`, change them as above, write their versions and hashes in
`library.json` and `LICENSES.txt`, then run `tests/test_html_export.py`, with `YAMLBOARD_TEST_BROWSER=chromium` too. Vega-Lite
must be at least the version of the installed Altair's specifications (`altair.VEGALITE_VERSION`): a test holds it.
