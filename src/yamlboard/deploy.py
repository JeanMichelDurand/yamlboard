"""``yamlboard deploy REPORTS TO``: the reports folder of the last commit, checked, then copied whole where boards read it
(docs/design/deploy.md, docs/how-to/deploy.md).

Git is the source. The files come from the commit, never from the disk: what a job wrote there, a password for instance, is
not in the copy. Exit codes: 0 deployed, or deployed already; 1 not deployed: a report, a password, the storage; 2 a mistake
in the command; 3 refused: what is deployed is newer than this commit, or cannot be compared with it.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Collection, Iterator, Mapping
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from yamlboard import __version__, bundle, deployed, places, yaml_text

if TYPE_CHECKING:
    from yamlboard.access import Access, Who

FAILED, USAGE, REFUSED = 1, 2, 3
DATA = (".csv", ".parquet", ".duckdb", ".db", ".sqlite", ".xlsx")  # a report's SQL or a datasource may name one
# What to do about a secret in a request: its end tells ``_make`` that the usual advice does not hold.
IN_REQUEST = ". A request does not read ${VAR}: put the key in `auth` or `headers` of the API's entry in datasources.yml"
SHOWN = 10  # names in one line of the log
COMMITS = 20  # of each report's history
GIT_TIME = 120  # seconds one Git command may take
TRIES = 5  # other deployments that may come in between, before this one gives up
_LFS = b"version https://git-lfs.github.com/spec/"
_EMAIL = re.compile(r"<?([^\s<>@]+)@[^\s<>@]+>?")
_PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_SECRET_HEADER = re.compile(r"auth|cookie|token|secret|key|password", re.IGNORECASE)
_SECRET_NAME = re.compile(r"(^|[_-])key$|webhook$|^sig(nature)?$", re.IGNORECASE)  # beside ``engine.SECRET_KEY``
_SCHEME = re.compile(r"^\s*(Bearer|Token|Basic|Key|Api-?Key|Bot|SSWS|Splunk|GenieKey)\s+", re.IGNORECASE)  # of an Authorization header
_PAGE_NAME = re.compile(r"^\$?(next|prev(ious)?|page|cursor|continuation|sync|skip|start(ing)?)[-_]?(page[-_]?)?token$", re.IGNORECASE)  # where a list goes on
_QUERY = re.compile(r"[?&]([^=&\s]+)=([^&\s]*)")
_LOGIN = re.compile(r"://[^\s/@:]*:([^\s/@]+)@")


class Stop(Exception):
    """Nothing is deployed: why, the exit code, and the file it is about."""

    def __init__(self, why: str, code: int = FAILED, file: str | None = None):
        super().__init__(why)
        self.code, self.file = code, file


# --- Git ---------------------------------------------------------------------------------------------------------------

def _git(folder: Path, *args: str, feed: bytes | None = None, ok: Collection[int] = (0,)) -> subprocess.CompletedProcess[bytes]:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], input=feed, capture_output=True, check=False, timeout=GIT_TIME,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})  # a partial clone fetches what it lacks
    except FileNotFoundError:
        raise Stop("git is not installed: the copy is made from a commit") from None
    except subprocess.TimeoutExpired:
        raise Stop(f"git {args[0]} did not end within {GIT_TIME} seconds") from None
    if done.returncode not in ok:
        raise Stop(f"git {args[0]}: {done.stderr.decode('utf-8', 'replace').strip() or done.returncode}")
    return done


def _line(folder: Path, *args: str) -> str:
    return _git(folder, *args).stdout.decode("utf-8", "surrogateescape").removesuffix("\n")


def _files(top: Path, commit: str, prefix: str) -> tuple[dict[str, bytes], list[str]]:
    """The folder's files in the commit, and those left out: a board reads neither a hidden file nor one of another kind, and what it does not
    read may be a password (``prod.env.local``, ``datasources.yml.bak``)."""
    objects, left_out, size = {}, [], 0
    listed = _git(top, "ls-tree", "-r", "-z", "-l", "--full-tree", commit, *(["--", prefix] if prefix else [])).stdout
    for entry in filter(None, listed.split(b"\0")):
        about, _, raw = entry.partition(b"\t")
        mode, kind, oid, length = about.split()
        try:
            name = raw.decode("utf-8").removeprefix(prefix)
        except UnicodeDecodeError:
            raise Stop(f"{raw!r}: its name is not UTF-8") from None
        if bundle.hidden(name) or (kind == b"blob" and mode != b"120000" and not _read_by_a_board(name)):
            left_out.append(name)
        elif mode == b"120000":
            raise Stop(f"{name} is a link: put the file itself in the folder", file=prefix + name)
        elif mode == b"160000":
            raise Stop(f"{name} is a submodule: put its files in the folder", file=prefix + name)
        else:
            objects[name] = oid
            size += int(length)
    if size > bundle.MAX_BYTES:  # before all of it is in memory
        raise Stop(f"{size / 2**20:.1f} MB of files: {bundle.MAX_BYTES // 2**20} MB at most")
    out, at, files = _git(top, "cat-file", "--batch", feed=b"".join(o + b"\n" for o in objects.values())).stdout, 0, {}
    for name in objects:
        end = out.index(b"\n", at)
        length = int(out[at:end].split()[2])
        files[name] = out[end + 1:end + 1 + length]
        at = end + length + 2
        if files[name].startswith(_LFS):
            raise Stop(f"{name} is kept in Git LFS: the commit has only a pointer to it. Put the file itself in Git", file=prefix + name)
    return files, left_out


def _read_by_a_board(name: str) -> bool:
    from yamlboard import theme

    return name.lower().endswith((".yml", ".yaml", ".sql", ".json", ".jwks", *theme.IMAGES, *theme.FONTS))


def _not_in_git(folder: Path) -> list[str]:
    """The files on the disk that a board would read, and that Git does not have: never added, or ignored."""
    found = _git(folder, "ls-files", "-z", "--others", "--", ".").stdout.decode("utf-8", "replace").split("\0")
    return sorted(n for n in found if n and not bundle.hidden(n) and _read_by_a_board(n))


def _some(names: list[str]) -> str:
    return ", ".join(sorted(names)[:SHOWN]) + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")


def _histories(folder: Path, reports: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """Each report's last commits, by its id. ``reports``: their files, by id. Only through ``history.of``, which keeps a commit while
    the file held that id: a report made from a restricted one must not bring its messages. Without the rest of the message: the copy
    leaves the repository's own access rules."""
    from yamlboard import history

    out = {}
    for rid, name in reports.items():
        try:
            found = history.of(folder / name, rid)
        except history.HistoryError as e:
            raise Stop(f"the history of report {rid!r}: {e}") from None
        out[rid] = {"changes": [_change(c) for c in found.changes[:COMMITS]], "more": bool(found.more) or len(found.changes) > COMMITS,
                    "partial": bool(found.partial)}
    return out


