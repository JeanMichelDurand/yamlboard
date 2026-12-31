"""``yamlboard deploy`` on Git repositories made here, to a storage in memory. The real ones: tests/test_places.py."""

import hashlib
import os
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

from yamlboard import access, bundle, deploy, places
from yamlboard.cli import main

DATASOURCES = 'default: "duckdb:///:memory:"\n'
ACCESS = "providers: [google]\nallow:\n  emails: [ana@example.com]\nrights:\n  dba:\n    emails: [ana@example.com]\n"
REPORT = "id: {id}\ntitle: {title}\nsql: select 1 as a\nfields: [{{name: a}}]\n"
TO = "s3://bucket/copy.zip"


class Memory:
    """A storage as ``places`` describes one. ``before_write``: what another deployment does in between."""

    shown = TO

    def __init__(self):
        self.content, self.fails, self.before_write, self.writes = None, None, None, 0

    @property
    def revision(self):
        return hashlib.sha256(self.content).hexdigest() if self.content is not None else None

    def read(self, seen=None):
        if self.fails:
            raise self.fails
        if self.content is None:
            raise places.Missing(TO)
        return None if seen == self.revision else places.Found(self.content, self.revision)

    def write(self, content, seen):
        if self.before_write:
            self.before_write()
        if seen != self.revision:
            raise places.Changed(TO)
        self.content, self.writes = content, self.writes + 1


@pytest.fixture
def storage(monkeypatch):
    memory = Memory()
    monkeypatch.setattr(places, "open_place", lambda address: memory)
    return memory


class Change(NamedTuple):
    id: str
    when: datetime
    who: str
    what: str
    why: str


class History(NamedTuple):
    """As ``history.History``, which is not iterated over either: its ``changes`` are."""

    changes: tuple[Change, ...] = ()
    more: bool = False
    partial: bool = False
    unsaved: bool = False


class HistoryError(Exception):
    pass


class Commits(dict):
    """What ``history.of`` answers, by report id, and what it was asked."""

    def __init__(self):
        super().__init__()
        self.asked = set()

    def of(self, path, report_id):
        self.asked.add((Path(path), report_id))
        found = self.get(report_id, History())
        if isinstance(found, Exception):
            raise found
        return found


@pytest.fixture(autouse=True)
def commits(request, monkeypatch):
    if "real_history" in request.fixturenames:
        return None
    found, module = Commits(), types.ModuleType("yamlboard.history")
    module.of, module.HistoryError = found.of, HistoryError
    monkeypatch.setitem(sys.modules, "yamlboard.history", module)
    monkeypatch.setattr("yamlboard.history", module, raising=False)
    return found


class Repository:
    def __init__(self, path):
        self.path, self.reports = path, path / "reports"
        self.reports.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        who = {f"GIT_{x}_{k}": v for x in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "Ana Lopez"), ("EMAIL", "ana@example.com"))}
        return subprocess.run(["git", "-C", str(self.path), "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True,
                              env={**os.environ, **who, "GIT_CONFIG_GLOBAL": os.devnull}).stdout.strip()

    def commit(self, message="change", **files):
        """``files``: texts by name in reports/, ``__`` for a dot, or None to delete."""
        return self.commit_files(message, {name.replace("__", "."): text for name, text in files.items()})

    def commit_files(self, message, files):
        for name, text in files.items():
            path = self.reports / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text if isinstance(text, bytes) else text.encode())
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    made = Repository(tmp_path / "repo")
    made.commit("First", datasources__yml=DATASOURCES, access__yml=ACCESS, sales__yml=REPORT.format(id="sales", title="Sales"))
    return made


def run(repo, *options):
    return main(["deploy", str(repo.reports), TO, *options])


def deployed(storage):
    return bundle.read(storage.content)


