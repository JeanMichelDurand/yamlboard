"""A field's ``link``: the address of another report filtered on the row's values, or no link at all."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl, unquote

import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

import yamlboard
from yamlboard import board, links, local_settings, settings, sort_table, url_state
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import for_name
from yamlboard.engine import engine_for, run
from yamlboard.schema import Report

APP = Path(yamlboard.__file__).with_name("app.py")
TYPES = ("string", "integer", "number", "boolean", "date", "timestamp")


def source(link, name="v", ftype="string", **more):
    return Report.model_validate({"id": "s", "title": "Source", "sql": "select 1", "fields": [
        {"name": name, "type": ftype, "link": link, **more}, {"name": "other"}]})


def target(**more):
    return Report.model_validate({"id": "t", "title": "Target & co", "sql": "select 1", "fields": [
        *({"name": f"f_{t}", "type": t, "filterable": True} for t in TYPES), {"name": "closed"}], **more})


def opened(link, to):
    """What the target reads of the address, as its page does."""
    assert link.startswith("?") and " " not in link
    query = dict(parse_qsl(link[1:], keep_blank_values=True))
    assert query["report"] == to.name
    read = url_state.read(to, query)
    assert not read.skipped
    return read


def follow(value, ftype="string", to_type=None):
    s, to = source({"report": "t", "filters": {f"f_{to_type or ftype}": "v"}}, ftype=ftype), target()
    assert not links.problems(s, {"s": s, "t": to})
    found = links.href(s, s.field_map["v"].link, to, {"v": value})
    return found and opened(found, to).filters


@pytest.mark.parametrize("text", ["a&b=c", "#1", "100%", "%20", "+", "it's", '"q"', "\\", "é ñ 漢字 🎉", " edge ", "a\nb", "?x=1",
                                  "'; drop table t; --", "https://evil.example/", "javascript:alert(1)", "", "x" * 3000])
def test_a_text_arrives_as_it_is(text):
    assert follow(text) == [q.Filter("f_string", "in", (text,))]


@pytest.mark.parametrize(("value", "ftype", "to_type", "got"), [
    (3, "integer", None, 3), (3.0, "integer", None, 3), (2**60, "integer", None, 2**60), (7, "integer", "string", "7"),
    (Decimal("12.30"), "number", None, 12.3), (Decimal(4), "number", "integer", 4), (0.1, "number", None, 0.1),
    (True, "boolean", None, True), (0, "boolean", None, False),
    (date(2026, 3, 1), "date", None, date(2026, 3, 1)), ("2026-03-01", "date", None, date(2026, 3, 1)),
    (pd.Timestamp("2026-03-01"), "date", None, date(2026, 3, 1)),
    (pd.Timestamp("2026-03-01 10:20:30.123456", tz="UTC"), "timestamp", None, datetime(2026, 3, 1, 10, 20, 30, 123456)),
    (12, "string", None, "12"),  # a field with no type written
])
def test_a_typed_value_arrives_exactly(value, ftype, to_type, got):
    (f,) = follow(value, ftype, to_type)
    assert f.op == "in" and f.values == (got,) and type(f.values[0]) is type(got)


def test_a_day_is_the_whole_day_of_a_timestamp():
    day = date(2026, 3, 1)
    assert follow(day, "date", "timestamp") == [q.Filter("f_timestamp", "between", (day, day))]


@pytest.mark.parametrize(("value", "ftype", "to_type"), [
    (None, "string", None), (float("nan"), "number", None), (pd.NaT, "timestamp", None), (float("inf"), "number", None),
    (Decimal("0.12345678901234567890"), "number", None), (1.5, "number", "integer"),
    (pd.Timestamp("2026-03-01 00:00:00.000000001"), "timestamp", None), ("x" * 5000, "string", None),
    ("soon", "date", None), (b"x", "string", None), (1.5, "string", None), ("abc", "integer", None),
])
def test_no_link_rather_than_another_value(value, ftype, to_type):
    assert follow(value, ftype, to_type) is None


def test_the_targets_other_filters_stay():
    to = target(view={"filters": [{"field": "f_string", "op": "in", "values": ["old"]},
                                  {"field": "f_integer", "op": "in", "values": [1]}]})
    s = source({"report": "t", "filters": {"f_string": "v"}})
    read = opened(links.href(s, s.field_map["v"].link, to, {"v": "new"}), to)
    assert read.filters == [q.Filter("f_integer", "in", (1,)), q.Filter("f_string", "in", ("new",))]


def test_a_value_equal_to_the_targets_default_is_written_too():
    """The browser may hold other settings of the target, which only what the address says wins over."""
    to = target(view={"filters": [{"field": "f_string", "op": "in", "values": ["a"]}]}, sql="select :p",
                parameters=[{"name": "p", "default": "a"}])
    s = source({"report": "t", "filters": {"f_string": "v"}, "parameters": {"p": "v"}})
    read = opened(links.href(s, s.field_map["v"].link, to, {"v": "a"}), to)
    assert read.filters == [q.Filter("f_string", "in", ("a",))] and read.params == {"p": "a"}


@pytest.mark.parametrize("link", [{"filters": {"f_date": "v"}}, {"parameters": {"a": "v", "b": "v"}}])
def test_a_link_is_not_mixed_with_what_the_browser_kept(link):
    """The target's own filters and period, and the link's: none of those the reader left there another day."""
    s, to = source({"report": "t", **link}, ftype="date"), with_parameters("date", ranges=[{"start": "a", "end": "b"}])
    kept = settings.dumps(settings.export({"report": to.name, "t:filters": [q.Filter("f_string", "in", ("us",))], "t:period:a": "last_day",
                          "t:chart": "bar"}, {"t": to}))
    address = dict(parse_qsl(links.href(s, s.field_map["v"].link, to, {"v": date(2026, 3, 1)})[1:]))
    keys, _ = local_settings.restored_keys(kept, {"t": to}, set(address))
    assert keys == {"t:chart": "bar"}
    keys, _ = local_settings.restored_keys(kept, {"t": to}, set())
    assert {"t:filters", "t:period:a", "t:chart"} <= set(keys)


def with_parameters(ftype, **more):
    return target(sql="select :a, :b", parameters=[{"name": "a", "type": ftype}, {"name": "b", "type": ftype}], **more)


def parameter(value, ftype, **more):
    s, to = source({"report": "t", "parameters": {"a": "v", "b": "v"}}, ftype=ftype), with_parameters(ftype, **more)
    assert not links.problems(s, {"s": s, "t": to})
    found = links.href(s, s.field_map["v"].link, to, {"v": value})
    return found and opened(found, to)


def test_parameters():
    day = date(2026, 3, 1)
    read = parameter(day, "date", ranges=[{"start": "a", "end": "b"}])
    assert read.params == {"a": day, "b": day} and read.periods == {"a": "custom"} and read.filters is None
    assert parameter("é&#%", "string").params["a"] == "é&#%"
    assert parameter(True, "boolean").params["a"] is True
    assert parameter(2.5, "number").params["a"] == 2.5
    # its rules, and what its box cannot hold
    assert parameter(day, "date", rules=[{"param": "a", "rule": "min", "value": "2026-04-01"}]) is None
    assert parameter("long", "string", rules=[{"param": "a", "rule": "max_length", "value": 3}]) is None
    assert parameter(datetime(2026, 3, 1, 10), "timestamp") is None and parameter(2**60, "integer") is None
    assert parameter("a\nb", "string") is None


def test_every_value_the_link_needs():
    s = source({"report": "t", "filters": {"f_string": "v", "closed": "other"}})
    to = target()
    to = to.model_copy(update={"fields": tuple(f.model_copy(update={"filterable": True}) for f in to.fields)})
    link = s.field_map["v"].link
    assert len(opened(links.href(s, link, to, {"v": "a", "other": "b"}), to).filters) == 2
    assert links.href(s, link, to, {"v": "a", "other": None}) is None
    assert links.hrefs(s, "v", to, pd.DataFrame({"v": ["a"]})) == [None]  # a pivot: no `other` in it


# --- what validate refuses, and a reader's rights ------------------------------


@pytest.mark.parametrize(("link", "ftype", "said"), [
    ({"report": "nope", "filters": {"x": "v"}}, "string", "no report 'nope'"),
    ({"report": "t", "filters": {"nope": "v"}}, "string", "'nope' is not a field"),
    ({"report": "t", "filters": {"closed": "v"}}, "string", "'closed' is not filterable"),
    ({"report": "t", "filters": {"f_integer": "v"}}, "string", "'v' is string, 'f_integer' is integer"),
    ({"report": "t", "parameters": {"a": "v"}}, "date", "are one range"),
    ({"report": "t", "parameters": {"reader_x": "v"}}, "string", "'reader_x' is not a parameter"),
    ({"report": "t", "parameters": {"nope": "v"}}, "string", "'nope' is not a parameter"),
])
def test_problems(link, ftype, said):
    s, to = source(link, ftype=ftype), with_parameters("date", ranges=[{"start": "a", "end": "b"}])
    reports = {"s": s, "t": to}
    assert any(said in p for p in links.problems(s, reports)), links.problems(s, reports)
    assert links.targets(s, reports, ["v"]) == {}


def test_a_link_never_fills_in_a_readers_value():
    """A report with a parameter of that name does not load: should one come by another way, the link is refused too."""
    asked = {"name": "reader_x", "type": "string"}
    with pytest.raises(ValueError, match="reader_"):
        target(parameters=[asked], sql="select :reader_x")
    to = with_parameters("string")
    to = to.model_copy(update={"parameters": tuple(p.model_copy(update={"name": "reader_x"}) for p in to.parameters)})
    s = source({"report": "t", "parameters": {"reader_x": "v"}})
    assert "reader_x" in to.param_map
    assert links.problems(s, {"s": s, "t": to}) == ["link of field 'v': 'reader_x' is not a parameter of report 't'"]
    assert links.targets(s, {"s": s, "t": to}, ["v"]) == {}


@pytest.mark.parametrize("link", [{"report": "t"}, {"filters": {"x": "v"}}, {"report": "t", "filters": {"x": "gone"}},
                                  {"report": "t", "filters": {"x": "v"}, "url": "https://x"}])
def test_a_link_that_makes_no_sense_does_not_load(link):
    with pytest.raises(ValueError, match="link|report|url"):
        source(link)


def test_two_reports_of_one_title():
    s, to = source({"report": "t", "filters": {"f_string": "v"}}), target()
    reports = {"s": s, "t": to, "u": to.model_copy(update={"id": "u"})}
    assert "another report has the title" in links.problems(s, reports)[0] and not links.targets(s, reports, ["v"])


def test_the_value_is_bound_not_written():
    text = "x' or '1'='1"
    to = target()
    stmt = q.detail(to, for_name("duckdb"), {}, follow(text))
    assert text not in stmt.sql and text in stmt.binds.values()


def test_the_pivot_holds_addresses_made_here_only():
    s, to = source({"report": "t", "filters": {"f_string": "v"}}), target()
    df = pd.DataFrame({"v": ["https://evil.example/", "100% é", None], "n": [1, 2, 3]})
    out = links.as_links(s, "v", to, df)["v"].tolist()
    assert pd.isna(out[2]) and all(o.startswith("?report=Target%20%26%20co&") for o in out[:2])
    assert [unquote(o.split("#v=")[1]) for o in out[:2]] == df["v"].tolist()[:2]
    # one value with no address: no link column at all, which would open the values themselves
    assert links.as_links(s, "v", to, pd.DataFrame({"v": ["https://evil.example/", "x" * 5000]})) is None


# --- on the board -------------------------------------------------------------


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"default": "duckdb:///:memory:"}))
    (tmp_path / "s.yml").write_text(yaml.safe_dump({
        "id": "s", "title": "A source", "sql": "select * from (values (1, 'x'), (2, null)) t(id, who)",
        "fields": [{"name": "id", "type": "integer", "visible": False},
                   {"name": "who", "groupable": True, "link": {"report": "t", "filters": {"id": "id"}, "label": "Secret t"}}]}))
    (tmp_path / "t.yml").write_text(yaml.safe_dump({
        "id": "t", "title": "Their target", "sql": "select 1 as id", "fields": [{"name": "id", "type": "integer", "filterable": True}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    return tmp_path


def shown(monkeypatch, **state):
    """The links the detail table is given."""
    from yamlboard import report_view

    given = []
    monkeypatch.setattr(report_view, "sort_table", lambda *a, **k: given.append(k["links"]))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["s:mode:basic"] = ["Detail"]
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception and not at.error
    return given[-1]


def test_the_detail_links_on_a_column_not_shown(folder, monkeypatch):
    title, addresses = shown(monkeypatch)["who"]
    assert title == "Secret t" and "%3A1" not in title and addresses[0].startswith("?report=Their%20target&t%3Afilters=")
    assert len(addresses) == 2  # the link needs `id`, which both rows have
    assert main(["validate", str(folder)]) == 0


def test_a_target_the_reader_may_not_open_leaves_no_trace(folder, monkeypatch):
    whole = board.workspace

    def without_t():
        ws = whole()
        return type(ws)({k: r for k, r in ws.reports.items() if k != "t"}, {}, ws.datasources)

    monkeypatch.setattr(board, "workspace", without_t)
    assert shown(monkeypatch) == {}


def in_a_frame():
    """The report's page as ``board_pages/embed.py`` draws it, without its session: that is ``test_embedding.py``."""
    from dataclasses import replace

    import streamlit as st

    from yamlboard import board, report_view

    ws = board.workspace()
    report_view.show(ws.reports["s"], ws.url(ws.reports["s"]), ws.reports, False, replace(board.SOURCE, framed=True), linked=True)
    st.session_state.address = st.query_params.to_dict()


