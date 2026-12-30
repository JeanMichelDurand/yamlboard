from datetime import date

import pandas as pd
import pytest
import yaml

from yamlboard import discover
from yamlboard import query as q
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.schema import FieldType, parse_report


@pytest.mark.parametrize("conn, url", [
    ("duckdb:///data/w.duckdb", "duckdb:///data/w.duckdb"),
    ("postgresql+psycopg://u:${PW}@h/db", "postgresql+psycopg://u:${PW}@h/db"),
    ("jdbc:duckdb:/data/w.duckdb", "duckdb:////data/w.duckdb?access_mode=read_only"),
    ("jdbc:duckdb:", "duckdb:///:memory:"),
    ("data/w.duckdb", "duckdb:///data/w.duckdb?access_mode=read_only"),
    (":memory:", "duckdb:///:memory:"),
    ("/data/Sales.XLSX", "excel:////data/Sales.XLSX"),
    ("book.xlsm", "excel:///book.xlsm"),
    ("jdbc:postgresql://db:5432/wh", "postgresql+psycopg://db:5432/wh"),
    ("jdbc:postgresql://db/wh?user=rep&password=${PGPASSWORD}&sslmode=require",
     "postgresql+psycopg://rep:${PGPASSWORD}@db/wh?sslmode=require"),
    ("jdbc:postgresql://db/wh?user=rep&password=p@ss:w/rd", "postgresql+psycopg://rep:p%40ss%3Aw%2Frd@db/wh"),
])
def test_to_url(conn, url):
    assert discover.to_url(conn) == url


@pytest.mark.parametrize("conn, error", [
    ("", "empty"), ("jdbc:oracle:thin:@h:1521:db", "unsupported JDBC"), ("warehouse", "not a connection"),
])
def test_to_url_rejects(conn, error):
    with pytest.raises(ValueError, match=error):
        discover.to_url(conn)


@pytest.mark.parametrize("conn", [
    "postgresql:/user:S3cr@host/db", "user:S3cr@host/db", "//user:S3cr@host/db", "postgresql:/host/db?password=S3cr",
    "Server=h;User=u;Password=S3cr", "jdbc:postgresql:user:S3cr@host/db", "jdbc:oracle:thin:user/S3cr@h:1521:db",
    "jdbc:oracle:thin:user/S3cr@//h:1521/db"])
def test_a_mistyped_connection_is_not_quoted(conn):
    with pytest.raises(ValueError) as failed:
        discover.to_url(conn)
    assert "S3cr" not in str(failed.value)


def test_tables(warehouse):
    df = discover.tables(warehouse)
    rows = set(df.itertuples(index=False, name=None))
    assert {("sales", "orders", "table"), ("sales", "customers", "table"), ("sales", "v_orders_north", "view"),
            ("main", "notes", "table")} <= rows
    assert not df["schema"].isin(discover.SYSTEM_SCHEMAS).any()


def test_columns(warehouse):
    df = discover.columns(warehouse, "sales", "orders")
    assert df["column"].tolist() == ["order_id", "customer_id", "order_date", "CreatedAt", "region", "channel",
                                     "amount", "paid"]
    assert df.set_index("column").loc["order_date", "type"] == "DATE"
    assert discover.columns(warehouse, "sales", "nope").empty


def test_select_all_quotes(warehouse):
    sql = discover.select_all(warehouse, "sales", "v_orders_north")
    assert sql == 'SELECT *\nFROM "sales"."v_orders_north"'
    assert len(discover.preview(warehouse, sql)) == 60


def test_preview_limit_binds_and_trailing_comment(warehouse):
    sql = "select * from sales.orders where order_date >= :since -- since a date\n;"
    df = discover.preview(warehouse, sql, {"since": date(2026, 4, 30), "unused": 1}, limit=5)
    assert len(df) == 2
    assert len(discover.preview(warehouse, "select * from sales.orders", limit=7)) == 7


