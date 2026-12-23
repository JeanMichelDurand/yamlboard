"""Rebuilds the gallery's data files from their public sources (needs the internet; the files are committed, so
nothing runs this at build time).

    uv run python examples/gallery/fetch_data.py [earthquakes|world-development|wikipedia-pageviews]

Each pack's README.md names its source and licence.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
AGENT = {"User-Agent": "yamlboard-gallery-build (https://github.com/JeanMichelDurand/yamlboard)"}


def get(url: str) -> bytes:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=120) as r:
                return r.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2)
    raise AssertionError


def earthquakes() -> None:
    """USGS: every magnitude 4.5+ event of 2024, the columns a report needs. Public domain."""
    url = ("https://earthquake.usgs.gov/fdsnws/event/1/query?format=csv&starttime=2024-01-01&endtime=2025-01-01"
           "&minmagnitude=4.5&orderby=time-asc")
    raw = HERE / "earthquakes" / "raw.csv"
    raw.write_bytes(get(url))
    duckdb.sql(f"""COPY (
        select cast(time as timestamp) as time, latitude, longitude,
               round(depth, 1) as depth_km, mag, magType as mag_type, place, id
        from read_csv('{raw}', types = {{'time': 'TIMESTAMP'}}) where type = 'earthquake' order by time
    ) TO '{HERE / "earthquakes" / "earthquakes_2024.csv"}' (HEADER, DELIMITER ',')""")
    raw.unlink()


INDICATORS = {"SP.POP.TOTL": "population", "NY.GDP.PCAP.CD": "gdp_per_capita_usd", "SP.DYN.LE00.IN": "life_expectancy",
              "SP.DYN.TFRT.IN": "fertility_rate", "IT.NET.USER.ZS": "internet_users_pct"}


def world_development() -> None:
    """World Bank WDI: five indicators, 2000-2023, countries only. CC BY 4.0."""
    base = "https://api.worldbank.org/v2"
    countries = json.loads(get(f"{base}/country?format=json&per_page=400"))[1]
    meta = {c["id"]: (c["name"], c["region"]["value"], c["incomeLevel"]["value"]) for c in countries
            if c["region"]["value"] != "Aggregates"}
    rows: dict[tuple[str, int], dict] = {}
    for code, col in INDICATORS.items():
        data = json.loads(get(f"{base}/country/all/indicator/{code}?format=json&per_page=20000&date=2000:2023"))[1]
        for d in data:
            iso = d["countryiso3code"]
            if iso in meta and d["value"] is not None:
                rows.setdefault((iso, int(d["date"])), {})[col] = d["value"]
    out = HERE / "world-development"
    lines = [{"iso3": iso, "country": meta[iso][0], "region": meta[iso][1], "income_group": meta[iso][2],
              "year": year, **{c: v.get(c) for c in INDICATORS.values()}} for (iso, year), v in sorted(rows.items())]
    tmp = out / "tmp.json"
    tmp.write_text(json.dumps(lines))
    duckdb.sql(f"""COPY (select * from read_json('{tmp}', format = 'array')
        order by iso3, year) TO '{out / "world_development.parquet"}' (FORMAT parquet, COMPRESSION zstd)""")
    tmp.unlink()


ARTICLES = {  # Wikipedia article: topic
    "Python_(programming_language)": "Language", "Rust_(programming_language)": "Language",
    "Go_(programming_language)": "Language", "JavaScript": "Language", "TypeScript": "Language",
    "PostgreSQL": "Database", "MySQL": "Database", "SQLite": "Database", "DuckDB": "Database",
    "MongoDB": "Database", "Redis": "Database", "Apache_Spark": "Data engine",
}


def wikipedia_pageviews() -> None:
    """Wikimedia: daily human views of twelve English Wikipedia articles, 2024. CC0."""
    out = HERE / "wikipedia-pageviews" / "pageviews_2024.csv"
    lines = ["day,article,topic,views"]
    for article, topic in ARTICLES.items():
        url = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
               f"{urllib.parse.quote(article, safe='()')}/daily/20240101/20241231")
        by_day = {d["timestamp"][:8]: d["views"] for d in json.loads(get(url))["items"]}
        day = date(2024, 1, 1)
        while day.year == 2024:
            lines.append(f"{day.isoformat()},{article.replace('_', ' ')},{topic},{by_day.get(day.strftime('%Y%m%d'), 0)}")
            day += timedelta(days=1)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


PACKS = {"earthquakes": earthquakes, "world-development": world_development, "wikipedia-pageviews": wikipedia_pageviews}

if __name__ == "__main__":
    for name in sys.argv[1:] or PACKS:
        PACKS[name]()
        print("wrote", name)
