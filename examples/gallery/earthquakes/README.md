# Earthquakes of 2024

`report.yml` reports on `earthquakes_2024.csv`: the 6,397 earthquakes of magnitude 4.5 or more between 2024-01-01 and
2024-12-31 (UTC), one row each, with the Map view on.

- **Source**: USGS Earthquake Catalog, <https://earthquake.usgs.gov/fdsnws/event/1/> (ComCat; contributing networks
  are credited in the catalog itself).
- **Licence**: USGS-authored data are in the U.S. Public Domain
  (<https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits>, read 2026-12-23): free to
  copy and redistribute; the USGS asks to be credited. Credit: U.S. Geological Survey.
- **Changes**: events of type `earthquake` only; the columns `time`, `latitude`, `longitude`, `depth` (rounded to
  0.1 km, named `depth_km`), `mag`, `magType` (`mag_type`), `place` and `id` kept; the rest dropped.
- **Rebuild**: `uv run python examples/gallery/fetch_data.py earthquakes`.
- **Run it on a board**: from this folder, `yamlboard run .` (the SQL reads the CSV by its name).
