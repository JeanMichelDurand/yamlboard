"""Where a deployed copy is kept, by its address: an object of S3, Azure or Google Cloud storage, or the one row of a
table (docs/design/deploy.md). A place reads the copy and replaces the one it has read, nothing else.

What went wrong matters to who sees what: a storage that does not answer (``Unreachable``) says nothing about the copy,
one that has none (``Missing``) or refuses the account (``Refused``) may be someone taking it away. What cannot be told
apart is a refusal. The libraries are imported by the place that needs them.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

from yamlboard import refs
from yamlboard.bundle import MAX_ZIP

DATABASES = ("postgresql", "mysql", "mariadb", "oracle", "mssql")
_ADDRESS = re.compile(rf"(s3|azure|gs|postgres|(?:{'|'.join(DATABASES)})(?:\+\w+)?)://")
# An address without a driver, as a host hands it out: the driver yamlboard's extra installs, not SQLAlchemy's default.
_DRIVERS = {"postgres": "postgresql+psycopg", "postgresql": "postgresql+psycopg", "mysql": "mysql+pymysql", "mariadb": "mariadb+pymysql",
            "oracle": "oracle+oracledb"}
CONNECT, ANSWER = 5, 20  # seconds: a board asks twice a minute, and goes on with the version it has meanwhile
TABLE = "yamlboard_deployed"
EXTRAS = {"boto3": "s3", "azure": "azure", "google": "gcs"}  # the module that is missing -> what installs it


class PlaceError(Exception):
    """Its text names no secret."""


class Setup(PlaceError):
    """The address or the installation is wrong: nothing was asked."""


class Unreachable(PlaceError):
    """No answer, or one that says nothing about the copy."""


class Withdrawn(PlaceError):
    """The storage answered, and gives no copy."""


class Missing(Withdrawn):
    """There is none."""


class Refused(Withdrawn):
    """The storage refuses this account."""


class Changed(PlaceError):
    """The copy is not the one that was read: nothing was written."""


class _Same(Exception):
    """The copy is still the one asked about."""


@dataclass(frozen=True)
class Found:
    content: bytes  # past ``MAX_ZIP``, cut: ``bundle.read`` refuses it
    revision: str


class Place(Protocol):
    shown: str  # the address, without a password

    def read(self, seen: str | None = None) -> Found | None:
        """The copy; None: it is still the revision ``seen``."""

    def write(self, content: bytes, seen: str | None) -> None:
        """Replace the revision ``seen`` (None: there is none), or raise ``Changed``."""


def is_address(text: str | None) -> bool:
    return bool(text and _ADDRESS.match(text))


def typed_as_one(text: str) -> bool:
    """Meant as an address, right or wrong: ``USER:PASSWORD@HOST``, or a slash forgotten, too."""
    return "://" in text or bool(re.search(r":.*@", text, re.DOTALL))


def shown(text: str) -> str:
    """What a user gave as an address or a folder, for a message: without its user, password and options when it has a ``://``, of
    whatever kind. Where they end is not always clear in an address typed by hand: then nothing but its start is shown."""
    if "://" not in text:
        return "***" if typed_as_one(text) else text
    scheme, _, rest = text.partition("://")
    if not re.fullmatch(r"[A-Za-z][\w+.-]*", scheme):
        return "***"
    where = re.split(r"[?#;]", rest, maxsplit=1)[0]
    _login, at, place = where.rpartition("@")
    if "@" in rest[len(where):] or (":" in place and not at):  # the password has a `?` or a `#`; or it may be KEY:PASSWORD
        return f"{scheme}://***"
    return f"{scheme}://{'***@' if at else ''}{place}"


def expected() -> str:
    return f"{', '.join(FORMS.values())}, or the SQLAlchemy address of a database: {', '.join(DATABASES)}"


def open_place(address: str) -> Place:
    """``Setup``: the address cannot be used as it is. Its ``${VAR}`` are read here."""
    scheme, _, rest = address.partition("://")
    name = shown(address)
    if scheme == "postgres" or scheme.partition("+")[0] in DATABASES:
        return Table(f"{_DRIVERS.get(scheme, scheme)}://{rest}")
    try:
        full = refs.expand(address)
    except ValueError as e:
        raise Setup(f"{name}: {e}") from None
    try:
        url = urlsplit(full)
    except ValueError:  # its text quotes the address
        raise Setup(f"{name}: expected {FORMS[scheme]}") from None
    path = url.path.lstrip("/")
    if url.query or url.fragment or re.search("[@:]", url.netloc) or not url.netloc or not path or path.endswith("/"):
        raise Setup(f"{name}: expected {FORMS[scheme]}, without a user or a password")
    try:
        if scheme == "azure":
            container, _, blob = path.partition("/")
            if not blob:
                raise Setup(f"{name}: expected {FORMS[scheme]}")
            return Azure(name, url.netloc, container, blob)
        return {"s3": S3, "gs": Google}[scheme](name, url.netloc, path)
    except ImportError as e:
        extra = EXTRAS.get((e.name or "").partition(".")[0], scheme)
        raise Setup(f"{name} needs a library that is not installed: pip install \"yamlboard[{extra}]\"") from None


FORMS = {"s3": "s3://BUCKET/NAME", "azure": "azure://ACCOUNT/CONTAINER/NAME", "gs": "gs://BUCKET/NAME"}


def _by_status(status: int | None, said: str) -> PlaceError:
    """What an HTTP answer means. A refusal is any 4xx but those that ask to come back: closed rather than open."""
    if status is None or status >= 500 or status in (408, 425, 429):
        return Unreachable(said)
    return Missing(said) if status == 404 else Refused(said)


class S3:
    def __init__(self, shown: str, bucket: str, key: str):
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError

        self.shown, self._at = shown, {"Bucket": bucket, "Key": key}
        try:
            self._client = boto3.client("s3", config=Config(connect_timeout=CONNECT, read_timeout=ANSWER,
                                                            retries={"mode": "standard", "total_max_attempts": 2}))
        except BotoCoreError as e:
            raise Setup(f"{shown}: {e}") from None
        except ValueError:  # its text quotes AWS_ENDPOINT_URL
            raise Setup(f"{shown}: AWS_ENDPOINT_URL is not an address") from None

    @contextmanager
    def _asking(self) -> Iterator[None]:
        from botocore.exceptions import BotoCoreError, ClientError
        from urllib3.exceptions import HTTPError

        try:
            yield
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 304:
                raise _Same from None
            if status in (409, 412):  # 409: another conditional write is on its way
                raise Changed(self.shown) from None
            raise _by_status(status, f"{self.shown}: {code or status}") from None
        except (BotoCoreError, HTTPError, OSError) as e:  # no answer, no credentials found
            raise Unreachable(f"{self.shown}: {type(e).__name__}") from None

    def read(self, seen: str | None = None) -> Found | None:
        try:
            with self._asking():
                answer = self._client.get_object(**self._at, **({"IfNoneMatch": seen} if seen else {}))
                found = Found(answer["Body"].read(MAX_ZIP + 1), answer["ETag"])
        except _Same:
            return None
        return found

    def write(self, content: bytes, seen: str | None) -> None:
        condition = {"IfMatch": seen} if seen else {"IfNoneMatch": "*"}
        try:
            with self._asking():
                self._client.put_object(**self._at, Body=content, ContentType="application/zip", **condition)
        except Missing:
            if seen is None:  # the bucket itself
                raise
            raise Changed(self.shown) from None


class Azure:
    def __init__(self, shown: str, account: str, container: str, blob: str):
        import os

        from azure.storage.blob import BlobServiceClient

        self.shown = shown
        limits = {"connection_timeout": CONNECT, "read_timeout": ANSWER, "retry_total": 1}
        if given := os.environ.get("AZURE_STORAGE_CONNECTION_STRING"):
            try:
                service = BlobServiceClient.from_connection_string(given, **limits)
            except ValueError:
                raise Setup("AZURE_STORAGE_CONNECTION_STRING is not a connection string") from None
            if service.account_name != account:  # the copy of another account, silently
                raise Setup(f"{shown}: AZURE_STORAGE_CONNECTION_STRING is for the account {service.account_name!r}")
        else:
            from azure.identity import DefaultAzureCredential

            host = account if "." in account else f"{account}.blob.core.windows.net"  # another cloud: its whole host
            service = BlobServiceClient(f"https://{host}", credential=DefaultAzureCredential(), **limits)
        self._blob = service.get_blob_client(container, blob)

    @contextmanager
    def _asking(self) -> Iterator[None]:
        from azure.core.exceptions import AzureError, HttpResponseError

        try:
            yield
        except HttpResponseError as e:
            code = str(getattr(e, "error_code", None) or e.status_code or type(e).__name__)
            if e.status_code == 412 or code.endswith("BlobAlreadyExists"):
                raise Changed(self.shown) from None
            raise _by_status(e.status_code, f"{self.shown}: {code}") from None
        except (AzureError, OSError) as e:
            raise Unreachable(f"{self.shown}: {type(e).__name__}") from None

    def read(self, seen: str | None = None) -> Found | None:
        from azure.core import MatchConditions
        from azure.core.exceptions import HttpResponseError

        condition: dict[str, Any] = {"etag": seen, "match_condition": MatchConditions.IfModified} if seen else {}
        with self._asking():
            try:
                stream = self._blob.download_blob(offset=0, length=MAX_ZIP + 1, **condition)
            except HttpResponseError as e:
                if e.status_code == 304:
                    return None
                raise
            return Found(stream.readall(), stream.properties.etag)

    def write(self, content: bytes, seen: str | None) -> None:
        from azure.core import MatchConditions

        condition: dict[str, Any] = {"etag": seen, "match_condition": MatchConditions.IfNotModified} if seen else {}
        try:
            with self._asking():
                self._blob.upload_blob(content, overwrite=seen is not None, **condition)
        except Missing:
            if seen is None:
                raise
            raise Changed(self.shown) from None


class Google:
    def __init__(self, shown: str, bucket: str, name: str):
        import os

        from google.auth.credentials import AnonymousCredentials
        from google.auth.exceptions import GoogleAuthError
        from google.cloud import storage

        self.shown, self._name = shown, name
        emulated = {"credentials": AnonymousCredentials(), "project": "local"} if os.environ.get("STORAGE_EMULATOR_HOST") else {}
        try:
            self._bucket = storage.Client(**emulated).bucket(bucket)
        except (GoogleAuthError, OSError) as e:
            raise Setup(f"{shown}: no Google Cloud account to sign in with ({type(e).__name__})") from None

    @contextmanager
    def _asking(self) -> Iterator[None]:
        from google.api_core.exceptions import GoogleAPICallError
        from google.auth.exceptions import GoogleAuthError, RefreshError
        from requests.exceptions import RequestException

        try:
            yield
        except GoogleAPICallError as e:
            if e.code == 412:
                raise Changed(self.shown) from None
            raise _by_status(e.code, f"{self.shown}: {type(e).__name__}") from None
        except RefreshError as e:
            kind = Unreachable if e.retryable else Refused
            raise kind(f"{self.shown}: {type(e).__name__}") from None
        except (GoogleAuthError, RequestException, OSError) as e:
            raise Unreachable(f"{self.shown}: {type(e).__name__}") from None

    def read(self, seen: str | None = None) -> Found | None:
        """The generation first, compared here: an emulator that ignores a condition would send the same copy each time."""
        for _ in range(3):
            with self._asking():
                blob = self._bucket.get_blob(self._name, timeout=(CONNECT, ANSWER), retry=None)
            if blob is None:
                raise Missing(f"{self.shown}: NotFound")
            if str(blob.generation) == seen:
                return None
            if (blob.size or 0) > MAX_ZIP:
                return Found(b"\0" * (MAX_ZIP + 1), str(blob.generation))
            try:
                with self._asking():
                    return Found(blob.download_as_bytes(if_generation_match=blob.generation, timeout=(CONNECT, ANSWER), retry=None),
                                 str(blob.generation))
            except (Changed, Missing):  # replaced in between
                continue
        raise Unreachable(f"{self.shown}: it changes too fast to be read")

    def write(self, content: bytes, seen: str | None) -> None:
        with self._asking():
            self._bucket.blob(self._name).upload_from_string(
                content, content_type="application/zip", if_generation_match=int(seen or 0), timeout=(CONNECT, ANSWER), retry=None)


# What stops a driver from waiting for a server that is gone. The others have limits of their own, or take the engine's.
_LIMITS = {"psycopg": {"connect_timeout": CONNECT, "keepalives_idle": 10, "keepalives_interval": 5, "keepalives_count": 2},
           "pymysql": {"connect_timeout": CONNECT, "read_timeout": ANSWER, "write_timeout": ANSWER}}


def _limited(address: str) -> str:
    """``address`` with its driver's limits, those it sets itself kept."""
    base, _, query = address.partition("?")
    given = {pair.partition("=")[0] for pair in query.split("&")}
    more = [f"{k}={v}" for k, v in _LIMITS.get(base.partition("://")[0].partition("+")[2], {}).items() if k not in given]
    return f"{base}?{'&'.join([*([query] if query else []), *more])}" if more else address


