# World development indicators

`report.yml` reports on `world_development.parquet`: five indicators of the World Development Indicators for 217
economies, 2000 to 2023, one row per economy and year (5,208 rows).

- **Source**: World Bank, World Development Indicators, <https://data.worldbank.org/> (API v2). Indicators:
  `SP.POP.TOTL` population, `NY.GDP.PCAP.CD` GDP per capita (current US$), `SP.DYN.LE00.IN` life expectancy at
  birth, `SP.DYN.TFRT.IN` fertility rate, `IT.NET.USER.ZS` individuals using the Internet (% of population).
- **Licence**: CC BY 4.0, the World Bank's default licence for its open data
  (<https://datacatalog.worldbank.org/public-licenses>, read 2026-12-23): copy, modify and redistribute for any
  purpose, giving credit and indicating changes. Credit: The World Bank, World Development Indicators, CC BY 4.0.
- **Changes**: regional and income aggregates removed (economies only); the five indicators joined into one wide
  table with each economy's region and income group; years without a value left empty. Values are the API's, unrounded.
- **Rebuild**: `uv run python examples/gallery/fetch_data.py world-development` (the World Bank revises its series,
  so a rebuild can differ).
- **Run it on a board**: from this folder, `yamlboard run .`.
