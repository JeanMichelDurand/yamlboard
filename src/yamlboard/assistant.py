"""``yamlboard assistant [FOLDER] --for TOOL``: the instructions that teach an AI assistant to use yamlboard, written where the
assistant looks for them.

One text for all of them, ``skills/yamlboard``, in the Agent Skills format (https://agentskills.io/specification): the
tools differ only by the folder they read. ``docs/how-to/ai-assistants.md`` says how each folder is known.

A file changed since yamlboard wrote it is kept. ``RECORD``, beside the files, holds the digest of each one as it was written:
that tells a file its owner changed from one an older yamlboard wrote, which is updated. An AGENTS.md or a CLAUDE.md is
never read nor written.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

NAME = "yamlboard"
SOURCE = Path(__file__).parent / "skills" / NAME
RECORD = ".yamlboard.json"

# Where each tool reads the skills of a project, from the folder it is started in.
TOOLS = {
    "claude": ".claude/skills",
    "codex": ".agents/skills",
    "copilot": ".github/skills",
    "kiro": ".kiro/skills",
    "coco": ".cortex/skills",                       # Snowflake CoCo (Cortex Code), its command line
    "coco-workspace": ".snowflake/cortex/skills",   # CoCo in a Snowsight workspace, and CoCo Desktop
    "genie": ".assistant/skills",                   # Databricks Genie Code: a workspace folder, not a repository's
}
NOTES = {
    "coco-workspace": "CoCo in Snowsight reads this folder in a workspace: upload it there if this is your own machine.",
    "genie": "Genie Code reads .assistant/ in the Databricks workspace, in /Workspace for everyone or in /Users/<name> for one "
             "person: upload it there if this is your own machine.",
}


def files() -> dict[str, str]:
    """The skill's files, by their path in its folder."""
    return {p.relative_to(SOURCE).as_posix(): p.read_text(encoding="utf-8") for p in sorted(SOURCE.rglob("*.md"))}


def digest(text: str) -> str:
    """Line ends aside: git may write a checkout's with CRLF."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _targets(root: Path, tools: Sequence[str]) -> list[Path]:
    return [root / TOOLS[t] / NAME for t in dict.fromkeys(tools)]


def blocked(root: Path, tools: Sequence[str]) -> list[str]:
    """What is in the place of a folder to make, and is none."""
    folders = {p for target in _targets(root, tools) for name in files() for p in (target / name).parents}
    return sorted(str(p) for p in folders if os.path.lexists(p) and not p.is_dir())


def _recorded(target: Path) -> dict[str, str]:
    """The digests written by the last run; none when the record is missing or is not one: every file then counts as
    changed, and is kept."""
    try:
        data = json.loads((target / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    held = data.get("files") if isinstance(data, dict) else None
    return {k: v for k, v in held.items() if isinstance(v, str)} if isinstance(held, dict) else {}


def _now(path: Path) -> str | None:
    """The digest of a file as it is; None for what is no readable text file, or is a link, never written through."""
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return digest(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def _put(path: Path, text: str) -> None:
    """The whole file or none of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".yamlboard-")
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(temp, 0o644)  # mkstemp's is the owner's alone: a teammate or a container reads it too
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def install(target: Path) -> list[tuple[str, Path]]:
    """Write the skill into ``target``; what was done of each file: ``wrote``, ``updated``, ``same`` or ``kept``."""
    before, after, done = _recorded(target), {}, []
    for name, text in files().items():
        path, new = target / name, digest(text)
        now = _now(path)
        if not os.path.lexists(path):
            what = "wrote"
        elif now == new:
            what = "same"
        else:
            what = "updated" if now is not None and now == before.get(name) else "kept"
        if what in ("wrote", "updated"):
            _put(path, text)
        if what != "kept":
            after[name] = new
        elif name in before:
            after[name] = before[name]
        done.append((what, path))
    if after != before:
        _put(target / RECORD, json.dumps({"about": "Written by yamlboard assistant: what it wrote, to keep what you change",
                                          "files": after}, indent=2) + "\n")
    return done


def write(root: Path, tools: Sequence[str]) -> int:
    """Install the skill for each of ``tools`` under ``root``, and say so."""
    from yamlboard.init_cmd import _say

    if wrong := blocked(root, tools):
        for path in wrong:
            _say(f"not a folder  {path}", sys.stderr)
        _say("yamlboard assistant: nothing written", sys.stderr)
        return 1
    kept = False
    for target in _targets(root, tools):
        try:
            done = install(target)
        except OSError as e:
            _say(f"yamlboard assistant: {e}", sys.stderr)
            return 1
        for what, path in done:
            _say(f"{what:<7} {path}")
            kept = kept or what == "kept"
    if kept:
        _say("\nkept: changed since yamlboard wrote it, or not its own. To take yamlboard's text, move the file away and run this again.")
    for tool in dict.fromkeys(tools):
        if tool in NOTES:
            _say(f"\n{NOTES[tool]}")
    return 0


def main(folder: str, tools: Sequence[str]) -> int:
    root = Path(folder)
    if not root.is_dir():  # a misspelt folder would hide the instructions where no assistant looks
        print(f"yamlboard assistant: {folder} is not a folder", file=sys.stderr)
        return 1
    code = write(root, tools)
    if not code:
        print("\nCommit the files, so that your team has them. Then ask your assistant for a report.")
    return code
