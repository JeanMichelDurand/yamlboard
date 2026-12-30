"""The SQL of a board without a time zone, in every dialect: ``tests/fixtures/sql_without_zone.txt`` holds what yamlboard
wrote before it knew zones (1.13.0), and ``tests/test_time_zone.py`` compares. Never write that
file again to make a test pass: a board without ``time_zone`` would then count otherwise."""

from datetime import date, datetime

from yamlboard import query as q
from yamlboard.dialects import DIALECTS, TimescaleDB
from yamlboard.schema import Grain, Report

REPORT = {"id": "r", "title": "R", "sql": "select * from t where at >= :since and d >= :day", "parameters": [
    {"name": "since", "type": "timestamp"}, {"name": "day", "type": "date"}, {"name": "a", "type": "date"}, {"name": "b", "type": "date"}],
    "ranges": [{"start": "a", "end": "b", "field": "ts"}], "fields": [
    {"name": "ts", "type": "timestamp", "filterable": True, "groupable": True, "grains": "all"},
    {"name": "d", "type": "date", "filterable": True, "groupable": True, "grains": "all"}]}
PARAMS = {"since": "2026-03-01", "day": "2026-03-02", "a": date(2026, 3, 3), "b": date(2026, 3, 9)}
FILTERS = {
    "days": [q.Filter("ts", "between", ("2026-03-04", "2026-03-05")), q.Filter("d", "between", ("2026-03-04", "2026-03-05"))],
    "instants": [q.Filter("ts", "between", (datetime(2026, 3, 4, 5), datetime(2026, 3, 4, 6))), q.Filter("ts", "not_in", ("2026-03-04",))],
    "period": [q.Filter("ts", "period", ("last_7_days",)), q.Filter("d", "period", ("last_month",))],
}


def statements():
    """Name and text of each statement; with ``YAMLBOARD_TODAY`` set, always the same."""
    report = Report.model_validate(REPORT)
    dialects = {**{n: DIALECTS[n] for n in sorted(DIALECTS)}, "timescale": TimescaleDB("public", "2.32.3")}
    for name, dialect in dialects.items():
        def said(what, s, name=name):
            return f"-- {name}: {what}\n{s.sql}\n{sorted(s.binds.items())}\n"

        for grain in Grain:
            groups = [q.Group("ts", grain)] + ([q.Group("d", grain)] if grain in report.field_map["d"].grains else [])
            yield said(f"by {grain.value}", q.aggregate(report, dialect, PARAMS, rows=groups))
        for what, filters in FILTERS.items():
            yield said(what, q.detail(report, dialect, PARAMS, filters))
        yield said("extents", q.extents(report, dialect, PARAMS, q.Group("ts", Grain.MONTH)))
