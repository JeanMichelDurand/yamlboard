"""``examples/warehouse-costs``: on its made-up data, and each warehouse's queries on stand-in tables.

No Snowflake, BigQuery nor Databricks has run these queries. Here sqlglot reads each in its own SQL and writes it in DuckDB's, which
runs it on tables with the columns the warehouse's documentation names, a few rows each, counted by hand."""

import shutil
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from yamlboard import query as q
from yamlboard import sources
from yamlboard.cli import main
from yamlboard.engine import Workspace, run

PACK = Path(__file__).parents[1] / "examples" / "warehouse-costs"
DAY = date(2026, 5, 4)

STAND_IN = {
    "snowflake": """
        create schema account_usage;
        create table account_usage.warehouse_metering_history (start_time timestamp, warehouse_name varchar, credits_used_compute double,
          credits_used_cloud_services double, credits_attributed_compute_queries double);
        insert into account_usage.warehouse_metering_history values
          ('2026-05-04 08:00', 'BI', 4, 0.5, 1), ('2026-05-04 23:00', 'BI', 2, 0, 2), ('2026-05-05 00:00', 'BI', 8, 0, 8),
          ('2026-05-04 09:00', 'ADAPTIVE', 1, 0, null);
        create table account_usage.metering_daily_history (usage_date date, service_type varchar, credits_used_compute double,
          credits_used_cloud_services double, credits_adjustment_cloud_services double);
        insert into account_usage.metering_daily_history values
          ('2026-05-04', 'WAREHOUSE_METERING', 7, 0.5, -0.4), ('2026-05-04', 'AUTO_CLUSTERING', 1.5, 0, 0), ('2026-05-04', 'PIPE', 0, 0, 0),
          ('2026-05-05', 'WAREHOUSE_METERING', 8, 0, 0);
        create table account_usage.query_attribution_history (query_id varchar, start_time timestamp, user_name varchar,
          warehouse_name varchar, query_parameterized_hash varchar, credits_attributed_compute double, credits_used_query_acceleration double);
        insert into account_usage.query_attribution_history values
          ('q1', '2026-05-04 08:01', 'ANA', 'BI', 'h1', 0.5, null), ('q2', '2026-05-04 08:02', 'ANA', 'BI', 'h1', 0.25, 0.25),
          ('q3', '2026-05-04 23:59', 'BO', 'BI', 'h2', 2, null), ('q4', '2026-05-05 00:00', 'BO', 'BI', 'h2', 8, null);
        create table account_usage.query_history (query_id varchar, start_time timestamp, query_text varchar);
        insert into account_usage.query_history values ('q1', '2026-05-04 08:01', 'select 1'), ('q2', '2026-05-04 08:02', 'select 1'),
          ('q3', '2026-05-04 23:59', repeat('x', 500));
        """,
    "bigquery": """
        create table jobs (creation_time timestamp, job_type varchar, statement_type varchar, reservation_id varchar, project_id varchar,
          user_email varchar, job_id varchar, query varchar, total_bytes_billed bigint,
          query_info struct(query_hashes struct(normalized_literals varchar)));
        insert into jobs select t.made, 'QUERY', t.kind, t.slot, 'shop', t.who, t.job, t.sql, t.tib * 1024::bigint ** 4,
          case when t.hash is null then null else {query_hashes: {normalized_literals: t.hash}} end
        from (values (timestamp '2026-05-04 00:00', 'SELECT', null, 'ana@x', 'j1', 'select 1', 1, 'h1'),
          (timestamp '2026-05-04 23:59', 'SELECT', null, 'ana@x', 'j2', 'select 2', 2, 'h1'),
          (timestamp '2026-05-04 10:00', 'SCRIPT', null, 'bo@x', 'j3', 'begin ... end', 4, null),
          (timestamp '2026-05-04 10:00', null, null, 'bo@x', 'j4', 'legacy', 4, null),
          (timestamp '2026-05-04 11:00', 'SELECT', 'slots', 'bo@x', 'j5', 'select 5', 64, 'h5'),
          (timestamp '2026-05-05 00:00', 'SELECT', null, 'ana@x', 'j6', 'select 6', 32, 'h1')) t(made, kind, slot, who, job, sql, tib, hash);
        """,
    "databricks": """
        create schema billing;
        create table billing.usage (usage_date date, usage_start_time timestamp, sku_name varchar, cloud varchar, usage_unit varchar,
          usage_quantity double, billing_origin_product varchar, record_type varchar, identity_metadata struct(run_as varchar),
          usage_metadata struct(warehouse_id varchar, job_id varchar, cluster_id varchar, job_run_id varchar));
        insert into billing.usage values
          ('2026-05-04', '2026-05-04 01:00', 'SQL', 'AWS', 'DBU', 10, 'SQL', 'ORIGINAL', {run_as: 'ana@x'}, {warehouse_id: 'w1', job_id: null, cluster_id: null, job_run_id: null}),
          ('2026-05-04', '2026-05-04 01:00', 'SQL', 'AWS', 'DBU', -10, 'SQL', 'RETRACTION', {run_as: 'ana@x'}, {warehouse_id: 'w1', job_id: null, cluster_id: null, job_run_id: null}),
          ('2026-05-04', '2026-05-04 01:00', 'SQL', 'AWS', 'DBU', 6, 'SQL', 'RESTATEMENT', {run_as: 'ana@x'}, {warehouse_id: 'w1', job_id: null, cluster_id: null, job_run_id: null}),
          ('2026-05-04', '2026-05-04 13:00', 'JOBS', 'AWS', 'DBU', 4, 'JOBS', 'ORIGINAL', null, {warehouse_id: null, job_id: '7', cluster_id: 'c1', job_run_id: 'r1'}),
          ('2026-05-04', '2026-05-04 11:00', 'JOBS', 'AWS', 'DBU', 4, 'JOBS', 'ORIGINAL', null, {warehouse_id: null, job_id: '7', cluster_id: 'c1', job_run_id: 'r2'}),
          ('2026-05-05', '2026-05-05 00:00', 'SQL', 'AWS', 'DBU', 99, 'SQL', 'ORIGINAL', null, null);
        create table billing.list_prices (sku_name varchar, cloud varchar, usage_unit varchar, currency_code varchar,
          price_start_time timestamp, price_end_time timestamp, pricing struct(effective_list struct("default" double)));
        insert into billing.list_prices values
          ('SQL', 'AWS', 'DBU', 'USD', '2020-01-01', null, {effective_list: {'default': 0.5}}),
          ('SQL', 'AWS', 'DBU', 'EUR', '2020-01-01', null, {effective_list: {'default': 9}}),
          ('SQL', 'AZURE', 'DBU', 'USD', '2020-01-01', null, {effective_list: {'default': 9}}),
          ('JOBS', 'AWS', 'DBU', 'USD', '2020-01-01', '2026-05-04 12:00', {effective_list: {'default': 1}}),
          ('JOBS', 'AWS', 'DBU', 'USD', '2026-05-04 12:00', null, {effective_list: {'default': 2}});
        """,
}
# What 4 May 2026 gives, at 3.00 a unit: (service, resource, units, cost, idle) and (person, resource, key, text, runs, cost).
FOUND = {
    "snowflake": ({("Warehouses", "BI", 6, 18, 9), ("Warehouses", "ADAPTIVE", 1, 3, None), ("Auto Clustering", "(all)", 1.5, 4.5, None),
                   ("Cloud services", "(all)", 0.1, 0.3, None)},
                  {("ANA", "BI", "h1", "select 1", 2, 3), ("BO", "BI", "h2", "x" * 300, 1, 6)}),
    "bigquery": ({("On-demand queries", "shop", 7, 21, None)},
                 {("ana@x", "shop", "h1", "select 2", 2, 9), ("bo@x", "shop", "j4", "legacy", 1, 12)}),
    "databricks": ({("SQL", "w1", 6, 9, None), ("JOBS", "7", 8, 36, None)},
                   {("ana@x", "w1", "SQL", "SQL", 0, 9), ("(not given)", "7", "JOBS", "JOBS", 2, 36)}),
}


