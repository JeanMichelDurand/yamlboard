"""File sources: formats, paths, and log lines cut by a pattern, run on DuckDB."""

import duckdb
import pytest

from yamlboard import files
from yamlboard.schema import FieldType

ACCESS = """\
127.0.0.1 - frank [10/Oct/2026:13:55:36 +0200] "GET /a.gif HTTP/1.0" 200 2326 "http://ex.com/" "Mozilla/4.08"
10.0.0.2 - - [10/Oct/2026:13:56:01 +0200] "POST /login HTTP/1.1" 302 - "-" "curl/8.0"
garbage line, with 'quote" and comma
10.0.0.3 - - [10/Oct/2026:14:00:00 +0000] "GET / HTTP/1.1" 404 120
"""


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("SET TimeZone = 'UTC'")
    return c


@pytest.fixture
def access(tmp_path):
    p = tmp_path / "it's access.log"                  # a quote in the path
    p.write_text(ACCESS)
    return str(p)


@pytest.mark.parametrize(("name", "fmt"), [("a.csv", "csv"), ("a.TSV", "csv"), ("a.jsonl", "json"),
                                           ("a.json.gz", "json"), ("a.parquet", "parquet"), ("app.log", "log"),
                                           ("syslog", "log")])
def test_guess_format(name, fmt):
    assert files.guess_format(name) is files.Format(fmt)


def test_resolve(tmp_path, monkeypatch):
    (tmp_path / "a.log").write_text("x\n")
    monkeypatch.chdir(tmp_path)
    assert files.resolve(" a.log ") == str(tmp_path / "a.log")
    assert files.resolve("*.log") == str(tmp_path / "*.log")   # a glob stays a glob
    with pytest.raises(FileNotFoundError):
        files.resolve("b.log")
    with pytest.raises(IsADirectoryError):
        files.resolve(str(tmp_path))
    with pytest.raises(ValueError, match="no file"):
        files.resolve("  ")


def test_structured_files(tmp_path, con):
    (tmp_path / "a.csv").write_text("region,amount\nNorth,1.5\nSouth,2\n")
    (tmp_path / "a.jsonl").write_text('{"region": "North", "n": 1}\n{"region": "South", "n": 2}\n')
    for name, fmt in (("a.csv", files.Format.CSV), ("a.jsonl", files.Format.JSON)):
        rows = con.sql(files.select_sql(str(tmp_path / name), fmt)).fetchall()
        assert [r[0] for r in rows] == ["North", "South"]


def test_groups():
    assert files.groups(r"^(\d+) (?P<user>\w+)(?:x)?") == [None, "user"]
    with pytest.raises(ValueError, match="no named group"):
        files.groups(r"^(\d+)")
    with pytest.raises(ValueError, match="invalid pattern"):
        files.groups(r"(?P<a>")
    with pytest.raises(ValueError, match="_g"):
        files.groups(r"(?P<_g1>x)")


def test_combined_log(access, con):
    fmt = files.LOG_FORMATS["combined"]
    assert con.sql(files.match_sql(access, fmt.pattern)).fetchall() == [(4, 3)]
    df = con.sql(files.log_sql(access, fmt.pattern, fmt.columns)).df()
    assert list(df.columns)[:4] == ["client", "user", "time", "method"]
    assert df["time"].dt.hour.tolist() == [11, 11, 14]          # +0200 read as an offset, shown in UTC
    assert df["status"].tolist() == [200, 302, 404]
    assert df["bytes"].isna().tolist() == [False, True, False]  # '-' is no size, not an error
    assert df["agent"].isna().tolist() == [False, False, True]  # the common format has no agent
    assert con.sql(files.unmatched_sql(access, fmt.pattern)).fetchall() == [("garbage line, with 'quote\" and comma",)]


def test_unnamed_groups_are_left_out(access, con):
    sql = files.log_sql(access, r"^(\S+) \S+ (?P<user>\S+) \[(?P<time>[^\]]+)\] \"(\S+) (?P<path>\S+)",
                        {"time": files.Column("time", FieldType.TIMESTAMP, "%d/%b/%Y:%H:%M:%S %z")})
    df = con.sql(sql).df()
    assert list(df.columns) == ["user", "time", "path"]
    assert df["path"].tolist() == ["/a.gif", "/login", "/"]


