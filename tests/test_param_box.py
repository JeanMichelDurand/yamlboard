"""A parameter whose value is searched in a list, one or several (``multiple``): what a report may say, the SQL, the page, and the
places that give a parameter its value.

AppTest sets the text at once: what depends on the keyboard and the pause was seen in Chromium."""

import json
from pathlib import Path

import duckdb
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from yamlboard import board, links, prepare, url_state
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import for_name
from yamlboard.schema import ReportError, parse_report, unused

LIST = {"sql": "select * from point", "value": "id", "label": "name", "search": {"name": "anywhere", "id": "start"}, "min_length": 0}
DOC = {"id": "r", "title": "R", "datasource": "shop", "sql": "select * from measure where point in (:point) and value >= :least",
       "parameters": [{"name": "point", "label": "Point", "required": True, "multiple": True, "choices": LIST}, {"name": "least", "type": "integer", "default": 0}],
       "result_columns": [{"name": "point", "filterable": True, "groupable": True}, {"name": "value", "type": "integer", "measures": ["sum"]}], "view": {"rows": ["point"]}}


def doc(**param):
    return {**DOC, "parameters": [{**DOC["parameters"][0], **param}, *DOC["parameters"][1:]]}


def read(data=DOC, **more):
    return parse_report(yaml.safe_dump({**data, **more}))


# --- what a report may say, and the SQL ---------------------------------------------------------------------------------

@pytest.mark.parametrize("data, said", [
    (doc(required=False), "`multiple` needs `required: true`"),
    ({**DOC, "sql": "select * from measure where point = :point and value >= :least"}, r"is `multiple`, a list: write it IN \(:point\)"),
    ({**DOC, "sql": "select :point as p, * from measure where point in (:point) and value >= :least"}, "is `multiple`, a list")])
def test_what_several_values_need(data, said):
    with pytest.raises(ReportError, match=said):
        read(data)


@pytest.mark.parametrize("param", [{"multiple": "a lot"}, {"multiple": True, "choices": None}])
def test_an_older_file_that_had_the_key_still_loads(param):
    data = {**doc(**param), "sql": "select * from measure where point = :point and value >= :least"}
    r = read(data)
    assert r.param_map["point"].multiple is False
    assert any("multiple is not used" in str(s) for s in unused(r, data))


def test_a_range_s_end_does_not_narrow_a_list():
    data = doc(choices={**LIST, "narrowed_by": {"day": "a"}})
    data["parameters"] = [*data["parameters"], {"name": "a", "type": "date"}, {"name": "b", "type": "date"}]
    with pytest.raises(ReportError, match="'a' is not another parameter of the report, or is the end of a range"):
        read(data, ranges=[{"start": "a", "end": "b"}], sql=DOC["sql"] + " and day between :a and :b")


@pytest.mark.parametrize("given, values", [
    ("A", ("A",)), ('["A","B","A"]', ("A", "B")), (["A", None, ""], ("A",)), (("A", "B"), ("A", "B")), ("[A", ("[A",)), ("A,B", ("A,B",)), ("1", ("1",))])
def test_what_is_read_as_several(given, values):
    assert q.coerce_parameters(read(), {"point": given})["point"] == values


@pytest.mark.parametrize("given, said", [([], "required"), ("[]", "required"), ([["A"]], "not a valid"), ({"a": 1}, "not a valid"),
                                         ([str(i) for i in range(1001)], "at most 1000 values")])
def test_what_is_refused(given, said):
    with pytest.raises(q.InvalidParameters, match=said):
        q.coerce_parameters(read(), {"point": given})


def test_each_value_is_a_bind_of_its_own():
    sql = DOC["sql"] + " and ':point' <> '' -- :point"
    stmt = q.detail(read(sql=sql), for_name("duckdb"), {"point": ["A", "' or 1=1 --"]})
    assert "point in (:yb_p_point_0, :yb_p_point_1) and value >= :least and ':point' <> '' -- :point" in stmt.sql
    assert stmt.binds["yb_p_point_1"] == "' or 1=1 --" and "point" not in stmt.binds and "1=1" not in stmt.sql


def test_a_rule_holds_for_each_value():
    r = read(rules=[{"param": "point", "rule": "max_length", "value": 2}])
    assert q.coerce_parameters(r, {"point": ["AA", "B"]})
    with pytest.raises(q.InvalidParameters, match="at most 2") as e:
        q.coerce_parameters(r, {"point": ["A", "BBB", "CCC"]})
    assert len(e.value.problems) == 1