def on_stand_ins(name: str, tmp_path: Path) -> dict[str, list[dict]]:
    sqlglot = pytest.importorskip("sqlglot")
    folder = tmp_path / "costs"
    shutil.copytree(PACK, folder)
    shutil.copy(folder / "snippets" / f"sources-{name}.yml.example", folder / "snippets" / "sources.yml")
    ws = Workspace.open(folder)
    assert not ws.errors
    found = {}
    with duckdb.connect() as con:
        con.execute("set timezone = 'UTC'")
        con.execute(STAND_IN[name])
        for table, source in ws.reports["cost_spend"].sources.items():
            sql = source.sql.replace("snowflake.account_usage.", "account_usage.").replace("system.billing.", "billing.")
            sql = sql.replace("`region-eu`.INFORMATION_SCHEMA.JOBS", "jobs")
            for bind in (":start", ":end"):
                assert bind in sql
                sql = sql.replace(bind, f"cast('{DAY}' as date)")
            cursor = con.execute(sqlglot.transpile(sql, read=name, write="duckdb")[0])
            names = [d[0].lower() for d in cursor.description]
            found[table] = [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]
    return found


@pytest.mark.parametrize("name", sorted(STAND_IN))
def test_a_warehouses_queries_on_stand_in_tables(name, tmp_path):
    found = on_stand_ins(name, tmp_path)
    n = lambda v: None if v is None else round(float(v), 6)
    assert {r["day"] for rows in found.values() for r in rows} == {DAY}
    spend, work = FOUND[name]
    assert {(r["service"], r["resource"], n(r["units"]), n(r["cost"]), n(r["idle_cost"])) for r in found["spend"]} == spend
    assert {(r["person"], r["resource"], r["query_key"], r["query_text"], r["runs"], n(r["cost"])) for r in found["work"]} == work