def _change(c: Any) -> dict[str, str]:
    def plain(text: str) -> str:  # a commit may hold what is not UTF-8
        return text.encode("utf-8", "replace").decode()

    who = _EMAIL.sub(lambda m: m[1], plain(c.who))  # who wrote an address as their name keeps what is before the @
    return {"id": c.id, "when": c.when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "who": who[:100],
            "what": _EMAIL.sub("", plain(c.what)).strip()[:200]}


# --- passwords ---------------------------------------------------------------------------------------------------------

def secrets(files: Mapping[str, bytes]) -> list[tuple[str, str]]:
    """What looks like a secret in the files, each with its file: the key, never the value. It catches an accident: a
    password in a report's SQL is not found."""
    out = []
    for name, content in files.items():
        suffix, base = name.rpartition(".")[2].lower(), name.rpartition("/")[2].lower()
        if _PRIVATE_KEY.search(content):
            out.append((name, "a private key"))
        elif suffix in ("json", "jwks"):
            out += [(name, why) for why in _in_json(content, dashboard=name.startswith("dashboards/"))]
        elif suffix in ("yml", "yaml"):
            data = _yaml(content)
            named = "datasource" in base  # datasources.yml, or another copy of it
            if _is_report(data, named):  # its keys are its columns' names, its words in another language
                sources = data.get("sources") if isinstance(data.get("sources"), dict) else {}
                asked = {f"sources.{k}.request": s["request"] for k, s in sources.items() if isinstance(s, dict) and "request" in s}
                out += [(name, why) for why in [*_in_keys(asked, plain=True, requests=True)] or _in_addresses(data)]
                continue
            found = list(_in_keys(data, top=named, plain="/snippets/" in f"/{name}", requests="/snippets/" in f"/{name}"))
            for key, entry in data.items():
                url = entry.get("url") if isinstance(entry, dict) else entry
                if isinstance(url, str) and (named or "://" in url):
                    found += _in_url(url, str(key))
            out += [(name, why) for why in found or _in_addresses(data)]
    return out


