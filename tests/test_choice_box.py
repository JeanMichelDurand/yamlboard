"""The box where a reader searches a list and ticks values from it (``choice_box``), on the board: what it asks, shows and writes down.

AppTest sets the text at once: the pause between two keys, the focus and an answer that comes late were seen in Chromium
(docs/design/search-and-request.md)."""

import json
import logging
from pathlib import Path

import duckdb
import pytest
import yaml

from yamlboard import audit, choice_box, choices
from yamlboard import query as q
from yamlboard.dialects import for_name
from yamlboard.plain_text import as_label
from yamlboard.schema import ReportError, parse_report

APP = Path(choice_box.__file__).with_name("app.py")
LIST = {"sql": "select * from point where site in (:reader_sites)", "value": "id", "label": "name", "show": ["unit"],
        "search": {"name": "anywhere", "id": "start"}, "narrowed_by": {"area": "area"}, "limit": 4}
SQL = "select * from measure where site in (:reader_sites)"
ACCESS = {"providers": ["google"], "allow": {"domains": ["example.com"]},
          "reader": {"sites": [{"values": ["s1"], "emails": ["ana@example.com"]}, {"values": ["s2"], "emails": ["bob@example.com"]}]}}
ANA, BOB = ({"sub": n, "email": f"{n}@example.com", "email_verified": True} for n in ("ana", "bob"))
NEW = "r:new:point"


def write(folder, field=None, **more):
    doc = {"id": "r", "title": "R", "datasource": "shop", "sql": SQL, "result_columns": [
        {"name": "point", "label": "Point", "filterable": True, "choices": {**LIST, **(field or {})}},
        {"name": "area", "filterable": True, "groupable": True}, {"name": "customer", "filterable": True, "choices": {"limit": 2}},
        {"name": "value", "type": "number"}], "view": {"rows": ["area"]}}
    (folder / "r.yml").write_text(yaml.safe_dump({**doc, **more}))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    from yamlboard import board

    with duckdb.connect(str(tmp_path / "shop.duckdb")) as con:
        con.execute("""create table point as select 'P' || i as id, case when i = 9 then '*Pump* [9]' else 'Pump ' || i end as name, 'bar' as unit,
                       case when i % 2 = 0 then 'north' else 'south' end as area, 's1' as site from range(1, 10) t(i)
                       union all values ('P', 'Zone', null, 'north', 's1'), ('Q1', 'Pump of two', 'C', 'north', 's2')""")
        con.execute("create table measure as select id as point, area, site, 'Ana ' || id as customer, 1 as value from point")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"shop": f"duckdb:///{tmp_path / 'shop.duckdb'}"}))
    (tmp_path / "access.yml").write_text(yaml.safe_dump(ACCESS))
    write(tmp_path)
    monkeypatch.delenv(audit.VAR, raising=False)
    monkeypatch.setattr(audit, "_target", None)
    monkeypatch.setattr(audit, "_torn", False)
    board._workspace.clear()
    return tmp_path


@pytest.fixture
def board_for(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board

    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)

    def make(claims=ANA, **address):
        monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
        monkeypatch.setattr(board, "missing_providers", lambda names: [])
        monkeypatch.setattr(board, "claims", lambda: claims)
        board._access.clear()
        at = AppTest.from_file(str(APP), default_timeout=60)
        for k, v in address.items():
            at.query_params[k.replace("__", ":")] = v
        return at.run()

    return make


@pytest.fixture
def asked(monkeypatch):
    """The binds of each statement sent for a list, in order."""
    from yamlboard import board

    real, seen = board._query, []

    def query(place, sql, binds):
        if "from point where" in sql:
            seen.append(binds)
        return real(place, sql, binds)

    monkeypatch.setattr(board, "_query", query)
    return seen


def opened(at, name="point"):
    at.selectbox(key="r:new_field").set_value(name).run()
    assert not at.exception and not at.error
    return at


def typed(at, text, key=NEW):
    at.text_input(key=f"{key}:search").set_value(text).run()
    assert not at.exception and not at.error
    return at


def boxes(at):
    return [c for c in at.checkbox if ":pick:" in c.key]  # not the chart's


def listed(at):
    return [c.label for c in boxes(at)]


def filters(at):
    return " ".join(m.value for m in at.markdown).replace("\\", "")


def says(at, text):
    return any(text in c.value for c in at.caption)


def tick(at, label):
    box = next(c for c in boxes(at) if c.label.startswith(label))
    box.set_value(not box.value).run()
    assert not at.exception
    return at


def added(at):
    at.button(key="r:add").click().run()
    assert not at.exception
    return next(m.value for m in at.markdown if " is " in m.value).replace("\\", "")


def test_nothing_is_asked_before_enough_is_typed(board_for, asked):
    at = opened(board_for())
    assert says(at, "Type 3 characters to search.") and not boxes(at)
    assert says(typed(at, "pu"), "Type 1 more character.") and not asked
    typed(at, "pump")
    assert listed(at) == ["Pump 1 · P1 · bar", "Pump 2 · P2 · bar", "Pump 3 · P3 · bar", "Pump 4 · P4 · bar"] and says(at, "More than 4: keep typing.")
    assert says(typed(at, "pump 7"), "1 choice") and listed(at) == ["Pump 7 · P7 · bar"]
    assert says(typed(at, "100%_*x*"), r"Nothing found for “100%\_\*x\*”.")


