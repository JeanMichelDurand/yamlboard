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
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from yamlboard import __version__, bundle, deployed, places, yaml_text

if TYPE_CHECKING:
    from yamlboard.access import Access, Who

FAILED, USAGE, REFUSED = 1, 2, 3
COMMITS = 20  # of each file's history
TRIES = 5  # other deployments that may come in between, before this one gives up
_LFS = b"version https://git-lfs.github.com/spec/"
_EMAIL = re.compile(r"([^\s<>@]+)@[^\s<>@]+\.[^\s<>@]+")
_PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_KEY_FILES = (".p12", ".pfx", ".jks", ".keystore", ".kdbx")
_SECRET_HEADER = re.compile(r"auth|cookie|token|secret|key|password", re.IGNORECASE)


class Stop(Exception):
    """Nothing is deployed: why, the exit code, and the file it is about."""

    def __init__(self, why: str, code: int = FAILED, file: str | None = None):
        super().__init__(why)
        self.code, self.file = code, file


# --- Git ---------------------------------------------------------------------------------------------------------------

def _git(folder: Path, *args: str, feed: bytes | None = None, ok: Collection[int] = (0,)) -> subprocess.CompletedProcess[bytes]:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], input=feed, capture_output=True, check=False)
    except FileNotFoundError:
        raise Stop("git is not installed: the copy is made from a commit") from None
    if done.returncode not in ok:
        raise Stop(f"git {args[0]}: {done.stderr.decode('utf-8', 'replace').strip() or done.returncode}")
    return done


def _line(folder: Path, *args: str) -> str:
    return _git(folder, *args).stdout.decode("utf-8", "surrogateescape").removesuffix("\n")


def _files(top: Path, commit: str, prefix: str) -> tuple[dict[str, bytes], list[str]]:
    """The folder's files in the commit, and the hidden ones left out."""
    objects, left_out, size = {}, [], 0
    listed = _git(top, "ls-tree", "-r", "-z", "-l", "--full-tree", commit, *(["--", prefix] if prefix else [])).stdout
    for entry in filter(None, listed.split(b"\0")):
        about, _, raw = entry.partition(b"\t")
        mode, _kind, oid, length = about.split()
        try:
            name = raw.decode("utf-8").removeprefix(prefix)
        except UnicodeDecodeError:
            raise Stop(f"{raw!r}: its name is not UTF-8") from None
        if bundle.hidden(name):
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


def _without_emails(text: str, longest: int) -> str:
    return _EMAIL.sub(r"\1", " ".join(text.split()))[:longest]


def _history(top: Path, commit: str, prefix: str, names: Collection[str]) -> dict[str, list[dict[str, str]]]:
    """Each file's last commits, the newest first, through its renames in the folder. Authors by name: no email."""
    out = _git(top, "log", "-z", "--name-status", "-M", "--no-show-signature", "--format=%x01%H%x02%aI%x02%aN%x02%s", commit,
               *(["--", f":(top,literal){prefix}"] if prefix else [])).stdout.decode("utf-8", "replace")
    found: dict[str, list[dict[str, str]]] = {}
    now = {name: name for name in names}  # a file's name at that point of the past -> its name today
    for part in out.split("\x01")[1:]:
        head, _, changed = part.partition("\0")
        said = head.split("\x02", 3)
        if len(said) < 4 or not bundle.COMMIT.fullmatch(said[0]):  # a message with these characters in it
            continue
        oid, at, author, subject = said
        when = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        line = {"commit": oid, "at": when, "author": _without_emails(author, 100), "message": _without_emails(subject, 200)}
        renamed = {}
        for status, old, new in _changes(changed):
            name = now.get(new.removeprefix(prefix))
            if name is None or (len(found.get(name, ())) >= COMMITS):
                continue
            found.setdefault(name, []).append(line)
            if status == "R":
                renamed[new.removeprefix(prefix)] = old.removeprefix(prefix)
            elif status == "A":
                renamed[new.removeprefix(prefix)] = ""  # older commits of that name are another file's
        for new, old in renamed.items():
            name = now.pop(new)
            if old:
                now[old] = name
    return found


def _changes(text: str) -> Iterator[tuple[str, str, str]]:
    """Each change of ``--name-status -z``: its letter, the name before, the name after."""
    words = iter(text.strip("\n").split("\0"))
    for status in words:
        if status := status.strip("\n"):
            old = next(words)
            yield status[0], old, next(words) if status[0] in "RC" else old


# --- passwords ---------------------------------------------------------------------------------------------------------

