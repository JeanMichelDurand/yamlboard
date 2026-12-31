"""``{{ snippet('name', arg=...) }}`` in a report's SQL (``yamlboard.snippets``), and the loader that expands it."""

import random
import time

import pytest

from yamlboard.cli import main
from yamlboard.schema import _LITERALS, Report, ReportError, load_report, load_reports, parse_report, sql_binds
from yamlboard.snippets import _TOKEN, Snippet, SnippetError, expand, scanned

HEAD = "id: r\ntitle: R\nresult_columns: [{name: a}]\n"


def ex(sql, **snippets):
    return expand(sql, {k: Snippet(f"snippets.{k}", v) for k, v in snippets.items()})


def test_a_call_is_replaced_by_the_text():
    assert ex("select * from ({{ snippet('t') }}) x", t="select 1;\n") == "select * from (select 1) x"
    assert ex('{{snippet("a")}},{{ snippet(\'a\', ) }}', a="1") == "1,1"


@pytest.mark.parametrize(("call", "expected"), [
    ("x='o.amount'", "f(o.amount)"), ("x=-1.5", "f(-1.5)"), ("x=\"'North'\"", "f('North')"),
    ("x='''a'''", "f('a')"), ("x='cast(:d as date)'", "f(cast(:d as date))")])
def test_arguments_are_sql(call, expected):
    assert ex("{{ snippet('f', " + call + ") }}", f="f({{ x }})") == expected


def test_an_argument_inside_quotes_stays_inside_them():
    assert ex("{{ snippet('f', x=\"O'Brien\") }}", f="n = '{{ x }}!'") == "n = 'O''Brien!'"


def test_a_snippet_calls_another_and_passes_its_argument():
    assert ex("{{ snippet('a', c='z') }}", a="1 + {{ snippet('b', v=c) }}", b="f({{ v }})") == "1 + f(z)"


def test_comments_and_other_braces_are_left_alone():
    sql = "select '{{ x }}', {{ other }} -- it's {{ snippet('x') }}\n/* {{ snippet('x') }} */"
    assert ex(sql) == sql


def test_an_argument_ending_like_a_comment_is_unchanged_inside_quotes():
    assert ex("{{ snippet('f', sep='--') }}", f="'{{ sep }}'") == "'--'"


@pytest.mark.parametrize(("text", "expected"), [
    ("select 1; -- note", "(select 1 -- note\n)"), ("select 1 ;\n/* n; */ ;", "(select 1 \n/* n; */ )"),
    ("select ';'", "(select ';')"), ("select 1 -- a;", "(select 1 -- a;\n)")])
def test_the_final_semicolon_goes_and_its_comment_stays(text, expected):
    assert ex("({{ snippet('a') }})", a=text) == expected


def test_a_final_comment_does_not_swallow_what_follows():
    assert ex("({{ snippet('a') }})", a="1 -- one") == "(1 -- one\n)"
    assert ex("{{ snippet('a', x='1 -- one') }}", a="({{ x }})") == "(1 -- one\n)"
    assert ex("({{ snippet('a') }})", a="'-- text'") == "('-- text')"


@pytest.mark.parametrize(("sql", "message"), [
    ("{{ snippet('no') }}", "no snippet 'no' (known: a, b, f)"),
    ("{{ snippet('a') }}", "a -> b -> a"),
    ("{{ snippet('f') }}", "snippets.f line 2: argument 'x' is not given"),
    ("{{ snippet('f', x=1, y=2) }}", "no argument 'y'"),
    ("{{ snippet('f', x=1, x=2) }}", "given twice"),
    ("{{ snippet('f', x=col) }}", "x='col'"),
    ("{{ snippet('f', x='{{ y }}') }}", "inside an argument"),
    ("a = 'it\\'s' and {{ snippet('f', x=1) }}", "inside quotes"),
    ("{{ snippet('f', 1) }}", "cannot read the call of 'f'"),
    ("{{ snippet(f) }}", "expected a quoted name")])
def test_errors_name_the_problem_and_the_line(sql, message):
    with pytest.raises(SnippetError) as e:
        ex("select 1,\n" + sql, a="{{ snippet('b') }}", b="{{ snippet('a') }}", f="1 +\n{{ x }}")
    assert message in str(e.value) and e.value.line == 2


@pytest.mark.parametrize(("sql", "line"), [
    ("sql: |\n  select 1 as a,\n  {{ snippet('x') }}\n", 6), ("sql: select {{ snippet('x') }} as a\n", 4),
    ("sql: >\n  select 1 as a,\n  {{ snippet('x') }}\n", 4)])
def test_a_report_error_gives_the_line_of_the_file(sql, line):
    with pytest.raises(ReportError, match=rf"^r\.yml: line {line}: no snippet 'x'"):
        parse_report(HEAD + sql, "r.yml")