def _is_report(data: Mapping[str, Any], named: bool) -> bool:
    """``named``: the file's name says datasources, and one of them may be called ``sql``."""
    return any(isinstance(data.get(k), list) for k in ("result_columns", "fields")) or ("sql" in data and not named)


def _yaml(content: bytes) -> Mapping[str, Any]:
    try:
        data = yaml_text.load(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, yaml.YAMLError):  # `validate` says why
        return {}
    return data if isinstance(data, dict) else {}


def _written(value: Any) -> bool:
    """A text of its own, or around a ``${VAR}``: a secret is the variable alone."""
    from yamlboard import refs

    text = "" if value is None or isinstance(value, bool) else str(value).strip()
    return bool(text) and not refs.REF.fullmatch(text) and not re.fullmatch(r"\$\{\{.*\}\}", text)  # the last: a CI workflow's


def _inside(data: Any, path: str = "") -> Iterator[tuple[str, str, str, Any]]:
    """Every value under ``data`` that is no list and no mapping: where, the key above it, its own, the value."""
    todo, seen = [(path, "", "", data)], set()
    while todo:
        where, above, key, value = todo.pop()
        if not isinstance(value, dict | list):
            yield where, above, key, value
        elif id(value) not in seen:  # a YAML alias may hold itself
            seen.add(id(value))
            pairs = value.items() if isinstance(value, dict) else ((key, v) for v in value)
            todo += [(f"{where}.{k}" if where and isinstance(value, dict) else where or str(k), key if isinstance(value, dict) else above, str(k), v)
                     for k, v in pairs]


def _in_keys(data: Any, top: bool = False, plain: bool = False, requests: bool = False) -> Iterator[str]:
    """``top``: the keys of ``data`` itself are names. ``plain``: a ``project_key`` there is a parameter or a column, as in the shared
    sources: only a name such as ``password`` or ``api_key`` counts. ``requests``: a ``${VAR}`` under a ``request`` is sent as it is, so
    it is no way to write a secret there."""
    from yamlboard.engine import SECRET_KEY

    for where, above, key, value in _inside(data):
        if plain and (above in ("fields", "types", "dates") or str(value).startswith(":")):  # columns by name, a parameter
            continue
        if above == "headers":
            if _SECRET_HEADER.search(key) and _written(_SCHEME.sub("", str(value))):
                yield f"{where}: write ${{VAR}} alone, or after a word such as Bearer"
            continue
        asked = requests and ".request." in where
        if asked and _PAGE_NAME.search(key) and "${" not in str(value):  # `page_token: 1`
            continue
        if asked and SECRET_KEY.search(key) and value not in (None, "") and not isinstance(value, bool):
            yield f"{where} is written in it{IN_REQUEST}"
        elif asked and key == "path" and any(  # `validate` refuses it too, and would send the key to `query`
                SECRET_KEY.search(m[1]) and not _PAGE_NAME.search(m[1]) and m[2] and not m[2].startswith(":") for m in _QUERY.finditer(str(value))):
            yield f"{where}: a key is written in it{IN_REQUEST}"
        elif (SECRET_KEY.search(key) or (not plain and _SECRET_NAME.search(key))) and not (top and where == key) and _written(value):
            yield f"{where} is written in it"
        elif isinstance(value, str) and "://" in value and any(
                (SECRET_KEY.search(m[1]) or _SECRET_NAME.search(m[1])) and _written(m[2]) for m in _QUERY.finditer(value)):
            yield f"{where}: a key is written in its address"


