"""`yamlboard changes` (changes.py) and its comment (comment.py), on repositories made here and a fake service."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_history import Repo
from tests.test_propose import ALIASES, SEVERAL
from yamlboard import changes, cli, comment

SALES = """id: sales
title: Sales
datasource: shop
rights: [finance]
sql: |
  select region, amount
  from orders
  where team in (:reader_team)
result_columns:
  - {name: region, filterable: true}
  - {name: amount, type: number}
"""


@pytest.fixture
def repo(tmp_path):
    made = Repo(tmp_path / "repo")
    write(made, "sales.yml", SALES)
    made.commit("Start")
    made.git("checkout", "-q", "-b", "work")
    return made


def write(repo, name, text, folder="reports"):
    path = repo.root / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def said(repo):
    repo.commit("Change")
    return changes.text(repo.root / "reports", "main")


def first(text):
    """What is under *Look at these first*."""
    return text.partition("**Look at these first**")[2].partition("####")[0]


def test_nothing(repo, capsys):
    write(repo, "readme.md", "x")
    repo.commit("Not a report")
    assert cli.main(["changes", str(repo.root / "reports"), "--from", "main"]) == 0
    assert capsys.readouterr().out == f"Nothing changes in the reports of {changes.code(str(repo.root / 'reports'))}.\n"  # a long path is cut


def test_a_changed_report(repo):
    write(repo, "sales.yml", SALES.replace("amount\n", "amount, vat\n").replace("filterable: true", "filterable: false")
          + "  - {name: vat, type: number}\n")
    text = said(repo)
    assert text.startswith(changes.MARK) and "Look at these first" not in text
    assert "fields added: `vat`" in text and "field `region`: `filterable`: `true` → `false`" in text
    assert "~~~diff\n" in text and "-select region, amount\n+select region, amount, vat\n" in text


def test_what_comes_first(repo):
    write(repo, "sales.yml", SALES.replace("rights: [finance]\n", "").replace("datasource: shop", "datasource: hr")
          .replace("\n  where team in (:reader_team)", ""))
    write(repo, "access.yml", "providers: [google]\n")
    write(repo, "datasources.yml", "hr: postgresql://u:SECRET@h/db\n")
    write(repo, "reports.yml", "x: 1\n", ".github/workflows")
    text = said(repo)
    top = first(text)
    assert "**every reader will see it**: its `rights` (`finance`) are taken out" in top
    assert "`:reader_team`" in top and "`shop` → `hr`" in top
    assert "`reports/access.yml` changes" in top and "`reports/datasources.yml` changes" in top
    assert top.index(".github/workflows/reports.yml") < top.index("every reader") and "SECRET" not in text


def test_nothing_is_said_twice(repo):
    write(repo, "sales.yml", SALES.replace("[finance]", "[finance, hr]"))
    text = said(repo)
    assert "`rights` `finance` → `finance`, `hr`" in first(text) and "####" not in text


def test_new_gone_and_renamed(repo):
    write(repo, "old.yml", SALES.replace("id: sales", "id: old"))
    repo.git("checkout", "-q", "main")
    repo.git("checkout", "-q", "work")
    repo.commit("One more")
    repo.git("branch", "-f", "main")
    (repo.root / "reports" / "old.yml").unlink()
    repo.git("mv", "reports/sales.yml", "reports/turnover.yml")
    write(repo, "new.yml", SALES.replace("id: sales", "id: new").replace("rights: [finance]\n", ""))
    text = said(repo)
    assert "`new`, new: a new report, for **every reader**, on `shop`" in first(text)
    assert "**Reports taken out**: `old`" in text and "file: `sales.yml` → `turnover.yml`" in text


def test_dashboards(repo):
    def board(*cells, **more):
        return json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": list(cells), **more}, indent=1)
    write(repo, "extra.yml", SALES.replace("id: sales", "id: extra"))
    view = {"yamlboard_settings": 1, "report": "sales", "reports": {"sales": {"chart": "bar"}}}
    write(repo, "v.json", json.dumps(view), "reports/dashboards/views")
    write(repo, "a.json", board({"report": "sales"}, {"report": "extra"}), "reports/dashboards")
    write(repo, "b.json", board({"view": "views/v.json"}), "reports/dashboards")
    write(repo, "c.json", board({"report": "sales"}), "reports/dashboards")
    repo.commit("Dashboards")
    repo.git("branch", "-f", "main")
    (repo.root / "reports" / "extra.yml").unlink()
    (repo.root / "reports" / "dashboards" / "c.json").unlink()
    write(repo, "a.json", board({"report": "sales"}, {"report": "extra"}, {"report": "sales", "title": "`x` @all"}, **{"`@k": 1}), "reports/dashboards")
    write(repo, "v.json", json.dumps(view).replace("bar", "line"), "reports/dashboards/views")
    write(repo, "d.json", "{SECRET", "reports/dashboards")
    text = said(repo)
    assert "- `dashboards/a.json`: charts added: 1; other keys: `'@ k`; **charts of a report that is gone**: `extra`" in text
    assert "- `dashboards/b.json`: its charts, through a view file" in text and "- `dashboards/c.json`: taken out" in text
    assert "- `dashboards/d.json`: it is not a dashboard that yamlboard accepts" in text and "SECRET" not in text


def test_the_board_s_settings_are_told_once(repo):
    write(repo, "board.yml", "region: en-US\ntime_zone: America/New_York\n")
    text = said(repo)
    assert "`reports/board.yml` changes: " in first(text) and "**totals can change**" in text and "####" not in text and "`sales`" not in text
    write(repo, "sales.yml", SALES.replace("title: Sales", "title: Sales\nnumbers: 1.234,56"))
    assert "`numbers`: none → `1.234,56`" in said(repo)
    write(repo, "board.yml", "time_zone: SECRET\n")
    text = said(repo)
    assert "`board.yml`: they are not settings that yamlboard accepts" in text and "SECRET" not in text and "`numbers`" in text


def test_through_a_snippet(repo):
    uses = SALES.replace("from orders", "from {{ snippet('orders') }}")
    write(repo, "orders.sql", "orders", "reports/snippets")
    for n in range(changes.NAMED + 3):
        write(repo, f"r{n:02}.yml", uses.replace("id: sales", f"id: r{n:02}"))
    repo.commit("Snippets")
    repo.git("branch", "-f", "main")
    write(repo, "orders.sql", "all_orders", "reports/snippets")
    text = said(repo)
    assert "change through a snippet or the shared sources**: `r00`, `r01`" in text and "`r19`, and 3 more" in text and "`r20`" not in text


def test_files_that_do_not_load(repo):
    """Named, and why in none of their words, on either side."""
    write(repo, "broken.yml", "id: x\nSECRET: [\n")
    write(repo, "wrong.yml", "id: x\ntitle: SECRET\nsql: 3\nSECRET: 1\n")
    (repo.root / "reports" / "latin.yml").write_bytes(b"id: \xe9SECRET")
    text = said(repo)
    assert "- `broken.yml`: its YAML has a mistake: expected the node content, line 3" in text and "- `wrong.yml`: it is not a report that yamlboard accepts" in text
    assert "- `latin.yml`: it is not UTF-8 text" in text and "SECRET" not in text
    repo.git("branch", "-f", "main")
    write(repo, "broken.yml", SALES.replace("id: sales", "id: b"))
    text = said(repo)
    assert "`broken.yml`, before this change: its YAML has a mistake" in text and "`b`, new" in text and "wrong.yml" not in text


def test_a_file_that_is_not_read_is_named(repo):
    """Too large, or a name that is not read: said, never taken for a report that is gone or for no change."""
    write(repo, "new.yml", SALES.replace("id: sales", "id: new") + "#" * 1_000_100)
    write(repo, "a\\b.yml", SALES.replace("id: sales", "id: b"))
    text = said(repo)
    assert "- `new.yml`: it is over 1,000,000 bytes" in text and "- `a\\b.yml`: its name holds a \\" in text
    write(repo, "sales.yml", SALES.replace("from orders", "from salaries") + "#" * 1_000_100)
    text = said(repo)
    assert "- `sales.yml`: it is over" in text and "taken out" not in text
    (repo.root / "reports" / "sales.yml").unlink()
    (repo.root / "reports" / "sales.yml").symlink_to("new.yml")
    text = said(repo)
    assert "- `sales.yml`: it is a link to another file" in text and "taken out" not in text
    (repo.root / "reports" / "sales.yml").unlink()
    assert "**Reports taken out, or moved to a file that is not compared**: `sales`" in said(repo)
    repo.git("branch", "-f", "main")
    write(repo, "other.yml", SALES.replace("id: sales", "id: other"))
    assert "new.yml" not in said(repo)  # as it was: this change has nothing to do with it


@pytest.mark.parametrize("key", ['"numbers": 1.234,56', "'money': 1 €", "? dates\n: 31.12.2026"])
def test_a_key_written_in_another_way(repo, key):
    write(repo, "sales.yml", SALES + key + "\n")
    text = said(repo)
    assert "comments" not in text and "none → " in text


def test_flow_yaml_and_keys_that_do_nothing(repo):
    write(repo, "sales.yml", "{id: sales, title: Sales, datasource: shop, rights: [finance], numbers: '1.234,56', result_columns: [{name: region}, {name: amount}],"
                             " sql: 'select region, amount from orders where team in (:reader_team)'}")
    assert "`numbers`: none → `1.234,56`" in said(repo)
    write(repo, "sales.yml", SALES + "ownr: finance\n")
    assert "keys that yamlboard does not read: `ownr`" in said(repo)
    write(repo, "sales.yml", SALES + "# more\n")
    assert "only its comments or its layout" in said(repo)


def test_nothing_stops_the_comparison(repo):
    """Each of these ended the command, and left the comment of an earlier push in place."""
    write(repo, "sales.yml", SALES.replace("title: Sales", 'title: "\\ud800"'))
    write(repo, "deep.json", "[" * 100_000, "reports/dashboards")
    write(repo, "deeper.json", "[" * 150 + "]" * 150, "reports/dashboards")
    write(repo, "deep.yml", SALES.replace("id: sales", "id: deep") + "x: " + "[" * 5000 + "]" * 5000)
    write(repo, "aliases.yml", SALES.replace("id: sales", "id: aliases") + ALIASES)
    write(repo, "itself.yml", SALES.replace("id: sales", "id: itself") + "x: &x [*x]\n")
    calls = "".join(f"  s{n}: \"{{{{ snippet('s{n - 1}') }}}} {{{{ snippet('s{n - 1}') }}}}\"\n" for n in range(1, 40))
    write(repo, "calls.yml", SALES.replace("id: sales", "id: calls").replace("from orders", "from {{ snippet('s39') }}") + "snippets:\n  s0: a\n" + calls)
    text = said(repo)
    text.encode()
    assert "`title`: `Sales` → `\\ud800`" in text
    assert re.search(r"- `dashboards/deep.json`: it (has too many levels|is not a dashboard)", text)  # as deep as this Python reads
    assert "- `dashboards/deeper.json`: it has over 100 levels" in text and "- `aliases.yml`: it holds over 20,000 values" in text
    assert "- `deep.yml`: it has over 100 levels" in text and "- `itself.yml`: it has over 100 levels" in text and "- `calls.yml`: it is not a report" in text


def test_a_report_whose_queries_are_too_long_together(repo):
    twice = "".join(f"  s{n}: \"{{{{ snippet('s{n - 1}') }}}} {{{{ snippet('s{n - 1}') }}}}\"\n" for n in range(1, 9))
    many = "".join(f"  t{n}: {{datasource: a, sql: \"select 1 n {{{{ snippet('s8') }}}}\"}}\n" for n in range(40))
    write(repo, "many.yml", "id: many\ntitle: M\nsql: select 1 n\nresult_columns: [{name: n}]\nsnippets:\n  s0: \"" + "a " * 900 + "\"\n" + twice + "sources:\n" + many)
    assert "- `many.yml`: its snippets make over 10,000,000 characters of SQL" in said(repo)


def test_two_files_with_one_id(repo):
    write(repo, "twin.yml", SALES)
    assert "- `twin.yml`: its `id` is already that of `sales.yml`" in said(repo)


def test_a_very_long_query(repo):
    write(repo, "sales.yml", SALES.replace("  from orders\n", "  from orders\n" * (changes.LINES + 1)))
    text = said(repo)
    assert "**its SQL**, not shown here: it is over 2,000 lines" in text and "~~~" not in text
    write(repo, "new.yml", SALES.replace("id: sales", "id: new").replace("  from orders\n", "  from orders\n" * (changes.LINES + 1)))
    assert "**its SQL** is over 2,000 lines: only the first 2,000 are shown here" in said(repo)


@pytest.mark.parametrize("char", ["\u2028", "\x85", "\\f", "\\r", "\\v"])
def test_a_line_ends_where_the_database_ends_it(repo, char):
    """What is still in the comment is not shown as a condition."""
    sql = 'sql: "select region, amount from orders where 1=1 -- ours%sand region in (:reader_region)"\n'
    plain = SALES[:SALES.index("sql: |")] + "%s" + SALES[SALES.index("result_columns"):]
    write(repo, "new.yml", plain.replace("id: sales", "id: new") % (sql % char).replace("\u2028", "\\u2028").replace("\x85", "\\x85"))
    text = said(repo)
    assert ("**a carriage return in its SQL**" in first(text)) == (char == "\\r")
    assert re.search(r"-- ours\\u[0-9a-f]{4}and region in", text) and "\n+and region" not in text
    write(repo, "sales.yml", plain % (sql % "\\n"))
    repo.commit("As it was")
    repo.git("branch", "-f", "main")
    write(repo, "sales.yml", plain % (sql % char).replace("\u2028", "\\u2028").replace("\x85", "\\x85"))
    text = said(repo)
    assert ("**a carriage return in its SQL**" in first(text)) == (char == "\\r")  # the one that ends a comment, in some databases
    assert "through a snippet" not in text and "~~~diff" in text and re.search(r"\+select .*-- ours\\u[0-9a-f]{4}and region in", text)


def test_a_report_that_is_not_one_query(repo):
    """Said without a database, when it is so in all of them."""
    write(repo, "new.yml", f"id: new\ntitle: N\ndatasource: a\nsql: {json.dumps(SEVERAL)}\nresult_columns: [{{name: n}}]\n")
    write(repo, "sales.yml", SALES.replace("from orders", "from (select 1)) x; delete from t; select * from (select 1"))
    top = first(said(repo))
    assert top.count("**it is not one query**") == 2
    write(repo, "sales.yml", SALES.replace("from orders", "from orders where 'it\\'s' = '); x'"))
    (repo.root / "reports" / "new.yml").unlink()
    assert "one query" not in said(repo)


def test_the_end_of_the_query(repo):
    write(repo, "sales.yml", SALES.replace("sql: |", "sql: |-"))
    text = said(repo)
    assert "its SQL: only the line breaks at its end" in text and "snippet" not in text


def test_a_submodule_is_named(repo):
    """Even one that asks Git not to be told of."""
    commit = repo.git("rev-parse", "HEAD").strip()
    write(repo, ".gitmodules", '[submodule "x"]\n\tpath = reports/more\n\turl = https://x.example/y\n\tignore = all\n', ".")
    repo.git("add", ".gitmodules")
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{commit},reports/more")
    repo.git("commit", "-q", "-m", "More reports")
    text = changes.text(repo.root / "reports", "main")
    assert "`reports/more` is another repository (a submodule): it is not read here" in first(text)
    repo.git("branch", "-f", "main")
    repo.git("rm", "-q", "--cached", "reports/more")
    repo.git("commit", "-q", "-m", "No more")
    assert "`reports/more` was another repository (a submodule)" in first(changes.text(repo.root / "reports", "main"))


def test_the_time_is_looked_at_while_comparing(repo, monkeypatch):
    late = []
    monkeypatch.setattr(changes, "_others", lambda *_: late.append(1) or [])
    real = changes.time.monotonic
    monkeypatch.setattr(changes.time, "monotonic", lambda: real() + 1000 * len(late))
    with pytest.raises(changes.ChangesError, match="read and compare"):
        said(repo)


def test_the_time_is_looked_at_while_reports_load(repo, monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(changes.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(changes, "BUDGET", 2)  # the one file is read in time, and loaded too late
    with pytest.raises(changes.ChangesError, match="more than 2 seconds"):
        said(repo)


def test_a_link_is_not_followed(repo, tmp_path):
    """It could point at any file of the machine that runs the job, its credentials first."""
    secret = tmp_path / "secret.yml"
    secret.write_text(SALES.replace("id: sales", "id: stolen"))
    (repo.root / "reports" / "x.yml").symlink_to(secret)
    (repo.root / "reports" / "dir").symlink_to(tmp_path)
    text = said(repo)
    assert "stolen" not in text and "`reports/x.yml` is a link to another file" in first(text)


HOSTILE = f"""```
~~~~~~
{changes.MARK}
/merge
  /approve
@everyone closes #1 <!-- hidden --> [x](http://evil.example) \u202egnp
""" + "a" * 5000


def test_hostile_text(repo):
    title = "`` @all <!-- x --> /merge \\u202e ~~~ [a](http://b.example)"
    body = "".join(f"  {line}\n" for line in HOSTILE.replace("\u202e", "").splitlines())
    write(repo, "sales.yml", SALES.replace("title: Sales", f'title: "{title}"').replace("  from orders\n", body + "  -- \u200b\n  from orders\n"))
    write(repo, "a`b@all.yml", SALES.replace("id: sales", 'id: "x`<!-- @all\\n/merge"'))
    text = said(repo)
    assert "\u202e" not in text and "\u200b" not in text and "\\u202e" in text and "\\u200b" in text
    assert text.count(changes.MARK) >= 2 and text.startswith(changes.MARK)
    assert max(map(len, text.splitlines())) < 1200 and "a" * 400 not in text
    outside, fence = [], ""
    for line in text.splitlines():
        if fence:
            fence = "" if line == fence else fence
        elif m := re.match("(~{3,})diff$", line):
            fence = m[1]
        else:
            outside.append(line)
        assert not line.lstrip().startswith("/")
    assert not fence
    bare = re.sub("`[^`]*`", "", "\n".join(outside[1:]))  # nothing of theirs is out of a code span
    assert not re.search(r"[@<`~]|http|merge", bare), bare


def test_a_context_line_that_gitlab_could_obey():
    assert changes.block([" /merge", "+/merge"]).splitlines()[1:3] == [" · /merge", "+/merge"]


def test_never_too_long(repo):
    for n in range(12):
        write(repo, f"r{n}.yml", SALES.replace("id: sales", f"id: r{n}").replace("  from orders\n", "  from orders -- x\n" * 800))
    text = said(repo)
    assert len(text) <= changes.MOST and "report(s) is left out" in text and "`r11`, new" in text
    for n in range(900):
        write(repo, f"s{n}.yml", SALES.replace("id: sales", f"id: s{n}").replace("title: Sales", f"title: {'t' * 70}"))
    text = said(repo)
    assert len(text) <= changes.MOST and "more report(s) change" in text and "This list is cut" in text


def test_a_shallow_copy_says_what_to_do(repo, tmp_path, capsys):
    repo.git("clone", "-q", "--depth", "1", f"file://{repo.root}", str(tmp_path / "copy"))
    assert cli.main(["changes", str(tmp_path / "copy" / "reports"), "--from", "origin/other"]) == 2
    assert "fetch-depth: 0" in capsys.readouterr().err
    assert cli.main(["changes", str(tmp_path / "copy" / "reports"), "--from=--output=x"]) == 2


# --- the comment ------------------------------------------------------------------------------------------------------

class Notes:
    """The comments of request 7, on either service."""

    def __init__(self, me):
        self.me, self.comments, self.refuses, self.asked = me, [], 0, []
        notes = self

        class Handler(BaseHTTPRequestHandler):
            def _any(self):
                size = int(self.headers.get("Content-Length") or 0)
                status, answer = notes.answer(self, json.loads(self.rfile.read(size) or "null"))
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PATCH = do_PUT = _any

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, who, body):
        self.comments.append({"id": len(self.comments) + 1, "body": body, "user": {"login": who}, "author": {"username": who}})

    def answer(self, h, body):
        parts = urlsplit(h.path)
        self.asked.append((h.command, parts.path))
        if parts.path.endswith("/user"):
            return (403, {}) if self.me == comment.BOT else (200, {"login": self.me, "username": self.me})
        if self.refuses and h.command != "GET":
            return self.refuses, {"message": "Resource not accessible"}
        if h.command == "GET":
            page = int(parse_qs(parts.query)["page"][0])
            return 200, self.comments[(page - 1) * 100:page * 100]
        if h.command == "POST":
            self.add(self.me, body["body"])
            return 201, {}
        self.comments[int(parts.path.rpartition("/")[2]) - 1]["body"] = body["body"]
        return 200, {}


