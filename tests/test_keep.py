"""Charts made once (``keep``, ``chart_engine``): the same one again only for the same rows, settings, language and colours."""

import pandas as pd
import pytest

from yamlboard import chart_engine, charts, i18n, keep, theme
from yamlboard.query import Measure
from yamlboard.schema import Aggregation, ChartFormat, ChartType, Empty, Grain, parse_report

REPORT = """
id: sales
title: Sales
sql: select 1
result_columns:
  - {name: day, type: date, groupable: true, grains: all}
  - {name: region, label: Region, groupable: true}
  - {name: amount, type: number, label: Amount, measures: [sum]}
"""
AMOUNT = Measure("amount", Aggregation.SUM)


@pytest.fixture
def report():
    return parse_report(REPORT)


@pytest.fixture
def rows():
    return pd.DataFrame({"region": ["North", "South", None], AMOUNT.alias: [1.5, 2.0, 4.0]})


@pytest.fixture
def made(monkeypatch):
    """How many charts were made."""
    chart_engine._DRAWN.clear()
    monkeypatch.delenv(chart_engine.VAR, raising=False)
    count, build = [], charts.build
    monkeypatch.setattr(charts, "build", lambda *a, **k: count.append(1) or build(*a, **k))
    yield count
    chart_engine._DRAWN.clear()


@pytest.fixture
def sent(monkeypatch):
    """What the page sends the browser for each chart."""
    from streamlit.delta_generator import DeltaGenerator

    out, enqueue = [], DeltaGenerator._enqueue

    def spy(self, kind, proto, *a, **k):
        if "vega" in kind:
            out.append(proto.SerializeToString(deterministic=True))
        return enqueue(self, kind, proto, *a, **k)

    monkeypatch.setattr(DeltaGenerator, "_enqueue", spy)
    return out


def test_the_same_chart_is_made_once_and_sent_the_same(report, rows, made, sent, monkeypatch):
    for _ in range(3):
        chart_engine.show(rows.copy(), ChartType.COLUMN, report, "region", [AMOUNT], height=300)
    assert len(made) == 1 and len(sent) == 3 and len(set(sent)) == 1
    monkeypatch.setattr(chart_engine, "_writer", lambda: None)  # a Streamlit without the step: as Altair's own chart
    chart_engine.show(rows, ChartType.COLUMN, report, "region", [AMOUNT], height=300)
    assert len(made) == 2 and sent[-1] == sent[0]


def test_streamlit_still_has_the_step():
    assert chart_engine._writer() is not None, "charts are made again each time: see _writer"


def test_the_run_of_the_rows_makes_no_other_chart(report, rows, made):
    for run in ("a", "b"):
        rows.attrs = {"run_id": run, "read_at": len(run)}
        chart_engine.show(rows, ChartType.COLUMN, report, "region", [AMOUNT])
        assert rows.attrs["run_id"] == run
    assert len(made) == 1


@pytest.mark.parametrize("other", [
    {"rows": lambda d: d.assign(region=["North", "East", None])},
    {"rows": lambda d: d.assign(**{AMOUNT.alias: [1.5, 2.0, 4.0000001]})},
    {"rows": lambda d: d.iloc[:2]},  # what a reader with fewer rights is given
    {"kind": ChartType.BAR},
    {"report": {"time_zone": "Europe/Paris"}},
    {"report": {"title": "Other"}},
    {"colors": {"North": "#ff0000"}},
    {"fmt": ChartFormat(empty=Empty.ZERO)},
    {"legend_width": 200},
    {"height": 301},
])
def test_anything_that_differs_makes_another_chart(report, rows, made, other):
    def draw(rows=lambda d: d, kind=ChartType.COLUMN, report=None, height=300, **more):
        asked = base.model_copy(update=report or {})
        chart_engine.show(rows(frame), kind, asked, "region", [AMOUNT], height=height, **more)

    base, frame = report, rows
    draw(), draw(**other)
    assert len(made) == 2


def test_the_readers_language_and_colours_make_another_chart(report, rows, made, monkeypatch):
    def draw():
        chart_engine.show(rows, ChartType.COLUMN, report, "region", [AMOUNT])

    draw()
    with i18n.spoken("fr"):
        draw()
    assert len(made) == 2
    for n, name in enumerate(("line", "ink", "soft"), 3):
        monkeypatch.setattr(theme, name, lambda n=n: f"#00000{n}")
        draw()
        assert len(made) == n
    monkeypatch.setattr(theme, "series", lambda: ["#123456", "#654321"])
    draw()
    assert len(made) == 6


@pytest.mark.parametrize("kind", [ChartType.LINE, ChartType.COLUMN_STACKED, ChartType.DONUT, ChartType.BAR])
def test_every_kind_is_sent_the_same_from_memory(report, made, sent, monkeypatch, kind):
    df = pd.DataFrame({"day": pd.to_datetime(["2026-01-01", "2026-02-01"] * 2, utc=True), "region": ["N", "N", "S", None],
                       AMOUNT.alias: [1.0, 2.0, None, 4.0]})
    x, color, grain = ("region", None, None) if kind.one_dimension or kind is ChartType.BAR else ("day", "region", Grain.MONTH)
    args = (df, kind, report, x, [AMOUNT], color, grain)
    chart_engine.show(*args), chart_engine.show(*args)
    monkeypatch.setattr(chart_engine, "_writer", lambda: None)
    chart_engine.show(*args)
    assert len(made) == 2 and len(sent) == 3 and len(set(sent)) == 1


def test_what_a_caller_changes_is_its_own():
    kept = keep.Keep(size=10_000, seconds=60)
    kept.get("a", lambda: {"x": [1]})["x"].append(2)
    kept.get("a", dict)["x"].append(3)
    assert kept.get("a", dict) == {"x": [1]}


def test_the_least_used_goes_first_and_all_go_with_time():
    now = [0.0]
    kept = keep.Keep(size=2500, seconds=60, clock=lambda: now[0])
    for name in "ab":
        kept.get(name, lambda: b"." * 1000)
    kept.get("a", bytes)
    kept.get("c", lambda: b"." * 1000)
    assert set(kept._kept) == {"a", "c"} and kept._used <= 2500
    kept.get("large", lambda: b"." * 5000)
    assert "large" not in kept._kept
    now[0] = 61
    assert kept.get("a", lambda: 1) == 1 and set(kept._kept) == {"a"}


def test_a_thing_larger_than_the_store_leaves_the_others():
    kept = keep.Keep(size=2500, seconds=60)
    kept.get("small", lambda: b"s")
    assert kept.get("large", lambda: b"l" * 5000) == b"l" * 5000
    assert kept.get("small", lambda: b"made again") == b"s"


def test_what_cannot_be_written_down_is_made_each_time():
    assert keep.key(lambda: 1) is None
    kept = keep.Keep(size=100, seconds=60)
    assert [kept.get(None, lambda n=n: n) for n in (1, 2)] == [1, 2] and not kept._kept