def _in_addresses(data: Any) -> Iterator[str]:
    """An address anywhere in ``data`` that has a password."""
    from yamlboard import refs

    for where, _above, _key, value in _inside(data):
        if isinstance(value, str) and "://" in value:
            text, back = refs.mask(value)
            if any(m[1] not in back for m in _LOGIN.finditer(text)):
                yield f"{where or 'it'}: a password is written in an address"


def _in_json(content: bytes, dashboard: bool) -> Iterator[str]:
    """``dashboard``: what its own keys hold are its reports' parameters and columns, by name."""
    import json

    from yamlboard.dashboards import KNOWN
    from yamlboard.embed_token import _PRIVATE

    try:
        data = json.loads(content)
    except (ValueError, RecursionError):  # `validate` says why
        return
    keys = data.get("keys") if isinstance(data, dict) else None
    if any(isinstance(k, dict) and "kty" in k and (_PRIVATE & set(k) or k["kty"] == "oct") for k in (keys if isinstance(keys, list) else [data])):
        yield "a private or shared key"
    unknown = {k: v for k, v in data.items() if k not in KNOWN} if dashboard and isinstance(data, dict) else data
    yield from _in_keys(unknown, plain=True)
    yield from _in_addresses(data)


def _in_url(url: str, name: str) -> Iterator[str]:
    from yamlboard import dev_datasources

    if not _written(url):  # one ${VAR} for the whole of it
        return
    try:
        if dev_datasources.without_secrets(url, name)[1]:
            yield f"{name}: a password or a key is written in its URL"
    except ValueError as e:
        yield f"{name}: {e}"


# --- access.yml, from one version to the next ----------------------------------------------------------------------------

def access_changes(old: Access | None, new: Access | None) -> list[str]:
    """What changes in who may see what, in kinds and counts: a CI log may be public, so no address, domain or group."""
    if old is None or new is None:
        return [] if old is new else ["the access rules are removed: everyone sees every report" if new is None else "access rules are added"]
    out = [*_who("allow", old.allow, new.allow, "anyone who signs in may open the board")]
    for what, a, b in (("sign-in providers", old.providers, new.providers), ("tenants", old.tenants, new.tenants),
                       ("applications in `embed`", {e.issuer for e in old.embed}, {e.issuer for e in new.embed})):
        out += _counted(what, set(a), set(b))
    for what, a, b in (("right", old.rights, new.rights), ("profile", {k.value: v for k, v in old.profiles.items()},
                                                             {k.value: v for k, v in new.profiles.items()})):
        out += [f"{what} {name!r} is removed" for name in a if name not in b]
        out += [f"{what} {name!r} is added" for name in b if name not in a]
        for name in a:
            if name in b:
                out += _who(f"{what} {name!r}", a[name], b[name])
    out += [f"the values of `reader` {name!r} change" for name in sorted({*old.reader_rules, *new.reader_rules})
            if old.reader_rules.get(name) != new.reader_rules.get(name)]
    return out or (["other settings change"] if old != new else [])


def _counted(what: str, old: set[Any], new: set[Any]) -> list[str]:
    more, less = len(new - old), len(old - new)
    return [f"{what}: {' and '.join([*([f'{more} added'] if more else []), *([f'{less} removed'] if less else [])])}"] if more or less else []


def _who(what: str, old: Who | None, new: Who | None, open_: str = "") -> list[str]:
    if old is None or new is None:
        return [] if old is new else [f"{what} is removed: {open_}" if new is None else f"{what} is added"]
    return [line for kind in ("emails", "domains", "groups", "roles")
            for line in _counted(f"{what}, {'people' if kind == 'emails' else kind}", set(getattr(old, kind)), set(getattr(new, kind)))]


