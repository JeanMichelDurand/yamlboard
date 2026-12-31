"""GitHub and GitLab, for ``yamlboard run --propose``: read a file on the main branch, open a request that changes it.

Nothing here writes to the main branch, nor merges: ``propose`` makes a branch of its own (``PREFIX``) from the commit that was read
and writes there alone. The token is read from the environment for each request and is taken out of every message.

Standard library only: ``yamlboard run`` keeps in memory what it imports. Contracts checked in the services' own documentation on
2026-12-30, and on a small server of our own (``tests/fake_forge.py``); never on the real services.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any, ClassVar
from urllib.parse import quote, urlencode, urlsplit

from yamlboard.names import PROPOSE_VAR

TOKEN = "YAMLBOARD_PROPOSE_TOKEN"
PREFIX = "yamlboard/"  # every branch made here, and no other, is written to
GITHUB, GITLAB = "github", "gitlab"
TIMEOUT = 10  # seconds for each request: a person waits
MAX_FILE = 1_000_000  # bytes: GitHub gives the text of no larger file with this call
_MOST = 8_000_000  # bytes of an answer: a hundred requests, each with its text
_LOCAL = ("localhost", "127.0.0.1")


class ForgeError(Exception):
    """The service did not do it. ``kind`` says what a person can do; the message is for the log only."""

    def __init__(self, kind: str, detail: str, wait: int = 0):
        super().__init__(detail)
        self.kind, self.wait = kind, wait  # refused, missing, wait (``wait`` seconds), unreachable, other


@dataclass(frozen=True)
class Target:
    """Where the board proposes: given when it starts, never in the reports folder, which a merged change could edit."""

    service: str
    web: str  # https://host/group/repository
    api: str
    repository: str  # group/repository
    branch: str = ""  # none: the repository's own
    folder: str = ""  # of the reports, in the repository

    def dumps(self) -> str:
        return json.dumps(asdict(self))


def from_env() -> Target | None:
    text = os.environ.get(PROPOSE_VAR)
    return Target(**json.loads(text)) if text else None


def target(url: str, branch: str | None = None, folder: str | None = None, service: str | None = None) -> Target:
    """What the options say; ``ValueError`` when it is no repository."""
    parts = urlsplit(url.strip())
    host, path = parts.hostname or "", parts.path.strip("/").removesuffix(".git")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ValueError(f"the address of the repository holds a login: put the token in {TOKEN}")
    if parts.scheme != "https" and not (parts.scheme == "http" and host in _LOCAL):
        raise ValueError("the address of the repository starts with https://")
    if parts.query or parts.fragment or not re.fullmatch(r"[\w.-]+(/[\w.-]+)+", path) or {".", "..", "-"} & set(path.split("/")):
        raise ValueError("give the address of the repository's own page, such as https://github.com/acme/reports")
    service = service or {"github.com": GITHUB, "gitlab.com": GITLAB}.get(host)
    if service is None:
        raise ValueError(f"say what {host} is: --propose-service github or gitlab")
    if service == GITHUB and path.count("/") != 1:
        raise ValueError("a GitHub repository is https://HOST/OWNER/NAME")
    folder = (folder or "").strip("/")
    if {"", ".", ".."} & set(folder.split("/")) and folder:
        raise ValueError(f"--propose-folder {folder}: a folder of the repository, such as bi/reports")
    if (branch or "").startswith(PREFIX):
        raise ValueError(f"--propose-branch {branch}: the board names its own branches {PREFIX}…")
    site = f"{parts.scheme}://{parts.netloc}"
    if service == GITLAB:
        api = f"{site}/api/v4"
    elif host == "github.com":
        api = "https://api.github.com"
    elif host.endswith(".ghe.com"):  # GitHub Enterprise Cloud with data residency
        api = f"https://api.{parts.netloc}"
    else:
        api = f"{site}/api/v3"
    return Target(service, f"{site}/{path}", api, path, branch or "", folder)


@dataclass(frozen=True)
class Main:
    """The branch that proposals ask to change."""

    branch: str
    commit: str
    protected: bool  # as far as the service tells: a direct change is refused
    public: bool  # anyone can read the repository, or nobody said otherwise


@dataclass(frozen=True)
class Request:
    number: str  # #12, !12
    url: str
    branch: str


def token(variable: str = TOKEN) -> str:
    found = os.environ.get(variable, "").strip()
    if not re.fullmatch(r"[!-~]+", found):
        raise ForgeError("refused", f"{variable} is {'not set' if not found else 'not a token: it holds spaces or unknown characters'}")
    return found


class Forge:
    """One repository. The two services below say how each thing is asked for."""

    headers: ClassVar[dict[str, str]] = {}

    def __init__(self, target: Target, variable: str = TOKEN):
        self.target, self.variable = target, variable

    def main(self) -> Main:
        raise NotImplementedError

    def read(self, path: str, ref: str) -> tuple[bytes, str]:
        """A file at ``ref``, and the version to give back when changing it."""
        raise NotImplementedError

    def found(self, path: str, ref: str) -> tuple[bytes | None, str | None]:
        """``read``, or nothing where there is no such file."""
        try:
            return self.read(path, ref)
        except ForgeError as e:
            if e.kind != "missing":
                raise
            return None, None

    def requests(self, head: str | None = None) -> list[Request]:
        """The requests now open to the main branch: those of the branch ``head``, or the last hundred."""
        raise NotImplementedError

    def _branch(self, head: str, commit: str) -> None:
        raise NotImplementedError

    def _write(self, head: str, path: str, data: bytes, version: str | None, message: str) -> None:
        """``version``: None makes the file."""
        raise NotImplementedError

    def _open(self, head: str, main: Main, title: str, body: str) -> Request:
        raise NotImplementedError

    def propose(self, main: Main, commit: str, head: str, path: str, data: bytes, message: str, title: str, body: str,
                new: bool = False) -> Request:
        """``data`` in the file ``path`` on the branch ``head``, made from ``commit``, and a request for it. Asked again after a
        failure, it goes on from what was done. ``new``: the file is made, never written over."""
        if not head.startswith(PREFIX) or head == main.branch:
            raise ForgeError("other", f"{head!r} is not a branch of the board's own")
        self._branch(head, commit)
        now, version = self.found(path, head)
        if new and now not in (None, data):
            raise ForgeError("taken", f"{path} is there already")
        if now != data:
            self._write(head, path, data, version, message)
        if already := self.requests(head):
            return already[0]
        return self._open(head, main, title, body)

    # requests

    def _auth(self) -> dict[str, str]:
        raise NotImplementedError

    def _ask(self, method: str, path: str, body: Any = None, **query: Any) -> Any:
        """The answer's JSON. ``ForgeError`` for anything but a success."""
        secret = token(self.variable)
        url = f"{self.target.api}{path}" + (f"?{urlencode(query)}" if query else "")
        data = None if body is None else json.dumps(body).encode()
        headers = {**self.headers, **self._auth(), "User-Agent": "yamlboard", "Content-Type": "application/json"}
        what = f"{method} {url}"
        handlers: list[Any] = [_AsIs]
        if urlsplit(url).hostname in _LOCAL:
            handlers.append(urllib.request.ProxyHandler({}))  # a proxy has another localhost
        try:
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            with urllib.request.build_opener(*handlers).open(request, timeout=TIMEOUT) as response:
                status, given, answer = response.status, response.headers, response.read(_MOST + 1)
        except (urllib.error.URLError, OSError) as e:
            raise ForgeError("unreachable", f"{what}: {_clean(str(getattr(e, 'reason', e)), secret)}") from None
        except Exception as e:  # noqa: BLE001 — any other reason may quote a header
            raise ForgeError("other", f"{what}: the request failed ({type(e).__name__})") from None
        if not 200 <= status < 300:
            said = _clean(answer.decode("utf-8", "replace"), secret)[:500]  # cut last: half a token is not found
            kind, wait = _kind(status, given)
            raise ForgeError(kind, f"{what}: HTTP {status}: {said}", wait)
        if len(answer) > _MOST:
            raise ForgeError("other", f"{what}: the answer is over {_MOST} bytes")
        try:
            return json.loads(answer)
        except ValueError:
            raise ForgeError("other", f"{what}: the answer is not JSON") from None

    def _found(self, read: Any) -> Any:
        try:
            return read()
        except (KeyError, TypeError, IndexError, AttributeError, ValueError) as e:
            raise ForgeError("other", f"{self.target.api}: an answer is not as expected ({type(e).__name__})") from None

    def _link(self, url: Any) -> str:
        """An address the service gives, when it is its own: it becomes a link."""
        ours = urlsplit(self.target.web)
        its = urlsplit(str(url))
        return str(url) if (its.scheme, its.netloc) == (ours.scheme, ours.netloc) else self.target.web


