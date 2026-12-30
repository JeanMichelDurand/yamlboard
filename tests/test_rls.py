"""Row-level security: access.yml `reader` values, bound as `:reader_<name>` (docs/design/row-level-security.md)."""

import logging
import re
import shutil
import sqlite3
import types
from pathlib import Path

import pytest
import streamlit as st
import yaml

from tests.conftest import db_url
from yamlboard import access, engine, settings
from yamlboard import query as q
from yamlboard.access import Access
from yamlboard.dialects import DIALECTS
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation, Report, load_report

RLS = Path(__file__).resolve().parents[1] / "examples" / "rls"
TENANT = "11111111-2222-3333-4444-555555555555"
ACCESS_YML = f"""
providers: [google, microsoft]
tenants: [{TENANT}]
allow:
  domains: [example.com]
reader:
  regions:
    - values: [North]
      emails: [ana@example.com]
    - values: [South, East]
      emails: [bob@example.com]
    - values: [North, West]
      roles: [yamlboard.sales-north]
    - values: [West]
      groups: [g-west]
"""
SHARE_KEY = "regional_sales:share:region"
ANA = {"email": "ana@example.com", "email_verified": True}
BOB = {"email": "bob@example.com", "email_verified": True}
EVE = {"email": "eve@example.com", "email_verified": True}   # signed in, no rule: no rows


def rules(text: str = ACCESS_YML) -> Access:
    return Access.model_validate(yaml.safe_load(text))


def report(sql: str = "select * from t where region in (:reader_regions)", **extra) -> Report:
    return Report.model_validate({"id": "r", "title": "R", "sql": sql,
                                  "fields": [{"name": "region", "filterable": True, "groupable": True}], **extra})


def values_of(claims) -> dict:
    a = rules()
    return a.reader_values(a.reader(claims))


# --- the mapping ---------------------------------------------------------------------------------------------------

def test_a_readers_values_are_the_union_of_the_rules_matching_them():
    assert values_of(ANA)["regions"] == ("North",)
    assert values_of(BOB)["regions"] == ("South", "East")
    assert values_of({**ANA, "groups": ["g-west"]})["regions"] == ("North", "West")
    assert values_of(EVE)["regions"] == ()
    assert values_of(ANA)["email"] == ("ana@example.com",)


def test_values_come_only_from_what_the_provider_vouches_for():
    # An unverified email, or app roles from a tenant not listed, give nothing.
    assert values_of({"email": "ana@example.com"}) == {"email": (), "regions": ()}
    assert values_of({"tid": "another-tenant", "roles": ["yamlboard.sales-north"]})["regions"] == ()
    assert values_of({"tid": TENANT, "roles": ["yamlboard.sales-north"]})["regions"] == ("North", "West")


def test_reader_rules_are_checked_on_load():
    with pytest.raises(ValueError, match="needs `tenants`"):
        rules("providers: [google]\nreader:\n  r:\n    - {values: [x], roles: [a]}\n")
    with pytest.raises(ValueError, match="built in"):
        rules("providers: [google]\nreader:\n  email:\n    - {values: [x], emails: [a@b.c]}\n")
    with pytest.raises(ValueError, match="lower-case"):
        rules("providers: [google]\nreader:\n  Regions:\n    - {values: [x], emails: [a@b.c]}\n")
    with pytest.raises(ValueError, match="who it is for"):
        rules("providers: [google]\nreader:\n  r:\n    - {values: [x]}\n")
    with pytest.raises(ValueError):
        rules("providers: [google]\nreader:\n  r:\n    - {values: [], emails: [a@b.c]}\n")
    with pytest.raises(ValueError, match="texts or numbers"):
        rules("providers: [google]\nreader:\n  r:\n    - {values: [null], emails: [a@b.c]}\n")
    assert rules().undefined_values(["regions", "email", "teams"]) == ["teams"]


# --- the report ----------------------------------------------------------------------------------------------------

def test_a_report_binds_reader_values_only_inside_in():
    assert report().reader_values == ["regions"]
    assert report("select * from t where region not in (:reader_regions) or x in (:reader_email)").reader_values \
        == ["regions", "email"]
    assert report("select ':reader_x' as a, region from t -- :reader_y").reader_values == []
    for sql in ("select * from t where region = :reader_regions",
                "select * from t where region in (:reader_regions, 'x')",
                "select :reader_regions as region from t where region in (:reader_regions)"):
        with pytest.raises(ValueError, match="used only as IN"):
            report(sql)


