"""The dev app, headless, on the DuckDB warehouse fixture."""

from pathlib import Path

import pytest

from tests.conftest import EXAMPLES
from yamlboard import query as q
from yamlboard.schema import ChartType, MapMode, parse_report

DEV = Path(__file__).parents[1] / "src" / "yamlboard" / "dev.py"


@pytest.fixture
def dev(monkeypatch, warehouse_url):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_DEV_URL", warehouse_url)
    monkeypatch.delenv("YAMLBOARD_DEV_YAML", raising=False)
    return AppTest.from_file(str(DEV), default_timeout=60)


def button(at, label):
    return next(b for b in at.button if b.label == label)


def test_schema_page_lists_tables(dev):
    dev.run()
    assert not dev.exception and not dev.error
    assert "Connected to" in dev.sidebar.caption[0].value
    tables = dev.dataframe[0].value
    assert {"orders", "v_orders_north", "notes"} <= set(tables["table"])


def test_bad_connection_is_reported(dev, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_DEV_URL", "jdbc:oracle:thin:@h:1521:db")
    dev.run()
    assert not dev.exception
    assert dev.sidebar.error[0].value.startswith("Not connected: unsupported JDBC")
    assert dev.info[0].value.startswith("Open a database or a file")


def test_a_failed_connection_leaves_one_state_on_the_sidebar(dev, tmp_path):
    """Not a red error above "Connected to" the connection before, which the pages do still use."""
    dev.run()
    dev.text_input(key="conn").set_value(f"duckdb:///{tmp_path}/gone/x.duckdb?access_mode=read_only")
    button(dev, "Connect").click().run()
    assert not dev.exception and [e.value.split(":")[0] for e in dev.sidebar.error] == ["Not connected"]
    assert "The pages still use the one before: `duckdb:///" in dev.sidebar.error[0].value
    assert not [c.value for c in dev.sidebar.caption if c.value.startswith(("Connected to", "Reading"))]
    dev.run()
    dev.text_input(key="conn").set_value("duckdb:///:memory:")
    button(dev, "Connect").click().run()
    assert not dev.sidebar.error and dev.sidebar.caption[0].value .startswith("Connected to `duckdb:///")


@pytest.mark.parametrize("name, sql", [("oracle", "SELECT 1 FROM dual"), ("postgresql", "SELECT 1")])
def test_the_connection_check_is_in_the_database_s_sql(monkeypatch, name, sql):
    """Oracle before 23ai refuses a SELECT without FROM; CI's Oracle is 23, which takes both."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from yamlboard import dev_state

    engine = MagicMock()
    engine.dialect.name = name
    state = SimpleNamespace(url=None, conn_error=None, file=None, preview=None)
    monkeypatch.setattr(dev_state, "engine_for", lambda url: engine)
    monkeypatch.setattr(dev_state.st, "session_state", state)
    dev_state.connect("oracle+oracledb://u:p@h/?service_name=X")
    con = engine.connect.return_value.__enter__.return_value
    assert [str(c.args[0]) for c in con.execute.call_args_list] == [sql]
    assert state.conn_error is None and state.url


def test_query_then_draft_then_run_the_view(dev):
    dev.run()
    dev.switch_page("dev_pages/query.py").run()
    dev.text_area[0].set_value("select * from sales.orders where order_date >= :since").run()
    dev.selectbox(key="bind_type:since").set_value("date").run()
    dev.text_input(key="bind_value:since").set_value("2026-04-01").run()
    button(dev, "Run").click().run()
    assert not dev.exception and not dev.error
    assert len(dev.dataframe[0].value) == 60

    next(t for t in dev.text_input if t.label == "Title").set_value("April orders")
    button(dev, "Draft the YAML").click().run()
    assert not dev.exception and not dev.error
    dev.switch_page("dev_pages/report.py").run()       # AppTest does not follow the app's own switch_page
    assert "April orders" in dev.success[0].value

    assert not dev.exception and not dev.error         # the board's view, under the editor, at once
    assert dev.date_input(key="april-orders:param:since").value.isoformat() == "2026-04-01"  # the tested value
    assert dev.title[0].value == "April orders"
    assert dev.get("arrow_vega_lite_chart") or dev.get("vega_lite_chart")


def test_sql_error_is_shown(dev):
    dev.run()
    dev.switch_page("dev_pages/query.py").run()
    dev.text_area[0].set_value("select nope from sales.orders").run()
    button(dev, "Run").click().run()
    assert not dev.exception
    assert "nope" in dev.error[0].value


def test_loaded_yaml_is_checked(dev, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "sales.yml"))
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    assert "Sales" in dev.success[0].value
    assert not dev.exception and not dev.error
    assert dev.selectbox(key="sales:chart")                            # the board's controls, as `run` shows them
    dev.segmented_control(key="sales:mode:basic").set_value(["Chart", "Detail"]).run()
    assert not dev.exception and not dev.error
    assert dev.selectbox(key="sales:page_size")                        # and its detail, paged


def test_invalid_yaml_is_explained(dev):
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    dev.text_area[0].set_value("id: x\ntitle: X\nsql: select 1 as a\nfields: [{name: a, grains: [day]}]\n").run()
    assert not dev.exception
    assert "grains need a date" in dev.error[0].value


@pytest.fixture
def dev_file(monkeypatch):
    from streamlit.testing.v1 import AppTest

    def open_(path):
        monkeypatch.delenv("YAMLBOARD_DEV_URL", raising=False)
        monkeypatch.delenv("YAMLBOARD_DEV_YAML", raising=False)
        monkeypatch.setenv("YAMLBOARD_DEV_FILE", str(path))
        return AppTest.from_file(str(DEV), default_timeout=60)

    return open_


def test_csv_file_then_query(dev_file, tmp_path):
    p = tmp_path / "sales.csv"
    p.write_text("region,amount\nNorth,1.5\nSouth,2\n")
    dev = dev_file(p)
    dev.run()
    assert not dev.exception and not dev.error
    assert "Reading" in dev.sidebar.caption[-1].value
    assert dev.dataframe[1].value["region"].tolist() == ["North", "South"]
    assert dev.session_state["file"]["csv"]["delim"] == ","  # sniffed once, on open
    button(dev, "Query this file").click().run()
    assert "read_csv(" in dev.session_state["dev_sql"] and "delim = ','" in dev.session_state["dev_sql"]


def test_csv_file_its_dialect_cannot_read_falls_back(dev_file, tmp_path, monkeypatch):
    from yamlboard import dev_state

    p = tmp_path / "sales.csv"
    p.write_text("region,amount\nNorth,1.5\nSouth,2\n")
    monkeypatch.setattr(dev_state, "sniffed", lambda path: {"delim": ",", "columns": "not a struct"})
    dev = dev_file(p)
    dev.run()
    assert not dev.exception and not dev.error
    assert dev.session_state["file"]["csv"] is None
    button(dev, "Query this file").click().run()
    assert "read_csv_auto" in dev.session_state["dev_sql"]


def test_log_file_with_a_format_then_a_custom_pattern(dev_file, tmp_path):
    from tests.test_files import ACCESS

    p = tmp_path / "access.log"
    p.write_text(ACCESS)
    dev = dev_file(p)
    dev.run()
    assert not dev.exception and not dev.error
    assert "3 of 4 lines match" in dev.markdown[0].value
    assert dev.dataframe[-1].value["status"].tolist() == [200, 302, 404]

    dev.selectbox(key="log_format").set_value("custom").run()
    dev.text_input(key="log_pattern:custom").set_value(r"^(?P<client>\S+) .*\" (?P<status>\d{3}) ").run()
    assert not dev.exception and not dev.error
    assert list(dev.dataframe[-1].value.columns) == ["client", "status"]
    dev.text_input(key="log_pattern:custom").set_value(r"(?<=x)(?P<a>y)").run()  # Python accepts it, RE2 does not
    assert not dev.exception
    assert dev.error


def test_missing_file_is_reported(dev_file, tmp_path):
    dev = dev_file(tmp_path / "nope.log")
    dev.run()
    assert not dev.exception
    assert "no file matches" in dev.sidebar.error[0].value


def test_a_draft_runs_the_query_that_has_not_run(dev):
    """The button showed only after *Run*, under the rows."""
    dev.run()
    dev.switch_page("dev_pages/query.py").run()
    assert button(dev, "Draft the YAML").disabled
    dev.text_area[0].set_value("select region, amount from sales.nope").run()
    button(dev, "Draft the YAML").click().run()
    assert dev.error and not dev.exception
    dev.text_area[0].set_value("select region, amount from sales.orders").run()
    button(dev, "Draft the YAML").click().run()
    assert not dev.exception
    assert "name: amount" in dev.session_state["yaml_text"]


def test_report_drafted_from_a_log_runs(dev_file, tmp_path):
    from tests.test_files import ACCESS

    p = tmp_path / "access.log"
    p.write_text(ACCESS)
    dev = dev_file(p)
    dev.run()
    button(dev, "Query this file").click().run()
    dev.switch_page("dev_pages/query.py").run()
    button(dev, "Run").click().run()
    assert not dev.exception and not dev.error
    next(t for t in dev.text_input if t.label == "Title").set_value("Access")
    button(dev, "Draft the YAML").click().run()
    dev.switch_page("dev_pages/report.py").run()
    assert "time:" in dev.session_state["yaml_text"] and "grains:" in dev.session_state["yaml_text"]
    assert not dev.exception and not dev.error
    assert dev.get("arrow_vega_lite_chart") or dev.get("vega_lite_chart")


def test_typed_path_opens_on_enter(dev, tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("region\nNorth\n")
    dev.run()
    dev.segmented_control(key="source_kind").set_value("File").run()
    dev.text_input(key="file_path").set_value(str(p)).run()
    assert not dev.exception
    assert dev.session_state["file"]["path"] == str(p)
    assert any(b.help == "Browse this machine's files" for b in dev.sidebar.button)


def test_a_tested_value_of_another_type_is_not_the_default(dev, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "sales.yml"))
    dev.session_state["tested_params"] = {"start": "100"}       # run as text on the Query page
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    assert not dev.exception and not dev.error


def test_the_view_and_the_yaml_follow_each_other(dev, monkeypatch, tmp_path):
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "sales.yml"))
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    original = dev.session_state["yaml_text"]
    assert dev.text_input(key="yaml_path").value == str(EXAMPLES / "sales.yml")

    dev.selectbox(key="sales:chart").set_value(ChartType.BAR).run()           # the controls into the YAML
    dev.selectbox(key="sales:col").set_value("product").run()
    dev.session_state["sales:filters"] = [q.Filter("region", "in", ("North",))]
    button(dev, "Update the YAML").click().run()
    assert not dev.exception and not dev.error
    text = dev.session_state["yaml_text"]
    assert dev.text_area[0].value == text
    view = parse_report(text).view
    assert (view.chart.value, view.rows, view.columns) == ("bar", ("order_date",), ("product",))
    assert [(f.field, f.op, f.values) for f in view.filters] == [("region", "in", ("North",))]
    assert text.split("view:")[0] == original.split("view:")[0]          # the rest as written, comments too
    assert text.split("\nreadme:")[1] == original.split("\nreadme:")[1]
    assert dev.selectbox(key="sales:chart").value.value == "bar"        # the controls stay

    dev.text_area[0].set_value(text.replace("chart: bar", "chart: area").replace("North", "South")).run()
    assert not dev.exception and not dev.error                           # a YAML edit into the controls
    assert dev.selectbox(key="sales:chart").value.value == "area"
    assert dev.session_state["sales:filters"] == [q.Filter("region", "in", ("South",))]

    target = tmp_path / "out" / "sales.yml"
    target.parent.mkdir()
    dev.text_input(key="yaml_path").set_value(str(target)).run()
    button(dev, "Save").click().run()
    assert not dev.exception and any(f"Saved to `{target}`" in m.value for m in dev.success)
    assert target.read_text(encoding="utf-8") == dev.session_state["yaml_text"]
    dev.text_input(key="yaml_path").set_value(str(tmp_path / "missing" / "x.yml")).run()
    button(dev, "Save").click().run()
    assert "Not saved" in dev.error[0].value


def test_save_makes_the_folder_that_is_not_there(dev, monkeypatch, tmp_path):
    """As the README's quickstart asks: reports/sales.yml in a directory that has no reports/ yet."""
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "sales.yml"))
    here = tmp_path / "work"
    here.mkdir()
    monkeypatch.chdir(here)
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    dev.text_input(key="yaml_path").set_value("reports/sales.yml").run()
    button(dev, "Save").click().run()
    assert not dev.exception and not dev.error
    assert (here / "reports" / "sales.yml").is_file() and "The folder `reports` was made." in [m.value for m in dev.info]
    button(dev, "Save").click().run()
    assert not any("was made" in m.value for m in dev.info)              # it is there now

    (here / "out").symlink_to(tmp_path)
    for outside in (tmp_path / "other" / "x.yml", "../other/x.yml", "out/other/x.yml"):
        dev.text_input(key="yaml_path").set_value(str(outside)).run()
        button(dev, "Save").click().run()
        assert "Not saved: there is no folder" in dev.error[0].value and str(here) in dev.error[0].value
        assert not (tmp_path / "other").exists()