def _rules(files: Mapping[str, bytes]) -> Access | None:
    from yamlboard import access

    text = next((files[name] for name in access.ACCESS_FILES if name in files), None)
    return None if text is None else access.Access.model_validate(yaml_text.load(text.decode("utf-8")))


# --- the command ---------------------------------------------------------------------------------------------------------

def _make(args: argparse.Namespace) -> tuple[Path, bundle.Bundle, str]:
    """The copy of the last commit, not checked yet; the repository; the folder in it."""
    folder = Path(args.reports)
    if not folder.is_dir():
        raise Stop(f"{folder} is not a folder", USAGE)
    prefix = _line(folder, "rev-parse", "--show-prefix")
    top = Path(_line(folder, "rev-parse", "--show-toplevel"))
    if _line(folder, "rev-parse", "--is-shallow-repository") == "true":
        raise Stop("this clone does not have the whole history, which says whether a commit is newer than another. "
                   "GitHub: `fetch-depth: 0` on actions/checkout. GitLab: `GIT_DEPTH: 0`")
    commit = _line(folder, "rev-parse", "--verify", "HEAD^{commit}")
    files, left_out = _files(top, commit, prefix)
    if left_out:
        beside = [n for n in left_out if not bundle.hidden(n) and n.lower().endswith(DATA)]
        if others := sorted(set(left_out) - set(beside)):
            print(f"left out, as a board does not read them: {_some(others)}")
        if beside:
            print(f"warn   data files are not in the copy: {_some(beside)}. A report that reads one will not find it there: put the data in a "
                  "database, or where the board can reach it", file=sys.stderr)
    if not files:
        raise Stop(f"{args.reports} has no file in commit {commit[:12]}: commit it first")
    if _git(folder, "status", "--porcelain", "--untracked-files=no", "--", ".").stdout.strip():
        print(f"warn   {args.reports} has changes that are not committed: they are not deployed", file=sys.stderr)
    if missing := _not_in_git(folder):
        print(f"warn   not deployed, as Git does not have them (never added, or ignored): {_some(missing)}", file=sys.stderr)
    if found := secrets(files):
        for name, why in found[1:]:
            print(f"error  {name}: {why}", file=sys.stderr)
        name, why = found[0]
        advice = ("Nothing secret goes into the copy. A key written in the file is in Git too: change it" if why.endswith(IN_REQUEST) else
                  "Nothing secret goes into the copy: write ${VAR}, and set the variable where the board runs. It is in Git too: change that "
                  "secret")
        raise Stop(f"{name}: {why}. {advice}", file=prefix + name)
    signs_in = bundle.has_rules(files)
    if not signs_in and not args.no_sign_in:
        raise Stop("no access.yml in the folder: whoever reaches the board would see every report. If that is what you want, "
                   "add --no-sign-in")
    if signs_in and args.no_sign_in:
        raise Stop("--no-sign-in, and the folder has an access.yml: take the option out", USAGE)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    made = bundle.Bundle(commit, now, __version__, signs_in, files)
    return top, made, prefix


def _validate(made: bundle.Bundle, prefix: str, args: argparse.Namespace) -> dict[str, str]:
    """The reports' files, by id, once all is right: ``yamlboard validate`` on the files of the copy, then what the board asks of them. Under the names they have in the
    repository, so that an annotation is on its file."""
    from yamlboard import cli, schema

    given = str(Path(args.datasources).resolve()) if args.datasources else None
    where, here = prefix.rstrip("/") or ".", Path.cwd()
    with deployed.private_folder() as root:
        folder = root / "commit" / where
        folder.parent.mkdir(parents=True, exist_ok=True)
        bundle.unpack(made, folder)
        os.chdir(root / "commit")
        try:
            code = cli._validate(argparse.Namespace(reports=where, datasources=given, out=cli.Output("validate", args.format), channels=None,
                                                    theme=None, strict=args.strict))
            wrong = [] if code else deployed.problems(Path(where), given)
            reports = {} if code or wrong else schema.load_reports(where)[0]
        finally:
            os.chdir(here)
    if code or wrong:
        raise Stop(wrong[0] if wrong else "`yamlboard validate` does not pass")
    return {rid: Path(r.path).relative_to(where).as_posix() for rid, r in reports.items()}


