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


# --- tests run as a reader (row-level security) --------------------------------------------------------------------

SALES = """select * from (values ('North', 1), ('North', 2), ('South', 3), (null, 4)) t(region, id)
  where region in (:reader_regions)"""
ACCESS = """providers: {google: Google}
allow: {domains: [example.com]}
rights: {finance: {groups: [fin]}}
reader:
  regions:
    - {values: [North], emails: [ana@example.com]}
    - {values: [North, South], groups: [sales]}
    - {values: [Nroth], groups: [misspelt]}
"""


def _rls(tmp_path, tests, sql=SALES, access=ACCESS, extra=""):
    _report(tmp_path, tests, sql=sql, extra=extra)
    if access:
        (tmp_path / "access.yml").write_text(access, encoding="utf-8")


ANA = "  - reader: {email: Ana@example.com}\n    sees: {region: [North]}\n"
NOBODY = "  - reader: {email: nobody@example.com}\n    row_count: {max: 0}\n"
SQL_ALONE = "  - reader: {values: {regions: [South]}}\n    sees: {region: [South]}\n"


def test_each_reader_sees_their_rows_only(tmp_path, capsys):
    _rls(tmp_path, ANA + NOBODY + SQL_ALONE + "  - reader: {groups: [sales], domain: example.com}\n    unique: [id]\n")
    code, out, err = _run(tmp_path, capsys)
    assert code == 0, err
    assert out.count("PASS") == 6 and "SKIP" not in out
    assert "PASS   r  as ana@example.com: sees(region)  (0 failing rows)" in out
    assert "as domain example.com, groups sales: unique(id)" in out


def test_the_condition_deleted_from_the_sql_fails(tmp_path, capsys):
    _rls(tmp_path, ANA + NOBODY + SQL_ALONE, sql=SALES.splitlines()[0])
    code, out, err = _run(tmp_path, capsys)
    assert code == 1
    assert "FAIL   r  as ana@example.com: sees(region)  (2 failing rows)" in out   # South and the NULL
    assert "FAIL   r  as nobody@example.com: row_count  (4 rows, wanted max 0)" in out
    assert "tests as a reader with regions: the report binds no :reader_regions" in err


def test_a_condition_that_lets_a_reader_without_values_through_fails(tmp_path, capsys):
    _rls(tmp_path, NOBODY, sql=SALES.replace("where region in (:reader_regions)",
                                             "where coalesce(region in (:reader_regions), true)"))
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "(4 rows, wanted max 0)" in out


@pytest.mark.parametrize(("granted", "failure"), [
    ("[North, South]", "sees(region)  (1 failing rows)"),                                    # one region too many
    ("[Nroth]", "sees(region), every value  (values listed without a row: 1 of 1)")])       # misspelt
def test_a_mistake_in_access_yml_fails(tmp_path, capsys, granted, failure):
    _rls(tmp_path, ANA, access=ACCESS.replace("{values: [North], emails", f"{{values: {granted}, emails"))
    code, out, err = _run(tmp_path, capsys, "--format", "github")
    assert code == 1 and failure in out
    assert "::error file=" in out + err
    assert "Nroth" not in out + err and "South" not in out + err   # what access.yml grants is never printed


def test_a_test_that_would_pass_on_no_rows_fails(tmp_path, capsys):
    _rls(tmp_path, "  - {reader: {email: a@example.com, groups: [misspelt]}, accepted_values: {region: [North]}}\n")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "no rows for this reader: the test proves nothing" in out


@pytest.mark.parametrize(("listed", "code"), [("[North, null]", 0), ("[null]", 1), ("[North]", 1), ("[North, South, null]", 1)])
def test_sees_takes_null_for_rows_without_a_value(tmp_path, capsys, listed, code):
    _rls(tmp_path, f"  - {{reader: {{email: ana@example.com}}, sees: {{region: {listed}}}}}\n",
         sql=SALES + " or region is null")
    assert _run(tmp_path, capsys)[0] == code


def test_sees_on_sqlite(tmp_path, capsys):
    _rls(tmp_path, "  - {reader: {email: ana@example.com}, sees: {region: [North, null]}}\n" + NOBODY,
         sql="select * from (select 'North' as region union all select 'South' union all select null) t\n"
             "  where region in (:reader_regions) or (region is null and 'North' in (:reader_regions))")
    (tmp_path / "datasources.yml").write_text('default: "sqlite://"\n', encoding="utf-8")
    code, out, err = _run(tmp_path, capsys)
    assert code == 0 and out.count("PASS") == 3, out + err


def test_sees_without_a_reader(tmp_path, capsys):
    _report(tmp_path, "  - sees: {kind: [a, b, c]}\n  - sees: {amount: [10, 20, -5, null]}\n")
    code, out, err = _run(tmp_path, capsys)
    assert code == 0 and out.count("PASS") == 4, err
    _report(tmp_path, "  - sees: {kind: [a, b, c, d]}\n")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "values listed without a row: 1 of 4" in out


