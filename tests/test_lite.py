"""yamlboard lite: what runs in Python, tested on DuckDB here; the browser side was checked in Chromium."""

from __future__ import annotations

import ast
import json
import re
import shutil
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml

from yamlboard import cli
from yamlboard.lite import build, duck, gallery
from yamlboard.lite.state import localize
from yamlboard.schema import Report


def _browser_like(sql: str) -> pd.DataFrame:
    """What ``duck.query`` does, with Python's DuckDB standing in for DuckDB-WASM's column arrays."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    described = con.sql(f"DESCRIBE {sql}").fetchall()
    names, types = [r[0] for r in described], [r[1] for r in described]
    rows = con.sql(duck.portable(sql, types)).fetchall()
    cols = [list(c) for c in zip(*rows, strict=True)] if rows else [[] for _ in types]
    return duck.frame(names, types, cols)


def test_kind():
    assert duck.kind("TIMESTAMP WITH TIME ZONE") == duck.kind("TIMESTAMP_NS") == duck.TIMESTAMP
    assert duck.kind("DATE") == duck.DATE
    assert duck.kind("DECIMAL(18,2)") == duck.kind("HUGEINT") == duck.NUMBER
    assert duck.kind("BIGINT") == duck.kind("VARCHAR") == duck.kind("BOOLEAN") == duck.PLAIN
    assert duck.kind("INTEGER[]") == duck.kind("STRUCT(a INTEGER)") == duck.kind("INTERVAL") == duck.TEXT


def test_portable_round_trip():
    df = _browser_like(
        "SELECT TIMESTAMPTZ '2026-10-02 10:00:00+02' AS ts, TIMESTAMP '2026-10-02 08:00:00.123456' AS naive, "
        "DATE '2026-10-02' AS d, 12.50::DECIMAL(10,2) AS amount, 170141183460469231731687303715884105727::HUGEINT AS big, "
        "[1, 2] AS l, {'a': 1} AS s, 'x' AS t, 7 AS n, NULL::TIMESTAMP AS empty, 1 AS dup, 2 AS dup"
    )
    assert list(df.columns) == ["ts", "naive", "d", "amount", "big", "l", "s", "t", "n", "empty", "dup", "dup"]
    row = df.iloc[0]
    assert row["ts"] == pd.Timestamp("2026-10-02 08:00:00", tz="UTC")
    assert row["naive"] == pd.Timestamp("2026-10-02 08:00:00.123456", tz="UTC")
    assert row["d"] == date(2026, 10, 2)
    assert row["amount"] == 12.5
    assert row["big"] == pytest.approx(1.7014118346046923e38)
    assert row["l"] == "[1, 2]" and row["t"] == "x" and row["n"] == 7
    assert pd.isna(row["empty"])
    assert isinstance(df["ts"].dtype, pd.DatetimeTZDtype) and isinstance(df["empty"].dtype, pd.DatetimeTZDtype)


def test_portable_no_rows():
    df = _browser_like("SELECT TIMESTAMPTZ '2026-10-02 10:00:00+02' AS ts, 'x' AS t WHERE false")
    assert list(df.columns) == ["ts", "t"] and df.empty
    assert isinstance(df["ts"].dtype, pd.DatetimeTZDtype)


def test_sql_value():
    assert duck.sql_value(None) == "NULL"
    assert duck.sql_value(True) == "TRUE"
    assert duck.sql_value(3) == "3" and duck.sql_value(Decimal("1.50")) == "1.50"
    assert duck.sql_value(float("inf")) == "CAST('inf' AS DOUBLE)"
    assert duck.sql_value(date(2026, 10, 2)) == "DATE '2026-10-02'"
    assert duck.sql_value(datetime(2026, 10, 2, 8, tzinfo=timezone.utc)) == "TIMESTAMPTZ '2026-10-02T08:00:00+00:00'"
    assert duck.sql_value(datetime(2026, 10, 2, 8)) == "TIMESTAMP '2026-10-02T08:00:00'"
    assert duck.sql_value("it's") == "'it''s'"


def test_inline_skips_strings_and_comments():
    sql = "SELECT ':a' AS s, :a AS v -- :b\nWHERE x >= :since /* :c */"
    out = duck.inline(sql, {"a": 1, "since": date(2026, 1, 1)})
    assert out == "SELECT ':a' AS s, 1 AS v -- :b\nWHERE x >= DATE '2026-01-01' /* :c */"
    assert duck.inline("SELECT x::INT, '{\"k\": 1}'", {}) == "SELECT x::INT, '{\"k\": 1}'"
    with pytest.raises(ValueError, match=":missing"):
        duck.inline("SELECT :missing", {})


def test_inlined_binds_run():
    sql = duck.inline("SELECT count(*) FROM range(10) t(i) WHERE TIMESTAMPTZ '2026-01-01 00:00:00+00' + to_days(i) "
                      ">= :since AND :label = 'a''b'",
                      {"since": datetime(2026, 1, 5, tzinfo=timezone.utc), "label": "a'b"})
    assert duckdb.sql(sql).fetchall() == [(6,)]


def test_error_text():
    assert duck.error_text(RuntimeError("Error: Binder Error: no column x\nLINE 1")) == "Binder Error: no column x"


def test_localize():
    sql = "SELECT * FROM read_csv('/var/log/nginx/access.log') JOIN read_csv('C:\\logs\\access.log') USING (x)"
    assert localize(sql, "access.log", "/data/access.log") == (
        "SELECT * FROM read_csv('/data/access.log') JOIN read_csv('/data/access.log') USING (x)")
    assert localize("FROM read_csv('/var/log/app-*.log')", "app-1.log", "/data/app-1.log") == (
        "FROM read_csv('/data/app-1.log')")
    untouched = "SELECT 'access.log.1', '*', 'other.log' FROM read_csv('/var/log/other.log')"
    assert localize(untouched, "access.log", "/data/access.log") == untouched


def test_build(tmp_path):
    index = build.build(tmp_path / "site")
    html = index.read_text(encoding="utf-8")
    listed = json.loads(re.search(r"const files = (\[.*?\]);", html).group(1))
    app = tmp_path / "site" / "app"
    assert all((app / f).is_file() for f in listed)
    assert "streamlit_app.py" in listed and "assets/yamlboard.svg" in listed
    assert not {f"yamlboard/{m}" for m in build.SERVER_ONLY} & set(listed)
    assert '"theme.primaryColor": "#174D98"' in html and f"@stlite/browser@{build.STLITE}" in html
    assert (tmp_path / "site" / ".nojekyll").exists()

    # every yamlboard module a shipped file imports is shipped too
    for f in listed:
        if not f.endswith(".py"):
            continue
        tree = compile((app / f).read_text(encoding="utf-8"), f, "exec",
                       flags=ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        for node in ast.walk(tree):
            names = ([node.module] if isinstance(node, ast.ImportFrom) and node.module else
                     [a.name for a in node.names] if isinstance(node, ast.Import) else [])
            if isinstance(node, ast.ImportFrom) and node.module in ("yamlboard", "yamlboard.lite"):
                names = [f"{node.module}.{a.name}" for a in node.names]
            for name in names:
                if name.startswith("yamlboard."):
                    path = name.replace(".", "/")
                    assert f"{path}.py" in listed or f"{path}/__init__.py" in listed, f"{f} imports {name}"


def test_build_for_search_engines(tmp_path):
    """Without a URL, no canonical link and no crawl files; with one, both, and the page has text before the app."""
    html = build.build(tmp_path / "local").read_text(encoding="utf-8")
    assert "canonical" not in html and not (tmp_path / "local" / "sitemap.xml").exists()
    assert "<h1>yamlboard lite</h1>" in html and 'property="og:title"' in html

    url = "https://example.org/yamlboard"
    html = build.build(tmp_path / "site", url).read_text(encoding="utf-8")
    site = tmp_path / "site"
    assert f'<link rel="canonical" href="{url}/">' in html
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html).group(1))
    assert ld["@type"] == "WebApplication" and ld["url"] == f"{url}/"
    assert not (site / "robots.txt").exists()  # read at a host's root only
    assert f"<loc>{url}/</loc>" in (site / "sitemap.xml").read_text()
    assert (site / "llms.txt").read_text().startswith("# yamlboard\n\n> ")
    assert cli.main(["lite", str(tmp_path / "cli"), "--url", url]) == 0 and (tmp_path / "cli" / "llms.txt").exists()
    assert "/docs/" not in (site / "sitemap.xml").read_text()   # no docs built: none listed


def test_the_crawl_files_list_the_docs_built_beside_the_app(tmp_path):
    """lite.yml builds the docs into site/docs/ first (one Pages artifact): the root sitemap and llms.txt list them."""
    url, docs = "https://example.org/yamlboard/", tmp_path / "docs"
    (docs / "search").mkdir(parents=True)
    (docs / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"<url><loc>{url}docs/</loc><lastmod>2026-12-23</lastmod></url>\n"
        f"<url><loc>{url}docs/quickstart/</loc></url>\n<url><loc>{url}docs/how-to/oracle/</loc></url>\n</urlset>\n")
    (docs / "search" / "search_index.json").write_text(json.dumps({"docs": [
        {"location": "", "title": "yamlboard"}, {"location": "quickstart/", "title": "Quickstart"},
        {"location": "quickstart/#install", "title": "Install"}]}))
    assert build.docs_pages(tmp_path) == [(f"{url}docs/", "yamlboard"), (f"{url}docs/quickstart/", "Quickstart"),
                                          (f"{url}docs/how-to/oracle/", "how-to/oracle")]
    build.build(tmp_path, url)
    sitemap = (tmp_path / "sitemap.xml").read_text()
    assert sitemap.index(f"<loc>{url}</loc>") < sitemap.index(f"<loc>{url}docs/quickstart/</loc>")
    llms = (tmp_path / "llms.txt").read_text()
    assert f"- [Documentation]({url}docs/)" in llms and f"- [Quickstart]({url}docs/quickstart/)" in llms
    assert "skills/yamlboard/SKILL.md" in llms and "docs/how-to/ai-assistants/" not in llms   # not built here: the skill alone
    assert "#install" not in llms and (docs / "sitemap.xml").exists()   # the docs' own files are left alone


def test_lite_scripts_compile():
    """The entry script and pages await at top level, which stlite allows and plain Python does not."""
    for rel, src in build.sources().items():
        if rel.endswith(".py"):
            compile(src.read_text(encoding="utf-8"), rel, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)


def test_cli_lite(tmp_path, capsys):
    assert cli.main(["lite", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "index.html").exists()
    assert "http.server" in capsys.readouterr().out


def test_negative_binds_are_not_comments():
    assert duck.sql_value(-5) == "(-5)" and duck.sql_value(-0.5) == "(-0.5)"
    assert duck.sql_value(Decimal("-1.5")) == "(-1.5)" and duck.sql_value(float("-inf")) == "CAST('-inf' AS DOUBLE)"
    assert duckdb.sql(duck.inline("SELECT 10 -:n + 1", {"n": -5})).fetchall() == [(16,)]  # not `10 --5 + 1`


# --- the board's report page on DuckDB-WASM (report_source) ---------------------


class _State(dict):
    """``st.session_state`` as the pages read it: keys and attributes."""

    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__


class _Rerun(Exception):
    pass


@pytest.fixture
def lite(monkeypatch):
    """report_source on Python's DuckDB, with a session of its own; ``runs`` counts the statements run."""
    import streamlit as st

    from yamlboard.lite import report_source

    state = _State(results={})
    monkeypatch.setattr(st, "session_state", state)
    runs = []
    monkeypatch.setattr(report_source, "_wait", lambda sql: runs.append(sql) or _browser_like(sql))

    def rerun(scope="app"):
        assert scope == "app"  # a fragment's run too must rerun the page, which settles first
        raise _Rerun

    monkeypatch.setattr(st, "rerun", rerun)
    return report_source, state, runs