def test_a_parameter_cannot_take_a_reader_name():
    with pytest.raises(ValueError, match="reader_"):
        report("select * from t where region = :reader_x",
               parameters=[{"name": "reader_x"}])


# --- the query: one bind per value, never in the text ---------------------------------------------------------------

def test_each_value_is_its_own_bind():
    stmt = q.detail(report(), DIALECTS["duckdb"], q.reader_params({"regions": ("North", "South")}))
    assert "region in (:yb_r_regions_0, :yb_r_regions_1)" in stmt.sql
    assert {k: v for k, v in stmt.binds.items() if k.startswith("yb_r_")} == \
        {"yb_r_regions_0": "North", "yb_r_regions_1": "South"}
    assert "North" not in stmt.sql and not any(k.startswith("reader_") for k in stmt.binds)


def test_no_values_is_no_rows_and_no_reader_is_refused():
    stmt = q.detail(report(), DIALECTS["duckdb"], q.reader_params({"regions": ()}))
    assert "region in (NULL)" in stmt.sql
    with pytest.raises(q.NotAllowed, match="sign-in"):
        q.detail(report(), DIALECTS["duckdb"], {})
    with pytest.raises(q.NotAllowed, match="sign-in"):
        q.coerce_parameters(report(), {}, reader={"teams": ("x",)})  # values, but not the ones it binds


def test_a_reader_value_cannot_come_from_the_url_a_form_or_a_saved_view():
    for forged in ("North", ["North"], ("North",), {"North"}):
        with pytest.raises(q.InvalidParameters, match="unknown parameters: reader_regions"):
            q.coerce_parameters(report(), {"reader_regions": forged}, reader={"regions": ()})
    # Only code makes a ReaderValues; even so, the board's own values are applied last.
    params = q.coerce_parameters(report(), {"reader_regions": q.ReaderValues(("West",))}, reader={"regions": ("N",)})
    assert params["reader_regions"] == ("N",)


@pytest.fixture
def sales(tmp_path):
    """A DuckDB file with four regions, ten rows each."""
    import duckdb

    path = tmp_path / "s.duckdb"
    con = duckdb.connect(str(path))
    con.execute("create table sales as select ['North','South','East','West'][1 + i % 4] as region, i "
                "from range(40) t(i)")
    con.close()
    return f"duckdb:///{path}"


def rows(url: str, r: Report, values: dict) -> list:
    engine = engine_for(url)
    params = q.reader_params(values)
    cmap = columns_for(engine, r, params)
    df = run(engine, q.aggregate(r, dialect_of(engine), params, rows=[q.Group("region")], columns_map=cmap))
    return sorted(df["region"].tolist())


def test_on_duckdb_each_reader_gets_their_rows(sales):
    r = report("select region from sales where region in (:reader_regions)")
    assert rows(sales, r, values_of(ANA)) == ["North"]
    assert rows(sales, r, values_of(BOB)) == ["East", "South"]
    assert rows(sales, r, values_of(EVE)) == []
    excluded = report("select region from sales where region not in (:reader_regions)")
    assert rows(sales, excluded, values_of(ANA)) == ["East", "South", "West"]
    assert rows(sales, excluded, values_of(EVE)) == []   # NOT IN (NULL) is true for no row: fail closed too


def test_a_default_measure_counts_only_the_readers_rows(sales):
    r = Report(id="r", title="R", sql="select region, i from sales where region in (:reader_regions)",
               fields=[{"name": "region"}, {"name": "i", "type": "integer"}])
    engine = engine_for(sales)
    params = q.reader_params(values_of(ANA))   # North: i = 0, 4, ... 36
    stmt = q.aggregate(r, dialect_of(engine), params, measures=[q.Measure("i", Aggregation.MAX)],
                       columns_map=columns_for(engine, r, params))
    assert run(engine, stmt)["max_i"].tolist() == [36]