def test_the_folder_of_the_commit_is_deployed_whole(repo, storage, capsys):
    commit = repo.commit_files("Second", {"team/costs.yml": REPORT.format(id="costs", title="Costs"), "dashboards/a.json": "{}",
                                          ".hidden": "x", "README.md": "x", "logo.png": b"\x89PNG\r\n\0"})
    assert run(repo) == 0
    there = deployed(storage)
    assert (there.commit, there.sign_in) == (commit, True)
    assert set(there.files) == {"access.yml", "datasources.yml", "sales.yml", "team/costs.yml", "dashboards/a.json", "logo.png"}
    assert there.files["logo.png"] == b"\x89PNG\r\n\0"
    said = capsys.readouterr().out
    assert "left out, as a board does not read them: .hidden, README.md\n" in said and f"deployed: commit {commit[:12]}, 6 files" in said
    assert run(repo) == 0
    assert "is deployed already" in capsys.readouterr().out and storage.writes == 1


def test_what_the_job_wrote_on_the_disk_is_not_in_the_copy(repo, storage, capsys):
    (repo.reports / "datasources.yml").write_text('default: "postgresql+psycopg://yb:hunter2@db/yb"\n')
    (repo.reports / ".env").write_text("PASSWORD=hunter2")
    (repo.reports / "new.yml").write_text("not a report")
    assert run(repo) == 0
    assert deployed(storage).files["datasources.yml"].decode() == DATASOURCES
    said = capsys.readouterr().err
    assert "changes that are not committed" in said and "never added, or ignored): new.yml\n" in said
    assert b"hunter2" not in storage.content


def test_a_report_git_does_not_have_is_named(repo, storage, capsys):
    """Even when there is nothing else to deploy: the job would end green without it."""
    repo.commit_files("Ignore", {".gitignore": "costs.yml\n"})
    run(repo)
    (repo.reports / "costs.yml").write_text(REPORT.format(id="costs", title="Costs"))
    (repo.reports / "notes.txt").write_text("x")
    capsys.readouterr()
    assert run(repo) == 0
    said = capsys.readouterr()
    assert "is deployed already" in said.out and "(never added, or ignored): costs.yml\n" in said.err


@pytest.mark.parametrize("name", ["prod.env", "prod.env.local", "pgpass", "pgpass.conf", "datasources.yml.bak", "datasources.yml~", "config.toml",
                                  "secrets.toml", "store.p12", "key.txt"])
def test_a_file_no_board_reads_is_not_in_the_copy(repo, storage, capsys, name):
    repo.commit_files("More", {f"team/{name}": "hunter2"})
    assert run(repo) == 0 and f"do not read them: team/{name}\n".replace("do not", "does not") in capsys.readouterr().out
    assert set(deployed(storage).files) == {"access.yml", "datasources.yml", "sales.yml"}


def test_a_data_file_beside_the_reports_is_said_to_be_missing(repo, storage, capsys):
    repo.commit_files("Data", {"data/orders.csv": "a", "x.DuckDB": "b", "notes.txt": "c", ".hidden.csv": "d"})
    assert run(repo) == 0
    said = capsys.readouterr()
    assert "do not read" not in said.out and "as a board does not read them: .hidden.csv, notes.txt\n" in said.out
    assert "warn   data files are not in the copy: data/orders.csv, x.DuckDB. A report that reads one will not find it" in said.err


def test_git_that_does_not_end_is_stopped(repo, storage, monkeypatch, capsys):
    def slow(args, *, timeout, **_):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(deploy.subprocess, "run", slow)
    assert main(["deploy", str(repo.reports), TO]) == 1 and "did not end within" in capsys.readouterr().err


def test_a_repository_that_is_the_reports_folder(tmp_path, storage, commits):
    repo = Repository(tmp_path / "whole")
    repo.commit("First", datasources__yml=DATASOURCES, access__yml=ACCESS, sales__yml=REPORT.format(id="sales", title="Sales"))
    repo.reports = repo.path / "reports"
    subprocess.run(["git", "init", "-q", str(repo.reports)], check=True)  # its own repository, inside
    inner = Repository.__new__(Repository)
    inner.path = inner.reports = repo.reports
    inner.git("add", "-A")
    inner.git("commit", "-q", "-m", "All")
    assert run(inner) == 0
    assert set(deployed(storage).files) == {"access.yml", "datasources.yml", "sales.yml"}
    assert commits.asked == {(inner.reports / "sales.yml", "sales")}