@pytest.fixture(params=["github", "gitlab"])
def notes(request, tmp_path, monkeypatch):
    made = Notes(comment.BOT if request.param == "github" else "project_bot")
    for name in ("GITLAB_CI", comment.TOKEN, "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if request.param == "github":
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"pull_request": {"number": 7}}))
        env = {"GITHUB_EVENT_PATH": event, "GITHUB_REPOSITORY": "acme/bi", "GITHUB_SERVER_URL": made.url, "GITHUB_API_URL": made.url, "GITHUB_TOKEN": "tok"}
    else:
        env = {"GITLAB_CI": "true", "CI_PROJECT_URL": made.url + "/acme/bi", "CI_API_V4_URL": made.url, "CI_PROJECT_ID": "3",
               "CI_MERGE_REQUEST_IID": "7", comment.TOKEN: "tok"}
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    yield made
    made.server.shutdown()
    made.server.server_close()


def test_one_comment_brought_up_to_date(notes):
    assert comment.post("") == "nothing to say" and not notes.comments
    for n in range(120):
        notes.add("ana", f"{n}")
    assert comment.post(f"{changes.MARK}\none") == "comment posted"
    assert comment.post(f"{changes.MARK}\ntwo") == "comment brought up to date"
    assert len(notes.comments) == 121 and notes.comments[-1]["body"].endswith("two")
    comment.post("")
    assert "any more" in notes.comments[-1]["body"]