def secrets(files: Mapping[str, bytes]) -> list[tuple[str, str]]:
    """What looks like a secret in the files, each with its file: the key, never the value. It catches an accident: a
    password in a report's SQL is not found."""
    out = []
    for name, content in files.items():
        base = name.rpartition("/")[2].lower()
        if base == "secrets.toml" or base.endswith((".env", *_KEY_FILES)):
            out.append((name, "a file of secrets"))
        elif _PRIVATE_KEY.search(content):
            out.append((name, "a private key"))
        elif re.fullmatch(r"datasources.*\.ya?ml", base):
            out += [(name, why) for why in _in_datasources(_yaml(content))]
        elif re.fullmatch(r"channels.*\.ya?ml", base):
            out += [(name, f"{key} is written in it") for key in _in_channels(_yaml(content))]
    return out


def _yaml(content: bytes) -> Mapping[str, Any]:
    try:
        data = yaml_text.load(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, yaml.YAMLError):  # `validate` says why
        return {}
    return data if isinstance(data, dict) else {}


def _written(value: Any) -> bool:
    """A text of its own, in place of a ``${VAR}``."""
    from yamlboard import refs

    return value not in (None, "") and not refs.REF.fullmatch(str(value).strip())


def _in_url(url: str, name: str) -> Iterator[str]:
    from yamlboard import dev_datasources

    if not _written(url):  # one ${VAR} for the whole of it
        return
    try:
        if dev_datasources.without_secrets(url, name)[1]:
            yield f"datasource {name!r}: a password or a key is written in its URL"
    except ValueError as e:
        yield f"datasource {name!r}: {e}"


def _in_datasources(data: Mapping[str, Any]) -> Iterator[str]:
    from yamlboard import refs

    for name, entry in data.items():
        if isinstance(entry, str):
            yield from _in_url(entry, str(name))
        elif isinstance(entry, dict):
            if isinstance(entry.get("url"), str):
                yield from _in_url(entry["url"], str(name))
            auth = entry.get("auth") if isinstance(entry.get("auth"), dict) else {}
            for key in ("token", "key", "password", "client_secret"):
                if _written(auth.get(key)):
                    yield f"datasource {name!r}: auth.{key} is written in it"
            for url in (entry.get("api"), auth.get("token_url")):
                if isinstance(url, str) and re.match(r"\w+://[^/@]*:[^/@]+@", refs.mask(url)[0]) and not re.match(r"\w+://[^/@:]*:\$\{[^}]*\}@", url):
                    yield f"datasource {name!r}: a password is written in its address"
            headers = entry.get("headers") if isinstance(entry.get("headers"), dict) else {}
            yield from (f"datasource {name!r}: the header {key} is written in it" for key, value in headers.items()
                        if _SECRET_HEADER.search(str(key)) and not refs.REF.search(str(value)))


def _in_channels(data: Any, path: str = "") -> Iterator[str]:
    from yamlboard import refs

    for key, value in data.items():
        where = f"{path}{key}"
        if isinstance(value, dict):
            yield from _in_channels(value, f"{where}.")
        elif (key == "password" and _written(value)) or (key == "webhook" and value and not refs.REF.search(str(value))):
            yield where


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
        print(f"left out, as their names start with a dot: {', '.join(sorted(left_out))}")
    if not files:
        raise Stop(f"{args.reports} has no file in commit {commit[:12]}: commit it first")
    if _git(folder, "status", "--porcelain", "--untracked-files=no", "--", ".").stdout.strip():
        print(f"warn   {args.reports} has changes that are not committed: they are not deployed", file=sys.stderr)
    if found := secrets(files):
        for name, why in found[1:]:
            print(f"error  {name}: {why}", file=sys.stderr)
        raise Stop(f"{found[0][0]}: {found[0][1]}. Nothing secret goes into the copy: write ${{VAR}}, and set the variable where the "
                   "board runs. It is in Git too: change that secret", file=prefix + found[0][0])
    signs_in = bundle.has_rules(files)
    if not signs_in and not args.no_sign_in:
        raise Stop("no access.yml in the folder: whoever reaches the board would see every report. If that is what you want, "
                   "add --no-sign-in")
    if signs_in and args.no_sign_in:
        raise Stop("--no-sign-in, and the folder has an access.yml: take the option out", USAGE)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    made = bundle.Bundle(commit, now, __version__, signs_in, files, _history(top, commit, prefix, files))
    return top, made, prefix


def _validate(made: bundle.Bundle, prefix: str, args: argparse.Namespace) -> None:
    """``yamlboard validate`` on the files of the copy, then what the board asks of them. Under the names they have in the
    repository, so that an annotation is on its file."""
    from yamlboard import cli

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
        finally:
            os.chdir(here)
    if code or wrong:
        raise Stop(wrong[0] if wrong else "`yamlboard validate` does not pass")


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
    except ValueError:  # rules this version does not read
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
        raise Stop(f"{args.to}: expected {', '.join(places.FORMS.values())}, or the SQLAlchemy address of a database: "
                   f"{', '.join(places.DATABASES)}", USAGE)
    top, made, prefix = _make(args)
    try:
        content = bundle.pack(made)
    except bundle.BundleError as e:
        raise Stop(str(e)) from None
    _validate(made, prefix, args)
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