def _compare(top: Path, new: bundle.Bundle, there: places.Found | None, replace: bool) -> bool:
    """Whether to write ``new`` over what is ``there``: False when it is deployed already. ``Stop``: it may not."""
    if there is None:
        print("nothing is deployed there yet")
        return True
    try:
        old = bundle.read(there.content)
    except bundle.BundleError as e:
        if not replace:
            raise Stop(f"what is there cannot be compared with this commit: {e}. --replace deploys over it", REFUSED) from None
        print(f"warn   what is there cannot be read, and is replaced: {e}", file=sys.stderr)
        return True
    if old.commit == new.commit and old.hashes == new.hashes and old.sign_in == new.sign_in:
        return False
    if old.commit != new.commit:
        code = _git(top, "merge-base", "--is-ancestor", old.commit, new.commit, ok=(0, 1, 128)).returncode
        if code and not replace:
            newer = code != 128 and not _git(top, "merge-base", "--is-ancestor", new.commit, old.commit, ok=(0, 1)).returncode
            why = "newer than" if newer else "not in the history of" if code == 1 else "unknown to this clone, so it cannot be compared with"
            raise Stop(f"commit {old.commit[:12]} is deployed, and it is {why} {new.commit[:12]}: nothing changes. To go back, revert the "
                       "change in Git and deploy, or add --replace", REFUSED)
    print(f"commit {old.commit[:12]} of {old.deployed_at} is there now")
    try:
        changes = access_changes(_rules(old.files), _rules(new.files))
    except (ValueError, yaml.YAMLError):  # rules this version does not read
        changes = ["the rules there now cannot be read by this yamlboard"]
    for change in changes:
        print(f"access.yml: {change}")
    return True


def _deploy(args: argparse.Namespace) -> None:
    try:
        place = places.open_place(args.to) if places.is_address(args.to) else None
    except places.Setup as e:
        raise Stop(str(e), USAGE) from None
    if place is None:
        raise Stop(f"{places.shown(args.to)}: expected {places.expected()}", USAGE)
    top, made, prefix = _make(args)
    try:
        bundle.pack(made)  # its names and its size, before any of it is written
        made = replace(made, history=_histories(top / prefix, _validate(made, prefix, args)))
        content = bundle.pack(made)
    except bundle.BundleError as e:
        raise Stop(str(e)) from None
    for _ in range(TRIES):
        try:
            try:
                there = place.read()
            except places.Missing:
                there = None
            if not _compare(top, made, there, args.replace):
                print(f"commit {made.commit[:12]} is deployed already: {place.shown}")
                return
            if args.dry_run:
                print(f"dry run: commit {made.commit[:12]} would be deployed, {len(made.files)} files, {len(content):,} bytes")
                return
            place.write(content, there.revision if there else None)
        except places.Changed:
            print("another deployment came in between: comparing again")
            continue
        except places.Refused as e:
            raise Stop(f"the storage refuses this account: {e}") from None
        except places.PlaceError as e:
            raise Stop(f"the storage: {e}. Whether the copy was replaced is not known: run the same command again, which is "
                       "safe") from None
        print(f"deployed: commit {made.commit[:12]}, {len(made.files)} files, {len(content):,} bytes, to {place.shown}")
        return
    raise Stop("other deployments keep coming in between: run one at a time")


def main(args: argparse.Namespace) -> int:
    from yamlboard import cli

    try:
        _deploy(args)
    except Stop as e:
        cli._problems([(e.file, f"not deployed: {e}")], [], args.format)
        return e.code
    return 0