@pytest.mark.parametrize(("files", "why"), [
    ({"bad.yml": "id: bad\ntitle: X\nfields: [{name: a}]\n"}, "validate"),
    ({"other.yml": REPORT.format(id="other", title="X") + "rights: [nobody]\n"}, "validate"),
    ({"access.yml": "providers: 3\n"}, "validate"),
    ({"sales.yml": None}, "no report in it"),
    ({"theme.yml": "light: {primary: nonsense}\n"}, "validate"),
])
def test_one_wrong_file_deploys_nothing(repo, storage, capsys, files, why):
    run(repo)
    before = storage.content
    repo.commit_files("Wrong", files)
    assert run(repo, "--format", "github") == 1
    said = capsys.readouterr()
    assert storage.content == before and f"not deployed: {'`yamlboard ' if why == 'validate' else ''}{why}" in said.err
    if "bad.yml" in files:
        assert "::error file=reports/bad.yml" in said.out  # its place in the repository, not in a temporary folder


def test_an_older_commit_does_not_replace_a_newer_one(repo, storage, capsys):
    old = repo.git("rev-parse", "HEAD")
    new = repo.commit("Second", sales__yml=REPORT.format(id="sales", title="Sales 2"))
    assert run(repo) == 0
    repo.git("checkout", "-q", old)
    assert run(repo) == 3
    assert f"commit {new[:12]} is deployed, and it is newer than {old[:12]}" in capsys.readouterr().err
    assert deployed(storage).commit == new
    assert run(repo, "--replace") == 0  # to go back
    assert deployed(storage).commit == old
    repo.git("checkout", "-q", "main")
    assert run(repo) == 0 and deployed(storage).commit == new  # the next merge needs no option


def test_a_commit_of_another_branch_or_repository_is_refused(repo, storage, tmp_path, capsys):
    repo.git("checkout", "-q", "-b", "other")
    repo.commit("Other", other__yml=REPORT.format(id="other", title="Other"))
    assert run(repo) == 0
    repo.git("checkout", "-q", "main")
    repo.commit("Main", main__yml=REPORT.format(id="main", title="Main"))
    assert run(repo) == 3
    assert "not in the history of" in capsys.readouterr().err
    stranger = Repository(tmp_path / "stranger")
    stranger.commit("First", datasources__yml=DATASOURCES, access__yml=ACCESS, sales__yml=REPORT.format(id="sales", title="Sales"), x__sql="")
    assert run(stranger) == 3
    assert "unknown to this clone" in capsys.readouterr().err


def test_a_clone_without_its_history_is_refused(repo, storage, tmp_path, capsys):
    repo.commit("Second")
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo.path}", str(tmp_path / "shallow")], check=True, capture_output=True)
    assert main(["deploy", str(tmp_path / "shallow" / "reports"), TO]) == 1
    assert "fetch-depth: 0" in capsys.readouterr().err and storage.content is None


def test_two_deployments_at_once(repo, storage, capsys):
    """The other one's copy comes between the reading and the writing: compared again, whichever is newer stays."""
    old = repo.git("rev-parse", "HEAD")
    new = repo.commit("Second", sales__yml=REPORT.format(id="sales", title="Sales 2"))
    run(repo)
    newest, storage.content = storage.content, None

    def the_newer_one():
        storage.content, storage.before_write = newest, None

    repo.git("checkout", "-q", old)
    storage.before_write = the_newer_one
    assert run(repo) == 3 and deployed(storage).commit == new

    run(repo, "--replace")
    older, storage.content = storage.content, None

    def the_older_one():
        storage.content, storage.before_write = older, None

    repo.git("checkout", "-q", "main")
    storage.before_write = the_older_one
    assert run(repo) == 0 and deployed(storage).commit == new