def test_fetch_waits_and_keeps(lite):
    report_source, _, runs = lite
    source = report_source.make(lambda sql: sql.replace("'app.log'", "'/data/app.log'"), wait=lambda: True)
    sql = "SELECT :n + 1 AS x, 'app.log' AS f"
    df = source.fetch("duckdb", sql, {"n": 41})
    assert df.to_dict("records") == [{"x": 42, "f": "/data/app.log"}]
    assert source.fetch("duckdb", sql, {"n": 41}) is df and len(runs) == 1  # from the session's results
    source.fetch("duckdb", sql, {"n": 1})
    assert len(runs) == 2  # other binds, another statement


def test_fetch_errors_are_query_errors(lite, monkeypatch):
    report_source, state, _ = lite
    source = report_source.make(lambda sql: sql, wait=lambda: True)
    with pytest.raises(report_source.QueryError, match="no value for :n"):
        source.fetch("duckdb", "SELECT :n", {})

    def refused(sql):
        raise RuntimeError("Error: Binder Error: no column x")

    monkeypatch.setattr(report_source, "_wait", refused)
    with pytest.raises(report_source.QueryError, match="^Binder Error: no column x$"):
        source.fetch("duckdb", "SELECT x", {})
    assert state.results == {}  # tried again on the next run

    shown = []
    monkeypatch.setattr(report_source, "error", shown.append)
    source = report_source.make(lambda sql: sql, wait=lambda: True)
    with source.shown_errors():
        source.fetch("duckdb", "SELECT x", {})
    assert [str(e) for e in shown] == ["Binder Error: no column x"]