def test_what_is_ticked_makes_the_filter(board_for):
    at = typed(opened(board_for()), "pump")
    assert at.button(key="r:add").disabled
    tick(at, "Pump 1")
    tick(typed(at, "pump 7"), "Pump 7")
    assert at.multiselect(key=f"{NEW}:values").value == ["P1", "P7"] and at.text_input(key=f"{NEW}:search").value == "pump 7"
    tick(at, "Pump 7")
    assert at.multiselect(key=f"{NEW}:values").value == ["P1"]
    tick(at, "Pump 7")
    at.multiselect(key=f"{NEW}:values").set_value(["P7"]).run()
    assert [c.value for c in boxes(at)] == [True]
    at.multiselect(key=f"{NEW}:values").set_value([]).run()
    assert [c.value for c in boxes(at)] == [False] and at.button(key="r:add").disabled
    tick(at, "Pump 7")
    assert added(at) == "Point is any of Pump 7 (P7)"
    assert at.session_state["r:filters"][0].values == ("P7",)


def test_a_filter_is_changed_in_the_same_box(board_for):
    at = board_for(r__filters=json.dumps([{"field": "point", "op": "in", "values": ["P1"]}]))
    at.button(key="r:change:0").click().run()
    assert at.multiselect(key="r:changed:1:values").value == ["P1"]
    tick(typed(at, "pump 2", "r:changed:1"), "Pump 2")
    at.button(key="r:apply").click().run()
    assert not at.exception and at.session_state["r:filters"][0].values == ("P1", "P2")


def test_another_filter_narrows_the_list_and_marks_what_is_out_of_it(board_for, asked):
    at = board_for(r__filters=json.dumps([{"field": "area", "op": "in", "values": ["north"]}, {"field": "point", "op": "in", "values": ["P1", "P2"]}]))
    assert "P1 (not in the list), Pump 2 (P2)" in filters(at)
    typed(opened(at), "pump")
    assert listed(at) == ["Pump 2 · P2 · bar", "Pump 4 · P4 · bar", "Pump 6 · P6 · bar", "Pump 8 · P8 · bar"]
    assert all("north" in binds.values() for binds in asked)


def test_each_reader_has_their_own_list(board_for, asked):
    assert len(listed(typed(opened(board_for(ANA)), "pump"))) == 4
    bob = typed(opened(board_for(BOB)), "pump")
    assert listed(bob) == ["Pump of two · Q1 · C"]
    assert [[v for k, v in b.items() if k.startswith("yb_r_")] for b in asked][-1] == ["s2"]
    # a link to a value of another reader's, and to one that does not exist: the same words
    at = board_for(BOB, r__filters=json.dumps([{"field": "point", "op": "in", "values": ["P1", "nowhere"]}]))
    assert "P1 (not in the list), nowhere (not in the list)" in filters(at)


def test_a_search_is_kept_for_the_same_reader_only(board_for, asked):
    for _ in range(2):
        typed(opened(board_for(ANA)), "pump 7")
    assert len(asked) == 1
    typed(opened(board_for(BOB)), "pump 7")
    assert len(asked) == 2


def test_a_value_past_the_limit_is_found_by_its_key(folder, board_for):
    write(folder, {"min_length": 1, "sql": LIST["sql"] + " order by id desc"})
    at = typed(opened(board_for()), "P")
    assert listed(at)[0] == "Zone · P" and len(listed(at)) == 5  # above the four drawn first


def test_a_field_s_own_values(board_for):
    at = typed(opened(board_for(), "customer"), "ana p", "r:new:customer")
    assert len(listed(at)) == 2 and says(at, "More than 2: keep typing.")
    assert listed(typed(at, "ana p7", "r:new:customer")) == ["Ana P7"]
    tick(at, "Ana P7")
    assert added(at) == "customer is any of Ana P7"


def test_a_label_is_read_as_it_is(board_for):
    at = typed(opened(board_for()), "[9]")
    assert listed(at) == [r"\*Pump\* \[9\] · P9 · bar"]
    assert as_label("SITE05/A_1.7 :red[x]") == r"SITE05/A_1.7 \:red\[x\]"
    assert as_label("see HTTP://e.example") == "see HTTP\\://\u2060e.example"  # no link