def test_a_write_whose_answer_was_lost(repo, storage, capsys):
    write = storage.write

    def lost(content, seen):
        write(content, seen)
        raise places.Unreachable("no answer")

    storage.write = lost
    assert run(repo) == 1
    assert "run the same command again" in capsys.readouterr().err
    storage.write = write
    assert run(repo) == 0 and storage.writes == 1


@pytest.mark.parametrize("fails", [places.Unreachable("x"), places.Refused("x")])
def test_a_storage_that_does_not_answer(repo, storage, fails):
    storage.fails = fails
    assert run(repo) == 1 and run(repo, "--replace") == 1 and storage.content is None


def test_a_copy_that_cannot_be_read_is_replaced_only_when_asked(repo, storage):
    storage.content = b"something else"
    assert run(repo) == 3 and storage.content == b"something else"
    assert run(repo, "--replace") == 0 and deployed(storage).sign_in


@pytest.mark.parametrize("rules", ["providers: [google", "- a", "providers: 3", b"\xff"])
def test_a_copy_whose_rules_cannot_be_read_is_repaired(repo, storage, capsys, rules):
    """Whoever put it there: the command does not."""
    there = {"access.yml": rules if isinstance(rules, bytes) else rules.encode(), "sales.yml": b"id: sales\n"}
    storage.content = bundle.pack(bundle.Bundle("a" * 40, "x", "1", True, there))
    assert run(repo) == 3 and run(repo, "--replace") == 0
    assert "the rules there now cannot be read by this yamlboard" in capsys.readouterr().out
    assert deployed(storage).files["access.yml"].decode() == ACCESS


def test_rules_lost_by_mistake_stop_the_deployment(repo, storage, capsys):
    run(repo)
    before = storage.content
    repo.commit("Oops", access__yml=None)
    assert run(repo) == 1 and run(repo, "--replace") == 1 and storage.content == before
    assert "whoever reaches the board would see every report" in capsys.readouterr().err
    assert run(repo, "--no-sign-in") == 0 and deployed(storage).sign_in is False
    assert "the access rules are removed: everyone sees every report" in capsys.readouterr().out
    repo.commit("Back", access__yml=ACCESS)
    assert run(repo, "--no-sign-in") == 2  # it cannot stay in a workflow by habit
    assert run(repo) == 0 and deployed(storage).sign_in


def test_rules_that_differ_only_by_case_are_no_rules(repo, storage):
    repo.commit_files("Renamed", {"access.yml": None, "Access.yml": ACCESS})
    assert run(repo) == 1 and storage.content is None


def test_a_dry_run_writes_nothing(repo, storage, capsys):
    assert run(repo, "--dry-run") == 0 and storage.content is None
    assert "would be deployed" in capsys.readouterr().out


def test_links_submodules_and_lfs_pointers_are_refused(repo, storage, capsys):
    (repo.reports / "link.yml").symlink_to("/etc/passwd")
    repo.commit("Link")
    assert run(repo) == 1 and "link.yml is a link" in capsys.readouterr().err
    (repo.reports / "link.yml").unlink()
    repo.commit_files("LFS", {"logo.png": "version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n"})
    assert run(repo) == 1 and "Git LFS" in capsys.readouterr().err
    repo.commit_files("No LFS", {"logo.png": None})
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},reports/sub")
    repo.git("commit", "-q", "-m", "Submodule")
    assert run(repo) == 1 and "submodule" in capsys.readouterr().err
    assert storage.content is None


def test_a_folder_that_is_too_large(repo, storage, monkeypatch, capsys):
    monkeypatch.setattr(bundle, "MAX_BYTES", 1000)
    repo.commit_files("Big", {"big.json": "0" * 2000})
    assert run(repo) == 1 and "at most" in capsys.readouterr().err


