"""Session state shared by the dev app's pages: the source (a database or a file), the SQL under test, the
report YAML.

Widget state is dropped when its page is not shown, so the SQL and the YAML live under plain keys; their
editors take a versioned key, bumped when another page replaces the text.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

import streamlit as st
from sqlalchemy import make_url, text

from yamlboard import engine, files
from yamlboard.discover import to_url
from yamlboard.engine import dialect_of, engine_for, error_text, sql_text
from yamlboard.schema import DATASOURCES_FILE, FieldType, Report


def init(conn: str, yaml_text: str = "", yaml_path: str = "") -> None:
    defaults = {
        "conn": conn, "url": None, "conn_error": None, "file": None, "file_path": "", "file_format": "auto",
        "dev_sql": "", "sql_version": 0, "bind_types": {}, "tested_params": {}, "preview": None,
        "yaml_text": yaml_text, "yaml_version": 0, "yaml_path": yaml_path,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def connect(conn: str) -> None:
    """Open ``conn`` and run its database's ``ping_sql``; on failure keep the previous connection and record the error."""
    try:
        url = to_url(conn)
        engine = engine_for(url)
        with engine.connect() as con:
            con.execute(text(dialect_of(engine).ping_sql()))
    except Exception as e:  # noqa: BLE001 — any driver, any cause: shown to the developer
        st.session_state.conn_error = error_text(e)
        return
    st.session_state.url, st.session_state.conn_error, st.session_state.file = url, None, None
    st.session_state.preview = None


def source_urls(report: Report) -> dict[str, str]:
    """The URLs of the report's ``sources``, from the file ``yamlboard dev`` was given or found (``cli._dev``)."""
    path = os.environ.get("YAMLBOARD_DEV_DATASOURCES")
    if not path:
        raise ValueError(f"This report names its datasources: start `yamlboard dev` with `--datasources FILE`, or with "
                         f"`--yaml` on a file that has a `{DATASOURCES_FILE}` beside it or above.")
    try:
        return engine.source_urls(report, engine.read_datasources(path)[0])
    except OSError as e:
        raise ValueError(f"{path}: {e.strerror or e}") from None


def open_file(path: str, fmt: str = "auto") -> None:
    """Make a file the source, read by an in-memory DuckDB; on failure keep the previous source and record why.

    ``fmt`` is a ``files.Format`` value, or ``auto`` to guess it from the extension.
    """
    try:
        full = files.resolve(path)
        kind = files.guess_format(full) if fmt == "auto" else files.Format(fmt)
        # A CSV file's dialect, found once: every statement would sniff it again. Pinned only if it reads the
        # file; else its encoding and decimal separator stay, DuckDB finding the rest.
        csv = sniffed(full) if kind is files.Format.CSV else None
        pinned = bool(csv) and _reads(full, kind, csv)
        if not pinned:
            csv = files.unpinned(csv)
        if kind is not files.Format.LOG and not pinned:  # read the header now: a bad file fails here, not on every page
            with engine_for(files.MEMORY_URL).connect() as con:
                con.execute(sql_text(f"DESCRIBE {files.select_sql(full, kind, csv)}"))
    except Exception as e:  # noqa: BLE001 — a missing file, a bad format: shown to the developer
        st.session_state.conn_error = error_text(e)
        return
    st.session_state.url, st.session_state.conn_error = files.MEMORY_URL, None
    st.session_state.file = {"path": full, "format": kind, "csv": csv}
    st.session_state.preview = None


def sniffed(path: str) -> dict | None:
    """A CSV file's ``read_csv`` options (``files.dialect``); None where DuckDB cannot sniff it alone, and the
    file is read as before, sniffed on every statement."""
    def one_row(sql: str) -> dict:
        with engine_for(files.MEMORY_URL).connect() as con:  # one a statement: a failed sniff leaves nothing behind
            return dict(con.execute(sql_text(sql)).mappings().one())

    try:
        return files.drive(files.dialect(path), one_row)
    except Exception:  # noqa: BLE001 — whatever stops it, the plain read decides and reports its own error
        return None


def _reads(path: str, kind: files.Format, csv: dict) -> bool:
    try:
        with engine_for(files.MEMORY_URL).connect() as con:
            con.execute(sql_text(f"DESCRIBE {files.select_sql(path, kind, csv)}"))
    except Exception:  # noqa: BLE001 — the plain read below decides, and reports its own error
        return False
    return True


def masked(url: str) -> str:
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001 — never show a password, whatever the URL
        return url.split("@")[-1]


def set_sql(sql: str, bind_types: Mapping[str, FieldType] | None = None) -> None:
    st.session_state.dev_sql = sql
    st.session_state.sql_version += 1
    st.session_state.bind_types.update(bind_types or {})
    st.session_state.preview = None


def set_yaml(yaml_text: str) -> None:
    st.session_state.yaml_text = yaml_text
    st.session_state.yaml_version += 1


def page(name: str) -> str:
    """A page path for ``st.switch_page``, relative to ``dev.py``."""
    return f"dev_pages/{name}.py"