def test_the_log_and_the_audit_trail_never_hold_what_is_typed(folder, board_for, tmp_path, monkeypatch):
    write(folder, {"min_length": 1})
    monkeypatch.setenv(audit.VAR, str(tmp_path / "audit.jsonl"))
    at = opened(board_for())
    log, said, ear = logging.getLogger("yamlboard"), [], logging.Handler()  # not ``caplog``: what it hears depends on the tests before
    monkeypatch.setattr(ear, "emit", lambda r: said.append(r.getMessage()))
    monkeypatch.setattr(log, "handlers", [*log.handlers, ear])
    monkeypatch.setattr(log, "level", logging.INFO)
    typed(at, "P")  # more than the limit: looked up by its key too
    typed(at, "pump 7")
    binds = [m.split("-- binds: ")[1] for m in said if "yb_s_" in m]
    assert len(binds) == 3 and all("<searched: 1 characters>" in b for b in binds[:2]) and "<searched: 6 characters>" in binds[2]
    assert "pump 7" not in "\n".join(said).lower() and "'P'" not in "\n".join(said)
    lines = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    searches = [e for e in lines if e["event"] == "read" and e["view"] is None and e["rows"] is None]
    assert len(searches) == 1 and searches[0]["report"] == "r" and "pump" not in json.dumps(lines).lower()


def test_a_search_that_takes_too_long_or_fails_says_so(board_for, monkeypatch):
    from yamlboard import board
    from yamlboard.engine import TimeLimit

    at, limits = opened(board_for()), []

    def slow(place, *_):
        limits.append(place.timeout)
        raise TimeLimit("5 s")

    monkeypatch.setattr(board, "_query", slow)
    typed(at, "pump 8")
    assert [w.value for w in at.warning] == ["The search took too long: type more letters."] and limits == [board.SEARCH_SECONDS]


@pytest.mark.parametrize("kept", [False, True])
def test_a_list_that_is_not_one_query_is_never_sent(folder, board_for, asked, kept):
    """``validate`` refuses it, but a board opens a folder that nobody validated."""
    write(folder, {"sql": LIST["sql"] + "; drop table point"})
    if kept:  # its labels are looked up as the page opens
        assert "Point is any of P1" in filters(board_for(r__filters=json.dumps([{"field": "point", "op": "in", "values": ["P1"]}])))
    else:
        at = opened(board_for())
        at.text_input(key=f"{NEW}:search").set_value("pump").run()
        assert [e.value.replace("\\", "") for e in at.error] == ["This list is not read: its SQL is not one query."] and not boxes(at)
    assert not asked
    with duckdb.connect(str(folder / "shop.duckdb")) as con:
        assert con.execute("select count(*) from point").fetchone()[0] == 11


def test_a_joined_report_s_own_values_have_the_time_of_a_search(folder, board_for, monkeypatch):
    """Not its sources' load, which the page waits for as well."""
    from yamlboard import board, sources
    from yamlboard.engine import _AT_MOST

    write(folder, None, sql="select customer, site, area, point, value from m", datasource=None, sources={"m": {"datasource": "shop", "sql": SQL}},
          result_columns=[{"name": "customer", "filterable": True, "choices": {}}, {"name": "area", "filterable": True, "groupable": True}])
    at, seen, real, load = opened(board_for(), "customer"), [], board.run, sources._load_source
    monkeypatch.setattr(board, "run", lambda engine, stmt: seen.append(_AT_MOST.get()) or real(engine, stmt))
    monkeypatch.setattr(sources, "_load_source", lambda *a: seen.append(("load", _AT_MOST.get())) or load(*a))
    sources.forget()
    assert listed(typed(at, "ana p7", "r:new:customer")) == ["Ana P7"]
    assert seen == [("load", None), board.SEARCH_SECONDS]


def test_a_reader_shut_out_searches_no_more(folder, board_for, asked, rerun_fragment):
    from yamlboard import board

    at = opened(board_for())
    (folder / "access.yml").write_text(yaml.safe_dump({**ACCESS, "allow": {"domains": ["other.example"]}}))
    board._access.clear()
    at.text_input(key=f"{NEW}:search").set_value("pump")
    rerun_fragment(at)
    assert not asked and not boxes(at)


def test_a_number_has_no_list():
    doc = {"id": "r", "title": "R", "datasource": "shop", "sql": "select 1 as n", "result_columns": [{"name": "n", "type": "number", "filterable": True, "choices": {"limit": 9}}]}
    with pytest.raises(ReportError, match="not for a number: its filter is a range"):
        parse_report(yaml.safe_dump(doc))


def test_the_exact_value_of_a_list():
    doc = {"id": "r", "title": "R", "datasource": "shop", "sql": "select * from t", "result_columns": [
        {"name": "n", "type": "integer", "filterable": True, "choices": {}},
        {"name": "p", "filterable": True, "choices": {"sql": "select id, name from point", "value": "id", "search": {"name": "anywhere"}, "show": ["name"]}}]}
    report, duck = parse_report(yaml.safe_dump(doc)), for_name("duckdb")
    n, p = report.searched
    assert choices.exact(report, p, duck, "x", {}, [], None, None) is None  # its value is not searched: it would tell that it exists
    assert choices.exact(report, n, duck, "seven", {}, [], None, None) is None
    stmt = choices.exact(report, n, duck, "7", {}, [q.Filter("n", "in", (3,))], None, None)
    assert 7 in stmt.binds.values() and all(k.startswith("yb_s_1_") and f":{k}" in stmt.sql for k, v in stmt.binds.items() if v == 7)