class _AsIs(urllib.request.HTTPErrorProcessor):
    """Every answer comes back as it is: urllib would follow a redirect to another host with the token."""

    def http_response(self, request, response):
        return response

    https_response = http_response


def _clean(text: str, secret: str) -> str:
    text = text.replace(secret, "***").replace(quote(secret, safe=""), "***")
    return " ".join(text.split())


def _kind(status: int, headers: Any) -> tuple[str, int]:
    after = str(headers.get("Retry-After") or "")
    if status == 429 or status == 403 and (after or headers.get("X-RateLimit-Remaining") == "0"):
        return "wait", min(int(after), 3600) if after.isdigit() else 60
    if status in (401, 403):
        return "refused", 0
    if status == 404:
        return "missing", 0
    return ("unreachable" if status >= 500 else "other"), 0


def _content(answer: Any) -> bytes:
    if answer.get("encoding") != "base64" or int(answer["size"]) > MAX_FILE:
        raise ForgeError("other", f"the file is over {MAX_FILE} bytes, or not text")
    return base64.b64decode(answer["content"])


class GitHub(Forge):
    headers: ClassVar[dict[str, str]] = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def __init__(self, target: Target, variable: str = TOKEN):
        super().__init__(target, variable)
        self.repo = f"/repos/{target.repository}"

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {token(self.variable)}"}

    def main(self) -> Main:
        try:
            about = self._ask("GET", self.repo)
        except ForgeError as e:  # what GitHub answers to a token that has no right on a private repository
            raise ForgeError("refused", str(e)) if e.kind == "missing" else e from None
        name = self.target.branch or self._found(lambda: str(about["default_branch"]))
        branch = self._ask("GET", f"{self.repo}/branches/{quote(name)}")
        return self._found(lambda: Main(name, str(branch["commit"]["sha"]), branch.get("protected") is True, about.get("private") is not True))

    def read(self, path: str, ref: str) -> tuple[bytes, str]:
        found = self._ask("GET", f"{self.repo}/contents/{quote(path)}", ref=ref)
        if not isinstance(found, dict) or found.get("type") != "file" or found.get("path") != path:
            raise ForgeError("missing", f"{path} is not a file of the repository")
        return self._found(lambda: (_content(found), str(found["sha"])))

    def requests(self, head: str | None = None) -> list[Request]:
        own = {"head": f"{self.target.repository.partition('/')[0]}:{head}"} if head else {}
        found = self._ask("GET", f"{self.repo}/pulls", state="open", per_page=100, **own)
        return self._found(lambda: [r for r in map(self._request, found) if head in (None, r.branch)])

    def _request(self, found: Any) -> Request:
        return Request(f"#{int(found['number'])}", self._link(found["html_url"]), str(found["head"]["ref"]))

    def _branch(self, head: str, commit: str) -> None:
        try:
            self._ask("GET", f"{self.repo}/branches/{quote(head)}")
        except ForgeError as e:
            if e.kind != "missing":
                raise
            self._ask("POST", f"{self.repo}/git/refs", {"ref": f"refs/heads/{head}", "sha": commit})

    def _write(self, head: str, path: str, data: bytes, version: str | None, message: str) -> None:
        # Without `branch`, GitHub writes to the repository's default one
        self._ask("PUT", f"{self.repo}/contents/{quote(path)}", {"message": message, "content": base64.b64encode(data).decode(),
                                                                 "branch": head, **({"sha": version} if version else {})})

    def _open(self, head: str, main: Main, title: str, body: str) -> Request:
        made = self._ask("POST", f"{self.repo}/pulls", {"title": title, "body": body, "head": head, "base": main.branch})
        return self._found(lambda: self._request(made))


