"""The board on a deployed copy (``yamlboard run s3://...``, docs/design/deploy.md): the version it shows, and the next one.

Each version is unpacked in a directory of its own, which never changes: reports and rights read there are of one commit.
A version becomes the current one only once all of it was checked. ``Follower.current`` gives it, or raises ``Closed`` when
the board may not vouch for it any more. No Streamlit here: ``board.settle`` keeps a session on one version for a whole run.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import logging
import os
import re
import shutil
import threading
import time
import weakref
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from yamlboard import bundle, logs, places
from yamlboard.names import THEME_FILES

ADDRESS_VAR = "YAMLBOARD_COPY"  # set by `yamlboard run` on an address, for the board it starts
OUTAGE_VAR = "YAMLBOARD_COPY_OUTAGE"  # seconds; also read by `yamlboard run`
READ_VAR = "YAMLBOARD_COPY_READ_AT"  # when the command read the version it started the board on
OUTAGE = 3600
EVERY = 30  # seconds between two looks at the storage
_DAY = 86400
log = logging.getLogger(logs.LOGGER)


class CopyError(Exception):
    """The copy cannot be used: why."""


class Closed(Exception):
    """The board shows nothing for now. The log says why."""


@dataclass(eq=False)
class Version:
    """One version's directory. A session holds the one it shows: the directory goes with the last who holds it."""

    folder: Path
    digest: str
    signs_in: bool
    commit: str = ""


def problems(folder: Path, datasources: str | Path | None = None) -> list[str]:
    """Why the board would not show this folder whole: a report that does not load, or rules that do not."""
    from yamlboard import access, region
    from yamlboard.engine import Workspace, redact

    try:
        region.load(folder)
        ws = Workspace.open(folder, datasources)
        rules = access.load(folder)
    except (OSError, ValueError) as e:  # AccessError and RegionError are
        found = [str(e)]
    else:
        found = [*ws.errors.values(), *(why for _, why in access.problems(rules, ws.reports.values()))]
        if not ws.reports and not found:
            found = ["no report in it"]
    return [redact(p).replace(f"{folder}{os.sep}", "").replace(str(folder), "the folder") for p in found]


def take(content: bytes, root: Path, datasources: str | Path | None = None, ruled: bool = False) -> Version:
    """The version ``content`` holds, checked and unpacked under ``root``. ``CopyError``: it is not one to show.
    ``ruled``: the board has had access rules, which must not go away."""
    try:
        found = bundle.read(content)
    except bundle.BundleError as e:
        raise CopyError(str(e)) from None
    if ruled and not found.sign_in:
        raise CopyError(f"commit {found.commit[:12]} has no access.yml, and this board has had one. Restart the board to open it to "
                        "everyone")
    digest = bundle.digest(content)
    folder = root / digest
    while folder.exists():  # the same copy deployed again while a session still shows it
        folder = folder.with_name(folder.name + "-")
    try:
        bundle.unpack(found, folder)
        if wrong := problems(folder, datasources):
            raise CopyError(f"commit {found.commit[:12]} does not load here ({len(wrong)} problem(s)): {wrong[0]}")
    except (ValueError, RecursionError) as e:  # what it holds: the same at the next look
        shutil.rmtree(folder, ignore_errors=True)
        raise CopyError(f"commit {found.commit[:12]} does not load here ({type(e).__name__})") from None
    except OSError as e:
        shutil.rmtree(folder, ignore_errors=True)
        if e.errno not in (errno.ENAMETOOLONG, errno.EINVAL, errno.EILSEQ):  # the disk: another time may do
            raise
        raise CopyError(f"commit {found.commit[:12]} has a file this system cannot write") from None
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Version(folder, digest, found.sign_in, found.commit)


