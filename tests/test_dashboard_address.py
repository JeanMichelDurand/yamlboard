"""A dashboard's address: its period, its date step and its filters, read once and written as they change."""

import json
import shutil
from datetime import date

import pytest

from tests.conftest import EXAMPLES
from tests.test_dashboards import APP
from yamlboard import board, settings, url_state
from yamlboard.dashboards import Settings, Variable
from yamlboard.engine import Workspace
from yamlboard.schema import Grain

REPORTS = Workspace.open(EXAMPLES).reports
VARIABLES = {"region": REPORTS["sales"], "order_date": REPORTS["sales"], "quantity": REPORTS["sales"], "gone": None}


def read(**query):
    return url_state.read_dashboard({k.replace("filter_", "filter:"): v for k, v in query.items()}, VARIABLES)


def test_what_a_link_may_set():
    link = read(period="custom", **{"from": "2026-01-01", "to": "2026-01-31"}, grain="week", filter_region='["North","South"]',
                filter_order_date='["2026-01-02","2026-01-03"]', filter_quantity="[]", other="x")
    assert (link.period, link.dates, link.grain) == ("custom", (date(2026, 1, 1), date(2026, 1, 31)), "week")
    assert link.values == {"region": ["North", "South"], "order_date": [date(2026, 1, 2), date(2026, 1, 3)], "quantity": []}
    assert not link.skipped
    assert (read(period="none", grain="none").period, read(period="last_month").period) == ("none", "last_month")


@pytest.mark.parametrize("query", [
    {"period": "SECRET"}, {"period": "custom"}, {"period": "custom", "from": "2026-02-01", "to": "2026-01-01"},
    {"period": "custom", "from": "SECRET", "to": "2026-01-01"}, {"grain": "SECRET"}, {"filter_gone": '["SECRET"]'}, {"filter_nope": '["SECRET"]'},
    {"filter_region": "SECRET"}, {"filter_region": '{"a": "SECRET"}'}, {"filter_region": '[["SECRET"]]'}, {"filter_region": "null"},
    {"filter_quantity": '["SECRET"]'}, {"filter_order_date": '["SECRET", "2026-01-01"]'}, {"filter_order_date": '["2026-01-01"]'},
    {"filter_order_date": '["2026-02-01", "2026-01-01"]'}, {"filter_quantity": "[1e999]"}, {"filter_region": "[true]"}, {"filter_region": "[5]"},
    {"from": "SECRET"}, {"from": "2026-01-01", "to": "2026-01-31"}])
def test_what_a_link_may_not_set_is_said_without_its_value(query):
    link = read(**query)
    assert len(link.skipped) == 1 and "SECRET" not in link.skipped[0]
    assert not link.period and not link.grain and not link.values


def test_a_link_too_deep_or_too_long_is_left_out():
    deep = read(filter_region="[" * 200_000)
    assert len(deep.skipped) == 1 and not deep.values
    most = read(filter_region=json.dumps([str(i) for i in range(1000)]))
    assert len(most.values["region"]) == 1000 and not most.skipped
    long = read(filter_region=json.dumps([str(i) for i in range(1001)]))
    assert long.skipped == ["the filter on Region: more than 1000 values"] and not long.values


def test_an_unknown_filter_is_said_once_without_its_name():
    link = read(filter_nope="[]", **{"filter_" + "x" * 5000: "[]", "filter_![](https://x.example/i.png)": "[]"})
    assert link.skipped == ["a filter this dashboard does not have"]


def test_the_reserved_word_names_no_period_and_no_grain():
    from yamlboard import times

    assert url_state.NONE not in {*times.PERIODS, settings.CUSTOM, *(g.value for g in Grain)}


def test_dates_beside_a_named_period_are_said_and_a_value_twice_is_one():
    link = read(period="last_month", **{"from": "2026-01-01", "to": "2026-01-31"}, filter_region='["West","West"]')
    assert link.period == "last_month" and not link.dates and link.values == {"region": ["West"]}
    assert link.skipped == ["the dates of the period"]