def test_somebody_else_s_mark_is_left_alone(notes):
    notes.add("eve", f"{changes.MARK}\nmine")
    notes.add(notes.me, f"about {changes.MARK}")
    comment.post(f"{changes.MARK}\none")
    assert [c["body"] for c in notes.comments[:2]] == [f"{changes.MARK}\nmine", f"about {changes.MARK}"] and len(notes.comments) == 3


def test_a_comment_refused_is_a_warning(notes, repo, capsys):
    """As for a request from a fork, whose token only reads."""
    notes.refuses = 403
    write(repo, "sales.yml", SALES.replace("title: Sales", "title: New"))
    repo.commit("Change")
    assert cli.main(["changes", str(repo.root / "reports"), "--from", "main", "--post"]) == 0
    out, err = capsys.readouterr()
    assert "`title`: `Sales` → `New`" in out and "warning: no comment" in err and "tok" not in err


def test_a_comparison_that_fails_replaces_the_comment(notes, repo, capsys, monkeypatch):
    """The comment of an earlier push would say that this one changes little."""
    comment.post(f"{changes.MARK}\nharmless")

    def fails(*_):
        raise MemoryError("SECRET")
    monkeypatch.setattr(changes, "_compared", fails)
    assert cli.main(["changes", str(repo.root / "reports"), "--from", "main", "--post"]) == 2
    out, err = capsys.readouterr()
    assert [c["body"] for c in notes.comments] == [changes.FAILED] and "MemoryError" in err and "SECRET" not in out + err
    monkeypatch.setattr(changes, "BUDGET", -1)
    assert cli.main(["changes", str(repo.root / "reports"), "--from", "main", "--post"]) == 2
    assert "seconds to read" in capsys.readouterr().err


