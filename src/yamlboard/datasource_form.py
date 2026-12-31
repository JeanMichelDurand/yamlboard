"""The *Datasources* dialog of ``yamlboard run --edit``, and *Add a connection* in ``yamlboard dev``: the datasources of
the file, a test of each, and a form that adds one (``connections``, ``dev_datasources``).

A connection test tells what answers on the network, so nobody but the author gets one: ``Target.allowed`` is asked again
before the form is drawn, before a test and before a save. No password is asked for, shown or written. An entry that is
in the file is never changed.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

from yamlboard import board, connections, dev_datasources, editing
from yamlboard.connections import FILE, KINDS, NONE, VARIABLE, Wrong
from yamlboard.engine import check_connection, read_datasources, shown_url
from yamlboard.i18n import known, tr
from yamlboard.schema import DATASOURCES_FILE

OPEN = "yb:datasources"  # the dialog is open: drawn on every run of the page, for one that refreshes must not close it
SAVED = "yb:datasources_saved"
K = "yb:ds:"  # the form's keys
NAME, SECRET_FILE = "warehouse", "/run/secrets/warehouse"  # examples, as they are written in the file


@dataclass(frozen=True)
class Target:
    """The file the form adds to, and how."""

    path: Path
    allowed: Callable[[], bool]
    add: Callable[[dev_datasources.Change], None]
    writes: bool = True  # False: the line is shown, to copy
    done: Callable[[str, str], None] = lambda name, url: None  # after a save, with the datasource's name and URL


def _board() -> Target:
    folder = editing.root() or Path()
    path = Path(os.environ.get("YAMLBOARD_DATASOURCES") or folder / DATASOURCES_FILE).resolve()

    def add(change: dev_datasources.Change) -> None:
        old, version = editing.read(path) if path.exists() else ("", None)
        editing.save(path, old + dev_datasources.appended(old, change.line), version)

    def done(name: str, url: str) -> None:
        board.read_again()  # the reports that were waiting for it load now

    return Target(path, editing.enabled, add, path.is_relative_to(folder) and path.suffix in editing.SUFFIXES, done)


def button(slot: object) -> None:
    """On the board, where it edits its files. ``--edit`` listens on this machine only and refuses a folder with access
    rules, so no reader comes here; a board that only proposes changes must not offer it."""
    slot.button(tr("Datasources"), icon=":material/database:", key="yb:datasources_open", width="stretch",
                on_click=start, help=tr("The databases the reports read: test one, add one"))


def start() -> None:
    """Open the dialog on an empty form, on the page's next run."""
    for key in [k for k in st.session_state if str(k).startswith(K)]:
        del st.session_state[key]
    st.session_state[OPEN] = True


def show(target: Callable[[], Target] | None = None) -> None:
    """The dialog, while it is open. ``target``: the file it adds to; None: the board's."""
    state = st.session_state
    if name := state.pop(SAVED, None):
        st.toast(tr("Datasource {name} added", name=name), icon=":material/check_circle:")
    if not state.get(OPEN):
        return
    to = (target or _board)()
    if not to.allowed():
        del state[OPEN]
        return
    st.dialog(tr("Datasources"), width="large", on_dismiss=lambda: state.pop(OPEN, None))(_content)(to)


def _content(target: Target) -> None:
    if not target.allowed():
        st.rerun(scope="app")
    st.caption(tr("Kept in `{file}`. No password is asked for here, or written there.", file=target.path))
    listed = _list(target)
    if listed is None:
        return
    st.subheader(tr("Add a datasource"), anchor=False)
    _form(target)


def _list(target: Target) -> bool | None:
    """The datasources of the file, each with its test; None: the file cannot be read, so nothing is added to it."""
    if not target.path.exists():
        st.caption(tr("No datasource yet: the file is made with the first one."))
        return True
    try:
        entries = read_datasources(target.path)[0]
    except ValueError as e:
        st.error(tr("`{file}` cannot be read: {why}. Correct it first.", file=target.path.name, why=dev_datasources.unreadable(e)),
                 icon=":material/error:")
        return None
    for i, (name, url) in enumerate(entries.items()):
        with st.container(border=True, horizontal=True, vertical_alignment="center"):
            if not isinstance(url, str):
                st.markdown(f"**{name}**", width="stretch")
                st.caption(tr("An API: not tested here"), width="content")
                continue
            st.markdown(f"**{name}** · {connections.kind_of(url)}  \n`{shown_url(url)}`", width="stretch")
            asked = st.button(tr("Test {name}", name=name), key=f"{K}test:{i}")
        if asked:
            _test(target, url)
    return True


def _test(target: Target, url: str) -> None:
    if not target.allowed():
        st.rerun(scope="app")
    with st.spinner(tr("Connecting…")):
        why = check_connection(url)
    if why is None:
        st.success(tr("The database answered."), icon=":material/check_circle:")
    else:
        st.error(tr("No connection: {why}", why=why), icon=":material/link_off:")


