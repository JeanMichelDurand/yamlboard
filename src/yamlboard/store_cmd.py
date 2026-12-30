"""``yamlboard store upgrade | status | downgrade | purge | forget``, and ``--store`` on ``yamlboard run``
(docs/how-to/storage.md).

Exit codes of ``yamlboard store``: 0 done; 1 the database does not answer, or refused; 2 a mistake in the command, or
something to delete and no ``--yes``.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import TYPE_CHECKING, Any

from yamlboard import logs, store

if TYPE_CHECKING:
    from yamlboard.store_pg import PostgresStore

URL_HELP = ("the storage's PostgreSQL address, postgresql+psycopg://user:${PASSWORD}@host:5432/database "
            "(default: $YAMLBOARD_STORE)")
EMPTY = "the storage has no tables yet: nothing is kept"


def _days(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 36500:
        raise argparse.ArgumentTypeError("a number of days, from 1 to 36500")
    return value


def add_options(p: argparse.ArgumentParser) -> None:
    """The storage's options of ``yamlboard run``."""
    p.add_argument("--store", metavar="URL", help=URL_HELP + ". The tables are made; the board does not use them yet")
    _keep_option(p)


def _keep_option(p: argparse.ArgumentParser) -> None:
    p.add_argument("--store-keep", type=_days, metavar="DAYS", help="the storage forgets who has not opened the board "
                   f"for DAYS (default: $YAMLBOARD_STORE_KEEP, else {store.KEEP_DAYS})")


def add_parser(sub: Any) -> None:
    p = sub.add_parser("store", help="the storage's tables: upgrade, status, downgrade, purge, forget (exit codes in "
                       "yamlboard.store_cmd)")
    actions = p.add_subparsers(dest="action", required=True)

    def action(name: str, help: str) -> argparse.ArgumentParser:
        a = actions.add_parser(name, help=help)
        a.add_argument("--store", metavar="URL", help=URL_HELP)
        return a

    action("upgrade", "make the tables, or bring them to this yamlboard's version")
    action("status", "the tables' version, and what they hold")
    a = action("downgrade", "undo the upgrades after version N, before going back to an older yamlboard")
    a.add_argument("--to", type=int, required=True, metavar="N", help="0 deletes every table")
    a.add_argument("--yes", action="store_true", help="do it: without it, say what would be deleted")
    _keep_option(action("purge", "forget now who has not opened the board for long"))
    a = action("forget", "delete what is kept for one person")
    a.add_argument("--email", required=True, metavar="ADDRESS", help="the address they last signed in with")
    a.add_argument("--shared-too", action="store_true", help="their shared dashboards too: else they stay, without an "
                   "owner, for the admins")
    a.add_argument("--yes", action="store_true", help="do it: without it, say who would be deleted")


def _quiet() -> None:
    """The command prints what went wrong: the store's own log record would say it twice on the console."""
    logging.getLogger(logs.LOGGER).addHandler(logging.NullHandler())


def _keep(args: argparse.Namespace, env: Any) -> int:
    """Days: the option, else the variable, else the default."""
    if args.store_keep is not None:
        return args.store_keep
    given = env.get("YAMLBOARD_STORE_KEEP", "").strip()
    try:
        return _days(given) if given else store.KEEP_DAYS
    except (ValueError, argparse.ArgumentTypeError):
        raise ValueError(f"YAMLBOARD_STORE_KEEP: {given!r} is not a number of days, from 1 to 36500") from None


def at_start(args: argparse.Namespace, env: dict[str, str]) -> int:
    """``yamlboard run``: check the store it was given, make its tables, and pass it on to the board in ``env``. 2 for
    a mistake in the command; a store that does not answer is a warning, as the board runs without it."""
    url = (args.store if args.store is not None else env.get("YAMLBOARD_STORE", "")).strip()
    env.pop("YAMLBOARD_STORE", None)
    if not url:
        env.pop("YAMLBOARD_STORE_KEEP", None)
        if args.store is None and args.store_keep is None:
            return 0
        return _say("--store is empty" if args.store is not None else "--store-keep goes with --store", 2)
    if not args.reports:
        return _say("--store (or $YAMLBOARD_STORE) needs a folder: a board that imports folders keeps nothing", 2)
    from yamlboard import access, store_pg

    _quiet()

    try:
        keep = _keep(args, env)
        opened = store_pg.PostgresStore(url, keep)
    except ValueError as e:  # StoreSetup is one
        return _say(f"--store: {e}", 2)
    env |= {store_pg.URL_VAR: url, store_pg.KEEP_VAR: str(keep)}
    try:
        signs_in = access.load(args.reports) is not None
    except access.AccessError:
        signs_in = True  # the board says what is wrong with it
    if not signs_in:
        return _say("warning: the storage is not opened. It needs sign-in: without access.yml in the reports' folder "
                    "nobody can be told apart", 0)
    try:
        opened.prepare()
    except store.StoreDown as e:
        return _say(f"warning: the board starts without its storage: {getattr(e, 'why', e)}", 0)
    except Exception as e:  # noqa: BLE001 — whatever it is, the reports do not need the storage
        return _say(f"warning: the board starts without its storage: {type(e).__name__}", 0)  # its text may quote a secret
    finally:
        opened.close()  # the board is another process: this one only waits for it
    return _say(f"the storage's tables are ready ({opened.shown}). The board of this version does not use them yet", 0)