def test_the_address_holds_them_as_a_list():
    r = read()
    key = "r:param:point"
    written = url_state.write(r, [], {}, {"point": ("A", "é,\"")}, {"point": None})
    assert written[key] == '["A","é,\\""]' and url_state.read(r, {key: written[key]}).params == {"point": ("A", "é,\"")}
    assert url_state.read(r, {key: "A"}).params == {"point": ("A",)}
    assert url_state.write(r, [], {}, {"point": ("A",)}, {"point": ("A",)})[key] is None
    assert url_state.read(r, {key: "[]"}).skipped


def test_a_link_opens_it_on_the_row_s_value():
    source = read(view={}, result_columns=[{"name": "point", "link": {"report": "r2", "parameters": {"point": "point"}}}, {"name": "value", "type": "integer"}])
    target = read(id="r2")
    at = links.href(source, source.field_map["point"].link, target, {"point": "A"})
    assert at and "%5B%22A%22%5D" in at


# --- the page -----------------------------------------------------------------------------------------------------------

@pytest.fixture
def folder(tmp_path, monkeypatch):
    with duckdb.connect(str(tmp_path / "shop.duckdb")) as con:
        con.execute("create table point as select 'P' || i as id, 'Pump ' || i as name, case when i % 2 = 0 then 'north' else 'south' end as area from range(1, 7) t(i)")
        con.execute("create table measure as select 'P' || (1 + i % 6) as point, i as value from range(60) t(i)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"shop": f"duckdb:///{tmp_path / 'shop.duckdb'}"}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    write(tmp_path)
    return tmp_path


def write(folder, data=DOC, **more):
    (folder / "r.yml").write_text(yaml.safe_dump({**data, **more}))
    board._workspace.clear()
    board.KEPT.clear()


@pytest.fixture
def ran(monkeypatch):
    """The binds of each statement on the report's rows."""
    from yamlboard import engine

    real, seen = engine.execute, []
    monkeypatch.setattr(engine, "execute", lambda e, stmt, read: (seen.append(stmt.binds) if "from measure" in stmt.sql else None) or real(e, stmt, read))
    return seen


def opened(**address):
    at = AppTest.from_file(str(Path(board.__file__).with_name("app.py")), default_timeout=60)
    for k, v in address.items():
        at.query_params[k.replace("__", ":")] = v
    at.run()
    assert not at.exception
    return at


def boxes(at):
    return [c for c in at.checkbox if ":pick:" in (c.key or "")]


def tick(at, label):
    next(c for c in boxes(at) if c.label.startswith(label)).set_value(True).run()
    assert not at.exception
    return at


def run(at):
    next(b for b in at.button if b.label == "Run" and ":run_it:" not in (b.key or "")).click().run()
    assert not at.exception and not at.error, [e.value for e in at.error]
    return at


def pending(at):
    return any("Press *Run* to apply" in c.value for c in at.caption)


def address(at):
    found = dict(at.query_params).get("r:param:point")
    return [found] if isinstance(found, str) else found  # AppTest gives the text on Streamlit 1.69, a list before


def points(binds):
    return sorted(v for k, v in binds.items() if k.startswith("yb_p_point"))


def test_several_are_ticked_then_run_once(folder, ran):
    at = opened()
    assert "Point is required" in at.error[0].value and len(boxes(at)) == 6 and not ran
    tick(tick(at, "Pump 1"), "Pump 3")
    assert pending(at) and not ran, "a tick is no query"
    run(at)
    assert ran and all(points(b) == ["P1", "P3"] for b in ran) and not pending(at)
    assert json.loads(address(at)[0]) == ["P1", "P3"]
    sent = len(ran)
    at.multiselect(key="r:param:point:values").set_value(["P3"]).run()
    assert pending(at) and len(ran) == sent
    assert all(points(b) == ["P3"] for b in run(at) and ran[sent:]) and len(ran) > sent


def test_one_takes_the_place_of_the_other(folder, ran):
    write(folder, doc(multiple=False, default="P2"), sql="select * from measure where point = :point and value >= :least")
    at = opened()
    assert {b["point"] for b in ran} == {"P2"} and at.multiselect(key="r:param:point:values").value == ["P2"]
    tick(at, "Pump 5")
    assert [c.label[:6] for c in boxes(at) if c.value] == ["Pump 5"] and pending(at)
    run(at)
    assert ran[-1]["point"] == "P5" and address(at) == ["P5"]


def test_a_link_opens_on_several_and_one_not_in_the_list_still_runs(folder, ran):
    at = opened(r__param__point='["P1","gone"]')
    assert not at.error and points(ran[-1]) == ["P1", "gone"] and not pending(at)
    assert at.multiselect(key="r:param:point:values").options == ["Pump 1 (P1)", "gone (not in the list)"]


def test_another_parameter_narrows_the_list(folder):
    data = doc(choices={**LIST, "narrowed_by": {"area": "area"}})
    data["parameters"] = [*data["parameters"], {"name": "area", "default": "north"}]
    write(folder, data, sql=DOC["sql"] + " and :area <> ''")
    at = opened()
    assert [c.label[:6] for c in boxes(at)] == ["Pump 2", "Pump 4", "Pump 6"]
    tick(at, "Pump 2")
    at.text_input(key="r:param:area").set_value("south")
    run(at)
    assert [c.label[:6] for c in boxes(at)] == ["Pump 1", "Pump 3", "Pump 5"]
    assert at.multiselect(key="r:param:point:values").options == ["P2 (not in the list)"], "kept, and said"


def test_on_request_the_form_s_run_is_the_request(folder, ran):
    write(folder, run="on_request")
    at = opened(r__param__point='["P1"]')
    tick(at, "Pump 3")
    assert not ran
    run(at)
    assert ran and points(ran[-1]) == ["P1", "P3"]
    sent = len(ran)
    tick(at, "Pump 4")
    assert len(ran) == sent and pending(at) and at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart"), "the chart stays until Run"


def test_a_source_takes_several(folder, ran):
    write(folder, doc(choices={**LIST, "datasource": "shop"}), sql="select * from m where value >= :least", datasource=None,
          sources={"m": {"datasource": "shop", "sql": "select * from measure where point in (:point)"}})
    at = run(tick(opened(), "Pump 2"))
    assert at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")


def test_what_a_page_opened_ahead_asks(folder):
    write(folder, doc(default=["P1", "P2"]))
    r = parse_report((folder / "r.yml").read_text())
    assert prepare.choices.picked(r, q.coerce_parameters(r, {})) == {"point": ("P1", "P2")}


# --- the commands -------------------------------------------------------------------------------------------------------

def test_the_commands_take_several(folder, capsys):
    write(folder, tests=[{"expression": "point in (:point)"}])
    at = str(folder)
    assert main(["validate", at]) == 0
    assert main(["check", at, "-p", 'point=["P1","P2"]']) == 0, capsys.readouterr()
    assert main(["test", at, "-p", 'point=["P1","P2"]']) == 0, capsys.readouterr()
    capsys.readouterr()
    out = folder / "out.csv"
    assert main(["export", "r", "--reports", at, "-o", str(out), "--format", "csv", "-p", 'point=["P1","P2"]']) == 0, capsys.readouterr()
    assert {line.split(",")[0] for line in out.read_text(encoding="utf-8-sig").splitlines()[1:]} == {"P1", "P2"}


@pytest.mark.parametrize("given", ["[1e999]", "[NaN]", "[1.5]", "[true]", [float("inf")], [1, True]])
def test_a_list_of_whole_numbers_takes_nothing_else(given):
    r = read(doc(type="integer"))
    assert q.coerce_parameters(r, {"point": "[1, 2.0]"})["point"] == (1, 2)
    with pytest.raises(q.InvalidParameters, match="not a valid"):
        q.coerce_parameters(r, {"point": given})


@pytest.mark.parametrize("multiple", [True, False])
@pytest.mark.parametrize(("kind", "given"), [("number", 10 ** 400), ("integer", float("inf"))], ids=["number", "integer"])
def test_a_number_too_large_is_refused(kind, given, multiple):
    """In an address, hundreds of digits are a number of Python's that no float holds."""
    r = read(doc(type=kind, multiple=multiple))
    with pytest.raises(q.InvalidParameters, match="not a valid"):
        q.coerce_parameters(r, {"point": json.dumps([given]) if multiple and kind == "number" else given})
