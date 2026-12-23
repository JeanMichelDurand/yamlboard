"""examples/ci/check_reports.py, the report check the CI examples run, on the example reports (DuckDB)."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

from tests.conftest import EXAMPLES
from yamlboard.engine import engine_for

SCRIPT = Path(__file__).parents[1] / "examples" / "ci" / "check_reports.py"
spec = importlib.util.spec_from_file_location("check_reports", SCRIPT)
check_reports = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_reports)

TODAY = datetime.now(timezone.utc).date()


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """The DuckDB file examples/reports/duckdb/catalog.yml reads.

    ``engine_for`` caches by the URL as written, ``${YAMLBOARD_DUCKDB}`` unexpanded: cleared on both sides, so no
    other test reads this file through a cached engine.
    """
    path = tmp_path / "catalog.duckdb"
    duckdb.connect(str(path)).close()
    monkeypatch.setenv("YAMLBOARD_DUCKDB", str(path))
    engine_for.cache_clear()
    yield
    engine_for.cache_clear()


def _args(*extra: str) -> list[str]:
    week, day = (str(TODAY - timedelta(days=n)) for n in (7, 1))
    return [str(EXAMPLES), "-p", f"start={week}", "-p", f"end={TODAY}", "-p", f"pg-activity:start={day}",
            "-p", f"ash-activity:datedeb={day}", "-p", f"ash-activity:datefin={TODAY}", *extra]


def test_every_example_report_runs(catalog, capsys):
    assert check_reports.main(_args()) == 0
    out = capsys.readouterr().out
    assert out.count("ok     ") == 6 and "ok     sales" in out


def test_probe_only(catalog):
    assert check_reports.main(_args("--probe-only")) == 0


def test_a_report_param_wins_and_a_typo_fails(catalog, capsys):
    assert check_reports.parse_params(["a=1", "r:a=2", "s:t=x=y"]) == {None: {"a": "1"}, "r": {"a": "2"},
                                                                    "s": {"t": "x=y"}}
    assert check_reports.main(_args("-p", "sales:nope=1", "-p", "ghost:a=1")) == 1
    err = capsys.readouterr().err
    assert "report 'sales': no parameter nope" in err and "no report 'ghost'" in err


def test_a_missing_parameter_and_a_missing_column_fail(tmp_path, capsys):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    (tmp_path / "r.yml").write_text(
        "id: r\ntitle: R\nparameters: [{name: n, type: integer, required: true}]\n"
        "sql: select :n as a\nfields: [{name: a, type: integer}]\n", encoding="utf-8")
    (tmp_path / "gone.yml").write_text(
        "id: gone\ntitle: Gone\nsql: select 1 as a\nfields: [{name: b, type: integer}]\n", encoding="utf-8")
    assert check_reports.main([str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "report 'r':" in err and "required" in err
    assert "report 'gone':" in err and "b" in err
    assert check_reports.main([str(tmp_path), "-p", "r:n=3"]) == 1  # gone still fails
    assert "report 'r'" not in capsys.readouterr().err
