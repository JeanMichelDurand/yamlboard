import pytest

from yamlboard.cli import main
from yamlboard.schema import ReportError, parse_report

DATA = ("select * from (values (1, 'a', 10), (2, 'b', 20), (3, 'b', null), (3, 'c', -5)) t(id, kind, amount)")


def _report(tmp_path, tests, name="r", sql=DATA, extra=""):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    (tmp_path / f"{name}.yml").write_text(
        f"id: {name}\ntitle: R\nsql: |\n  {sql}\n{extra}fields: [{{name: id, type: integer}}]\ntests:\n{tests}",
        encoding="utf-8")


def _run(tmp_path, capsys, *args):
    code = main(["test", str(tmp_path), *args])
    out, err = capsys.readouterr()
    return code, out, err


def test_every_kind_passes_on_good_data(tmp_path, capsys):
    _report(tmp_path, """  - not_null: [id, kind]
  - unique: [id, kind]
  - accepted_values: {kind: [a, b, c]}
  - row_count: {min: 4, max: 4}
  - expression: id > 0
""")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 0 and out.count("PASS") == 6 and "FAIL" not in out


def test_each_kind_fails_with_its_count(tmp_path, capsys):
    _report(tmp_path, """  - not_null: [amount]
  - unique: [id]
  - accepted_values: {kind: [a, b]}
  - row_count: {min: 5}
  - name: positive
    expression: amount > 0
""")
    code, out, err = _run(tmp_path, capsys)
    lines = {x.split("  ")[2]: x for x in out.splitlines()}
    assert code == 1
    assert "(1 failing rows)" in lines["not_null(amount)"]
    assert "(1 failing rows)" in lines["unique(id)"]          # id 3 twice: one duplicated key
    assert "(1 failing rows)" in lines["accepted_values(kind)"]
    assert "(4 rows, wanted min 5)" in lines["row_count"]
    assert "(2 failing rows)" in lines["positive: expression(amount > 0)"]  # -5 and the NULL
    assert "report 'r': test unique(id): 1 failing rows" in err


def test_a_null_is_not_a_duplicate_nor_an_unaccepted_value(tmp_path, capsys):
    _report(tmp_path, "  - unique: [amount]\n  - accepted_values: {amount: [10, 20, -5]}\n")
    assert _run(tmp_path, capsys)[0] == 0


def test_a_query_that_fails_is_a_failed_test(tmp_path, capsys):
    _report(tmp_path, "  - not_null: [nope]\n")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "FAIL   r  not_null(nope)  (error:" in out


def test_select_and_no_tests(tmp_path, capsys):
    _report(tmp_path, "  - row_count: {min: 1}\n")
    code, _, err = _run(tmp_path, capsys, "--select", "ghost")
    assert code == 1 and "--select 'ghost': no such report" in err
    _report(tmp_path, "  - row_count: {min: 99}\n", name="other")
    code, out, _ = _run(tmp_path, capsys, "--select", "r")
    assert code == 0 and "other" not in out


def test_a_report_without_tests_says_so(tmp_path, capsys):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    (tmp_path / "r.yml").write_text("id: r\ntitle: R\nsql: select 1 as a\nfields: [{name: a}]\n", encoding="utf-8")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 0 and "no data tests declared" in out


def test_a_test_uses_the_parameters(tmp_path, capsys):
    _report(tmp_path, "  - expression: id <= :top\n", sql=DATA + " where :top > 0",
            extra="parameters: [{name: top, type: integer, default: 3}]\n")
    assert _run(tmp_path, capsys)[0] == 0
    assert _run(tmp_path, capsys, "-p", "top=2")[0] == 1


def test_format_github_annotates_the_failure(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path.parent))
    _report(tmp_path, "  - row_count: {min: 99}\n")
    _, out, _ = _run(tmp_path, capsys, "--format", "github")
    assert f"::error file={tmp_path.name}/r.yml,title=yamlboard error::" in out


@pytest.mark.parametrize("tests, message", [
    ("  - {}\n", "exactly one of"),
    ("  - {not_null: [a], unique: [a]}\n", "found not_null, unique"),
    ("  - {row_count: {}}\n", "needs min, max or both"),
    ("  - {row_count: {min: 5, max: 2}}\n", "above max"),
    ("  - {accepted_values: {a: []}}\n", "at least one value"),
    ("  - {expression: ' '}\n", "expression is empty"),
    ("  - {accepted_values: {a: [x, null]}}\n", "a NULL is not a value to accept"),
])
def test_a_bad_test_is_refused_at_load(tests, message):
    text = f"id: r\ntitle: R\nsql: select 1 as a\nfields: [{{name: a}}]\ntests:\n{tests}"
    with pytest.raises(ReportError, match=message):
        parse_report(text)


def test_an_expression_may_end_in_a_comment(tmp_path, capsys):
    _report(tmp_path, "  - expression: id > 0  -- ids start at 1\n")
    assert _run(tmp_path, capsys)[0] == 0


def test_a_row_level_security_report_is_skipped_not_passed(tmp_path, capsys):
    import shutil
    from pathlib import Path

    rls = Path(__file__).resolve().parents[1] / "examples" / "rls"
    shutil.copytree(rls, tmp_path / "rls")
    with (tmp_path / "rls" / "regional_sales.yml").open("a", encoding="utf-8") as f:
        f.write("tests:\n  - not_null: [region]\n")
    code, out, err = _run(tmp_path / "rls", capsys)
    assert code == 0 and "SKIP   regional_sales" in out and "PASS" not in out
    assert "data tests skipped, the report binds reader values" in err