def test_a_report_expands_its_own_snippets_before_its_checks():
    text = HEAD + "snippets: {w: 'a = :p and b in (:reader_team)'}\nsql: select a from t where {{ snippet('w') }}\n"
    with pytest.raises(ReportError, match="undeclared parameters: p"):
        parse_report(text)
    report = parse_report(text + "parameters: [{name: p}]\n")
    assert report.sql == "select a from t where a = :p and b in (:reader_team)"
    assert report.reader_values == ["team"]
    assert Report.model_validate_json(report.model_dump_json()) == report  # as the board's cache rebuilds it


def test_snippets_of_a_wrong_shape_are_refused():
    with pytest.raises(ReportError, match="snippets"):
        parse_report(HEAD + "sql: select 1 as a\nsnippets: [x]\n")


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "snippets").mkdir()
    (tmp_path / "sub").mkdir()
    (tmp_path / "datasources.yml").write_text("default: duckdb://\n")
    (tmp_path / "snippets" / "one.sql").write_text("select 1 as a;\n")
    (tmp_path / "sub" / "r.yml").write_text(HEAD + "sql: \"{{ snippet('one') }}\"\n")
    return tmp_path


def test_shared_snippets_reach_every_report_of_the_folder(folder):
    (folder / "own.yml").write_text(HEAD.replace("id: r", "id: own")
                                    + "snippets: {one: select 2 as a}\nsql: \"{{ snippet('one') }}\"\n")
    reports, errors = load_reports(folder)
    assert not errors
    assert {k: r.sql for k, r in reports.items()} == {"r": "select 1 as a", "own": "select 2 as a"}
    assert load_report(folder / "sub" / "r.yml").sql == "select 1 as a"  # one file: found by its datasources.yml


def test_an_unreadable_snippet_fails_only_the_reports_that_call_it(folder):
    (folder / "snippets" / "bad.sql").write_bytes(b"\xff\xfe")
    (folder / "bad.yml").write_text(HEAD.replace("id: r", "id: bad") + "sql: \"{{ snippet('bad') }}\"\n")
    reports, errors = load_reports(folder)
    assert set(reports) == {"r"}
    assert "snippets/bad.sql cannot be read" in errors[str(folder / "bad.yml")]


def test_the_cli_validates_and_prints_expanded_sql(folder, capsys):
    assert main(["validate", str(folder)]) == 0
    assert main(["sql", str(folder / "sub" / "r.yml")]) == 0
    assert "select 1 as a" in capsys.readouterr().out


def test_a_query_that_would_grow_for_ever():
    """A few lines: thirty snippets that each call the one before twice make a billion."""
    twice = {f"s{n}": Snippet(f"s{n}", f"{{{{ snippet('s{n - 1}') }}}} " * 2) for n in range(1, 31)}
    for start in ("", "a" * 20_000):
        with pytest.raises(SnippetError, match="too many snippet calls|over 10,000,000 characters"):
            expand("{{ snippet('s30') }}", {"s0": Snippet("s0", start), **twice})
    chain = {f"s{n}": Snippet(f"s{n}", f"{{{{ snippet('s{n - 1}') }}}}") for n in range(1, 2000)}
    with pytest.raises(SnippetError, match="one inside another"):
        expand("{{ snippet('s1999') }}", {"s0": Snippet("s0", "a"), **chain})


def test_comments_never_closed():
    """Each was looked for to the end of the text: 12 s."""
    start = time.perf_counter()
    for sql in ("select 1 " + "/*'" * 30_000, "select 1 " + '"/*" ' * 30_000):
        assert expand(sql, {}) == sql and sql_binds(sql) == set()
    assert time.perf_counter() - start < 3


def test_what_loaded_before_still_does():
    paths = ", ".join(f"'s3://b/{n}/*.csv'" for n in range(3000))
    assert expand(f"select {{{{ snippet('a') }}}} in ({paths})", {"a": Snippet("a", "x")}) == f"select x in ({paths})"
    comments = "-- /* x\n" * 5000
    assert expand(comments + "{{ snippet('a') }}", {"a": Snippet("a", "x")}) == comments + "x"
    big = "'a'," * 135_000
    assert len(expand("{{ snippet('b') }} {{ snippet('b') }}", {"a": Snippet("a", big), "b": Snippet("b", "{{ snippet('a') }}")})) == 2 * len(big) + 1


def test_a_comment_is_found_where_it_was():
    """`scanned` only spares the search: the same comments, quotes and calls, at the same places."""
    pick = random.Random(1)
    for _ in range(20_000):
        text = "".join(pick.choices(["/*", "*/", "/", "*", "'", '"', "--", "\n", ":a", " ", "{{ x }}"], k=12))
        for pattern in (_TOKEN, _LITERALS):
            assert [m.span() for m in pattern.finditer(text)] == [m.span() for m in pattern.finditer(scanned(text))], text