def _form(target: Target) -> None:
    state = st.session_state
    row = st.container(horizontal=True)
    kind = connections.BY_NAME[row.selectbox(tr("Database"), [k.name for k in KINDS], key=K + "kind", width=260)]
    name = row.text_input(tr("Name") + " *", key=K + "name", placeholder=NAME, width=260,
                          help=tr("What a report writes after `datasource:`")).strip()
    install = connections.missing_driver(kind)
    if install and getattr(sys, "frozen", False):  # the standalone executable has no pip
        st.warning(tr("The driver of {database} is not in this executable: use yamlboard's Python package, with its extra `{extra}`. "
                      "You can already save this datasource, not test it.", database=kind.name, extra=kind.extra), icon=":material/extension_off:")
    elif install:
        st.warning(tr("The driver of {database} is not installed: `{command}`, then start again. You can already save this "
                      "datasource, not test it.", database=kind.name, command=install), icon=":material/extension_off:")
    values = {}
    grid = st.container(horizontal=True)
    for f in kind.fields:
        key = f"{K}{kind.name}:{f.key}"
        label = known(f.label) + (" *" if f.required else "")
        about = known(f.help) if f.help else None
        if f.options:
            values[f.key] = grid.selectbox(label, f.options, key=key, width=260, help=about,
                                           format_func=lambda o: o or tr("Default"))
        else:
            state.setdefault(key, f.default)
            values[f.key] = grid.text_input(label, key=key, placeholder=f.example, width=260, help=about)
    secret, ready = _secret(kind, name) if kind.secret else ("", True)
    test, save = _asked(target, bool(install))
    if not (test or save):
        return
    if not target.allowed():
        st.rerun(scope="app")
    try:
        if save and not name:
            raise Wrong(tr("{field}: to fill in.", field=tr("Name")))
        url = connections.url_of(kind, values, connections.reference(*secret) if kind.secret else "")
    except Wrong as e:
        st.error(str(e), icon=":material/error:")
        return
    if test:
        if ready:
            _test(target, url)
        else:
            st.info(tr("The password is not set yet: see above."), icon=":material/key_off:")
        return
    _save(target, name, url)


def _asked(target: Target, no_driver: bool) -> tuple[bool, bool]:
    row = st.container(horizontal=True, vertical_alignment="center")
    test = row.button(tr("Test the connection"), icon=":material/cable:", key=K + "test", disabled=no_driver)
    save = row.button(tr("Save") if target.writes else tr("Show the line to add"), icon=":material/save:", type="primary", key=K + "save")
    return test, save


def _secret(kind: connections.Kind, name: str) -> tuple[tuple[str, str], bool]:
    """Where the password is, and whether it has a value here."""
    state, what = st.session_state, known(kind.secret)
    names = {VARIABLE: tr("In an environment variable"), FILE: tr("In a file"), NONE: tr("There is none")}
    # A token is always needed
    where = st.radio(what, [VARIABLE, FILE] if kind.login else [VARIABLE, FILE, NONE], format_func=names.get, horizontal=True, key=K + "where")
    if where == NONE:
        return (NONE, ""), True
    if where == VARIABLE:
        proposed = connections.variable_for(name, kind)
        if state.get(K + "variable") in (None, "", state.get(K + "proposed")):  # it follows the name until it is changed
            state[K + "variable"] = proposed
        state[K + "proposed"] = proposed
        given = st.text_input(tr("Name of the variable"), key=K + "variable", width=400, help=tr("Its name, never the password"))
    else:
        given = st.text_input(tr("Path of the file"), key=K + "file", placeholder=SECRET_FILE, width=400,
                              help=tr("A file that holds the password and nothing else, on the machine that runs the board"))
    try:
        reference = connections.reference(where, given)
    except Wrong as e:
        if given:
            st.caption(f":red[{e}]")
        return (where, given), False
    if connections.is_set(reference):
        st.caption(tr(":material/check: Set. Its value is not shown."))
        return (where, given), True
    if where == VARIABLE:
        st.caption(tr(":material/key_off: Not set. Stop yamlboard, type this line with your password, then start it again from the same "
                      "window. In the password, write `%40` for `@`, `%2F` for `/`, `%3A` for `:` and `%25` for `%`."))
        st.code(f"$env:{given} = 'password'" if os.name == "nt" else f"export {given}='password'", language=None)
        st.caption(tr("Or choose *In a file*: it needs no restart, and the password is written there as it is."))
    else:
        st.caption(tr(":material/key_off: Not found, empty, or not readable. Write the password in that file, as it is: no restart is needed."))
    return (where, given), False


def _save(target: Target, name: str, url: str) -> None:
    try:
        change = dev_datasources.plan(target.path, name, url)
        if change.line is None:
            st.info(tr("This connection is already there: {name}.", name=change.name), icon=":material/info:")
            return
        if change.name != name:
            st.error(tr("{name} is already another datasource, which is not changed: give this one another name.", name=name),
                     icon=":material/error:")
            return
        if not target.writes:
            st.info(tr("The board does not write outside the reports folder. Add this line to `{file}`:", file=target.path),
                    icon=":material/content_copy:")
            st.code(change.line, language="yaml")
            return
        target.add(change)
    except (ValueError, OSError) as e:
        st.error(tr("Not saved: {why}", why=dev_datasources.unreadable(e)), icon=":material/error:")
        return
    target.done(name, url)
    st.session_state[SAVED] = name
    st.session_state.pop(OPEN, None)
    st.rerun()