def test_an_injection_through_a_claim_value_stays_a_value(sales):
    """An email the provider vouches for is still text the reader chose: it is bound, never written into the SQL."""
    evil = "x' or 1=1 --@example.com"
    a = Access.model_validate({"providers": ["google"], "reader": {
        "regions": [{"values": ["North"], "emails": [evil]}]}})
    vals = a.reader_values(a.reader({"email": evil, "email_verified": True}))
    assert vals == {"email": (evil,), "regions": ("North",)}
    r = report("select region from sales where region in (:reader_regions) and 'x' not in (:reader_email)")
    stmt = q.detail(r, DIALECTS["duckdb"], q.reader_params(vals))
    assert evil not in stmt.sql and evil in stmt.binds.values()
    assert rows(sales, r, vals) == ["North"]
    # The value itself as a region: matches nothing, and the "or 1=1" does not open every row.
    r = report("select region from sales where region in (:reader_email)")
    assert rows(sales, r, vals) == []


def test_the_cache_keeps_each_readers_rows_apart(monkeypatch, sales, midday):
    """The board's cached fetch and column lookup, for two readers of one report in one process (one cache)."""
    pytest.importorskip("streamlit")
    from yamlboard import board

    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "600")
    monkeypatch.setattr(board.st, "session_state", {})
    calls = []
    real = board._query
    monkeypatch.setattr(board, "_query", lambda *a: calls.append(a) or real(*a))
    r = report("select region from sales where region in (:reader_regions)")
    seen = {}
    for who, claims in (("ana", ANA), ("bob", BOB), ("ana again", ANA), ("eve", EVE)):
        params = q.coerce_parameters(r, {}, values_of(claims))
        cmap = board.resolved_columns(sales, r.model_dump_json(), params)
        stmt = q.aggregate(r, dialect_of(engine_for(sales)), params, rows=[q.Group("region")], columns_map=cmap)
        seen[who] = sorted(board.fetch(sales, stmt.sql, stmt.binds)["region"].tolist())
    assert seen == {"ana": ["North"], "bob": ["East", "South"], "ana again": ["North"], "eve": []}
    assert len(calls) == 3   # ana's second run came from the cache, and only hers


# --- validate and the board ----------------------------------------------------------------------------------------

def test_validate_refuses_reader_values_without_sign_in_or_undefined(tmp_path, capsys):
    from yamlboard import cli

    folder = tmp_path / "rls"
    shutil.copytree(RLS, folder)
    assert cli.main(["validate", str(folder)]) == 0
    (folder / "access.yml").unlink()
    assert cli.main(["validate", str(folder)]) == 1
    assert "nobody signs in" in capsys.readouterr().err
    shutil.copy(RLS / "access.yml", folder / "access.yml")
    text = (folder / "regional_sales.yml").read_text().replace(":reader_regions", ":reader_teams")
    (folder / "regional_sales.yml").write_text(text)
    assert cli.main(["validate", str(folder)]) == 1
    assert "not defined in access.yml `reader`: teams" in capsys.readouterr().err


def test_sql_prints_a_readers_binds(capsys):
    from yamlboard import cli

    assert cli.main(["sql", str(RLS / "regional_sales.yml"), "-r", "regions=North,West"]) == 0
    out = capsys.readouterr().out
    assert "in (:yb_r_regions_0, :yb_r_regions_1)" in out and "'yb_r_regions_1': 'West'" in out
    assert cli.main(["sql", str(RLS / "regional_sales.yml")]) == 1
    assert "sign-in" in capsys.readouterr().err


APP = Path(access.__file__).with_name("app.py")


@pytest.fixture
def board_on(monkeypatch):
    """The board on a folder, signed in with ``claims`` (None: no access.yml in the folder, or nobody signed in)."""
    from streamlit.testing.v1 import AppTest

    from yamlboard import board
    from yamlboard.board import AUTH_PACKAGES

    for name in AUTH_PACKAGES:
        pytest.importorskip(name)

    def make(folder, claims):
        monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
        monkeypatch.setattr(board, "missing_providers", lambda names: [])
        monkeypatch.setattr(board, "claims", lambda: claims)
        board._access.clear()
        return AppTest.from_file(str(APP), default_timeout=60)

    return make