def test_preview_rejects(warehouse):
    with pytest.raises(ValueError, match="no value for :since"):
        discover.preview(warehouse, "select * from sales.orders where order_date >= :since")
    with pytest.raises(ValueError, match="limit"):
        discover.preview(warehouse, "select 1", limit=0)


def test_infer_type(warehouse):
    df = discover.preview(warehouse, "select * from sales.orders")
    types = {c: discover.infer_type(df[c]) for c in df.columns}
    assert types == {
        "order_id": FieldType.INTEGER, "customer_id": FieldType.INTEGER, "order_date": FieldType.DATE,
        "CreatedAt": FieldType.TIMESTAMP, "region": FieldType.STRING, "channel": FieldType.STRING,
        "amount": FieldType.NUMBER, "paid": FieldType.BOOLEAN,
    }
    assert discover.infer_type(pd.Series([None, None], dtype=object)) is FieldType.STRING


def test_draft_yaml_has_no_aliases():
    """Fields drafted alike share one list: the YAML writes it out each time, not as &id001 / *id001."""
    df = pd.DataFrame({"a_id": [1], "b_id": [2], "c_id": [3]})
    text = discover.to_yaml(discover.draft_report("SELECT 1", df, "T"))
    assert "&id" not in text and "*id" not in text
    assert text.count("measures: [count_distinct]") == 3


def test_draft_field_permissions():
    assert discover.draft_field("customer_id", FieldType.INTEGER)["measures"] == ["count_distinct"]
    assert "measures" not in discover.draft_field("valid", FieldType.INTEGER)   # none listed: all its type allows
    assert discover.draft_field("region", FieldType.STRING)["groupable"] is True
    assert discover.draft_field("CreatedAt", FieldType.TIMESTAMP)["label"] == "Created at"


@pytest.mark.parametrize("name", ["id", "ID", "customer_id", "Identifiant", "id_client", "Identifiant client",
                                  "customerId", "CustomerID", "order_identifier", "uuid", "row_guid"])
def test_identifiers_count_distinct(name):
    assert discover.draft_field(name, FieldType.INTEGER)["measures"] == ["count_distinct"]


@pytest.mark.parametrize("name", ["valid", "paid", "rapid_count", "idle_minutes", "guidance", "amount"])
def test_words_holding_id_still_sum(name):
    assert "measures" not in discover.draft_field(name, FieldType.INTEGER)


def test_draft_splits_only_by_a_text_the_palette_can_colour():
    days = pd.date_range("2026-01-01", periods=40).date
    df = pd.DataFrame({"day": days, "name": [f"n{i}" for i in range(40)],
                       "region": ["north", "south"] * 20, "amount": range(40)})
    assert discover.draft_report("q", df, "T")["view"]["columns"] == ["region"]   # name: 40 colours, skipped
    assert "columns" not in discover.draft_report("q", df.drop(columns="region"), "T")["view"]
    tags = df.drop(columns="region").assign(tags=[["a"], ["b"]] * 20)          # a list (an array) per cell
    assert discover.draft_report("q", tags, "T")["view"]["columns"] == ["tags"]


def test_drafted_report_loads_and_runs(warehouse):
    sql = "select * from sales.orders where order_date >= :since"
    since = date(2026, 3, 1)
    result = discover.preview(warehouse, sql, {"since": since}, limit=1000)  # every row, to compare sums
    draft = discover.draft_report(sql, result, "Orders since", {"since": FieldType.DATE})
    text = discover.to_yaml(draft)
    assert "sql: |\n" in text and "grains: [day, week, month, quarter, year]" in text

    report = parse_report(text)
    assert report.id == "orders-since"
    assert [(p.name, p.type, p.required) for p in report.parameters] == [("since", FieldType.DATE, True)]
    assert report.view.rows == ("order_date",) and report.view.columns == ("region",)
    assert report.view.chart.value == "line"

    params = q.coerce_parameters(report, {"since": since.isoformat()})
    cmap = columns_for(warehouse, report, params)
    df = run(warehouse, q.default_view(report, dialect_of(warehouse), params, columns_map=cmap))
    assert len(df) == 2 * 4                            # March and April, by 4 regions
    assert df["sum_amount"].astype(float).sum() == pytest.approx(result["amount"].astype(float).sum())


