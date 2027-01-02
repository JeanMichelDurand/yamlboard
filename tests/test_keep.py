"""Charts made once (``keep``, ``chart_engine``): the same one again only for the same rows, settings, language and colours."""

import random
from datetime import datetime, timedelta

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
FILL = charts.fill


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


def filled(report, rows, **given):
    asked = {"kind": ChartType.COLUMN_STACKED, "report": report, "x": "day", "measures": [AMOUNT], "color": "region", "x_grain": Grain.MONTH,
             "empty": Empty.GAPS, "span": None, "trim": False} | given
    return chart_engine.filled(charts.fill, (rows,), **asked)


@pytest.fixture
def days():
    return pd.DataFrame({"day": pd.to_datetime(["2026-10-01", "2026-12-01", "2026-12-01"]), "region": ["North", "South", None], AMOUNT.alias: [1.5, 2.0, 4.0]})


@pytest.fixture
def fills(monkeypatch):
    """How many times rows were filled."""
    chart_engine._DRAWN.clear()
    count = []

    def spy(*a):
        count.append(1)
        return FILL(*a)

    monkeypatch.setattr(charts, "fill", spy)
    yield count
    chart_engine._DRAWN.clear()


def test_rows_are_filled_once_and_as_they_were(report, days, fills):
    days.attrs["run_id"] = "one"
    first = filled(report, days)
    days.attrs["run_id"] = "two"  # another run of the same rows
    first.loc[:, AMOUNT.alias] = 0  # its own: the next reader's are as they were made
    again = filled(report, days)
    assert len(fills) == 1 and not again.attrs
    pd.testing.assert_frame_equal(again, FILL(
        days, ChartType.COLUMN_STACKED, report, "day", [AMOUNT], "region", Grain.MONTH))
    filled(report, days.assign(region=["North", "South", "West"]))
    filled(report, days, empty=Empty.ZERO)
    filled(report, days, x_grain=Grain.QUARTER)
    assert len(fills) == 4


def test_too_many_cells_is_kept_too(report, fills, monkeypatch):
    monkeypatch.setattr("yamlboard.query.MAX_GROUPS", 3)
    rows = pd.DataFrame({"day": pd.to_datetime(["2026-10-01", "2026-12-01"]), "region": ["North", "South"], AMOUNT.alias: [1.5, 2.0]})
    assert filled(report, rows) is None and filled(report, rows) is None and len(fills) == 1


@pytest.mark.parametrize(("grain", "later", "same"), [
    (Grain.MONTH, "2026-12-30 10:14:59", True), (Grain.MONTH, "2027-01-01 00:00", False), (Grain.DAY, "2026-12-31 00:00", False),
    (Grain.MINUTE, "2026-12-30 10:00:59", True), (Grain.MINUTE, "2026-12-30 10:01", False)])
def test_a_period_that_is_not_over_is_filled_up_to_now(report, days, fills, monkeypatch, grain, later, same):
    """Kept for an hour, a chart would else miss the day that has begun."""
    rows = days.assign(day=pd.to_datetime(["2026-12-30 09:58"] * 3) if grain is Grain.MINUTE else days["day"])
    span = (datetime(2026, 12, 30, 9, 58) if grain is Grain.MINUTE else datetime(2026, 10, 1), datetime(2027, 2, 1))
    seen = []
    for now in ("2026-12-30 10:00", later):
        monkeypatch.setattr("yamlboard.times.now", lambda *_, at=now: datetime.fromisoformat(at))
        seen.append(filled(report, rows, x_grain=grain, span=span))
        pd.testing.assert_frame_equal(seen[-1], FILL(
            rows, ChartType.COLUMN_STACKED, report, "day", [AMOUNT], "region", grain, Empty.GAPS, span))
    assert (len(fills) == 1) is same
    assert seen[0].equals(seen[1]) is same


def test_the_last_days_are_filled_once_a_quarter_of_an_hour(report, days, fills, monkeypatch):
    """On a timestamp, both ends of "Last 7 days" move with the clock."""
    for minute in (16, 17, 29):
        now = datetime(2026, 12, 7, 10, minute, 30)
        monkeypatch.setattr("yamlboard.times.now", lambda *_, at=now: at)
        filled(report, days, x_grain=Grain.DAY, span=(now - timedelta(days=7), now + timedelta(minutes=1)))
    assert len(fills) == 1