def test_the_board_binds_the_signed_in_readers_values(board_on):
    at = board_on(RLS, ANA)
    at.run()
    assert not at.exception and not at.error
    assert at.session_state["yb:reader"]["regions"] == ("North",)
    assert list(at.selectbox(key="report").options) == ["Regional sales"]


def test_without_sign_in_the_board_does_not_offer_the_report(tmp_path, board_on):
    folder = tmp_path / "rls"
    shutil.copytree(RLS, folder)
    (folder / "access.yml").unlink()
    at = board_on(folder, None)
    at.run()
    assert not at.exception
    assert "not offered (regional_sales)" in at.sidebar.warning[0].value
    assert not at.selectbox(key="report").options if at.selectbox else True


def test_a_dashboard_cell_runs_with_the_readers_values(tmp_path, monkeypatch, board_on):
    from yamlboard import board

    folder = tmp_path / "rls"
    shutil.copytree(RLS, folder)
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "mine.json").write_text(
        '{"yamlboard_dashboard": 1, "name": "Mine", "cells": [{"report": "regional_sales", "title": "By region",'
        ' "view": {"chart": "bar", "row": "region"}}]}')
    real, seen = board.fetch, []
    monkeypatch.setattr(board, "fetch", lambda url, sql, binds, *a: seen.append(binds) or real(url, sql, binds, *a))
    for claims, regions in ((ANA, {"North"}), (BOB, {"South", "East"}), (EVE, set())):
        seen.clear()
        at = board_on(folder, claims)
        at.switch_page("board_pages/dashboard.py").run()
        assert not at.exception and not at.error
        assert "By region" in " ".join(m.value for m in at.markdown)
        assert seen and {v for b in seen for k, v in b.items() if k.startswith("yb_r_regions_")} == regions


def test_the_examples_hq_rule_gives_every_region():
    a = access.load(RLS)
    hq = a.reader({"email": "lee@hq.example.com", "email_verified": True})
    assert a.refusal(hq) is None
    assert a.reader_values(hq)["regions"] == ("North", "South", "East", "West")


def test_too_many_values_is_refused_before_any_query():
    many = {"regions": tuple(f"r{i}" for i in range(q.MAX_IN_VALUES + 1))}
    with pytest.raises(q.NotAllowed, match="too many"):
        q.coerce_parameters(report(), {}, many)


def test_the_run_log_masks_reader_values(sales, caplog):

    caplog.set_level(logging.INFO, logger="yamlboard")
    r = report("select region from sales where region in (:reader_regions) and 'x' not in (:reader_email)")
    assert rows(sales, r, values_of(ANA)) == ["North"]
    assert "<reader value>" in caplog.text and "ana@example.com" not in caplog.text and "'North'" not in caplog.text


def test_a_reader_without_values_is_told_so(board_on):
    at = board_on(RLS, EVE)
    at.run()
    assert not at.exception
    assert [i.value for i in at.info] == ["Your account gives you no rows in this report."]
    at = board_on(RLS, ANA)
    at.run()
    assert not at.info


# -- a share line: the YAML may list values of rows the reader must not know of

def share_folder(tmp_path, values="[North, South]"):
    folder = tmp_path / "rls"
    shutil.copytree(RLS, folder)
    path = folder / "regional_sales.yml"
    path.write_text(path.read_text().rstrip() + f"\n  chart: column-stacked\n  share: {{values: {values}}}\n")
    return folder, path


def shown(at) -> str:
    """All the page says: texts, options, the chart's spec and its rows."""
    assert not at.exception and not at.error
    charts = [*at.get("arrow_vega_lite_chart"), *at.get("vega_lite_chart")]
    options = [o for w in (*at.multiselect, *at.selectbox) for o in w.options]
    return " ".join([*(e.value for e in (*at.caption, *at.markdown, *at.warning, *at.info)), *options,
                     *(str(c.proto) for c in charts)])


def share_state(at) -> dict:
    return {k: at.session_state[k] for k in (SHARE_KEY, "regional_sales:share_held")}


def saved(at, r) -> dict:
    return settings.export(share_state(at), {r.id: r})["reports"].get(r.id, {})


