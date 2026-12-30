"""Post ``yamlboard changes`` as one comment of the pull or merge request that a CI job runs for, and bring it up to date.

The only comment changed is one with ``changes.MARK`` first **and** written by the same account: anybody can write the mark.
Standard library only, over ``forge``'s requests.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

from yamlboard import forge
from yamlboard.changes import MARK
from yamlboard.forge import ForgeError, Target

TOKEN = "YAMLBOARD_COMMENT_TOKEN"
PAGES = 10  # of a hundred comments each
BOT = "github-actions[bot]"  # who writes with the job's own token


def _github() -> tuple[forge.Forge, str]:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        number = int(json.load(f)["pull_request"]["number"])
    repository = os.environ["GITHUB_REPOSITORY"]
    target = Target(forge.GITHUB, f"{os.environ['GITHUB_SERVER_URL']}/{repository}", os.environ["GITHUB_API_URL"], repository)
    return forge.GitHub(target, TOKEN if os.environ.get(TOKEN) else "GITHUB_TOKEN"), str(number)


def _gitlab() -> tuple[forge.Forge, str]:
    target = Target(forge.GITLAB, os.environ["CI_PROJECT_URL"], os.environ["CI_API_V4_URL"], os.environ["CI_PROJECT_ID"])
    return forge.GitLab(target, TOKEN), str(int(os.environ["CI_MERGE_REQUEST_IID"]))


def _me(service: forge.Forge, key: str) -> str:
    try:
        return str(service._ask("GET", "/user")[key])
    except ForgeError as e:
        if e.kind == "refused" and service.target.service == forge.GITHUB:  # the job's token is no user
            return BOT
        raise


def _mine(service: forge.Forge, where: str, author: Callable[[Any], str], me: str) -> str | None:
    for page in range(1, PAGES + 1):
        found = service._ask("GET", where, per_page=100, page=page)
        for c in found:
            if str(c["body"]).startswith(MARK) and author(c) == me:
                return str(int(c["id"]))
        if len(found) < 100:
            return None
    return None


def post(text: str) -> str:
    """Post ``text``, or put it in the comment posted before; what was done. Empty: nothing changes, which only a comment that is there
    says. ``ForgeError``: it cannot be posted."""
    try:
        service, number = _gitlab() if os.environ.get("GITLAB_CI") else _github()
    except (KeyError, TypeError, ValueError, OSError):
        raise ForgeError("other", "this is not the CI job of a pull request or a merge request") from None
    if service.target.service == forge.GITLAB:
        where, one, how = f"{service.repo}/merge_requests/{number}/notes", f"{service.repo}/merge_requests/{number}/notes/", "PUT"
        me, author = _me(service, "username"), lambda c: str(c["author"]["username"])
    else:
        where, one, how = f"{service.repo}/issues/{number}/comments", f"{service.repo}/issues/comments/", "PATCH"
        me, author = _me(service, "login"), lambda c: str((c["user"] or {}).get("login"))
    mine = service._found(lambda: _mine(service, where, author, me))
    if mine is None and not text:
        return "nothing to say"
    body = {"body": text or f"{MARK}\nNothing changes in the reports any more.\n"}
    if mine is None:
        service._ask("POST", where, body)
        return "comment posted"
    service._ask(how, one + mine, body)
    return "comment brought up to date"