def test_draft_without_dates_or_numbers(warehouse):
    sql = "select region, channel from sales.orders"
    report = parse_report(discover.to_yaml(discover.draft_report(sql, discover.preview(warehouse, sql), "Regions")))
    assert report.view.rows == ("region",) and report.view.measures[0].field == "*"
    assert report.parameters == ()


def test_draft_from_an_empty_result(warehouse):
    sql = "select * from main.notes"
    report = parse_report(discover.to_yaml(discover.draft_report(sql, discover.preview(warehouse, sql), "Notes")))
    assert {f.type for f in report.fields} == {FieldType.STRING}


def test_with_view_rewrites_the_view_section_only():
    text = ("# header comment\nid: r\nsql: |\n  select 1 as a\n  -- view: not a key\nview:   # old\n  rows: [a]\n"
            "\n  # inside\n  chart: pie\n\n# about the readme\nreadme: hi\n")
    out = discover.with_view(text, {"rows": ["a"], "chart": "bar", "filters": [{"field": "a", "values": ["x"]}]})
    assert out == ("# header comment\nid: r\nsql: |\n  select 1 as a\n  -- view: not a key\n"
                   "view:\n  rows: [a]\n  chart: bar\n  filters:\n  - field: a\n    values: [x]\n"
                   "\n# about the readme\nreadme: hi\n")
    assert discover.with_view("id: r\nview: {rows: [a]}\n", {"chart": "bar"}) == "id: r\nview:\n  chart: bar\n"
    assert discover.with_view("id: r", {"chart": "bar"}) == "id: r\nview:\n  chart: bar\n"   # none: at the end


def test_with_fields_writes_the_permissions_in_canonical_keys():
    text = ("id: r\ntitle: R\nsql: select a, n, d from t\nresult_columns:   # the columns\n"
            "  - {mapping: a, label: A, filtrage: true, groupable: true, colors: {x: '#000000'}}\n"
            "  - name: n\n    type: integer\n    measures: [sum]\n  - {name: d, type: date, exclude: true}\n"
            "view:\n  rows: [a]\n")
    edits = {"a": {"type": "string", "visible": False, "filterable": False, "groupable_rows": True,
                   "groupable_columns": False, "grains": [], "measures": ["count"]},
             "n": {"type": "number", "visible": True, "filterable": True, "groupable_rows": True,
                   "groupable_columns": True, "grains": [], "measures": ["sum", "avg"]}}
    out = discover.with_fields(text, edits)
    assert out.split("result_columns:")[0] == "id: r\ntitle: R\nsql: select a, n, d from t\n"
    assert out.endswith("view:\n  rows: [a]\n")
    r = parse_report(out)
    a, n = r.field_map["a"], r.field_map["n"]
    assert (a.label, a.visible, a.filterable, a.groupable_rows, a.groupable_columns, a.colors) == (
        "A", False, False, True, False, {"x": "#000000"})
    assert [m.value for m in a.measures] == ["count"]
    assert (n.type, n.filterable, n.groupable_columns, [m.value for m in n.measures]) == (
        FieldType.NUMBER, True, True, ["sum", "avg"])
    assert "d" not in r.field_map and r.fields[2].exclude                 # an excluded field as it was
    assert "filtrage" not in out and "mapping: a" in out and "groupable: true" in out


def test_with_section_takes_the_unindented_list_items_with_it():
    text = discover.to_yaml({"id": "r", "result_columns": [{"name": "a"}, {"name": "b"}], "view": {"rows": ["a"]}})
    assert "\n- name: a\n" in text                                         # to_yaml does not indent a list
    out = discover.with_section(text, "result_columns", [{"name": "a", "filterable": True}, {"name": "b"}])
    assert out == "id: r\nresult_columns:\n- name: a\n  filterable: true\n- name: b\nview:\n  rows: [a]\n"
    assert discover.with_section("a: 1\nview: x\n---\nb: 2\n", "view", "y") == "a: 1\nview: y\n---\nb: 2\n"