def _say(message: str, code: int) -> int:
    print(f"yamlboard: {message}", file=sys.stderr)
    return code


def main(args: argparse.Namespace) -> int:
    url = (args.store if args.store is not None else os.environ.get("YAMLBOARD_STORE", "")).strip()
    if not url:
        return _say("give the storage's address: --store URL, or $YAMLBOARD_STORE", 2)
    from yamlboard import store_pg, store_schema

    _quiet()
    try:
        opened = store_pg.PostgresStore(url, _keep(args, os.environ) if args.action == "purge" else store.KEEP_DAYS)
        return {"upgrade": _upgrade, "status": _status, "downgrade": _downgrade, "purge": _purge,
                "forget": _forget}[args.action](opened, args)
    except store_pg.Unavailable as e:
        return _say(f"the storage: {e.why}", 1)
    except store.StoreError as e:
        return _say(f"the storage: {e}", 1)
    except (ValueError, store_schema.SchemaError) as e:
        return _say(str(e), 2)


def _upgrade(opened: PostgresStore, args: argparse.Namespace) -> int:
    done = opened.upgrade()
    now = opened.installed()
    print(f"upgraded to version {now.version}" if done else f"already at version {now.version}")
    return 0


def _status(opened: PostgresStore, args: argparse.Namespace) -> int:
    from yamlboard.store_schema import LATEST

    now = opened.installed()
    print(f"storage: {opened.shown}\ntables: {f'version {now.version}' if now.version else 'none'}\n"
          f"this yamlboard: version {LATEST}")
    if now.version < LATEST:
        print("to do: yamlboard store upgrade (the board does it when it starts, if its database user may)")
    elif not now.usable_by(LATEST):
        print(f"this yamlboard is too old for these tables, which need version {now.compatible_from}")
    if now.version and now.usable_by(LATEST):
        n = opened.counts()
        print(f"people: {n['people']}\ndashboards: {n['dashboards']}, of which shared: {n['shared']}")
    return 0


def _downgrade(opened: PostgresStore, args: argparse.Namespace) -> int:
    from yamlboard.store_schema import to_undo

    todo = to_undo(opened.installed(), args.to)
    if not todo:
        print("nothing to undo")
        return 0
    for step in todo:
        print(f"version {step.version}: deletes {step.deletes}")
    if not args.yes:
        return _say("nothing is done: stop the board, then run it again with --yes", 2)
    opened.downgrade(args.to)
    print(f"the tables are at version {args.to}" if args.to else "the tables are deleted")
    return 0


def _purge(opened: PostgresStore, args: argparse.Namespace) -> int:
    if not opened.installed().version:
        print(EMPTY)
        return 0
    print(f"people forgotten: {opened.purge()} (no visit for {opened.keep_days} days)")
    if why := opened.not_counted():
        print(why)
    return 0


def _forget(opened: PostgresStore, args: argparse.Namespace) -> int:
    if not opened.installed().version:
        return _say(EMPTY, 1)
    opened.prepare()
    found = opened.people(args.email)
    if not found:
        return _say("nobody was last seen with this address", 1)
    for who, shared in found:
        print(f"{who.shown}, {who.name or 'no name'} (subject {who.subject}): shared dashboards: {shared}, "
              f"{'deleted too' if args.shared_too else 'kept without an owner'}")
    if not args.yes:
        return _say("nothing is deleted: run it again with --yes", 2)
    for who, _ in found:
        opened.forget(who, args.shared_too)
    print(f"people forgotten: {len(found)}")
    return 0
