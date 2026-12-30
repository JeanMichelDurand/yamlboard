from datetime import timedelta

import openpyxl
import pandas as pd
import pytest

from tests.conftest import EXAMPLES
from yamlboard import export_cmd as ec
from yamlboard import times
from yamlboard.cli import main

REPORT = """\
id: {id}
title: Orders
datasource: wh
{extra}
sql: select region, order_date, amount from sales.orders where region <> :skip
parameters: [{{name: skip, default: West}}]
fields:
  - {{name: region, groupable: true, filterable: true}}
  - {{name: order_date, type: date, groupable_rows: true, grains: [month]}}
  - {{name: amount, type: number, measures: [sum]}}
view: {{rows: [order_date], columns: [region], measures: [{{field: amount, aggregation: sum}}], grains: {{order_date: month}}}}
"""


@pytest.fixture
def folder(tmp_path, warehouse_url):
    (tmp_path / "datasources.yml").write_text(f"wh: '{warehouse_url}'\n")
    (tmp_path / "orders.yml").write_text(REPORT.format(id="orders", extra=""))
    return tmp_path


def export(folder, tmp_path, *extra, name="orders", fmt="csv"):
    out = tmp_path / f"out.{fmt}"
    code = main(["export", name, "--reports", str(folder), "--format", fmt, "-o", str(out), *extra])
    return code, out


def test_csv_is_the_opening_view(folder, tmp_path, capsys):
    code, out = export(folder, tmp_path)
    assert code == 0 and capsys.readouterr().err == ""
    df = pd.read_csv(out)
    assert list(df.columns) == ["order_date", "region", "sum_amount"]
    assert set(df.region) == {"North", "South", "East"}  # the parameter's default left West out
    assert len(df) == 12  # 4 months of 3 regions


def test_parameter_changes_the_rows(folder, tmp_path):
    code, out = export(folder, tmp_path, "-p", "skip=North")
    assert code == 0 and set(pd.read_csv(out).region) == {"South", "East", "West"}


def test_detail_xlsx(folder, tmp_path):
    code, out = export(folder, tmp_path, "--view", "detail", fmt="xlsx")
    assert code == 0
    sheet = openpyxl.load_workbook(out).active
    assert [c.value for c in sheet[1]] == ["region", "order_date", "amount"]
    assert sheet.max_row == 1 + 180  # 240 orders, a fourth is West


def test_the_examples_run(tmp_path):
    end = times.today()  # sales.yml makes up the last 365 days: a fixed period would run out of rows
    code, out = export(EXAMPLES, tmp_path, "-p", f"start={end - timedelta(days=31)}", "-p", f"end={end}", name="sales")
    assert code == 0 and len(pd.read_csv(out)) > 0


def test_usage_errors(folder, tmp_path, capsys):
    assert export(folder, tmp_path, name="nope")[0] == ec.USAGE
    assert "no report 'nope'" in capsys.readouterr().err
    assert export(folder, tmp_path, "--view", "map")[0] == ec.USAGE
    assert export(folder, tmp_path, "-p", "other=1")[0] == ec.USAGE
    assert "unknown parameters" in capsys.readouterr().err
    assert export(folder, tmp_path, "-p", "skip")[0] == ec.USAGE


def test_database_failure(folder, tmp_path, capsys):
    (folder / "datasources.yml").write_text("wh: 'duckdb:////nonexistent/dir/x.duckdb?access_mode=read_only'\n")
    code, out = export(folder, tmp_path)
    assert code == ec.DB_FAILED and not out.exists()
    assert "the database failed" in capsys.readouterr().err