# --- passwords -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("name", "text"), [
    ("datasources.yml", 'default: "postgresql+psycopg://yb:hunter2@db/yb"'),
    ("datasources.yml", 'default: {url: "postgresql+psycopg://yb:hunter2@db/yb", cache: 10m}'),
    ("datasources.yml", 'default: "duckdb:///md:x?motherduck_token=hunter2"'),
    ("datasources.yml", 'default: "mssql+pyodbc:///?odbc_connect=Driver%3Dx%3BUID%3Dyb%3BPWD%3Dhunter2"'),
    ("old/datasources-prod.yaml", 'default: "postgresql+psycopg://yb:hunter2@db/yb"'),
    ("datasources.yml", "d: {api: 'https://x.example', auth: {type: bearer, token: hunter2}}"),
    ("datasources.yml", "d: {api: 'https://x.example', auth: {type: oauth2, token_url: 'https://x.example', client_id: a, client_secret: hunter2}}"),
    ("datasources.yml", "d: {api: 'https://yb:hunter2@x.example'}"),
    ("datasources.yml", "d: {api: 'https://x.example', headers: {X-Api-Key: hunter2}}"),
    ("channels.yml", "ops: {type: slack, webhook: 'https://hooks.example/hunter2'}"),
    ("channels.yml", "channels: {ops: {type: email, password: hunter2}}"),
    ("prod-datasources.yml", 'default: "postgresql+psycopg://yb:hunter2@db/yb"'),
    ("connections.yml", 'prod: "postgresql+psycopg://yb:hunter2@db/yb"'),
    ("snippets/x.yml", "a: [{b: 'https://yb:hunter2@db.example/x'}]"),
    ("datasources.yml", 'default: "postgresql+psycopg://yb:hunter2${X}@db/yb"'),
    ("datasources.yml", "d: {api: 'https://x.example', headers: {Authorization: 'Bearer hunter2${X}'}}"),
    ("datasources.yml", "d: {api: 'https://x.example', headers: {Authorization: 'hunter2 ${X}'}}"),
    ("datasources.yml", "d: {api: 'https://x.example', auth: {type: bearer, token: 'hunter2${X}'}}"),
    ("datasources.yml", "d: {api: 'https://x.example?api_key=hunter2'}"),
    ("channels.yml", "channels: {ops: {type: slack, webhook: 'https://hooks.example/hunter2/${B}'}}"),
    ("access.yml", ACCESS + "embed: [{issuer: a, secret: hunter2}]\n"),
    ("creds.json", '{"password": "hunter2"}'), ("team/creds.json", '[{"db": {"api_key": "hunter2"}}]'), ("dashboards/creds.json", '{"token": "hunter2"}'),
    ("dashboards/creds.json", '{"cells": [], "db": {"password": "hunter2"}}'), ("dashboards/creds.json", '[{"password": "hunter2"}]'),
    ("snippets/sources.yml", "t: {datasource: d, request: {query: {api_key: hunter2}}}"),
    ("datasources.yml", 'sql: "postgresql+psycopg://yb:hunter2@db/yb"'),
    ("creds.json", '{"api-key": "hunter2"}'), ("creds.json", '{"subscription_key": "hunter2"}'),
    ("portal.json", '{"keys": [{"kid": "a", "kty": "EC", "d": "hunter2"}]}'), ("portal.jwks", '{"kty": "oct", "k": "hunter2"}'),
    ("query.sql", "-- -----BEGIN RSA PRIVATE KEY-----\nhunter2"),
    ("google.json", '{"private_key": "-----BEGIN PRIVATE KEY-----\\nhunter2"}')
])
def test_a_secret_is_refused_and_never_quoted(repo, storage, capsys, name, text):
    repo.commit_files("Secret", {name: text})
    assert run(repo) == 1 and storage.content is None
    said = "".join(capsys.readouterr())
    assert "Nothing secret goes into the copy" in said and "hunter2" not in said