class GitLab(Forge):
    def __init__(self, target: Target, variable: str = TOKEN):
        super().__init__(target, variable)
        self.repo = f"/projects/{quote(target.repository, safe='')}"

    def _auth(self) -> dict[str, str]:
        return {"PRIVATE-TOKEN": token(self.variable)}

    def main(self) -> Main:
        try:
            about = self._ask("GET", self.repo)
        except ForgeError as e:
            raise ForgeError("refused", str(e)) if e.kind == "missing" else e from None
        name = self.target.branch or self._found(lambda: str(about["default_branch"]))
        branch = self._ask("GET", f"{self.repo}/repository/branches/{quote(name, safe='')}")
        # `can_push`: whether this account may, whatever its role and the project's rules
        return self._found(lambda: Main(name, str(branch["commit"]["id"]), branch.get("protected") is True and branch.get("can_push") is False,
                                        about.get("visibility") not in ("private", "internal")))

    def read(self, path: str, ref: str) -> tuple[bytes, str]:
        found = self._ask("GET", f"{self.repo}/repository/files/{quote(path, safe='')}", ref=ref)
        return self._found(lambda: (_content(found), str(found["last_commit_id"])))

    def requests(self, head: str | None = None) -> list[Request]:
        own = {"source_branch": head} if head else {}
        found = self._ask("GET", f"{self.repo}/merge_requests", state="opened", per_page=100, **own)
        return self._found(lambda: [r for r in map(self._request, found) if head in (None, r.branch)])

    def _request(self, found: Any) -> Request:
        return Request(f"!{int(found['iid'])}", self._link(found["web_url"]), str(found["source_branch"]))

    def _branch(self, head: str, commit: str) -> None:
        where = f"{self.repo}/repository/branches"
        try:
            self._ask("GET", f"{where}/{quote(head, safe='')}")
        except ForgeError as e:
            if e.kind != "missing":
                raise
            self._ask("POST", where, {"branch": head, "ref": commit})

    def _write(self, head: str, path: str, data: bytes, version: str | None, message: str) -> None:
        how = {"action": "update", "last_commit_id": version} if version else {"action": "create"}
        self._ask("POST", f"{self.repo}/repository/commits", {"branch": head, "commit_message": message, "actions": [
            {**how, "file_path": path, "content": base64.b64encode(data).decode(), "encoding": "base64"}]})

    def _open(self, head: str, main: Main, title: str, body: str) -> Request:
        made = self._ask("POST", f"{self.repo}/merge_requests", {"title": title, "description": body, "source_branch": head,
                                                                 "target_branch": main.branch, "remove_source_branch": True})
        return self._found(lambda: self._request(made))


def forge(target: Target) -> Forge:
    return (GitLab if target.service == GITLAB else GitHub)(target)


def warning(target: Target) -> str | None:
    """What the person who starts the board should know of the repository; None: nothing."""
    try:
        main = forge(target).main()
    except ForgeError as e:
        return f"proposals may not work: {e}"
    if main.protected:
        return None
    return (f"the branch {main.branch} of {target.repository} is not known to be protected: this token may be able to write to it directly. "
            "Protect it and ask for a review (docs: how-to/propose.md)")