def test_a_share_line_never_names_a_value_the_reader_s_rows_do_not_hold(tmp_path, board_on):
    folder, path = share_folder(tmp_path)
    r = load_report(path)
    at = board_on(folder, ANA).run()
    assert "South" not in shown(at) and "1 of its values is not in these rows" in shown(at)
    assert "Share of North +1" in shown(at)
    assert at.multiselect(key=SHARE_KEY).value == ["North"]
    assert "South" not in str(saved(at, r)) and "share" not in saved(at, r)   # the author's list, not a copy cut short
    assert settings.format_of(share_state(at), r)[0].share.values == ("North", "South")

    at.multiselect(key=SHARE_KEY).set_value([]).run()                          # the reader's own choice is kept
    assert "Share of" not in shown(at) and saved(at, r)["share"] == {"region": []}

    at = board_on(folder, {"email": "eve@hq.example.com", "email_verified": True}).run()
    assert at.multiselect(key=SHARE_KEY).value == ["North", "South"] and "not in these rows" not in shown(at)


def test_a_share_line_of_only_hidden_values_names_none(tmp_path, board_on):
    folder, _ = share_folder(tmp_path, "[South, West]")
    at = board_on(folder, ANA).run()
    assert not [w for w in ("South", "West") if w in shown(at)]
    assert "2 of its values are not in these rows" in shown(at) and at.multiselect(key=SHARE_KEY).value == []
    at.multiselect(key=SHARE_KEY).set_value(["North"]).run()
    at.multiselect(key=SHARE_KEY).set_value([]).run()
    assert "Share of" not in shown(at)                                         # picked, then removed: no line


def test_a_cell_s_share_opened_in_reports_names_no_hidden_value(tmp_path, board_on):
    r = load_report(share_folder(tmp_path)[1])
    state = settings.over_page(settings.given_by_author({"regional_sales:col": "region", SHARE_KEY: ["North", "East"]}, r), [r])
    assert settings.format_of(state, r)[0].share.values == ("North", "East")
    assert settings.share_choices(state, r, "region", ["North"]) == ["North"] == state[SHARE_KEY]
    assert settings.format_of(state, r)[0].share.values == ("North", "East")
    assert settings.export(state, {r.id: r})["reports"][r.id]["share"] == {"region": ["North"]}
    assert settings.share_choices(state, r, "region", ["East", "North"]) == ["East", "North"]
    assert set(state[SHARE_KEY]) == {"North", "East"}                          # rows of a wider period hold it


# --- a page left open: the detail's pager and sort rerun its fragment alone, which skips `board.gate` ---------------

@pytest.fixture
def open_detail(tmp_path, monkeypatch, board_on, rerun_fragment):
    """Ana's page on the detail of the example, then her pager after ``change(folder)``: the page, and the regions each
    query bound."""
    from yamlboard import board

    real, seen = board._query, []
    monkeypatch.setattr(board, "_query", lambda place, sql, binds: seen.append(
        [v for k, v in binds.items() if k.startswith("yb_r_")]) or real(place, sql, binds))
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")
    folder = tmp_path / "rls"
    shutil.copytree(RLS, folder)

    def clicked(change, first=lambda folder: None):
        first(folder)
        board._workspace.clear()
        at = board_on(folder, ANA)
        at.session_state["regional_sales:mode:basic"] = ["Detail"]
        at.run()
        assert not at.exception and seen
        change(folder)
        board._access.clear()   # a minute later
        board._workspace.clear()
        seen.clear()
        at.session_state["regional_sales:page"] = 2
        return rerun_fragment(at), seen

    return clicked


def edit(name, old, new):
    def change(folder):
        text = (folder / name).read_text(encoding="utf-8")
        assert old in text
        (folder / name).write_text(text.replace(old, new), encoding="utf-8")
    return change


def test_the_pager_alone_runs_the_detail_alone(open_detail, monkeypatch):
    from yamlboard import board

    gates, real = [], board.gate
    monkeypatch.setattr(board, "gate", lambda: gates.append(1) or real())
    at, seen = open_detail(lambda folder: None)
    assert len(gates) == 1   # the page's first run: without this, the tests below prove nothing
    assert not at.exception and len(seen) == 2 and at.session_state["regional_sales:page"] == 2   # the count, the page