@pytest.mark.parametrize("text", [
    'd: "postgresql+psycopg://yb:${PG_PASSWORD}@db/yb"', 'd: "postgresql+psycopg://yb:${file:/run/secrets/pg}@db/yb"', 'd: "${WHOLE_URL}"',
    'd: "postgresql+psycopg://yb@db/yb?sslmode=require"', 'd: "duckdb:///data.duckdb"', DATASOURCES,
    "d: {api: 'https://x.example', auth: {type: bearer, token: '${TOKEN}'}, headers: {Accept: application/json, Authorization: 'Token ${T}'}}",
    "d: {api: 'https://yb:${PW}@x.example'}", "token: 'duckdb:///x.duckdb'", "d: {api: 'https://x.example?api_key=${K}'}",
    "d: {api: 'https://yb:${file:/run/secrets/pw}@x.example', headers: {Authorization: 'Bearer ${T}'}}", "a: &a [*a]",
])
def test_a_variable_is_no_secret(text):
    assert deploy.secrets({"datasources.yml": text.encode()}) == []


def test_a_reports_own_words_are_no_secret():
    report = "id: a\nfields: [{name: token}]\ntranslations: {fr: {Password: Mot de passe}}\n"
    assert deploy.secrets({"a.yml": report.encode(), "datasource_usage.yml": report.encode(), "dashboards/a.json": b'{"name": "x", "a": ["b"]}', "bad.json": b"{"}) == []


@pytest.mark.parametrize("columns", ["fields", "result_columns"])
@pytest.mark.parametrize("more", ["", "tests: [{accepted_values: {customer_key: [x, y]}}]\n", "snippets: {surrogate_key: \"md5({{ a }})\"}\n"])
def test_a_report_may_have_a_column_named_key(columns, more):
    from yamlboard import schema

    report = f"id: a\ntitle: A\nsql: select 1 as n, 2 as customer_key\n{more}{columns}:\n  - {{name: customer_key, type: integer}}\n"
    if not more:
        report += "  - {name: n, type: integer, link: {report: b, filters: {customer_key: customer_key}}}\n"
    assert schema.parse_report(report) and deploy.secrets({"a.yml": report.encode()}) == []


@pytest.mark.parametrize("columns", ["fields", "result_columns"])
@pytest.mark.parametrize(("request_", "secret"), [
    ("query: {api_key: hunter2}", True), ("body: {token: hunter2, x: {password: hunter2}}", True), ("body: [{a: {password: hunter2}}]", True),
    ("variables: {access_token: 'hunter2${X}'}", True), ("query: {token: '${T}'}", True), ("query: {Ocp-Apim-Subscription-Key: hunter2}", True),
    ("query: {api_key: ':k', project_key: ABC, key: ABC}", False),
    ("fields: {api_key: a.b}", False),
    ("query: {page_token: 1, next_token: abc, pageToken: x, cursor: a, continuation_token: b, $skiptoken: c}", False),
    ("query: {page_token: '${T}'}", True), ("query: {token: 1}", True), ("query: {refresh_token: hunter2}", True),
    ("query: {page_token: 1, access_token: hunter2}", True),
    ("path: '/x?a=b&api_key=hunter2'", True), ("path: '/x?token=${T}'", True),
    ("path: '/x?page_token=1&project_key=ABC&api_key=:k'", False), ("path: /api_key/x", False),
])
def test_a_secret_in_a_reports_request(columns, request_, secret):
    report = f"id: a\nsources: {{t: {{datasource: api, request: {{{request_}}}}}}}\n{columns}: [{{name: n}}]\n"
    found = deploy.secrets({"a.yml": report.encode()})
    assert bool(found) is secret and "hunter2" not in str(found)
    shared = deploy.secrets({"snippets/sources.yml": f"t: {{datasource: api, request: {{{request_}}}}}".encode()})
    assert bool(shared) is secret
    assert all("`auth` or `headers` of the API's entry" in why for _, why in found + shared)


def test_the_advice_for_a_request_is_not_a_variable(repo, storage, capsys):
    """A request sends `${VAR}` as it is."""
    repo.commit_files("Key", {"api.yml": "id: api\nsources: {t: {datasource: a, request: {path: /x, query: {api_key: '${T}'}}}}\nfields: [{name: n}]\n"})
    assert run(repo) == 1 and storage.content is None
    said = capsys.readouterr().err
    assert "sources.t.request.query.api_key is written in it. A request does not read ${VAR}" in said and "write ${VAR}" not in said