def test_not_in_a_request(repo, monkeypatch, capsys):
    for name in ("GITLAB_CI", "GITHUB_EVENT_PATH"):
        monkeypatch.delenv(name, raising=False)
    assert cli.main(["changes", str(repo.root / "reports"), "--from", "main", "--post"]) == 0
    assert "not the CI job" in capsys.readouterr().err


def test_the_action_s_step(repo, tmp_path):
    """Its own script: the text in the job's summary, a warning beside `check`, and the token for this step alone."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    import yaml

    action = yaml.safe_load((Path(__file__).parents[1] / "action.yml").read_text("utf-8"))
    steps = action["runs"]["steps"]
    step, = [s for s in steps if s.get("name") == "yamlboard changes"]
    assert action["inputs"]["comment"]["default"] == "false" and "inputs.comment == 'true'" in step["if"]
    assert [s.get("name") for s in steps if "github.token" in str(s)] == ["yamlboard changes"]
    write(repo, "sales.yml", SALES.replace("title: Sales", "title: New"))
    repo.commit("Change")
    repo.git("update-ref", "refs/remotes/origin/main", "main")
    bin = tmp_path / "bin"
    bin.mkdir()
    (bin / "yamlboard").write_text(f'#!/bin/sh\nexec "{sys.executable}" -m yamlboard "$@"\n')
    (bin / "yamlboard").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin}:{os.environ['PATH']}", "REPORTS": "reports", "BASE": "main", "CHECK": "true", "GITHUB_TOKEN": "tok",
           "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"), "RUNNER_TEMP": str(tmp_path)}
    env.pop("GITHUB_EVENT_PATH", None)
    done = subprocess.run(["bash", "-c", step["run"]], cwd=repo.root, env=env, capture_output=True, text=True, check=True)
    assert "`Sales` → `New`" in (tmp_path / "summary").read_text("utf-8")
    assert "::warning::comment and check in one job" in done.stdout and "warning: no comment" in done.stdout