@pytest.mark.parametrize("change", [
    edit("access.yml", "domains: [example.com, hq.example.com]", "domains: [hq.example.com]"),
    edit("regional_sales.yml", "title: Regional sales", "title: Regional sales\nrights: [finance]"),
    edit("access.yml", "providers:", "oops:"),
], ids=["not allowed any more", "a right they lack", "a broken access.yml"])
def test_a_reader_shut_out_gets_no_other_page_of_rows(open_detail, change):
    _, seen = open_detail(change)
    assert not seen


def test_a_reader_whose_values_changed_gets_the_new_ones(open_detail):
    _, seen = open_detail(edit("access.yml", "values: [North]", "values: [West]"))
    assert seen and all(v == ["West"] for v in seen)


def test_the_report_s_new_sql_holds_from_the_next_click(open_detail):
    at, _ = open_detail(edit("regional_sales.yml", "in (:reader_regions)", "in (:reader_regions) and 1 = 0"))
    assert not at.exception and at.session_state["regional_sales:page"] == 1   # the whole page ran, on no rows


def test_a_page_opened_before_the_folder_had_access_rules_asks_to_sign_in(open_detail, monkeypatch):
    from yamlboard import board

    rules = (RLS / "access.yml").read_text(encoding="utf-8")

    def open_to_all(folder):
        (folder / "access.yml").unlink()
        edit("regional_sales.yml", "where region in (:reader_regions)", "")(folder)

    def closed(folder):
        (folder / "access.yml").write_text(rules, encoding="utf-8")
        monkeypatch.setattr(board, "claims", lambda: None)

    at, seen = open_detail(closed, first=open_to_all)
    assert not seen and [b.label for b in at.button] == ["Sign in with Google"]


def test_access_rules_added_without_the_sign_in_s_settings_show_the_page_s_message(open_detail, monkeypatch):
    from yamlboard import board

    rules = (RLS / "access.yml").read_text(encoding="utf-8")

    def open_to_all(folder):
        (folder / "access.yml").unlink()
        edit("regional_sales.yml", "where region in (:reader_regions)", "")(folder)

    def closed(folder):
        (folder / "access.yml").write_text(rules, encoding="utf-8")
        monkeypatch.setattr(board, "missing_providers", lambda names: names)
        monkeypatch.setattr(board, "claims", lambda: st.user.no_such_attribute)   # as st.user.is_logged_in there

    at, seen = open_detail(closed, first=open_to_all)
    assert not seen and not at.exception and any("does not configure" in e.value for e in at.error)


def test_a_click_in_the_detail_reads_no_file(open_detail, monkeypatch):
    """The check reads what the board keeps for a minute, as every query of the page does for the log."""
    from yamlboard import board

    loads = []
    for name in ("_access", "_workspace"):
        monkeypatch.setattr(getattr(board, name), "clear", lambda: None)
    real = access.load
    monkeypatch.setattr(access, "load", lambda folder: loads.append(folder) or real(folder))
    at, seen = open_detail(lambda folder: None)
    assert not at.exception and len(seen) == 2 and len(loads) <= 2  # one read of the folder: the rules before and after its reports


@pytest.mark.parametrize("url", ["duckdb:///:memory:", "sqlite://", pytest.param("postgres", marks=pytest.mark.db("postgres"))])
@pytest.mark.parametrize("sql", ["select * from nowhere where t in (:yb_r_mail_0)", "select cast(:yb_r_mail_0 as integer) + 1 / 0"])
def test_the_run_log_of_a_query_that_fails_masks_reader_values(url, sql, caplog):
    """SQLAlchemy's error holds every bind, and the database's own message may quote one."""
    caplog.set_level(logging.INFO, logger="yamlboard")
    asked = engine_for(db_url("postgres") if url == "postgres" else url)
    try:
        run(asked, q.Statement(sql, {"yb_r_mail_0": "ana@example.com"}))
    except Exception as e:  # noqa: BLE001 — SQLite computes the second one
        assert "ana@example.com" not in str(e).split("[SQL")[-1]
        assert "failed after" in caplog.text
    assert "<reader value>" in caplog.text and "ana@example.com" not in caplog.text


def test_a_short_reader_value_is_masked_alone_in_an_error():
    said = engine.without_reader_values("no 'a' in table a_b, at 12:1", {"yb_r_x_0": "a", "yb_r_x_1": 1, "p": "table"})
    assert said == "no '<reader value>' in table a_b, at 12:<reader value>"


