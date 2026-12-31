"""A small GitHub and GitLab on this machine, for the proposals' tests: the calls ``forge.py`` makes, as the services' documentation
describes them (read on 2026-12-30). It keeps files per branch, and what was asked. Run alone, it serves a folder:
``python tests/fake_forge.py PORT FOLDER [PREFIX]``."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

TOKEN = "tok_secret_123"


def sha(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


class FakeForge:
    def __init__(self, files: dict[str, bytes], port: int = 0, private: bool = True, protected: bool = True):
        self.commits: dict[str, dict[str, bytes]] = {}
        self.branches: dict[str, str] = {}
        self.private, self.protected, self.token = private, protected, TOKEN
        self.asked: list[tuple[str, str]] = []
        self.requests: list[dict] = []
        self.messages: list[str] = []
        self.fails: list[tuple[str, str, int, dict, bool]] = []  # method, part of the path, status, headers, done all the same
        self.push("main", files)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _any(self):
                fake.handle(self)
            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _any

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def push(self, branch: str, files: dict[str, bytes]) -> str:
        """``files`` on ``branch``, over what it has."""
        now = {**self.commits.get(self.branches.get(branch, ""), {}), **files}
        commit = sha(repr((len(self.commits), sorted(now.items()))).encode())
        self.commits[commit] = now
        self.branches[branch] = commit
        return commit

    def files(self, ref: str) -> dict[str, bytes] | None:
        return self.commits.get(self.branches.get(ref, ref))

    def fail(self, method: str, part: str, status: int, headers: dict | None = None, done: bool = False):
        """The next such call is answered so; ``done``: after it did its work, as when an answer is lost."""
        self.fails.append((method, part, status, headers or {}, done))

    def handle(self, h):
        body = json.loads(h.rfile.read(int(h.headers.get("Content-Length") or 0)) or "null")
        parts = urlsplit(h.path)
        path, query = unquote(parts.path), {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.asked.append((h.command, path))
        failing = next((f for f in self.fails if f[0] == h.command and f[1] in path), None)
        if failing:
            self.fails.remove(failing)
        if self.token not in (h.headers.get("Authorization", "").removeprefix("Bearer "), h.headers.get("PRIVATE-TOKEN")):
            status, answer = 401, {"message": f"Bad credentials {h.headers.get('Authorization')}"}
        elif failing and not failing[4]:
            status, answer = failing[2], {"message": f"said by the service: {h.headers.get('Authorization') or h.headers.get('PRIVATE-TOKEN')}"}
        else:
            api = path.removeprefix("/api")
            status, answer = (self.github if api.startswith("/v3") else self.gitlab)(h.command, api[3:], query, body)
            if failing:
                status, answer = failing[2], {}
        data = json.dumps(answer).encode()
        h.send_response(status)
        for k, v in (failing[3] if failing else {}).items():
            h.send_header(k, v)
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _file(self, files, name):
        data = files[name]
        return {"type": "file", "path": name, "file_path": name, "size": len(data), "encoding": "base64", "sha": sha(data),
                "last_commit_id": sha(data), "content": base64.encodebytes(data).decode()}

    def _request(self, head, base, title, text):
        n = len(self.requests) + 1
        made = {"number": n, "iid": n, "title": title, "body": text, "head": {"ref": head}, "source_branch": head, "base": base,
                "html_url": f"{self.url}/acme/bi/pull/{n}", "web_url": f"{self.url}/acme/bi/-/merge_requests/{n}"}
        self.requests.append(made)
        return made

    def github(self, method, path, query, body):
        repo = "/repos/acme/bi"
        if not path.startswith(repo):
            return 404, {}
        rest = path[len(repo):]
        if (method, rest) == ("GET", ""):
            return 200, {"default_branch": "main", "private": self.private}
        if method == "GET" and rest.startswith("/branches/"):
            name = rest[len("/branches/"):]
            return (200, {"commit": {"sha": self.branches[name]}, "protected": self.protected and name == "main"}) if name in self.branches else (404, {})
        if rest.startswith("/contents/"):
            name = rest[len("/contents/"):]
            if method == "GET":
                files = self.files(query["ref"])
                return (200, self._file(files, name)) if files and name in files else (404, {})
            branch = body.get("branch", "main")  # as GitHub: the default branch when none is given
            if (sha(self.files(branch)[name]) if name in self.files(branch) else None) != body.get("sha"):
                return 409, {}
            self.messages.append(body["message"])
            return 200, {"commit": {"sha": self.push(branch, {name: base64.b64decode(body["content"])})}}
        if (method, rest) == ("POST", "/git/refs"):
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.branches or body["sha"] not in self.commits:
                return 422, {}
            self.branches[name] = body["sha"]
            return 201, {}
        if (method, rest) == ("GET", "/pulls"):
            head = query.get("head", "").partition(":")[2]
            return 200, [r for r in reversed(self.requests) if not head or r["source_branch"] == head]
        if (method, rest) == ("POST", "/pulls"):
            if any(r["source_branch"] == body["head"] for r in self.requests):
                return 422, {}
            return 201, self._request(body["head"], body["base"], body["title"], body["body"])
        return 404, {}

    def gitlab(self, method, path, query, body):
        repo = "/projects/acme/bi"
        if not path.startswith(repo):
            return 404, {}
        rest = path[len(repo):]
        if (method, rest) == ("GET", ""):
            return 200, {"default_branch": "main", "visibility": "private" if self.private else "public"}
        if method == "GET" and rest.startswith("/repository/branches/"):
            name = rest[len("/repository/branches/"):]
            shut = self.protected and name == "main"
            return (200, {"commit": {"id": self.branches[name]}, "protected": shut, "can_push": not shut}) if name in self.branches else (404, {})
        if (method, rest) == ("POST", "/repository/branches"):
            if body["branch"] in self.branches or body["ref"] not in self.commits:
                return 400, {}
            self.branches[body["branch"]] = body["ref"]
            return 201, {}
        if method == "GET" and rest.startswith("/repository/files/"):
            name, files = rest[len("/repository/files/"):], self.files(query["ref"])
            return (200, self._file(files, name)) if files and name in files else (404, {})
        if (method, rest) == ("POST", "/repository/commits"):
            action, = body["actions"]
            there = self.files(body["branch"]).get(action["file_path"])
            if (action["action"] == "create") != (there is None) or there is not None and sha(there) != action["last_commit_id"]:
                return 400, {}
            self.messages.append(body["commit_message"])
            return 201, {"id": self.push(body["branch"], {action["file_path"]: base64.b64decode(action["content"])})}
        if (method, rest) == ("GET", "/merge_requests"):
            head = query.get("source_branch")
            return 200, [r for r in reversed(self.requests) if not head or r["source_branch"] == head]
        if (method, rest) == ("POST", "/merge_requests"):
            if any(r["source_branch"] == body["source_branch"] for r in self.requests):
                return 409, {}
            return 201, self._request(body["source_branch"], body["target_branch"], body["title"], body["description"])
        return 404, {}


if __name__ == "__main__":
    import sys
    from pathlib import Path

    port, folder, *prefix = sys.argv[1:]
    top = Path(folder)
    served = FakeForge({"/".join([*prefix, p.relative_to(top).as_posix()]): p.read_bytes() for p in [*top.rglob("*.yml"), *top.rglob("*.json")]}, int(port))
    print(served.url, flush=True)
    threading.Event().wait()