def test_a_reader_the_board_refuses_passes_only_the_test_of_no_rows(tmp_path, capsys):
    """Out of ``allow``, then without the report's right: they see nothing, whatever the SQL would give them."""
    _rls(tmp_path, ANA.replace("Ana@example.com", "ana@other.org") + NOBODY.replace("example.com", "other.org"))
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "PASS   r  as nobody@other.org: row_count" in out
    assert out.count("the board does not show them this report: your account is not allowed here") == 3
    _rls(tmp_path, ANA + "  - {reader: {email: ana@example.com}, row_count: {max: 0}}\n", extra="rights: [finance]\n")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "FAIL   r  as ana@example.com: sees(region)  (the board does not show them this report: " in out
    assert "PASS   r  as ana@example.com: row_count  (the board does not show them this report: it needs one of the rights finance)" in out


def test_a_refused_reader_without_values_does_not_hide_sql_that_leaks(tmp_path, capsys):
    _rls(tmp_path, NOBODY.replace("example.com", "other.org"), sql=SALES + " or true")
    code, out, _ = _run(tmp_path, capsys)
    assert code == 1 and "4 rows for a reader without values" in out


def test_rights_are_tested_on_a_report_without_reader_values(tmp_path, capsys):
    _rls(tmp_path, "  - {reader: {email: b@example.com}, row_count: {max: 0}}\n"
                   "  - {reader: {email: b@example.com, groups: [fin]}, row_count: {min: 4}}\n",
         sql=DATA, extra="rights: [finance]\n")
    assert _run(tmp_path, capsys)[0] == 0


@pytest.mark.parametrize(("tests", "access", "reason"), [
    (ANA, None, "the folder has no access.yml"),
    (ANA, "providers: [", "access.yml: "),
    (ANA, ACCESS.replace("regions:", "areas:"), "reader values not defined in access.yml `reader`: regions"),
    ("  - {reader: {values: {area: [x]}}, row_count: {max: 0}}\n", None, "the report binds no :reader_area")])
def test_a_reader_that_cannot_be_resolved_fails(tmp_path, capsys, tests, access, reason):
    _rls(tmp_path, tests, access=access)
    code, out, err = _run(tmp_path, capsys)
    assert code == 1 and "FAIL   r  tests as" in out and reason in err


def test_the_values_written_need_no_access_yml_and_are_not_printed(tmp_path, capsys):
    _rls(tmp_path, "  - {reader: {values: {regions: [Secret]}}, row_count: {min: 1}}\n"
                   "  - {reader: {values: {regions: []}}, row_count: {max: 0}}\n", access=None)
    code, out, err = _run(tmp_path, capsys)
    assert code == 1 and "as a reader with regions: row_count  (0 rows, wanted min 1)" in out and "PASS" in out
    assert "Secret" not in out + err


@pytest.mark.parametrize("reader", ["{}", "{email: ana}", "{emails: [ana@example.com]}", "{values: {}}",
                                    "{email: a@example.com, values: {regions: [x]}}", "{values: {regions: [true]}}"])
def test_a_reader_written_wrong_does_not_load(reader):
    with pytest.raises(ReportError, match="reader"):
        parse_report(f"id: r\ntitle: R\nsql: select 1 as a\nfields: [{{name: a}}]\ntests: [{{reader: {reader}, row_count: {{max: 0}}}}]")


def test_a_source_binds_the_tests_reader(tmp_path, capsys):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    (tmp_path / "access.yml").write_text(ACCESS, encoding="utf-8")
    sql = SALES.replace("\n ", " ")
    (tmp_path / "r.yml").write_text(f"id: r\ntitle: R\nsources:\n  s: {{datasource: default, sql: \"{sql}\"}}\n"
                                    f"sql: select * from s\nfields: [{{name: region}}]\ntests:\n{ANA}{NOBODY}", encoding="utf-8")
    code, out, err = _run(tmp_path, capsys)
    assert code == 0 and out.count("PASS") == 3, out + err


def test_a_row_level_security_report_is_skipped_not_passed(tmp_path, capsys):
    import shutil
    from pathlib import Path

    rls = Path(__file__).resolve().parents[1] / "examples" / "rls"
    shutil.copytree(rls, tmp_path / "rls")
    path = tmp_path / "rls" / "regional_sales.yml"
    text = path.read_text(encoding="utf-8")
    start, end = text.index("tests:"), text.index("result_columns:")
    path.write_text(text[:start] + "tests:\n  - not_null: [region]\n" + text[end:], encoding="utf-8")
    code, out, err = _run(tmp_path / "rls", capsys)
    assert code == 0 and "SKIP   regional_sales" in out and "PASS" not in out
    assert "data tests skipped, the report binds reader values" in err