def test_a_data_test_that_fails_does_not_print_a_reader_value(tmp_path, capsys):
    (tmp_path / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "sql": "select 1 as n where 1 in (:reader_regions)", "fields": [{"name": "n", "type": "integer"}],
        "tests": [{"row_count": {"min": 0}, "reader": {"values": {"regions": ["north-7"]}}}]}))
    from yamlboard.cli import main
    assert main(["test", str(tmp_path)]) == 1
    said = "".join(capsys.readouterr())
    assert "error: duckdb error ConversionException. Its text is left out" in said and "north-7" not in said


LEFT_OUT = r" Its text is left out: it can quote the reader's values\. The reader's page shows it; .* to run by hand$"
JSONB, ARRAY = "'{\"a\": 1}'::jsonb in (:v)", "array[1] in (:v)"


def failed_line(caplog, url, sql, value, bind="yb_r_mail_0"):
    caplog.set_level(logging.INFO, logger="yamlboard")
    with pytest.raises(engine.DB_ERRORS):
        run(engine_for(url), q.Statement(sql.replace(":v", f":{bind}"), {bind: value}))
    return next(m for m in reversed(caplog.messages) if "failed after" in m).split(" s: ", 1)[1]


@pytest.mark.db("postgres")
@pytest.mark.parametrize(("sql", "value", "said"), [
    (f"select 1 as n where {JSONB}", "ana@example.com", "InvalidTextRepresentation 22P02"),
    (f"select 1 as n where {JSONB}", "ana" * 200, "InvalidTextRepresentation 22P02"),
    (f"select 1 as n where {ARRAY}", "{ana: 1}", "InvalidTextRepresentation 22P02"),
    ("select * from nowhere where a in (:v)", "ana", "UndefinedTable 42P01"),
    ("select n, case when n = 90000 then cast(cast(:v as text) as jsonb) end from generate_series(1, 100000) n", "ana@b",
     "InvalidTextRepresentation 22P02"),
])
def test_postgresql_keeps_no_part_of_a_reader_value_in_the_log(sql, value, said, caplog):
    line = failed_line(caplog, db_url("postgres"), sql, value)
    assert re.fullmatch(rf"postgresql error {said}\.{LEFT_OUT}", line), line
    assert "ana" not in caplog.text


@pytest.mark.parametrize(("url", "sql", "said"), [
    ("duckdb:///:memory:", "select 1 as n where '{}'::json in (:v)", "duckdb error ConversionException"),
    ("sqlite://", "select json_extract('{}', :v)", r"sqlite error OperationalError( SQLITE_ERROR)?"),  # the code: Python 3.11
])
def test_a_long_or_quoted_reader_value_leaves_no_part_in_the_log(url, sql, said, caplog):
    line = failed_line(caplog, url, sql, "ana's " * 50)
    assert re.fullmatch(rf"{said}\.{LEFT_OUT}", line), line
    assert "ana" not in caplog.text


@pytest.mark.parametrize("url", ["duckdb:///:memory:", "sqlite://", pytest.param("postgres", marks=pytest.mark.db("postgres")),
                                 pytest.param("mariadb", marks=pytest.mark.db("mariadb"))])
def test_without_reader_values_the_log_has_the_whole_error(url, caplog):
    line = failed_line(caplog, url if ":" in url else db_url(url), "select * from nowhere where a = :v", "bob", bind="p")
    assert "nowhere" in line and "[SQL: " in line and "left out" not in line


def test_a_refused_connection_is_said_whole(tmp_path, caplog):
    """Nothing was sent: the author needs the reason, and it can quote no value."""
    line = failed_line(caplog, f"duckdb:///{tmp_path}/none/x.duckdb", "select 1 where 'a' in (:v)", "ana")
    assert "left out" not in line and "none" in line


@pytest.mark.parametrize(("args", "said"), [
    ((1064, "near 'ana'"), "ValueError 1064"), (("42S02", "[42S02] 'ana'"), "ValueError 42S02"),
    (("ANA", "x"), "ValueError"), (("ana",), "ValueError"),
])
def test_only_a_code_is_kept_of_a_drivers_error(args, said):
    line = engine._for_log(ValueError(*args), engine_for("sqlite://"), {"yb_r_m_0": "ana"})
    assert line.startswith(f"sqlite error {said}. Its text")