def test_python_log_and_iso_times(tmp_path, con):
    p = tmp_path / "yamlboard.log"
    p.write_text("2026-10-02 10:11:12,345 INFO yamlboard run 1 on duckdb\nSELECT 1\n"
                 "2026-10-02 10:11:12,400 WARNING yamlboard run 1 failed\n")
    fmt = files.LOG_FORMATS["python"]
    df = con.sql(files.log_sql(str(p), fmt.pattern, fmt.columns)).df()
    assert df["level"].tolist() == ["INFO", "WARNING"]          # the SQL line is left out
    assert df["time"].dt.microsecond.tolist() == [345000, 400000]


def test_python_log_in_utc_with_an_offset(tmp_path, con):  # yamlboard 1.4 on writes this
    p = tmp_path / "yamlboard.log"
    p.write_text("2026-12-23T11:21:04.123+00:00 INFO yamlboard [report=sales] run 1 on duckdb\nSELECT 1\n"
                 "2026-12-23T13:21:04.500+02:00 WARNING yamlboard run 1 failed\n")
    fmt = files.LOG_FORMATS["python"]
    df = con.sql(files.log_sql(str(p), fmt.pattern, fmt.columns)).df()
    assert df["level"].tolist() == ["INFO", "WARNING"] and df["logger"].tolist() == ["yamlboard", "yamlboard"]
    times = df["time"].dt.tz_convert("UTC")
    assert [t.isoformat() for t in times] == ["2026-12-23T11:21:04.123000+00:00", "2026-12-23T11:21:04.500000+00:00"]


def test_head(access):
    assert files.head(access, 2)[1].startswith("10.0.0.2")


def test_listing(tmp_path):
    (tmp_path / "b.csv").write_text("a\n1\n")
    (tmp_path / "A.log").write_text("x\n")
    (tmp_path / ".hidden").write_text("")
    (tmp_path / "z_dir").mkdir()
    (tmp_path / "broken").symlink_to(tmp_path / "missing")
    df = files.listing(tmp_path)
    assert df["name"].tolist() == ["z_dir/", "A.log", "b.csv"]   # directories first, then by name
    assert df["kind"].tolist() == ["dir", "log", "csv"]
    assert df["size"].tolist()[1:] == [2, 4]
    assert ".hidden" in files.listing(tmp_path, hidden=True)["name"].tolist()


def test_brackets_are_a_name_not_a_pattern(tmp_path):
    log = tmp_path / "[prod] app.log"
    log.write_text("one\ntwo\n")
    assert files.resolve(str(log)) == str(log)
    assert files.head(str(log)) == ["one", "two"]
    assert files.head(str(tmp_path / "*.log")) == ["one", "two"]   # a glob still matches
    with pytest.raises(FileNotFoundError):
        files.head(str(tmp_path / "*.csv"))


def test_a_log_line_comes_back_whole_whatever_it_holds(tmp_path, con):
    p = tmp_path / "yamlboard-dev.log"
    lines = [r"FROM read_csv('x.log', delim = '\0', quote = '')", 'a "quote", a comma; a\ttab', "\\"]
    p.write_text("\n".join(lines) + "\n")                       # the dev log holds its own SQL, '\0' included
    assert [r[0] for r in con.sql(f"SELECT line FROM {files.reader(str(p), files.Format.LOG)}").fetchall()] == lines