def test_the_map_fields_apply_at_once_then_go_into_the_yaml(dev, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "places.yml"))
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    lat = next(s for s in dev.selectbox if s.key.startswith("map:places:lat:"))
    assert lat.value == "lat"
    lat.select_index(0).run()                                            # None: no map, the view goes at once
    assert not dev.exception and not dev.error
    assert "Map" not in dev.segmented_control(key="places:mode:basic").options
    button(dev, "Update the YAML").click().run()
    assert parse_report(dev.session_state["yaml_text"]).map is None
    assert "\nmap:" not in dev.session_state["yaml_text"]
    for role, name in (("lat", "lat"), ("lon", "lon")):                  # picked again, before any update
        next(s for s in dev.selectbox if s.key.startswith(f"map:places:{role}:")).set_value(name).run()
    assert "Map" in dev.segmented_control(key="places:mode:basic").options
    button(dev, "Update the YAML").click().run()
    assert parse_report(dev.session_state["yaml_text"]).map.lon == "lon"


def test_the_map_fields_keep_the_mode_written_in_the_yaml(dev, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "places.yml"))
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    next(s for s in dev.selectbox if s.key.startswith("map:places:label:")).set_value("city").run()
    assert not dev.exception and not dev.error
    button(dev, "Update the YAML").click().run()
    placed = parse_report(dev.session_state["yaml_text"]).map
    assert placed.label == "city" and placed.mode is MapMode.AGGREGATE


def test_full_screen_leaves_the_editor_out(dev, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(EXAMPLES / "sales.yml"))
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    dev.segmented_control(key="sales:mode:basic").set_value(["Chart", "Detail"]).run()
    dev.button(key="sales:focus:detail").click().run()
    assert not dev.exception and not dev.error
    assert not dev.text_area and not [b for b in dev.button if b.label == "Update the YAML"]
    dev.button(key="sales:focus:detail").click().run()
    assert dev.text_area and dev.text_area[0].value == dev.session_state["yaml_text"]
