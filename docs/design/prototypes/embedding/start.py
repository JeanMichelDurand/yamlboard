"""PROTOTYPE: start the board and the Angular host on this machine, everything they write under one work folder.

    uv run python docs/design/prototypes/embedding/start.py WORK_DIR

Then open http://portal.localhost:4200/login?as=ana (Chrome resolves *.localhost). Keys are made at each start, in
WORK_DIR, never in the repository. The Angular build needs npm and its registry, once.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def prepare(work: Path, portal: str, board: str) -> Path:
    """The example of row-level security, a report behind a right, a dashboard, and the board's list of hosts."""
    reports = work / "reports"
    shutil.copytree(ROOT / "examples" / "rls", reports, dirs_exist_ok=True)
    margins = (reports / "regional_sales.yml").read_text(encoding="utf-8")
    margins = margins.replace("id: regional_sales", "id: margins\nrights: [finance]").replace(
        "title: Regional sales", "title: Margins")
    (reports / "margins.yml").write_text(margins, encoding="utf-8")
    with (reports / "access.yml").open("a", encoding="utf-8") as f:
        f.write("\nrights:\n  finance:\n    emails: [bob@example.com]\n")
    (reports / "dashboards").mkdir(exist_ok=True)
    (reports / "dashboards" / "regional.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "Regional", "grid": {"columns": 2, "height": 300},
        "cells": [{"report": "regional_sales", "title": "My regions"},
                  {"report": "margins", "title": "Margins"}]}), encoding="utf-8")
    config = work / "embed.json"
    config.write_text(json.dumps({
        "issuer": portal, "audience": board, "origins": [portal], "keys": str(work / "host-keys.json"),
        "domains": ["example.com", "elsewhere.example"]}), encoding="utf-8")
    return config


def build(web: Path) -> None:
    """The Angular page, compiled once in ``web``."""
    shutil.copytree(HERE / "angular", web, dirs_exist_ok=True)
    if not (web / "node_modules").is_dir():
        subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=web, check=True)
    subprocess.run(["node_modules/.bin/esbuild", "main.ts", "--bundle", "--format=esm", "--outfile=main.js",
                    "--log-level=warning"], cwd=web, check=True)


def start(work: Path, web: Path, portal: str, board: str, lifetime: int = 300) -> list[subprocess.Popen[bytes]]:
    work.mkdir(parents=True, exist_ok=True)
    config = prepare(work, portal, board)
    (work / "logs").mkdir(exist_ok=True)
    env = {**os.environ, "EMBED_CONFIG": str(config), "EMBED_WEB": str(web), "EMBED_LIFETIME": str(lifetime),
           "EMBED_HOST_PORT": portal.rpartition(":")[2], "EMBED_CHECK": "1",
           "YAMLBOARD_REPORTS": str(work / "reports"), "YAMLBOARD_LOG_DIR": str(work / "logs"),
           "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"}
    streamlit = [sys.executable, "-m", "streamlit", "run", str(HERE / "serve.py"), "--server.headless=true",
                 "--server.address=127.0.0.1", f"--server.port={board.rpartition(':')[2]}"]
    out = [(work / f"{name}.out").open("wb") for name in ("host", "board")]
    return [subprocess.Popen([sys.executable, str(HERE / "host.py")], env=env, stdout=out[0], stderr=out[0]),
            subprocess.Popen(streamlit, env=env, cwd=work, stdout=out[1], stderr=out[1])]


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    build(folder / "web")
    running = start(folder, folder / "web", "http://portal.localhost:4200",
                    "http://board.localhost:8601")
    try:
        for p in running:
            p.wait()
    except KeyboardInterrupt:
        for p in running:
            p.terminate()