def test_each_warehouse_gives_the_columns_of_the_sample(tmp_path):
    ws = Workspace.open(PACK)
    report = ws.reports["cost_spend"]
    engine = sources.engine_at(q.place(report, ws.url(report), {"start": DAY, "end": DAY}))
    sample = {t: list(run(engine, q.Statement(f"select * from {t}", {})).columns) for t in ("spend", "work")}
    for name in STAND_IN:
        found = on_stand_ins(name, tmp_path / name)
        assert {t: list(rows[0]) for t, rows in found.items()} == sample


def report_rows(name: str, start: date, end: date) -> list[dict]:
    ws = Workspace.open(PACK)
    report, params = ws.reports[name], {"start": start, "end": end}
    engine = sources.engine_at(q.place(report, ws.url(report), params))
    return run(engine, q.Statement(report.sql, {k: v for k, v in params.items() if f":{k}" in report.sql})).to_dict("records")


def test_what_grew_needs_two_whole_weeks():
    today = date.today()
    grown = {r["resource"]: r for r in report_rows("cost_growth", today - timedelta(days=30), today)}
    assert max(grown, key=lambda k: grown[k]["change"]) == "BI_WH" and grown["BI_WH"]["change_percent"] > 20
    assert grown["LOADING_WH"]["this_week"] > 0 and abs(grown["LOADING_WH"]["change_percent"]) < 10
    assert report_rows("cost_growth", today - timedelta(days=10), today) == []


def test_the_dashboard_opens(monkeypatch):
    from streamlit.testing.v1 import AppTest

    import yamlboard

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(PACK))
    app = AppTest.from_file(str(Path(yamlboard.__file__).with_name("app.py")), default_timeout=60).run()
    page = app.switch_page("board_pages/dashboard.py").run()
    assert not page.exception and not page.error and [t.value for t in page.title] == ["Warehouse costs"]


@pytest.fixture
def restricted(tmp_path):
    folder = tmp_path / "costs"
    shutil.copytree(PACK, folder)
    (folder / "access.yml.example").rename(folder / "access.yml")
    return folder


def test_the_access_example_validates(restricted, capsys):
    assert main(["validate", str(restricted)]) == 0
    out, err = capsys.readouterr()
    assert "access.yml: sign-in with google" in out and "warn" not in err


@pytest.mark.parametrize(("who", "sees"), [("ana", True), ("bob", False)])
def test_who_runs_what_is_for_one_group(who, sees, restricted, monkeypatch):
    from streamlit.testing.v1 import AppTest

    import yamlboard
    from yamlboard import board

    for package in board.AUTH_PACKAGES:
        pytest.importorskip(package)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(restricted))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"email": f"{who}@example.com", "email_verified": True, "name": who})
    board._access.clear()
    app = AppTest.from_file(str(Path(yamlboard.__file__).with_name("app.py")), default_timeout=60).run()
    options = " ".join(app.selectbox(key="report").options)
    assert "What we spend" in options and "What grew" in options and ("Who and what costs" in options) == sees
    page = app.switch_page("board_pages/dashboard.py").run()
    assert not page.exception and not page.error
    text = " ".join(m.value for m in page.markdown)
    assert "Cost per day" in text and ("Costliest queries" in text) == sees and ("Cost by person" in text) == sees