def test_a_draft_places_rows_named_as_coordinates_and_never_sums_them():
    result = pd.DataFrame({"site_lat": [48.8], "lng": [2.3], "name": ["A"], "power": [5.0]})
    draft = discover.draft_report("select 1", result, "Sites")
    assert draft["map"] == {"lat": "site_lat", "lon": "lng", "label": "name"}
    assert draft["view"]["measures"] == [{"field": "power", "aggregation": "sum"}]
    assert parse_report(discover.to_yaml(draft)).map.lat == "site_lat"
    assert "map" not in discover.draft_report("select 1", result[["site_lat", "name"]], "Half")
    assert discover.draft_map([{"name": "lat", "type": "string"}, {"name": "lon", "type": "number"}]) is None


def test_with_section_none_takes_the_section_out():
    text = "a: 1\nmap:\n  lat: x\n  lon: y\n# about b\nb: 2\n"
    assert discover.with_section(text, "map", None) == "a: 1\n# about b\nb: 2\n"
    assert discover.with_section("a: 1\n", "map", None) == "a: 1\n"


def test_to_url_opens_a_sqlite_db_file_as_sqlite_read_only(tmp_path):
    # Before 1.3, any `.db` path opened as DuckDB, so a SQLite app.db failed to open.
    import sqlite3

    import sqlalchemy as sa

    path = tmp_path / "app.db"
    with sqlite3.connect(path) as con:
        con.execute("create table t (x integer)")
        con.execute("insert into t values (1)")
    con.close()
    url = discover.to_url(str(path))
    assert url == f"sqlite:///file:{path}?mode=ro&uri=true"
    engine = sa.create_engine(url)
    with engine.connect() as c:
        assert c.execute(sa.text("select x from t")).scalar() == 1
        with pytest.raises(sa.exc.OperationalError, match="readonly"):
            c.execute(sa.text("insert into t values (2)"))
    engine.dispose()


def test_to_url_keeps_a_duckdb_db_file_and_a_missing_one_on_duckdb(tmp_path):
    import duckdb

    path = tmp_path / "w.db"
    duckdb.connect(str(path)).close()
    assert discover.to_url(str(path)).startswith("duckdb:///")
    assert discover.to_url(str(tmp_path / "missing.db")).startswith("duckdb:///")


@pytest.mark.parametrize("name", ["a?b.db", "a#b.db", "a%41b.db", "a b.db"])
def test_to_url_opens_a_sqlite_file_whose_path_needs_quoting(tmp_path, name):
    # Before the fix the raw path went into the URI: `?` and `#` cut it, `%41` read as `A`, another file opened.
    import sqlite3

    import sqlalchemy as sa

    folder = tmp_path / "x#y"
    folder.mkdir()
    with sqlite3.connect(folder / name) as con:
        con.execute("create table t (x text)")
        con.execute("insert into t values (?)", (name,))
    con.close()
    engine = sa.create_engine(discover.to_url(str(folder / name)))
    with engine.connect() as c:
        assert c.execute(sa.text("select x from t")).scalar() == name
    engine.dispose()