class Table:
    """The one row of ``yamlboard_deployed``, in the connection's default schema. Plain SQL that every database here
    has: its revision is compared in the UPDATE, and the count of its rows says whether it was the one read."""

    def __init__(self, address: str):
        import sqlalchemy as sa
        from sqlalchemy.dialects import mysql

        from yamlboard.engine import LimitedUrl, engine_for

        self.shown = shown(address)
        try:
            self._engine = engine_for(LimitedUrl(_limited(address), ANSWER))
        except ImportError as e:
            raise Setup(f"{self.shown}: the driver {e.name} is not installed: see the extras of pip install \"yamlboard[...]\"") from None
        except Exception as e:  # noqa: BLE001 — a URL that cannot be read, a ${VAR} without a value; redacted already
            raise Setup(f"{self.shown}: {e}") from None
        self._table = sa.Table(TABLE, sa.MetaData(),
                               sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
                               sa.Column("revision", sa.String(64), nullable=False),
                               sa.Column("content", sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql", "mariadb"), nullable=False))

    @contextmanager
    def _asking(self) -> Iterator[Any]:
        """A transaction, committed at the end."""
        from sqlalchemy.exc import DBAPIError, SQLAlchemyError

        try:
            with self._engine.begin() as con:
                yield con
        except DBAPIError as e:
            raise _by_database(e, self.shown) from None
        except (SQLAlchemyError, OSError) as e:
            raise Unreachable(f"{self.shown}: {type(e).__name__}") from None
        except (TypeError, ValueError) as e:
            raise Setup(f"{self.shown}: the driver does not take an option of the address ({type(e).__name__})") from None

    def _exists(self) -> bool:
        import sqlalchemy as sa

        with self._asking() as con:
            return sa.inspect(con).has_table(TABLE)

    def read(self, seen: str | None = None) -> Found | None:
        try:
            return self._read(seen)
        except Unreachable:  # each database has its own word for a table that is not there
            if not self._exists():
                raise Missing(f"{self.shown}: no table {TABLE}") from None
        return self._read(seen)  # another deployment may have made it in between

    def _read(self, seen: str | None) -> Found | None:
        import sqlalchemy as sa

        t = self._table
        with self._asking() as con:
            now = con.execute(sa.select(t.c.revision).where(t.c.id == 1)).scalar()
            if now is not None and now == seen:
                return None
            row = None if now is None else con.execute(sa.select(t.c.revision, t.c.content).where(t.c.id == 1)).one_or_none()
        if row is None:
            raise Missing(f"{self.shown}: {TABLE} is empty")
        return Found(bytes(row.content), row.revision)

    def write(self, content: bytes, seen: str | None) -> None:
        t, revision = self._table, hashlib.sha256(content).hexdigest()
        self._room_for(content)
        if seen is None:
            if not self._exists():
                try:
                    with self._asking() as con:
                        t.create(con)
                except PlaceError:
                    if not self._exists():  # else another deployment has just made it
                        raise
            with self._asking() as con:  # another deployment that made the row first: ``Changed``
                con.execute(t.insert().values(id=1, revision=revision, content=content))
            return
        with self._asking() as con:
            done = con.execute(t.update().where(t.c.id == 1, t.c.revision == seen).values(revision=revision, content=content))
            if done.rowcount != 1:
                raise Changed(self.shown)

    def _room_for(self, content: bytes) -> None:
        """MySQL and MariaDB cut a connection that sends more than ``max_allowed_packet``, with an error that does not say
        so. The driver writes the bytes in the statement, a backslash before some of them."""
        import sqlalchemy as sa

        if self._engine.dialect.name not in ("mysql", "mariadb"):
            return
        with self._asking() as con:
            limit = int(con.execute(sa.text("SELECT @@max_allowed_packet")).scalar())
        needed = len(content) + sum(content.count(c) for c in (b"\0", b"\n", b"\r", b"\x1a", b"'", b'"', b"\\")) + 1024
        if needed > limit:
            raise Refused(f"{self.shown}: the copy takes {needed / 2**20:.1f} MB, and the server's max_allowed_packet is "
                          f"{limit / 2**20:.1f} MB. Raise it on the server, or take the large files out of the reports folder")


# A refused sign-in or a right that is missing, in each database's own numbers.
_REFUSED = {"postgresql": ("28", "42501"), "mysql": (1044, 1045, 1142, 1143, 1227, 1698, 4151), "oracle": (1017, 1031, 1045, 28000, 28001),
            "mssql": ("28000", "42000")}


def _by_database(e: Any, shown: str) -> PlaceError:
    """What a driver's error means. Its text is left out: it may quote the statement, or the account."""
    from sqlalchemy.exc import IntegrityError

    from yamlboard.engine import redact

    if isinstance(e, IntegrityError):
        return Changed(shown)
    said = f"{shown}: {type(e.orig).__name__}"
    state = str(getattr(e.orig, "sqlstate", None) or "")
    first = e.orig.args[0] if getattr(e.orig, "args", ()) else None
    code = getattr(first, "code", first)  # oracledb's own object
    text = redact(str(e.orig)).lower()
    module = type(e.orig).__module__.partition(".")[0]
    if ((module == "psycopg" and (state.startswith(_REFUSED["postgresql"]) or "authentication failed" in text or "no password supplied" in text
                                  or "no pg_hba.conf entry" in text or "permission denied" in text))
            or (module == "pymysql" and code in _REFUSED["mysql"]) or (module == "oracledb" and code in _REFUSED["oracle"])
            or (module == "pyodbc" and str(code) in _REFUSED["mssql"] and ("login failed" in text or "permission" in text))):
        return Refused(f"{said}: the account is refused")
    if module == "oracledb" and code == 942:  # no table, or one this account may not see: Oracle does not tell
        return Missing(f"{said}: no table {TABLE}, or none this account may read")
    return Unreachable(f"{said}{f' {state or code}' if state or isinstance(code, int) else ''}")