def test_write_failure(folder, tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    code = main(["export", "orders", "--reports", str(folder), "--format", "csv", "-o", str(blocker / "out.csv")])
    assert code == ec.WRITE_FAILED and "cannot write" in capsys.readouterr().err


def test_a_cut_result_is_written_with_exit_3(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(ec.q, "MAX_GROUPS", 5)
    code, out = export(folder, tmp_path)
    assert code == ec.TRUNCATED and len(pd.read_csv(out)) == 5


ACCESS = "providers: [google]\nallow: {domains: [example.com]}\nrights: {dba: {emails: [a@example.com]}}\n"


def test_access_rules(folder, tmp_path, capsys):
    (folder / "access.yml").write_text(ACCESS)
    assert export(folder, tmp_path)[0] == 0  # names no right: exports
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="rights: [dba]"))
    out_file = tmp_path / "out.csv"
    out_file.unlink()
    code, out = export(folder, tmp_path)
    assert code == ec.REFUSED and not out.exists() and "--rights" in capsys.readouterr().err
    assert export(folder, tmp_path, "--rights", "dba")[0] == 0
    assert export(folder, tmp_path, "--rights", "dba,nobody")[0] == ec.USAGE  # not defined in access.yml


def test_a_broken_access_file_refuses(folder, tmp_path):
    (folder / "access.yml").write_text("providers: []\n")
    assert export(folder, tmp_path)[0] == ec.USAGE


def test_rights_without_access_file(folder, tmp_path):
    assert export(folder, tmp_path, "--rights", "dba")[0] == ec.USAGE


def test_reader_values_are_refused(tmp_path):
    """Row-level security (feature/rls) binds ``:reader_<name>``: with no signed-in reader the export must not
    run it, whatever else the report says. The check reads the SQL's binds, so it holds once that merges: its
    own tests (reader values in the schema) will need this one kept passing."""
    report = ec.Report.model_construct(id="r", sql="select 1 where region in (:reader_regions)", rights=())
    with pytest.raises(ec.Failed) as e:
        ec.check_access(report, tmp_path, ())
    assert e.value.code == ec.REFUSED


def test_a_literal_in_the_sql_is_not_a_bind(tmp_path):
    report = ec.Report.model_construct(id="r", sql="select ':reader_x' -- :reader_y", rights=())
    ec.check_access(report, tmp_path, ())


def test_log_has_its_own_file_and_no_stderr(folder, tmp_path):
    """A fresh process: the logger is configured once per process, which other tests have done."""
    import subprocess
    import sys

    logs = tmp_path / "logs"
    run = subprocess.run([sys.executable, "-m", "yamlboard", "export", "orders", "--reports", str(folder), "--format",
                          "csv", "-o", str(tmp_path / "o.csv"), "--log-dir", str(logs)], capture_output=True, text=True, check=False)
    assert run.returncode == 0 and run.stderr == "" and run.stdout == ""
    text = (logs / "yamlboard-export.log").read_text()
    assert "reader=export" in text and "report=orders view=aggregate" in text
    assert not (logs / "yamlboard.log").exists()


def test_file_is_replaced_whole(folder, tmp_path):
    out = tmp_path / "out.csv"
    out.write_text("old")
    export(folder, tmp_path)
    assert out.read_text().startswith("order_date")
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".part")] == []


def test_a_cell_the_writer_refuses_is_a_write_failure(folder, tmp_path, capsys):
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="").replace(
        "select region,", "select region || chr(7) as region,"))
    code, out = export(folder, tmp_path, "--view", "detail", fmt="xlsx")
    assert code == ec.WRITE_FAILED and not out.exists() and "cannot write" in capsys.readouterr().err


def test_a_bad_datasource_url_is_a_configuration_error(folder, tmp_path):
    (folder / "datasources.yml").write_text("wh: 'nodialect//host/db'\n")
    assert export(folder, tmp_path)[0] == ec.USAGE


def test_the_extension_must_match_the_format(folder, tmp_path, capsys):
    out = tmp_path / "sales.csv"
    code = main(["export", "orders", "--reports", str(folder), "--format", "xlsx", "-o", str(out)])
    assert code == ec.USAGE and not out.exists() and ".xlsx file is expected" in capsys.readouterr().err


def test_a_surprise_is_a_code_not_a_traceback(folder, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ec, "parameters", lambda *a: 1 / 0)
    code, _ = export(folder, tmp_path)
    assert code == ec.DB_FAILED and "unexpected ZeroDivisionError" in capsys.readouterr().err


def test_an_unknown_view_is_logged(folder, tmp_path, caplog):
    with caplog.at_level("WARNING", logger="yamlboard"):
        assert export(folder, tmp_path, "--view", "map")[0] == ec.USAGE
    assert "unknown view" in caplog.text