def test_resolved_columns_from_a_probe(lite):
    from yamlboard.schema import parse_report

    report_source, _, _ = lite
    report = parse_report("id: t\ntitle: T\ndatasource: x\nsql: SELECT * FROM (VALUES (1, 'a')) v(N, name)\n"
                          "fields:\n  - {name: n, type: integer}\n  - {name: name, type: string}\n", "report")
    source = report_source.make(lambda sql: sql, wait=lambda: True)
    assert source.resolved_columns("duckdb", report.model_dump_json(), {}) == {"n": "N", "name": "name"}
    assert source.dialect("duckdb").name == "duckdb" and source.refresh is None and source.auto_refresh is None


def test_without_jspi_the_page_reruns_once_per_statement(lite, monkeypatch):
    import asyncio

    report_source, state, runs = lite

    async def query(sql, binds=None):
        if "boom" in sql:
            raise RuntimeError("Error: Parser Error: boom")
        return _browser_like(sql)

    monkeypatch.setattr(duck, "query", query)
    source = report_source.make(lambda sql: sql, wait=lambda: False)
    with pytest.raises(_Rerun):
        source.fetch("duckdb", "SELECT :n AS x", {"n": 7})
    assert state[report_source.WANTED] == "SELECT 7 AS x"
    asyncio.run(report_source.settle())  # the page, before it draws again
    assert report_source.WANTED not in state
    assert source.fetch("duckdb", "SELECT :n AS x", {"n": 7})["x"].tolist() == [7] and runs == []

    with pytest.raises(_Rerun):
        source.fetch("duckdb", "SELECT boom", {})
    asyncio.run(report_source.settle())
    with pytest.raises(report_source.QueryError, match="^Parser Error: boom$"):
        source.fetch("duckdb", "SELECT boom", {})  # shown once
    with pytest.raises(_Rerun):
        source.fetch("duckdb", "SELECT boom", {})  # and run again on the next run