def test_an_empty_result_that_began_this_quarter_has_its_period(report, days, fills, monkeypatch):
    now = datetime(2026, 12, 7, 16, 12)
    monkeypatch.setattr("yamlboard.times.now", lambda *_: now)
    span = (datetime(2026, 12, 7, 16, 2), datetime(2026, 12, 7, 16, 13))
    asked = {"kind": ChartType.COLUMN, "color": None, "x_grain": Grain.HOUR, "span": span}
    assert len(filled(report, days[["day", AMOUNT.alias]].head(0), **asked)) == 1


def test_any_span_is_filled_as_without_keeping(report, days, fills, monkeypatch):
    chance = random.Random(1)
    start = datetime(2026, 12, 7, 15)

    def moment():
        return start + timedelta(seconds=chance.randint(0, 9000))

    for _ in range(600):
        now, span, grain = moment(), (moment(), moment()), chance.choice([Grain.MINUTE, Grain.HOUR, Grain.DAY])
        monkeypatch.setattr("yamlboard.times.now", lambda *_, at=now: at)
        step = {Grain.MINUTE: {"second": 0}, Grain.HOUR: {"minute": 0, "second": 0}, Grain.DAY: {"hour": 0, "minute": 0, "second": 0}}[grain]
        rows = pd.DataFrame({"day": pd.to_datetime([moment().replace(**step)] * chance.randint(0, 1)), "region": "North", AMOUNT.alias: 1.5})
        wanted = FILL(rows, ChartType.COLUMN_STACKED, report, "day", [AMOUNT], "region", grain, Empty.GAPS, span, now)
        pd.testing.assert_frame_equal(filled(report, rows, x_grain=grain, span=span), wanted)
        bare = rows[["day", AMOUNT.alias]]
        wanted = FILL(bare, ChartType.COLUMN, report, "day", [AMOUNT], None, grain, Empty.GAPS, span, now)
        pd.testing.assert_frame_equal(filled(report, bare, kind=ChartType.COLUMN, color=None, x_grain=grain, span=span), wanted)


@pytest.fixture
def figures(monkeypatch):
    """Plotly's charts: how many were made, and what the page sends the browser for each."""
    pytest.importorskip("plotly")
    from streamlit.delta_generator import DeltaGenerator

    from yamlboard import charts_plotly

    chart_engine._DRAWN.clear()
    monkeypatch.setenv(chart_engine.VAR, "plotly")
    made, sent, build, enqueue = [], [], charts_plotly.build, DeltaGenerator._enqueue
    monkeypatch.setattr(charts_plotly, "build", lambda *a, **k: made.append(1) or build(*a, **k))

    def spy(self, kind, proto, *a, **k):
        if "plotly" in kind:
            sent.append(proto.spec)
        return enqueue(self, kind, proto, *a, **k)

    monkeypatch.setattr(DeltaGenerator, "_enqueue", spy)
    yield made, sent
    chart_engine._DRAWN.clear()


def test_a_plotly_chart_is_made_once_and_sent_as_streamlit_sends_a_new_one(report, rows, figures):
    import plotly.io

    from yamlboard import charts_plotly

    made, sent = figures
    asked = (rows, ChartType.COLUMN, report, "region", AMOUNT)
    for _ in range(3):
        chart_engine.show(*asked)
    assert len(made) == 1 and len(set(sent)) == 1
    fresh = charts_plotly.build(*asked)
    ink = {"tickfont_color": theme.soft(), "title_font_color": theme.soft()}
    fresh.update_xaxes(**ink)
    fresh.update_yaxes(**ink)
    assert sent[0] == plotly.io.to_json(fresh, validate=False)


def test_a_plotly_chart_of_other_rows_or_colours_is_another(report, rows, figures, monkeypatch):
    made, sent = figures
    chart_engine.show(rows, ChartType.COLUMN, report, "region", AMOUNT)
    chart_engine.show(rows.head(2), ChartType.COLUMN, report, "region", AMOUNT)  # a reader with other rights
    chart_engine.show(rows, ChartType.LINE, report, "region", AMOUNT)
    monkeypatch.setattr(theme, "soft", lambda: "#123456")
    chart_engine.show(rows, ChartType.COLUMN, report, "region", AMOUNT)
    assert len(made) == len(set(sent)) == 4 and "#123456" in sent[-1]


def test_an_engine_never_gets_what_the_other_made(report, rows, figures, monkeypatch):
    made, sent = figures
    chart_engine.show(rows, ChartType.COLUMN, report, "region", AMOUNT)
    monkeypatch.setenv(chart_engine.VAR, "vega")
    chart_engine.show(rows, ChartType.COLUMN, report, "region", AMOUNT)
    monkeypatch.setenv(chart_engine.VAR, "plotly")
    chart_engine.show(rows, ChartType.COLUMN, report, "region", AMOUNT)
    assert len(made) == 1 and len(sent) == 2
