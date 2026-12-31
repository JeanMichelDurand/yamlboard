"""Whether a report's SQL is one query, as each database reads it: what leaves its parentheses is refused, and no report of the
repository is."""

from __future__ import annotations

import random
from pathlib import Path

import duckdb
import pytest

from yamlboard import cli
from yamlboard.engine import Workspace
from yamlboard.one_statement import READINGS, problem

ROOT = Path(__file__).resolve().parents[1]
OUT = "select 1 as n) x; copy (select 1) to 'f'; select * from (select 1 as n"


@pytest.mark.parametrize("dialect", sorted(READINGS))
def test_what_every_database_reads_alike(dialect):
    for sql in ("select 1 as n", "select 1 as n;", "select (1) as n -- a ; and a )\nfrom t", "select ';)' as n, 'it''s )' as m /* ; ) */",
                "with a as (select 1 as n)\nselect * from a where (n in (1, 2))\n", "select 'é–)' as \"a\" from t"):
        assert problem(sql, dialect) is None, sql
    for sql in (OUT, "select 1; select 2", "select 1) x, (select 2", "select (1", "select 'a", "select 1 /* a", "select 1 -- a\n; drop table t",
                "select ''';' ; drop table t", "select 1 /* */ ) x; drop table t --", "select 1 -- a\r) x; drop table t"):
        assert problem(sql, dialect), sql


@pytest.mark.parametrize(("dialect", "sql"), [
    ("postgresql", "select $$;)$$ as n"), ("postgresql", "select $a$ $$ ;) $a$ as n"), ("postgresql", r"select E'\';)' as n"),
    ("postgresql", "select 1 /* a /* ; */ ) */ as n"), ("duckdb", "select $$;)$$ as n"),
    ("snowflake", "select $$;)$$ as n // ;)"), ("snowflake", r"select '\';)' as n"), ("mssql", "select 1 as [a;)]"), ("mssql", "select 1 as [a]];)]"),
    ("oracle", "select q'[it's ;)]' as n from dual"), ("oracle", "select nq'!it's ;)!' as n from dual"),
    ("mariadb", "select ';)' as `a;)` # ;)"), ("mariadb", "select 1--1 as n"), ("bigquery", "select '''it's ;)''' as n # ;)"),
    ("bigquery", r"select r'\d;)' as n"), ("databricks", r"select '\';)' as `;)`"), ("sqlite", "select 1 as [;)], 2 as `;)`"),
    ("clickhousedb", r"select '\';)' as `;)`"), ("trino", r"select '\' as n"),
])
def test_what_one_database_reads_its_way(dialect, sql):
    assert problem(sql, dialect) is None


@pytest.mark.parametrize(("dialect", "sql"), [
    ("postgresql", r"select '\') x; drop table t; select (' '"), ("postgresql", "select 1 as a$$) x; drop table t; select ($$ "),
    ("trino", "select $$) x; drop table t; select ($$"), ("sqlite", "select 1 /* /* */ ) x; drop table t; select ( /* */ 1"),
    ("mariadb", "select 1 /*! ) x; drop table t */"), ("mariadb", "select 1 --) x; drop table t; select (1"),
    ("mssql", "select '[') x; drop table t; select (']'"), ("oracle", "select '[' ) x; drop table t; select ('q'"),
    (None, "select 1"), ("other", "select 1"),
])
def test_what_would_hide_a_second_statement(dialect, sql):
    assert problem(sql, dialect)


def test_against_duckdb_s_own_reading():
    """What is accepted is one statement for DuckDB too, once placed."""
    parts = ["'", '"', "$$", "$a$", "/*", "*/", "--", "\n", ";", "(", ")", "e'", "\\", " ", "select 1", "a", "]", "[", "`", "#"]
    pick, accepted = random.Random(7), 0
    for _ in range(20_000):
        sql = "select 1 " + "".join(pick.choice(parts) for _ in range(pick.randint(1, 9)))
        if problem(sql, "duckdb") is None:
            accepted += 1
            try:
                found = duckdb.extract_statements(f"SELECT * FROM (\n{sql.strip().rstrip(';').rstrip()}\n) yb_base WHERE 1 = 0")
            except duckdb.Error:
                continue
            assert len(found) == 1, sql
    assert accepted > 1000


def test_no_report_of_the_repository_is_refused():
    folders = [p.parent for p in (ROOT / "examples").rglob("datasources.yml")]
    seen = 0
    for ws in map(Workspace.open, folders):
        for report in ws.reports.values():
            seen += 1
            assert cli._not_one_query(report, ws.datasources, tests=True) == ([], []), report.path
    assert seen > 50


@pytest.mark.parametrize("sql", [r"select n from t where n like '10!%' escape '!'", r"select n from t where n like '10\\%' escape E'\\'",
                                 r"select E'C:\\dir\\' as n"])
def test_what_the_docs_say_to_write_on_postgresql(sql):
    assert problem(sql, "postgresql") is None
    for other in (r"select n from t where n like '1' escape '\'", r"select 'C:\dir\' as n"):
        assert not problem(other, "postgresql").certain


def test_every_database_has_its_reading():
    from yamlboard.dialects import DIALECTS
    assert {d.name for d in DIALECTS.values()} <= set(READINGS)


@pytest.mark.parametrize(("dialect", "sql"), [
    ("duckdb", "select 1; select 2"), ("postgresql", "select 1) x, (select 2"), ("mariadb", "select 1; drop table t"),
    ("snowflake", "select 1 /* a */ ; 'b'"), ("clickhousedb", OUT)])
def test_what_is_certain(dialect, sql):
    assert problem(sql, dialect).certain


@pytest.mark.parametrize(("dialect", "sql"), [
    ("mariadb", r"select '\' as a) yb; drop table t -- '"), ("mariadb", r"""select "\" as a) yb; drop table t -- " """),
    ("mariadb", r"select 'it\'s' as n"), ("postgresql", r"select '\' as n"), ("postgresql", r"select '\') x; drop table t; select (' '"),
    ("postgresql", "select 1 as a$$) x"), ("duckdb", "select 1 -- a\r) x"), ("duckdb", "select 1; -- the end"), ("duckdb", "select (1"),
    ("duckdb", "select 'a"), (None, "select 1; select 2")])
def test_what_cannot_be_told_or_only_fails(dialect, sql):
    assert not problem(sql, dialect).certain