def test_kept_results_are_bounded(lite):
    from yamlboard.lite import state as lite_state

    _, state, _ = lite
    for i in range(lite_state.MAX_RESULTS + 5):
        lite_state.keep(f"q{i}", i)
    assert lite_state.stored("q5") == 5  # now the most recent
    lite_state.keep("one more", 0)
    assert len(state.results) == lite_state.MAX_RESULTS and "q5" in state.results and "q6" not in state.results


def test_enable_components_points_runtime_at_stlite_s_functions(monkeypatch):
    from streamlit import runtime
    from streamlit.runtime import Runtime

    from yamlboard.lite import report_source

    report_source.enable_components()  # Streamlit's own Runtime has them: left alone
    assert Runtime.exists is not runtime.exists
    monkeypatch.delattr(Runtime, "exists")
    monkeypatch.delattr(Runtime, "instance")
    monkeypatch.setattr(runtime, "exists", lambda: True, raising=False)
    monkeypatch.setattr(runtime, "get_instance", lambda: "live", raising=False)
    report_source.enable_components()
    try:
        assert Runtime.exists() is True and Runtime.instance() == "live"
    finally:
        del Runtime.exists, Runtime.instance  # monkeypatch puts Streamlit's back


GALLERY = Path(__file__).resolve().parent.parent / "examples" / "gallery"
PACKS = [p["id"] for p in json.loads((GALLERY / "index.json").read_text(encoding="utf-8"))]