def test_a_parameter_named_key_is_no_secret():
    sources = "t: {datasource: d, types: {api_key: string}, request: {variables: {project_key: ABC, api_key: ':k'}, fields: {api_key: a.b}}}"
    view = b'{"name": "A", "cells": [{"filters": {"customer_key": "x", "token": "y"}}]}'
    assert deploy.secrets({"snippets/sources.yml": sources.encode(), "dashboards/a.json": view,
                           "map.json": b'{"properties": {"region_key": "FR"}}'}) == []


def test_the_examples_hold_no_secret():
    from tests.conftest import EXAMPLES

    for folder in EXAMPLES.parent.iterdir():
        files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()} if folder.is_dir() else {}
        assert deploy.secrets(files) == [], folder.name


# --- history -------------------------------------------------------------------------------------------------------------

def test_the_history_comes_from_history_of_by_report(repo, storage, commits):
    """Never from a `git log` of its own: `history.of` knows since when a file holds that report."""
    repo.commit_files("Costs", {"team/costs.yml": REPORT.format(id="spending", title="Costs"), "notes.txt": "x"})
    paris = timezone(timedelta(hours=2))
    commits["spending"] = History((
        Change("c2", datetime(2026, 7, 2, 1, 0, tzinfo=paris), "ben@example.com", "Ask ana@example.com", "A body nobody deploys."),
        Change("c1", datetime(2026, 7, 1, 1, 0, tzinfo=paris), "Ana Lopez", "First", "")), partial=True)
    assert run(repo) == 0
    assert commits.asked == {(repo.reports / "sales.yml", "sales"), (repo.reports / "team" / "costs.yml", "spending")}
    history = deployed(storage).history
    assert history == {"sales": {"changes": [], "more": False, "partial": False}, "spending": {"more": False, "partial": True, "changes": [
        {"id": "c2", "when": "2026-07-01T23:00:00Z", "who": "ben", "what": "Ask"},
        {"id": "c1", "when": "2026-06-30T23:00:00Z", "who": "Ana Lopez", "what": "First"}]}}


@pytest.mark.parametrize(("count", "more", "said"), [(50, False, True), (20, False, False), (3, True, True)])
def test_the_history_keeps_the_last_commits_of_a_report(repo, storage, commits, count, more, said):
    commits["sales"] = History(tuple(Change(f"c{i}", datetime(2026, 7, 1, tzinfo=timezone.utc), "Ana", "x", "") for i in range(count)), more=more)
    run(repo)
    found = deployed(storage).history["sales"]
    assert [c["id"] for c in found["changes"]] == [f"c{i}" for i in range(min(count, 20))] and found["more"] is said


def test_a_history_that_cannot_be_read_deploys_nothing(repo, storage, commits, capsys):
    commits["sales"] = HistoryError("no Git here")
    assert run(repo) == 1 and storage.content is None
    assert "the history of report 'sales': no Git here" in capsys.readouterr().err


@pytest.fixture
def real_history():
    """``history.of`` itself, on the repository made here."""