def test_a_frame_names_the_target_by_its_id_and_leaves_its_address_alone(folder, monkeypatch):
    from yamlboard import report_view

    s = folder / "s.yml"
    s.write_text(s.read_text().replace("name: id\n", "name: id\n  measures: [count]\n", 1))
    given = []
    monkeypatch.setattr(report_view, "sort_table", lambda *a, **k: given.append(k["links"]))
    at = AppTest.from_function(in_a_frame, default_timeout=60)
    asked = {"report": "s", "s:row": "who", "t:filters": "[]"}  # the last: what the Reports page would remove
    for k, v in asked.items():
        at.query_params[k] = v
    at.session_state["s:mode:basic"] = ["Chart", "Detail"]
    at.run()
    assert not at.exception and not at.error
    assert given[-1]["who"][1][0].startswith("?report=t&t%3Afilters=")
    assert at.selectbox(key="s:row").value is None  # nor does the address choose the view, only filters, periods, parameters
    at.selectbox(key="s:row").select("who").run()
    assert not at.exception and at.session_state.address == asked


def test_an_imported_folder_has_no_links(folder, monkeypatch):
    monkeypatch.setattr(board, "can_import", lambda: True)
    monkeypatch.setattr(board, "import_folder", lambda: None)
    assert not shown(monkeypatch)


def test_validate_refuses_a_broken_link_and_the_board_still_opens(folder, capsys, monkeypatch):
    (folder / "t.yml").unlink()
    assert main(["validate", str(folder)]) != 0
    out = capsys.readouterr()
    assert "link of field 'who': no report 't'" in out.out + out.err
    assert shown(monkeypatch) == {}


def test_the_table_gets_the_addresses_by_column(monkeypatch):
    sent = {}
    monkeypatch.setattr(sort_table.st.components.v2, "component", lambda *a, **k: lambda **kw: sent.update(kw["data"]))
    sort_table.sort_table(pd.DataFrame({"a": ["x"], "b": [1]}), {}, [], key="k", on_sort=print, links={"a": ("Open", ["?r"])})
    assert sent["links"] == [{"title": "Open", "hrefs": ["?r"]}, None]


def test_the_filter_finds_the_row():
    df = run(engine_for("duckdb:///:memory:"), q.detail(
        Report.model_validate({"id": "t", "title": "T", "sql": "select * from (values ('a''b%'), ('ab')) t(f_string)",
                               "fields": [{"name": "f_string", "filterable": True}]}),
        for_name("duckdb"), {}, follow("a'b%")))
    assert df["f_string"].tolist() == ["a'b%"]