def test_build_with_the_gallery(tmp_path):
    html = build.build(tmp_path / "site", gallery_dir=GALLERY).read_text(encoding="utf-8")
    site = tmp_path / "site"
    packs = gallery.load(site / "app")
    assert [p.id for p in packs] == PACKS
    for pack in packs:
        assert all((site / "gallery" / pack.id / name).is_file() for name in ("report.yml", "README.md", pack.data))
        assert f'href="?example={pack.id}"' in html  # what a crawler reads before the app starts
    assert gallery.MANIFEST in json.loads(re.search(r"const files = (\[.*?\]);", html).group(1))
    assert "gallery_base.txt" in html and "page_base.txt" in html  # the addresses the app reads
    assert gallery.url("https://h/p/gallery/", packs[0], "report.yml") == f"https://h/p/gallery/{packs[0].id}/report.yml"


def test_build_without_the_gallery(tmp_path):
    html = build.build(tmp_path / "site").read_text(encoding="utf-8")
    assert not (tmp_path / "site" / "gallery").exists() and gallery.load(tmp_path / "site" / "app") == []
    assert "?example=" not in html


def test_a_pack_missing_a_file_stops_the_build(tmp_path):
    source = tmp_path / "gallery"
    shutil.copytree(GALLERY, source)
    (source / PACKS[0] / "report.yml").unlink()
    with pytest.raises(FileNotFoundError, match="report.yml"):
        build.build(tmp_path / "site", gallery_dir=source)


def test_a_manifest_entry_with_other_keys_stops_the_build(tmp_path):
    source = tmp_path / "gallery"
    shutil.copytree(GALLERY, source)
    (source / "index.json").write_text('[{"id": "earthquakes", "title": "T"}]', encoding="utf-8")
    with pytest.raises(ValueError, match="keys must be exactly"):
        build.build(tmp_path / "site", gallery_dir=source)


@pytest.mark.parametrize("pack", PACKS)
def test_a_pack_runs_on_its_own_data(pack, monkeypatch):
    """The report validates, its SQL reads the data file by name from the pack's folder, and every column it
    declares is in the result: what the start page promises when it opens one."""
    monkeypatch.chdir(GALLERY / pack)
    report = Report.model_validate(yaml.safe_load(Path("report.yml").read_text(encoding="utf-8")))
    assert report.id == pack
    entry = next(p for p in json.loads((GALLERY / "index.json").read_text(encoding="utf-8")) if p["id"] == pack)
    assert Path(entry["data"]).stat().st_size < 3_000_000
    assert entry["data"] in report.sql and "licence" in Path("README.md").read_text(encoding="utf-8").lower()
    con = duckdb.connect()
    cols = [d[0] for d in con.execute(f"select * from ({report.sql}) limit 0").description]
    assert {f.name for f in report.fields} <= set(cols)
    assert con.execute(f"select count(*) from ({report.sql})").fetchone()[0] > 1000


def test_the_search_console_file_is_published_byte_for_byte(tmp_path):
    """static/ holds files served as they are at the site root: Google checks this one's 53 bytes, no newline."""
    root = Path(__file__).resolve().parent.parent
    token = root / "static" / "googlead260c1202b382e2.html"
    assert token.read_bytes() == b"google-site-verification: googlead260c1202b382e2.html"
    assert "cp static/* site/" in (root / ".github" / "workflows" / "lite.yml").read_text(encoding="utf-8")
    build.build(tmp_path, "https://example.org/yamlboard/")   # the build leaves a file at the root alone
    shutil.copy(token, tmp_path)
    build.build(tmp_path, "https://example.org/yamlboard/")
    assert (tmp_path / token.name).read_bytes() == token.read_bytes()