def test_only_what_differs_from_the_file_is_written():
    filed, given = Settings("last_month", grain=Grain.DAY), [Variable("region", ("North",)), Variable("order_date")]

    def written(now, *values):
        return url_state.write_dashboard(filed, now, given, values or given)

    assert written(filed) == {}
    assert written(Settings()) == {"period": "none", "grain": "none"}
    days = (date(2026, 1, 1), date(2026, 1, 31))
    assert written(Settings(settings.CUSTOM, days, Grain.WEEK)) == {
        "period": "custom", "from": "2026-01-01", "to": "2026-01-31", "grain": "week"}
    assert written(Settings(settings.CUSTOM, None, Grain.DAY)) == {}  # a second date to pick
    out = written(filed, Variable("region"), Variable("order_date", days))
    assert out == {"filter:region": "[]", "filter:order_date": '["2026-01-01","2026-01-31"]'}
    assert url_state.read_dashboard(out, VARIABLES).values == {"region": [], "order_date": list(days)}


# --- the page ---


@pytest.fixture
def folder(tmp_path, monkeypatch):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    for name in ("A", "B"):
        (out / "dashboards" / f"{name}.json").write_text(json.dumps({
            "yamlboard_dashboard": 1, "name": name, "variables": [{"field": "region", "values": ["East"]}], "cells": [{"report": "sales"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(out))
    return out


def opened(**query):
    """The dashboards' page as a link opens it."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=60)
    at.switch_page("board_pages/dashboard.py")
    for k, v in query.items():
        at.query_params[k.replace("filter_", "filter:")] = v
    at.run()
    assert not at.exception and not at.error
    return at


def kept(at):
    return {k: v[0] if isinstance(v, list) else v for k, v in dict(at.query_params).items() if url_state.is_dashboard_key(k)}


def control(at, kind, name):
    return next(w for w in getattr(at, kind) if w.key.endswith(name) and ":c" not in w.key)


def said(at):
    return next(c.value for c in at.main.caption if c.value.startswith("Sum of Amount"))


def test_a_link_opens_the_same_view_and_follows_the_page(folder):
    asked = {"period": "last_month", "grain": "day", "filter:region": '["North","West"]'}
    at = opened(dashboard="B", **asked)
    assert at.title[0].value == "B" and "One month to today" in said(at) and "(day)" in said(at) and "Region: North, West" in said(at)
    assert kept(at) == asked and not at.main.warning
    control(at, "selectbox", "period").set_value("last_7_days").run()
    control(at, "multiselect", "var:region").set_value([]).run()
    assert kept(at) == {"period": "last_7_days", "grain": "day", "filter:region": "[]"}
    at.button(key=next(b.key for b in at.button if b.key.endswith(":reset"))).click().run()
    assert kept(at) == {} and "Region: East" in said(at)


def test_a_link_of_before_opens_as_the_file_says(folder):
    at = opened(dashboard="B")
    assert at.title[0].value == "B" and "Region: East" in said(at) and kept(at) == {} and not at.main.warning


def test_another_dashboard_does_not_take_what_the_address_has(folder):
    at = opened(dashboard="B", period="last_month", filter_region='["North"]')
    at.selectbox(key="dashboard").set_value("A").run()
    assert at.title[0].value == "A" and "Region: East" in said(at) and kept(at) == {}
    at.selectbox(key="dashboard").set_value("B").run()
    assert "Region: North" in said(at) and kept(at) == {"period": "last_month", "filter:region": '["North"]'}


def test_a_dashboard_that_is_gone_gives_its_filters_to_no_other(folder):
    at = opened(dashboard="Gone", period="last_month", filter_region='["North"]')
    assert at.title[0].value == "A" and "Region: East" in said(at) and kept(at) == {}
    assert "which is not here" in at.main.warning[0].value


def test_what_is_refused_is_left_out_and_said_once(folder, caplog):
    path = folder / "sales.yml"
    text = path.read_text(encoding="utf-8")
    at = opened(dashboard="B", period="SECRET", grain="day", filter_region='["West"]', filter_product='["SECRET"]')
    [warning] = at.main.warning
    assert "the period" in warning.value and "a filter this dashboard does not have" in warning.value and "SECRET" not in warning.value
    assert "Region: West" in said(at) and kept(at) == {"grain": "day", "filter:region": '["West"]'}
    at.run()
    assert not at.main.warning and "SECRET" not in caplog.text
    # The field is not filterable any more.
    data = text.split("- name: region")
    assert len(data) == 2
    path.write_text(data[0] + "- name: region" + data[1].replace("filterable: true", "filterable: false", 1), encoding="utf-8")
    board._workspace.clear()
    at = opened(dashboard="B", filter_region='["West"]')
    assert "region" in at.main.warning[0].value and "West" not in said(at) and kept(at) == {}


@pytest.mark.parametrize("text", ["![](https://x.example/i.png)", "[x](https://x.example)"])
def test_markdown_in_an_address_is_shown_as_text(folder, text):
    from yamlboard.kept_dashboards import as_text

    at = opened(dashboard="B", filter_region=json.dumps([text]), **{"filter_" + text: "[]", "period": text})
    shown = [e.value for kind in ("caption", "warning", "markdown", "error", "info") for e in getattr(at.main, kind)]
    assert not [s for s in shown if text in s]
    assert as_text(text) in said(at)


def test_a_value_that_another_report_refuses_is_shown_as_text(folder):
    """The dashboard's filter is a text in its first report and a number in its second."""
    text = (folder / "sales.yml").read_text(encoding="utf-8")
    head, tail = text.split("- name: region", 1)
    (folder / "other.yml").write_text(head.replace("order_date, region,", "order_date, 1 as region,", 1).replace("id: sales", "id: other", 1) + "- name: region" + "\n    type: integer" + tail, encoding="utf-8")
    path = folder / "dashboards" / "B.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"cells": [{"report": "sales"}, {"report": "other"}]}))
    board._workspace.clear()
    text = "![](https://x.example/i.png)"
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=60)
    at.switch_page("board_pages/dashboard.py")
    at.query_params["dashboard"], at.query_params["filter:region"] = "B", json.dumps([text])
    at.run()
    assert not at.exception
    shown = [t for kind in ("caption", "warning", "markdown", "error") for e in getattr(at.main, kind) for t in (e.value, getattr(e, "help", "")) if t]
    assert any("integer" in t for t in shown) and not [t for t in shown if text in t]


def test_the_colours_set_on_a_dashboard_show_the_datas_values_as_text(folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    path = folder / "dashboards" / "B.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"colors": {"region": {"![](https://x.example/i.png)": "#112233"}}}))
    at = opened(dashboard="B")
    at.button(key="dashboard:edit").click().run()
    [caption] = [c.value for c in at.main.caption if c.value.startswith("Set on the dashboard")]
    assert "![](" not in caption and "Region" in caption


def test_the_editor_starts_from_the_file(folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    at = opened(dashboard="B", filter_region='["West"]')
    at.button(key="dashboard:edit").click().run()
    assert not at.exception and kept(at) == {} and "Region: East" in said(at)


@pytest.mark.parametrize("values", ["[]", '["South"]', '["North","South"]'])
def test_a_link_never_widens_the_rows_a_reader_sees(tmp_path, monkeypatch, request, values):
    import streamlit as st

    st.cache_data.clear()  # each statement has to run, here and in the tests after
    request.addfinalizer(st.cache_data.clear)
    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    out = tmp_path / "rls"
    shutil.copytree(EXAMPLES.parent / "rls", out)
    (out / "dashboards").mkdir(exist_ok=True)
    (out / "dashboards" / "R.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "R", "variables": [{"field": "region", "values": ["North"]}], "cells": [{"report": "regional_sales"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(out))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"email": "ana@example.com", "email_verified": True})
    board._access.clear()
    real, seen = board.run, []
    monkeypatch.setattr(board, "run", lambda engine, stmt: seen.append(stmt.binds) or real(engine, stmt))
    at = opened(dashboard="R", filter_region=values, filter_reader_regions='["South"]')
    assert at.title[0].value == "R" and "a filter this dashboard does not have" in at.main.warning[0].value
    assert kept(at) == {"filter:region": values}
    held = [v for b in seen for k, v in b.items() if k.startswith("yb_r_regions")]
    assert held and set(held) == {"North"}