def test_multiline_keeps_each_trace_with_its_entry(tmp_path):
    import duckdb

    from yamlboard import files

    a = tmp_path / "part-0001.log"
    b = tmp_path / "part-0002.log"
    a.write_text("orphan line\n"
                 "2026-10-08 14:02:11.481 ERROR [exec-7] c.a.Orders - Payment failed\n"
                 "java.lang.IllegalStateException: gateway timeout\n"
                 "    at com.acme.Pay.call(Pay.java:118)\n")
    b.write_text("    at com.acme.Orders.pay(Orders.java:64)\n"  # the trace goes on in the next part
                 "2026-10-08 14:02:11.502 INFO  [exec-3] c.a.Orders - Order created\n")
    fmt = files.LOG_FORMATS["logback"]
    sql = files.log_sql(str(tmp_path / "part-*.log"), fmt.pattern, fmt.columns, multiline=True)
    rows = duckdb.sql(sql).fetchall()
    assert [r[1] for r in rows] == ["ERROR", "INFO"] and rows[0][2] == "exec-7"
    assert rows[0][-1].splitlines() == ["java.lang.IllegalStateException: gateway timeout",
                                        "    at com.acme.Pay.call(Pay.java:118)",
                                        "    at com.acme.Orders.pay(Orders.java:64)"]
    assert rows[1][-1] is None
    single = duckdb.sql(files.log_sql(str(tmp_path / "part-*.log"), fmt.pattern, fmt.columns)).fetchall()
    assert len(single) == 2 and len(single[0]) == len(rows[0]) - 1


def test_multiline_refuses_a_group_named_trace():
    import pytest

    from yamlboard import files

    with pytest.raises(ValueError, match="trace"):
        files.log_sql("/x.log", r"^(?P<time>\S+) (?P<trace>.*)$", multiline=True)


@pytest.mark.parametrize("multiline", [False, True])
def test_a_percent_in_the_pattern_is_kept(tmp_path, con, multiline):
    p = tmp_path / "disk.log"
    p.write_text("95% /var full\n12% /home ok\n")
    sql = files.log_sql(str(p), r"^(?P<pct>\d+%) (?P<msg>.*)$", multiline=multiline)
    assert [r[0] for r in con.sql(sql).fetchall()] == ["95%", "12%"]


def _options(con, path):
    return files.csv_options(con.sql(files.sniff_sql(path)).df().iloc[0].to_dict())


@pytest.mark.parametrize(("name", "text"), [
    ("semi.csv", "Région;Montant;Jour\nNord;1,5;03/02/2026\nSud;2;04/02/2026\n"),
    ("tab.tsv", "region\tamount\nNorth\t1.5\nSouth\t2\n"),
    ("quoted.csv", 'region,note\nNorth,"a, b"\nSouth,"say ""hi"""\n'),
    ("bare.csv", "North;1\nSouth;2\n"),
])
def test_pinned_dialect_reads_as_auto(tmp_path, con, name, text):
    """The sniffed options read the file as read_csv_auto does: same columns, same types, same rows."""
    p = tmp_path / name
    p.write_text(text)
    csv = _options(con, str(p))
    auto, pinned = files.select_sql(str(p), files.Format.CSV), files.select_sql(str(p), files.Format.CSV, csv)
    assert "read_csv_auto" in auto and "read_csv(" in pinned and "delim = " in pinned
    assert con.sql(f"DESCRIBE {pinned}").fetchall() == con.sql(f"DESCRIBE {auto}").fetchall()
    assert con.sql(pinned).fetchall() == con.sql(auto).fetchall()


def test_csv_options_values():
    row = {"Delimiter": ";", "Quote": "(empty)", "Escape": "(empty)", "Comment": "(empty)", "SkipRows": 0,
           "HasHeader": True, "DateFormat": "%d/%m/%Y", "TimestampFormat": float("nan")}
    assert files.csv_options(row) == {"delim": ";", "quote": "", "escape": "", "header": True,
                                      "dateformat": "%d/%m/%Y"}
    assert files.csv_options(row | {"SkipRows": 2, "Comment": "#"})["skip"] == 2
    assert files.reader("/d/it's.csv", files.Format.CSV, {"delim": "'", "header": False}) == (
        "read_csv('/d/it''s.csv', delim = '''', header = false)")


