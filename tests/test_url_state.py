"""A report's filters, periods and parameters in the page address (``url_state``), and the board reading them."""

import json
import re
from datetime import date
from pathlib import Path

import pytest

from yamlboard import query as q
from yamlboard import url_state
from yamlboard.schema import load_reports

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(scope="module")
def sales():
    reports, _ = load_reports(EXAMPLES / "reports")
    return reports["sales"]


def test_a_link_round_trips(sales):
    filters = [q.Filter("region", "in", ("North", "East")), q.Filter("order_date", "between", (date(2026, 1, 1), None)),
               q.Filter("channel", "is_null")]
    params = {"start": date(2026, 1, 1), "end": date(2026, 3, 31)}
    first = {"start": date(2025, 12, 23), "end": date(2026, 12, 23)}
    out = url_state.write(sales, filters, {"start": "custom"}, params, first)
    assert out["sales:period:start"] == "custom" and out["sales:param:start"] == "2026-01-01"
    link = url_state.read(sales, {k: v for k, v in out.items() if v is not None})
    assert link.filters == filters and link.periods == {"start": "custom"} and link.params == params and not link.skipped


def test_defaults_leave_the_address(sales):
    out = url_state.write(sales, [], {"start": "last_year"}, {"start": date(2026, 1, 1)}, {"start": date(2026, 1, 1)})
    assert set(out.values()) == {None}  # every key removed: the report opens as its YAML sets it
    out = url_state.write(sales, [], {"start": "last_month"}, {"start": date(2020, 1, 1)}, {})
    assert out["sales:period:start"] == "last_month" and out["sales:param:start"] is None  # not custom: computed


def test_invalid_values_are_left_out_and_said(sales):
    bad = [{"field": "region", "op": "in", "values": ["North"]}, {"field": "nope", "op": "in", "values": [1]},
           {"field": "quantity", "op": "in", "values": ["many"]}, {"field": "region", "op": "drop", "values": []}]
    link = url_state.read(sales, {"sales:filters": json.dumps(bad), "sales:period:start": "forever",
                                  "sales:param:start": "yesterday", "sales:param:end": "2026-02-30"})
    assert link.filters == [q.Filter("region", "in", ("North",))]
    assert len(link.skipped) == 6 and not link.periods and not link.params
    assert url_state.read(sales, {"sales:filters": "{not json"}).skipped == ["the filters are not readable"]


def test_reader_values_are_never_read_from_the_address():
    reports, _ = load_reports(EXAMPLES / "rls")
    r = reports["regional_sales"]
    link = url_state.read(r, {"regional_sales:param:reader_regions": "South", "reader_regions": "South",
                              "regional_sales:reader_regions": "South"})
    assert link.params == {} and link.filters is None  # nothing a coerce_parameters call could trust


def _board(monkeypatch, folder):
    from streamlit.testing.v1 import AppTest

    from yamlboard import access

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    return AppTest.from_file(str(Path(access.__file__).with_name("app.py")), default_timeout=60)


def test_the_board_opens_a_link_and_writes_the_address(monkeypatch):
    pytest.importorskip("streamlit")
    at = _board(monkeypatch, EXAMPLES / "reports")
    at.query_params["report"] = "Sales"
    at.query_params["sales:filters"] = json.dumps([{"field": "region", "op": "in", "values": ["West"]},
                                                   {"field": "quantity", "op": "in", "values": ["many"]}])
    at.query_params["sales:period:start"] = "last_month"
    at.run()
    assert not at.exception
    assert at.session_state["sales:filters"] == [q.Filter("region", "in", ("West",))]
    assert at.session_state["sales:period:start"] == "last_month"
    assert any("Left out of the link" in w.value and "quantity" in w.value for w in at.warning)
    # AppTest gives a query parameter as a list in some Streamlit versions, as a string in others.
    written = at.query_params["sales:filters"]
    written = written if isinstance(written, str) else written[0]
    assert json.loads(written) == [{"field": "region", "op": "in", "values": ["West"]}]
    at.run()
    assert not any("Left out of the link" in w.value for w in at.warning)  # said once


def test_a_link_cannot_set_a_readers_values(monkeypatch):
    from yamlboard import board

    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"email": "ana@example.com", "email_verified": True})
    board._access.clear()
    real, seen = board.run, []  # what reaches the database, whatever the cache or the page's own reference
    monkeypatch.setattr(board, "run", lambda engine, stmt: seen.append(stmt.binds) or real(engine, stmt))
    at = _board(monkeypatch, EXAMPLES / "rls")
    for k in ("regional_sales:param:reader_regions", "reader_regions", "regional_sales:reader_regions"):
        at.query_params[k] = "South"
    at.query_params["regional_sales:filters"] = json.dumps([{"field": "region", "op": "in", "values": ["South"]}])
    at.run()
    assert not at.exception
    assert at.session_state["yb:reader"]["regions"] == ("North",)
    region_binds = [v for b in seen for k, v in b.items() if k.startswith("yb_r_regions")]
    assert region_binds and set(region_binds) == {"North"}  # the filter narrows; it never widens the reader's rows


def test_review_cases(sales):
    from decimal import Decimal

    from yamlboard import settings

    nested = [{"field": "region", "op": "in", "values": [["a"], {"x": 1}]}]
    assert url_state.read(sales, {"sales:filters": json.dumps(nested)}).filters == []  # scalars only
    assert settings.filter_entries([q.Filter("amount", "in", (Decimal("12.50"), Decimal(3)))]) == [
        {"field": "amount", "op": "in", "values": [12.5, 3]}]  # a NUMERIC column's value writes as JSON
    assert url_state._param(url_state.FieldType.STRING, "") == ""  # an emptied text reopens empty
    assert url_state.is_link_key("sales:filters") and url_state.is_link_key("a:param:b")
    assert not url_state.is_link_key("sales:chart") and not url_state.is_link_key("report")