def test_the_real_history_there_and_back(real_history, repo, storage, tmp_path):
    """Read back on the board, without Git: by the report's id, never by the file's past."""
    from yamlboard import history

    secret = REPORT.format(id="pay", title="Pay") + "rights: [dba]\n"
    repo.commit_files("Salaries of Ben <ben@example.com>\n\nA body nobody deploys.", {"team/pay.yml": secret})
    repo.git("mv", "reports/team/pay.yml", "reports/costs.yml")
    repo.commit_files("Costs, from the pay report", {"costs.yml": REPORT.format(id="costs", title="Costs")})
    repo.commit_files("Sales renamed", {"sales.yml": REPORT.format(id="sales", title="Sales 2")})
    assert run(repo) == 0
    bundle.unpack(deployed(storage), tmp_path / "copy")
    board = tmp_path / "copy"
    assert history.offered(board) and history.offered(board / "team") and not (board / ".git").exists()
    sales, costs = (history.of(board / f"{name}.yml", name) for name in ("sales", "costs"))
    assert [(c.who, c.what, c.why) for c in sales.changes] == [("Ana Lopez", "Sales renamed", ""), ("Ana Lopez", "First", "")]
    assert [c.what for c in costs.changes] == ["Costs, from the pay report"]  # not the restricted report's messages
    here = history.of(repo.reports / "sales.yml", "sales")
    assert [(c.id, c.when) for c in here.changes] == [(c.id, c.when) for c in sales.changes]
    assert history.of(board / "sales.yml", "other") == history.History(())  # no guess
    assert b"Salaries" not in storage.content and "Salaries" not in str(deployed(storage).history) and "nobody" not in str(deployed(storage).history)


# --- what changes in access.yml ------------------------------------------------------------------------------------------

def rules(**changes):
    return access.Access.model_validate({"providers": ["google"], "allow": {"domains": ["example.com"]},
                                         "rights": {"dba": {"emails": ["ana@example.com"]}, "hr": {"groups": ["g1"]}}, **changes})


@pytest.mark.parametrize(("new", "said"), [
    ({}, []),
    ({"rights": {"dba": {"emails": ["ana@example.com", "ben@secret.example", "cy@secret.example"]}, "hr": {"groups": ["g1"]}}},
     ["right 'dba', people: 2 added"]),
    ({"rights": {"dba": {"emails": ["ben@secret.example"]}, "ops": {"domains": ["secret.example"]}}},
     ["right 'hr' is removed", "right 'ops' is added", "right 'dba', people: 1 added and 1 removed"]),
    ({"allow": None}, ["allow is removed: anyone who signs in may open the board"]),
    ({"allow": {"domains": ["example.com", "secret.example"]}}, ["allow, domains: 1 added"]),
    ({"profiles": {"admin": {"emails": ["ben@secret.example"]}}}, ["profile 'admin' is added"]),
    ({"reader": {"region": [{"values": ["secret"], "domains": ["example.com"]}]}}, ["the values of `reader` 'region' change"]),
    ({"providers": {"google": "secret"}}, ["other settings change"]),
])
def test_what_changes_in_the_rules_is_said_without_a_name(new, said):
    found = deploy.access_changes(rules(), rules(**new))
    assert found == said and "secret" not in str(found)


def test_going_back_says_which_rights_come_back(repo, storage, capsys):
    old = repo.git("rev-parse", "HEAD")
    repo.commit("Ana leaves", access__yml=ACCESS.replace("ana@", "ben@"))
    run(repo)
    repo.git("checkout", "-q", old)
    capsys.readouterr()
    assert run(repo, "--replace") == 0
    said = capsys.readouterr().out
    assert "access.yml: right 'dba', people: 1 added and 1 removed" in said and "@" not in said


@pytest.mark.parametrize(("to", "code"), [("reports-copy", 2), ("http://x/y", 2), ("s3://bucket", 2), ("azure://account/container", 2)])
def test_an_address_that_is_none(repo, to, code, capsys):
    assert main(["deploy", str(repo.reports), to]) == code and "expected" in capsys.readouterr().err


@pytest.mark.parametrize(("event", "code"), [("push", 0), ("workflow_dispatch", 0), ("pull_request", 1), ("pull_request_target", 1),
                                             ("pull_request_review", 1), ("merge_group", 1)])
def test_the_action_refuses_before_the_merge(event, code):
    steps = yaml.safe_load((Path(__file__).parents[1] / "action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
    assert steps[0]["if"] == steps[-1]["if"] == "${{ inputs.deploy-to != '' }}" and "yamlboard deploy" in steps[-1]["run"]
    done = subprocess.run(["bash", "-c", steps[0]["run"]], env={**os.environ, "GITHUB_EVENT_NAME": event}, capture_output=True, check=False)
    assert done.returncode == code