@pytest.mark.db("mariadb")
def test_mariadb_keeps_its_number(caplog):
    line = failed_line(caplog, db_url("mariadb"), "select extractvalue('<a/>', :v)", "ana@example.com")
    assert re.match(r"(mariadb|mysql) error OperationalError 1105\b", line) and "example" not in caplog.text


@pytest.mark.db("oracle")
def test_oracle_keeps_its_ora_code(caplog):
    line = failed_line(caplog, db_url("oracle"), "select 1 as n from dual where 1 in (:v)", "ana@example.com")
    assert re.match(r"oracle error DatabaseError ORA-01722\b", line) and "example" not in caplog.text


def test_a_drivers_own_code_is_kept_past_the_error_it_wraps():
    from sqlalchemy.exc import DatabaseError

    inner, outer = OSError(111, "refused"), sqlite3.DatabaseError("ORA-12541: 'ana'")
    outer.args, outer.__cause__ = (types.SimpleNamespace(full_code="ORA-12541"),), inner
    line = engine._for_log(DatabaseError("select 1", {}, outer), engine_for("sqlite://"), {"yb_r_m_0": "ana"})
    assert line.startswith("sqlite error DatabaseError ORA-12541 111. Its text")


def test_what_the_database_says_of_a_time_limit_follows_the_same_rule(caplog):
    caplog.set_level(logging.INFO, logger="yamlboard")
    lite = engine_for("sqlite://")
    with lite.connect() as con, pytest.MonkeyPatch.context() as patch:
        patch.setitem(engine._LIMITS, lite, 1e-9)
        for binds in ({"yb_r_m_0": "ana@example.com"}, {}):
            with pytest.raises(engine.TimeLimit), engine._limited(con, engine.for_name("sqlite"), binds):
                raise ValueError("cancelled at 'ana@ex'")
    held, whole = [m for m in caplog.messages if m.startswith("the database said")]
    assert "sqlite error ValueError. Its text" in held and "ana" not in held
    assert whole == "the database said: cancelled at 'ana@ex'"


@pytest.mark.parametrize(("url", "source", "sql", "said"), [
    ("duckdb:///:memory:", "select 'x' as name where '{}'::json in (:reader_names)", "select name from s", "ConversionException"),
    # The join binds no reader value, but its rows were chosen by one.
    ("duckdb:///:memory:", "select * from (values ('{a' || 'na: ' || repeat('b', 90))) t(name) where name in (:reader_names)",
     "select cast(name as json) as name from s", "ConversionException"),
    ("duckdb:///:memory:", "select * from (values ('{a' || 'na: ' || repeat('b', 90))) t(name) where name in (:reader_names)",
     "select cast(name as integer) as name from s", "ConversionException"),  # quoted whole
    pytest.param("postgres", f"select 'x' as name where {JSONB.replace(':v', ':reader_names')}", "select name from s",
                 "InvalidTextRepresentation 22P02", marks=pytest.mark.db("postgres")),
    pytest.param("postgres", "select n::text as name, 1 / (n - 90000) from generate_series(1, 100000) n where 'a' not in (:reader_names)",
                 "select name from s", "DivisionByZero 22012", marks=pytest.mark.db("postgres")),  # rows were read already
])
def test_a_joined_report_tested_as_a_reader_says_no_part_of_a_value(url, source, sql, said, tmp_path, capsys, caplog):
    from yamlboard import cli

    caplog.set_level(logging.INFO, logger="yamlboard")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"d": db_url(url) if url == "postgres" else url}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "sources": {"s": {"datasource": "d", "sql": source}}, "sql": sql, "result_columns": [{"name": "name"}],
        "tests": [{"reader": {"values": {"names": ["{ana: " + "b" * 90]}}, "not_null": ["name"]}]}))
    assert cli.main(["test", str(tmp_path)]) == 1
    out, err = capsys.readouterr()
    assert f"error {said}. Its text is left out" in out + err, out + err
    said = re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "", out + err + caplog.text)  # a run's id can hold "bbb"
    assert "ana" not in said and "bbb" not in said