def test_a_link_key_leaves_the_reports_stored_settings_applied(sales):
    from yamlboard import local_settings, settings

    stored = settings.dumps({"yamlboard_settings": settings.VERSION,
                             "reports": {"sales": {"chart": "bar", "filters": [
                                 {"field": "region", "op": "in", "values": ["North"]}]}}})
    keys, rids = local_settings.restored_keys(stored, {"sales": sales}, {"sales:filters"})
    assert "sales:filters" not in keys and keys.get("sales:chart") is not None and rids == ["sales"]
    keys, _ = local_settings.restored_keys(stored, {"sales": sales}, {"sales:chart"})
    assert keys == {}  # a view choice in the address: the link sets the view, the store none of it


def test_switching_reports_drops_the_others_link_keys(monkeypatch):
    pytest.importorskip("streamlit")
    at = _board(monkeypatch, EXAMPLES / "reports")
    at.query_params["report"] = "Sales"
    at.query_params["sales:filters"] = json.dumps([{"field": "region", "op": "in", "values": ["West"]}])
    at.run()
    assert "sales:filters" in at.query_params
    at.selectbox(key="report").set_value("ash-activity").run()
    assert not at.exception and "sales:filters" not in at.query_params


# A link is written by whoever sends it: what it holds is shown, never read as Markdown.
HOSTILE = ["![i](http://e.example/pixel.png)", "[Sign in again](http://e.example/login)", "http://e.example/bare"]


def _formatted(at) -> list[str]:
    """The page's texts that Streamlit would make an image or a link of."""
    texts = [str(e.value) for kind in ("caption", "markdown", "error", "warning", "info", "toast") for e in at.get(kind)]
    return [t for t in texts if "e.example" in t.replace("\\", "") and re.search(r"(?<!\\)\]\(|https?://(?!\u2060)", t)]


def test_a_links_filter_values_are_shown_as_text(monkeypatch):
    at = _board(monkeypatch, EXAMPLES / "reports")
    at.query_params["report"] = "Sales"
    at.query_params["sales:filters"] = json.dumps([{"field": "region", "op": "in", "values": HOSTILE}])
    at.run()
    assert not at.exception and at.session_state["sales:filters"][0].values == tuple(HOSTILE)
    assert any("Sign in again" in c.value for c in at.caption)
    assert not _formatted(at)


def test_a_links_refused_values_are_shown_as_text(monkeypatch):
    at = _board(monkeypatch, EXAMPLES / "reports")
    at.query_params["report"] = "Sales"
    at.query_params["sales:filters"] = json.dumps([{"field": "quantity", "op": "in", "values": [HOSTILE[1]]}])
    at.query_params["sales:period:start"] = HOSTILE[0]
    at.query_params["sales:start"] = HOSTILE[1]
    at.run()
    assert not at.exception and any("Left out of the link" in w.value and "pixel" in w.value for w in at.warning)
    assert not _formatted(at)


def test_an_infinite_number_in_a_link_is_left_out(sales):
    link = url_state.read(sales, {"sales:filters": '[{"field":"quantity","op":"in","values":[1e999]}]'})
    assert link.filters == [] and "quantity" in link.skipped[0]


def test_a_link_nested_too_deep_is_left_out(sales):
    link = url_state.read(sales, {"sales:filters": "[" * 200_000})
    assert link.filters is None and len(link.skipped) == 1


@pytest.mark.parametrize("sizes, kept", [([1000], 1), ([1001], 0), ([600, 600], 1)])
def test_a_link_with_more_values_than_a_filter_takes_is_left_out(sales, sizes, kept):
    entries = [{"field": "region", "op": "in", "values": [f"{i}-{n}" for n in range(size)]} for i, size in enumerate(sizes)]
    link = url_state.read(sales, {"sales:filters": json.dumps(entries)})
    assert len(link.filters) == kept and len(link.skipped) == len(sizes) - kept
    assert all("more than 1000 values" in s for s in link.skipped)


@pytest.mark.parametrize("value, kept", [(10**38 - 1, 1), (-(10**38), 0), (1e308, 0)])
def test_a_whole_number_that_no_database_holds_is_left_out(sales, value, kept):
    link = url_state.read(sales, {"sales:filters": json.dumps([{"field": "quantity", "op": "in", "values": [value]}])})
    assert len(link.filters) == kept and len(link.skipped) == 1 - kept
    link = url_state.read_dashboard({"filter:quantity": json.dumps([value])}, {"quantity": sales})
    assert len(link.values) == kept and len(link.skipped) == 1 - kept


def test_the_address_names_the_report_that_opens(monkeypatch):
    pytest.importorskip("streamlit")

    def address(at):
        text = at.query_params.get("report")
        return text[0] if isinstance(text, list) else text

    at = _board(monkeypatch, EXAMPLES / "reports").run()
    first = at.selectbox(key="report")
    assert not at.exception and first.value and address(at) == first.options[0]


def test_an_address_that_names_no_report_opens_the_first_and_says_so(monkeypatch):
    pytest.importorskip("streamlit")
    at = _board(monkeypatch, EXAMPLES / "reports")
    at.query_params["report"] = "Nothing of the kind"
    at.run()
    name = at.query_params["report"]
    assert not at.exception and (name if isinstance(name, str) else name[0]) == at.selectbox(key="report").options[0]
    [said] = [w.value for w in at.warning if "address" in w.value]
    assert "Nothing" not in said
    at.run()
    assert not [w for w in at.warning if "address" in w.value]