def test_to_url_expands_the_home_directory_of_a_sqlite_path(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("HOME", str(tmp_path))
    sqlite3.connect(tmp_path / "app.db").execute("create table t (x)").connection.close()
    assert discover.to_url("~/app.db") == f"sqlite:///file:{tmp_path}/app.db?mode=ro&uri=true"


def test_sqlite_url_of_windows_paths():
    pct = "%25" if discover._UNQUOTES_DATABASE else "%"  # quoted twice for SQLAlchemy 2.1, once for 2.0
    assert discover._sqlite_url(r"C:\data\my app.db") == f"sqlite:///file:/C:/data/my{pct}20app.db?mode=ro&uri=true"
    assert discover._sqlite_url(r"\\srv\share\a.db") == "sqlite:///file:////srv/share/a.db?mode=ro&uri=true"
    assert discover._sqlite_url("/home/a\\b.db") == f"sqlite:///file:/home/a{pct}5Cb.db?mode=ro&uri=true"  # POSIX name


def test_sqlite_quoting_follows_sqlalchemy():  # SQLAlchemy 2.0 (Python 3.10) leaves the database part as written
    import sqlalchemy as sa

    assert discover._UNQUOTES_DATABASE is (sa.make_url("sqlite:///%41").database == "A")


def test_the_dev_app_does_not_write_a_default_into_the_file():
    text = discover.to_yaml(discover.draft_report("select 1", pd.DataFrame({"region": ["a"], "amount": [1.5]}), "R"))
    report = parse_report(text)
    edits = {f.name: {"type": f.type.value, "visible": f.visible, "filterable": f.filterable,
                      "groupable_rows": f.groupable_rows, "groupable_columns": f.groupable_columns,
                      "grains": [], "measures": [a.value for a in f.measures]} for f in report.fields}

    def written(**amount):
        new = discover.with_fields(text, edits | {"amount": edits["amount"] | amount})
        return {f["name"]: f for f in yaml.safe_load(new)["result_columns"]}["amount"]

    assert "measures" not in written(filterable=False)
    assert "measures" not in written(measures=["count", "count_distinct", "sum", "avg", "min", "max"])  # no median
    assert "measures" not in written(visible=False)          # untouched: hiding the field takes them away
    assert written(measures=["sum"])["measures"] == ["sum"]
    assert written(measures=[])["measures"] == []            # none, which no key would not say


def test_iso_text_of_sqlite_is_drafted_as_dates(tmp_path):
    """SQLite has no date type: its dates are text, in the form values are bound in. Text of any other kind, or of
    another database, stays text."""
    import sqlite3
    from contextlib import closing

    rows = [("2026-01-05", "2026-01-05 10:00:00", "2026-01-05T10:00:00Z", "2026-01-05", "2026-02-30", "2026-01-05", None),
            (None, "2026-02-06 11:30:00.25", "2026-02-06T11:30:00Z", "soon", "2026-02-06", "2026-02-06 11:30:00", None),
            ("2026-02-07", None, None, None, None, None, "")]
    with closing(sqlite3.connect(tmp_path / "a.db")) as con:
        con.execute("create table t (day text, at text, iso text, note text, wrong text, mixed text, blank text)")
        con.executemany("insert into t values (?, ?, ?, ?, ?, ?, ?)", rows)
        con.commit()
    engine = engine_for(discover.to_url(str(tmp_path / "a.db")))
    df = discover.preview(engine, "select * from t")
    draft = discover.draft_report("select * from t", df, "T")
    fields = {f["name"]: f for f in draft["result_columns"]}
    assert {n: f["type"] for n, f in fields.items()} == {
        "day": "date", "at": "timestamp", "iso": "string", "note": "string", "wrong": "string", "mixed": "string",
        "blank": "string"}
    with closing(sqlite3.connect(tmp_path / "a.db")) as con:
        con.execute("insert into t (day, at) values ('', '2026-02-06 11:30:00')")
        con.commit()
    empty = discover.preview(engine, "select * from t")  # '' is no NULL, which a filter on "no date" looks for
    assert [discover.infer_type(empty[c]) for c in ("day", "at")] == [FieldType.STRING, FieldType.TIMESTAMP]
    assert fields["day"]["grains"] == discover.DATE_GRAINS and draft["view"]["rows"] == ["day"]
    report = parse_report(discover.to_yaml(draft))
    months = run(engine, q.default_view(report, dialect_of(engine), {}, columns_map=columns_for(engine, report, {})))
    assert [str(m)[:7] for m in months["day"].dropna()] == ["2026-01", "2026-02"]
    duck = discover.preview(engine_for("duckdb:///:memory:"), "select '2026-01-05' as day")
    assert discover.infer_type(duck["day"]) is FieldType.STRING