def fetch(address: str, root: Path, datasources: str | Path | None = None) -> Version:
    """The copy at ``address`` as it is now, for a command. ``CopyError``."""
    try:
        found = places.open_place(address).read()
        return take(found.content, root, datasources)  # type: ignore[union-attr]
    except places.Missing as e:
        raise CopyError(f"nothing is deployed there ({e})") from None
    except places.Refused as e:
        raise CopyError(f"the storage refuses this account, or has no copy ({e})") from None
    except places.Unreachable as e:
        raise CopyError(f"the storage does not answer ({e})") from None
    except (places.Setup, CopyError) as e:
        raise CopyError(str(e)) from None
    except OSError as e:
        raise CopyError(f"cannot unpack it: {e}") from None


class Follower:
    """The current version of a running board. One thread calls ``check``; every session reads ``current``."""

    def __init__(self, open_place: Callable[[], places.Place], first: Version, datasources: str | None = None, outage: int = OUTAGE,
                 age: float = 0.0, clock: Callable[[], float] = time.monotonic):
        self._open, self._place = open_place, None
        self._first = self._current = first  # the first one's theme is read as long as the board runs
        self._root, self._datasources, self._outage, self._clock = first.folder.parent, datasources, outage, clock
        self._confirmed = clock() - max(age, 0.0)  # when the storage last said that this is its copy
        self._revision: str | None = None  # what was last read there, taken or not
        self._ruled = first.signs_in
        self._said = ""  # the last trouble logged: once, not twice a minute
        self._failing = self._withdrawn = False
        self._refused = False  # what was last read there is not shown
        self._fresh = clock()
        self._checking = threading.Lock()

    def current(self) -> Version:
        age = self._clock() - self._confirmed
        # The last case: a check that hangs. It has no failure to tell of.
        if self._withdrawn or (self._failing and age > self._outage) or age > self._outage + 4 * EVERY:
            raise Closed
        return self._current

    @property
    def commit(self) -> str:
        return self._current.commit

    @property
    def up_to_date(self) -> bool:
        """The storage answers, and what it holds is what the board shows."""
        return not self._said

    def check(self) -> None:
        """Ask the storage, and take a new version. What goes wrong is logged, never raised."""
        with self._checking:
            try:
                self._place = self._place or self._open()
                found = self._place.read(self._revision)
            except places.Withdrawn as e:
                self._withdrawn = True
                self._trouble(f"the deployed copy is gone, or refused to this account: the board shows nothing until it is back ({e})")
                return
            except Exception as e:  # noqa: BLE001 — whatever it is, the board does not know what is deployed now
                self._failing = True
                why = str(e) if isinstance(e, places.PlaceError) else type(e).__name__
                self._trouble(f"the storage of the deployed copy does not answer: the board goes on with commit {self.commit[:12] or '?'} "
                              f"for {self._outage} s after its last answer, then shows nothing ({why})")
                return
            self._confirmed, self._failing = self._clock(), False  # still withdrawn, until a version is accepted
            if found is None:
                if not self._refused:
                    self._well()
            else:
                self._read(found)
            self._keep_files()

    def _read(self, found: places.Found) -> None:
        if bundle.digest(found.content) == self._current.digest:
            if not self._current.commit:
                self._current.commit = bundle.read(found.content).commit
            self._revision, self._refused = found.revision, False
            self._well()
            return
        try:
            new = take(found.content, self._root, self._datasources, self._ruled)
        except CopyError as e:
            self._revision, self._refused = found.revision, True  # not read again until it changes
            self._trouble(f"the deployed copy is not taken, {self._instead()}: {e}")
            return
        except Exception as e:  # noqa: BLE001 — the disk, most likely: tried again
            self._refused = True
            self._trouble(f"the deployed copy could not be unpacked, {self._instead()}: {type(e).__name__}")
            return
        old, self._current = self._current, new
        self._revision, self._refused, self._ruled = found.revision, False, self._ruled or new.signs_in
        weakref.finalize(new, shutil.rmtree, new.folder, ignore_errors=True)
        self._said, self._withdrawn = "", False
        log.info("deployed copy: commit %s, in place of %s", new.commit[:12], old.commit[:12] or "?")
        if waits := _at_start(self._first.folder, new.folder):
            log.warning("deployed copy: restart the board to take %s of commit %s", " and ".join(waits), new.commit[:12])

    def _instead(self) -> str:
        """What the board does with a copy it does not take. The one before was taken away: it does not come back."""
        return "the board still shows nothing" if self._withdrawn else f"the board keeps commit {self.commit[:12] or '?'}"

    def _trouble(self, why: str) -> None:
        if why != self._said:
            log.error("%s", why)
        self._said = why

    def _well(self) -> None:
        if self._said:
            log.info("the deployed copy is read again: commit %s", self.commit[:12])
        self._said, self._withdrawn = "", False

    def _keep_files(self) -> None:
        """Once a day, a new date on every file: a system that empties its temporary directory takes the old ones."""
        if self._clock() - self._fresh < _DAY:
            return
        self._fresh = self._clock()
        for path in self._root.rglob("*"):
            with contextlib.suppress(OSError):
                os.utime(path)


