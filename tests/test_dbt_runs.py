"""``examples/dbt-runs``: on its made-up data, and with ``from_dbt/`` on the files of real runs of dbt 1.12.

``tests/fixtures/dbt``: a project of 2 seeds, 5 models and 4 tests on DuckDB, 2026-12-30. ``build`` (a failing test, so two models
skipped), ``run`` (all well), ``test``, ``run_prod`` (``--target prod``, a model in error, the next skipped), ``compile``. What the pack
does not read is cut out."""

import shutil
from pathlib import Path

import pytest

from yamlboard.engine import Workspace, engine_for, run
from yamlboard.query import Statement

ROOT = Path(__file__).parents[1]
PACK, DBT = ROOT / "examples" / "dbt-runs", ROOT / "tests" / "fixtures" / "dbt"


def rows(folder: Path, report: str) -> list[dict]:
    ws = Workspace.open(folder)
    assert not ws.errors
    df = run(engine_for("duckdb:///:memory:"), Statement(ws.reports[report].sql, {}))
    return df.astype(object).where(df.notna(), None).to_dict("records")


@pytest.fixture
def real(tmp_path):
    """The pack as the how-to says to set it up."""
    folder = tmp_path / "board"
    shutil.copytree(PACK, folder)
    shutil.copytree(DBT / "history", tmp_path / "history")
    shutil.copy(tmp_path / "history" / "run.json", tmp_path / "history" / "again.json")  # a file kept twice
    for name, path, mine in (("results", "dbt_history/**/*.json", tmp_path / "history" / "**" / "*.json"),
                             ("lineage", "target/manifest.json", DBT / "manifest.json")):
        sql = (PACK / "from_dbt" / f"{name}.sql").read_text("utf-8")
        assert sql.count(f"'{path}'") == 1
        (folder / "snippets" / f"{name}.sql").write_text(sql.replace(path, mine.as_posix()), "utf-8")
    return folder


def test_real_runs(real):
    found = {(r["command"], r["target"]): (r["outcome"], r["failed"], r["warnings"], r["skipped"], r["nodes"])
             for r in rows(real, "dbt_runs")}
    assert len(rows(real, "dbt_runs")) == 4 and found == {  # not the compile, and one run a file
        ("build", "(default)"): ("Failed", 1, 1, 2, 11), ("run", "(default)"): ("OK", 0, 0, 0, 5),
        ("test", "(default)"): ("Failed", 1, 1, 0, 4), ("run", "prod"): ("Failed", 1, 0, 1, 5)}
    built = next(r for r in rows(real, "dbt_runs") if r["command"] == "build")
    assert str(built["run_at"]).startswith("2026-12-30 10:23:20.29") and 0 < built["minutes"] < 1


def test_real_problems(real):
    found = {(r["name"][:20], r["target"]): r for r in rows(real, "dbt_problems")}
    assert {k: (r["state"], r["runs_in_a_row"], r["failures"]) for k, r in found.items()} == {
        ("relationships_orders", "(default)"): ("Failed", 2, 1), ("not_null_stg_custome", "(default)"): ("Warning", 2, 1),
        ("customer_totals", "prod"): ("Failed", 1, None), ("best_customer", "prod"): ("Skipped", 1, None)}
    assert "customer_totals" in found["customer_totals", "prod"]["message"]


def test_real_models_and_lineage(real):
    models = rows(real, "dbt_models")
    assert all(r["seconds"] > 0 and r["pace"] == "Too few runs" for r in models)
    assert [r["rows_affected"] for r in models if r["name"] == "orders" and r["target"] == "(default)"] == [3, 3]
    edges = {(r["parent"], r["child"]): (r["child_kind"], r["parent_state"], r["child_state"]) for r in rows(real, "dbt_lineage")}
    assert len(edges) == 11 and edges["orders", "customer_totals"] == ("model", "OK", "Failed")


def test_the_made_up_data_tells_its_story():
    problems = {r["name"]: (r["state"], r["runs_in_a_row"]) for r in rows(PACK, "dbt_problems")}
    assert problems == {"customer_lifetime": ("Failed", 1), "marketing_audience": ("Skipped", 1),
                        "relationships_orders_customer_id": ("Failed", 3), "not_null_customers_email": ("Warning", 30)}
    last = [r["name"] for r in rows(PACK, "dbt_models") if r["last_run"] and r["pace"] == "Slower"]
    assert last == ["customers"]
    # What the reports link by: every node of the graph but the sources has a result, and every result is in the graph.
    states = rows(PACK, "dbt_lineage")
    assert not [r for r in states if "Not run" in (r["parent_state"], r["child_state"])]


def test_both_snippets_give_the_same_columns(real):
    engine = engine_for("duckdb:///:memory:")
    for name in ("results", "lineage"):
        sample, mine = (run(engine, Statement((f / "snippets" / f"{name}.sql").read_text("utf-8"), {})) for f in (PACK, real))
        assert list(sample.columns) == list(mine.columns)


def test_the_dashboard_opens():
    from streamlit.testing.v1 import AppTest

    import yamlboard

    def at(monkey):
        monkey.setenv("YAMLBOARD_REPORTS", str(PACK))
        app = AppTest.from_file(str(Path(yamlboard.__file__).with_name("app.py")), default_timeout=60).run()
        return app.switch_page("board_pages/dashboard.py").run()

    with pytest.MonkeyPatch.context() as monkey:
        page = at(monkey)
    assert not page.exception and not page.error and [t.value for t in page.title] == ["dbt"]