def test_sniff_a_glob_on_its_first_file(tmp_path, con):
    for n in ("b", "a"):
        (tmp_path / f"{n}.csv").write_text("x;y\n1;2\n")
    assert f"sniff_csv('{tmp_path}/a.csv')" in files.sniff_sql(str(tmp_path / "*.csv"))
    csv = _options(con, str(tmp_path / "*.csv"))
    assert con.sql(files.select_sql(str(tmp_path / "*.csv"), files.Format.CSV, csv)).fetchall() == [(1, 2), (1, 2)]


def _dialect(con, path):
    """``files.dialect`` driven on DuckDB, a fresh cursor a statement: a failed sniff leaves nothing behind."""
    return files.drive(files.dialect(path), lambda sql: con.cursor().sql(sql).df().iloc[0].to_dict())


def test_windows_file_is_read_in_its_encoding(tmp_path, con):
    p = tmp_path / "export.csv"
    p.write_bytes("Libellé;Prix\nCafé crème;2\nThé;3\n".encode("cp1252"))
    csv = _dialect(con, str(p))
    assert csv["encoding"] in files.ENCODINGS
    assert con.sql(files.select_sql(str(p), files.Format.CSV, csv)).fetchall() == [("Café crème", 2), ("Thé", 3)]


def test_utf8_file_names_no_encoding(tmp_path, con):
    p = tmp_path / "export.csv"
    p.write_text("Libellé;Prix\nCafé;2\n", encoding="utf-8")
    assert "encoding" not in _dialect(con, str(p))


def test_decimal_comma_makes_numbers(tmp_path, con):
    p = tmp_path / "fr.csv"
    p.write_text("Région;Montant;Jour\nNord;1,5;03/02/2026\nSud;2,25;04/02/2026\n")
    csv = _dialect(con, str(p))
    assert csv["decimal_separator"] == "," and csv["delim"] == ";"
    assert con.sql(f"SELECT sum(Montant) FROM {files.reader(str(p), files.Format.CSV, csv)}").fetchall() == [(3.75,)]


@pytest.mark.parametrize("text", ["a;b\n1.5;x\n2.5;y\n",        # point decimals: a decimal comma would lose them
                                  "a,b\n1.5,x\n2.5,y\n",        # comma-delimited: never a decimal comma
                                  "a;b\nx;y\n"])                # no number either way
def test_decimal_comma_only_when_it_finds_more_numbers(tmp_path, con, text):
    p = tmp_path / "f.csv"
    p.write_text(text)
    assert "decimal_separator" not in _dialect(con, str(p))


def test_dialect_steps():
    """The order: UTF-8, then each of ``ENCODINGS`` while the file is not UTF-8; any other error stops it."""
    row = {"Delimiter": ",", "HasHeader": True, "Numbers": 1}
    tried = []

    def run(sql):
        tried.append(sql)
        if "encoding" not in sql:
            raise ValueError("Invalid unicode (byte sequence mismatch) detected. This file is not utf-8 encoded.")
        if "cp1252" in sql:
            raise ValueError('The CSV Reader does not support the encoding: "cp1252"')  # no encodings extension
        return row

    assert files.drive(files.dialect("/f.csv"), run) == {"encoding": "latin-1", "delim": ",", "header": True}
    assert len(tried) == 3

    def broken(sql):
        raise ValueError("No files found that match the pattern")

    with pytest.raises(ValueError, match="No files"):
        files.drive(files.dialect("/f.csv"), broken)
    assert files.unpinned({"encoding": "cp1252", "delim": ";", "decimal_separator": ",", "quote": ""}) == {
        "encoding": "cp1252", "delim": ";", "decimal_separator": ","}
    assert files.unpinned({"encoding": "cp1252", "delim": ";", "header": True}) == {"encoding": "cp1252"}
    assert files.unpinned({"delim": ";"}) is None


def test_csv_note():
    assert files.csv_note(None) == files.csv_note({"delim": ";"}) == ""
    assert files.csv_note({"encoding": "cp1252", "decimal_separator": ","}) == (
        ". Not UTF-8, read as cp1252. Decimal comma: 1,5 is read as 1.5.")
    assert "€" in files.csv_note({"encoding": "latin-1"})