def _at_start(first: Path, new: Path) -> list[str]:
    """What the board reads only as it starts, and which ``new`` changes."""
    from yamlboard import access

    def theme(folder: Path) -> list[bytes]:
        return [p.read_bytes() for name in THEME_FILES if (p := folder / name).is_file()]

    def embeds(folder: Path) -> bool:
        rules = access.load(folder)
        return bool(rules and rules.embed)

    return [*(["theme.yml"] if theme(first) != theme(new) else []),
            *(["`embed`"] if embeds(new) and not embeds(first) else [])]


# --- the board's own follower ------------------------------------------------------------------------------------------

_follower: Follower | None = None
_STARTING = threading.Lock()


def on() -> bool:
    """This board shows a deployed copy."""
    return bool(os.environ.get(ADDRESS_VAR))


def variables(address: str, version: Version, outage: int) -> dict[str, str]:
    """What `yamlboard run` tells the board it starts; ``version`` is in ``YAMLBOARD_REPORTS``."""
    return {ADDRESS_VAR: address, OUTAGE_VAR: str(outage), READ_VAR: str(time.time())}


def follower(env: Mapping[str, str] = os.environ) -> Follower:
    global _follower
    with _STARTING:
        if _follower is None:
            folder = Path(env["YAMLBOARD_REPORTS"])
            first = Version(folder, folder.name, bundle.has_rules(p.name for p in folder.iterdir()))
            made = Follower(lambda: places.open_place(env[ADDRESS_VAR]), first, env.get("YAMLBOARD_DATASOURCES"),
                            int(env.get(OUTAGE_VAR) or OUTAGE), time.time() - float(env.get(READ_VAR) or 0))
            made.check()  # the first reader may come long after the board started
            threading.Thread(target=_follow, args=(made,), name="yamlboard-copy", daemon=True).start()
            _follower = made
        return _follower


def _follow(one: Follower) -> None:
    while True:
        time.sleep(EVERY)
        one.check()


def known() -> Follower | None:
    """The follower, if a page started it (``metrics``)."""
    return _follower


def name() -> str:
    """What a browser keeps this board's settings under: the same for each version, and it does not tell the address, nor
    anything made from its password."""
    return "copy:" + hashlib.sha256(places.shown(os.environ[ADDRESS_VAR]).encode()).hexdigest()[:16]


@contextlib.contextmanager
def private_folder() -> Iterator[Path]:
    """Where a command unpacks a copy: this user's alone, gone with the command."""
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="yamlboard-copy-")).resolve()  # mode 0700
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def seconds(text: str) -> int:
    if not re.fullmatch(r"\d{1,6}", text) or int(text) > _DAY:
        raise ValueError(f"{text!r}: from 0 (show nothing as soon as the storage does not answer) to {_DAY} seconds")
    return int(text)
