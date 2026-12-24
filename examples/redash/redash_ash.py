"""Create the ASH example in Redash: two queries, a stacked chart, a table and a dashboard.

Dry run by default: prints each API call it would make, sends nothing. ``--apply`` sends them.
``--apply`` reads REDASH_URL and REDASH_API_KEY (your user API key, from your Redash profile page)
from the environment. The key is never printed. Standard library only.

    python redash_ash.py --data-source-id 3            # dry run
    python redash_ash.py --data-source-id 3 --apply    # create them
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent

# Enterprise Manager's colours for the wait classes, as in examples/reports/ash_activity.yml.
COLORS = {
    "CPU": "#00cc00", "User I/O": "#0054d6", "System I/O": "#0099ff", "Concurrency": "#8b1a00",
    "Application": "#c02800", "Commit": "#e46800", "Configuration": "#5c440b", "Administrative": "#717354",
    "Network": "#9f9371", "Cluster": "#c9c2af", "Queueing": "#c2b79b", "Other": "#f06eaa",
    "enq: TX - row lock contention": "#d00000",  # used when the chart is split by event
}
WAIT_CLASSES = [name for name in COLORS if not name.startswith("enq:")]
SPLITS = ["wait_class", "event", "top_level_sql_id", "sql_id", "sql_plan_hash_value", "machine", "program"]

# Date range, grain, split and wait class: dropdown and date parameters only, so Redash treats the
# queries as safe (shareable, usable by view-only users). Each dropdown value is checked against its list.
PERIOD = {"name": "period", "title": "Period (start day + 1 day max, UTC)", "type": "date-range", "value": "d_today"}
GRAIN = {"name": "grain", "title": "Grain", "type": "enum", "enumOptions": "minute\nhour\nday", "value": "minute"}
SPLIT = {"name": "split_by", "title": "Split by", "type": "enum", "enumOptions": "\n".join(SPLITS),
         "value": "wait_class"}
WAIT = {"name": "wait_class", "title": "Wait class", "type": "enum", "enumOptions": "\n".join(["ALL", *WAIT_CLASSES]),
        "value": ["ALL"], "multiValuesOptions": {"prefix": "", "suffix": "", "separator": ",", "quoteCharacter": "'"}}

CHART = {
    "globalSeriesType": "column",
    "series": {"stacking": "stack", "error_y": {"type": "data", "visible": True}},
    "columnMapping": {"sample_time": "x", "samples": "y", "series": "series"},
    "xAxis": {"type": "datetime", "labels": {"enabled": True}},
    "yAxis": [{"type": "linear", "title": {"text": "Active session samples (10 s each)"}},
              {"type": "linear", "opposite": True}],
    "legend": {"enabled": True},
    "missingValuesAsZero": True,
    "seriesOptions": {name: {"color": color} for name, color in COLORS.items()},
}


class Redash:
    def __init__(self, url: str, key: str, apply: bool) -> None:
        self.url, self.key, self.apply = url.rstrip("/"), key, apply
        self.fake = 0

    def post(self, path: str, body: dict) -> dict:
        if not self.apply:
            self.fake += 1
            print(f"POST {path}\n{json.dumps(body, indent=2)}\n")
            return {"id": f"<id {self.fake}>", "visualizations": [{"id": f"<table of id {self.fake}>"}]}
        req = urllib.request.Request(
            self.url + path, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Key {self.key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:  # TLS verified; a CA goes in SSL_CERT_FILE
            return json.load(resp)

    def query(self, name: str, sql_file: str, description: str, params: list[dict], data_source_id) -> dict:
        q = self.post("/api/queries", {
            "name": name, "description": description, "data_source_id": data_source_id,
            "query": (HERE / sql_file).read_text(encoding="utf-8"), "options": {"parameters": params}})
        self.post(f"/api/queries/{q['id']}", {"is_draft": False})
        return q


def widget(dashboard_id, visualization_id, params: list[dict], col: int, row: int, size_x: int, size_y: int) -> dict:
    mappings = {p["name"]: {"name": p["name"], "type": "dashboard-level", "mapTo": p["name"], "value": None, "title": ""}
                for p in params}
    return {"dashboard_id": dashboard_id, "visualization_id": visualization_id, "width": 1, "text": "",
            "options": {"parameterMappings": mappings,
                        "position": {"col": col, "row": row, "sizeX": size_x, "sizeY": size_y}}}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-source-id", required=True, type=int, help="the Oracle data source's id in Redash")
    ap.add_argument("--apply", action="store_true", help="send the calls (default: print them)")
    args = ap.parse_args()

    url, key = os.environ.get("REDASH_URL", ""), os.environ.get("REDASH_API_KEY", "")
    if args.apply and not (url and key):
        print("--apply needs REDASH_URL and REDASH_API_KEY in the environment", file=sys.stderr)
        return 2
    api = Redash(url or "<REDASH_URL>", key, args.apply)

    activity = api.query(
        "Database activity", "ash_activity.sql",
        "Active sessions sampled every 10 seconds, by wait class. Sessions not waiting count as CPU. UTC. "
        "The period is capped at its start day and the next one.",
        [PERIOD, GRAIN, SPLIT, WAIT], args.data_source_id)
    chart = api.post("/api/visualizations", {
        "query_id": activity["id"], "type": "CHART", "name": "Active sessions", "options": CHART})

    top_sql = api.query(
        "Database activity: top SQL", "ash_top_sql.sql",
        "The 50 SQL with the most active-session samples over the period, with the start of their text.",
        [PERIOD, WAIT], args.data_source_id)
    table_id = (top_sql.get("visualizations") or [{}])[0].get("id")  # Redash adds a table to each new query
    if table_id is None:
        table_id = api.post("/api/visualizations", {
            "query_id": top_sql["id"], "type": "TABLE", "name": "Table", "options": {}})["id"]

    dash = api.post("/api/dashboards", {"name": "Database activity"})
    api.post("/api/widgets", widget(dash["id"], chart["id"], [PERIOD, GRAIN, SPLIT, WAIT], 0, 0, 6, 10))
    api.post("/api/widgets", widget(dash["id"], table_id, [PERIOD, WAIT], 0, 10, 6, 10))
    api.post(f"/api/dashboards/{dash['id']}", {"is_draft": False})

    if args.apply:
        print(f"Created: {url.rstrip('/')}/dashboards/{dash['id']}")
    else:
        print("Dry run: nothing sent. Add --apply to create them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
