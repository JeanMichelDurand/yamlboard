"""The places a copy is deployed to, one contract for all. Databases run with their YAMLBOARD_TEST_*_URL, the object
storages on an emulator each: YAMLBOARD_TEST_S3_URL (moto), _AZURE_URL (Azurite), _GCS_URL (fake-gcs-server), the
emulator's address. No real S3, Azure or Google Cloud was tried."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from tests.conftest import db_url
from yamlboard import places
from yamlboard.places import Changed, Missing, Refused, Setup, Unreachable, open_place

# Azurite's own account, the same in every installation: https://learn.microsoft.com/azure/storage/common/storage-use-azurite
AZURITE = ("devstoreaccount1", "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==")
KINDS = ("postgres", "mariadb", "oracle", "s3", "azure", "gcs")


def _object_storage(kind, monkeypatch):
    """A new bucket, and the address of an object in it."""
    bucket, at = f"boards-{uuid.uuid4().hex[:12]}", db_url(kind)
    if kind == "s3":
        import boto3

        for name, value in (("AWS_ENDPOINT_URL", at), ("AWS_ACCESS_KEY_ID", "x"), ("AWS_SECRET_ACCESS_KEY", "x"),
                            ("AWS_DEFAULT_REGION", "us-east-1")):
            monkeypatch.setenv(name, value)
        boto3.client("s3").create_bucket(Bucket=bucket)
        return f"s3://{bucket}/a/copy.zip"
    if kind == "azure":
        from azure.storage.blob import BlobServiceClient

        given = f"DefaultEndpointsProtocol=http;AccountName={AZURITE[0]};AccountKey={AZURITE[1]};BlobEndpoint={at}/{AZURITE[0]};"
        monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", given)
        BlobServiceClient.from_connection_string(given).create_container(bucket)
        return f"azure://{AZURITE[0]}/{bucket}/a/copy.zip"
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import storage

    monkeypatch.setenv("STORAGE_EMULATOR_HOST", at)
    storage.Client(project="local", credentials=AnonymousCredentials()).create_bucket(bucket)
    return f"gs://{bucket}/a/copy.zip"


def _drop(address):
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(address)
    with engine.begin() as con:
        if inspect(con).has_table(places.TABLE):
            con.execute(text(f"DROP TABLE {places.TABLE}"))
    engine.dispose()


@pytest.fixture(params=[pytest.param(k, marks=pytest.mark.db(k)) for k in KINDS])
def address(request, monkeypatch):
    if request.param in ("s3", "azure", "gcs"):
        yield _object_storage(request.param, monkeypatch)
        return
    given = db_url(request.param)
    _drop(given)
    yield given
    _drop(given)


def test_a_copy_is_written_read_and_replaced(address):
    place = open_place(address)
    with pytest.raises(Missing):
        place.read()
    content = bytes(range(256)) * 400  # past what a VARCHAR or a RAW holds
    place.write(content, None)
    first = open_place(address).read()
    assert first.content == content
    assert place.read(first.revision) is None  # as twice a minute
    place.write(b"second", first.revision)
    second = place.read(first.revision)
    assert second.content == b"second" and second.revision != first.revision


def test_only_the_copy_that_was_read_is_replaced(address):
    place = open_place(address)
    place.write(b"one", None)
    with pytest.raises(Changed):
        place.write(b"two", None)  # there is one already
    first = place.read()
    place.write(b"two", first.revision)
    with pytest.raises(Changed):
        place.write(b"three", first.revision)
    assert place.read().content == b"two"


def test_of_writers_at_once_one_wins(address):
    place = open_place(address)
    place.write(b"start", None)
    seen = place.read().revision

    def write(i):
        try:
            open_place(address).write(b"writer %d" % i, seen)
        except Changed:
            return None
        return b"writer %d" % i

    with ThreadPoolExecutor(8) as pool:
        won = [w for w in pool.map(write, range(8)) if w]
    assert won == [place.read().content]


def test_first_deployments_at_once(address):
    """In a database, each finds no table and makes it."""
    together = Barrier(8)

    def write(i):
        place = open_place(address)
        together.wait()
        try:
            place.read()
        except Missing:
            pass
        try:
            place.write(b"writer %d" % i, None)
        except Changed:
            return None
        return b"writer %d" % i

    with ThreadPoolExecutor(8) as pool:
        won = [w for w in pool.map(write, range(8)) if w]
    assert won == [open_place(address).read().content]


def test_a_copy_as_large_as_allowed(address):
    from yamlboard.bundle import MAX_BYTES

    place, content = open_place(address), os.urandom(MAX_BYTES)
    try:
        place.write(content, None)
    except Refused as e:  # MySQL and MariaDB as installed: said before the server cuts the connection
        assert "max_allowed_packet" in str(e) and db_url("mariadb") == address
        return
    assert place.read().content == content


@pytest.mark.db("postgres")
def test_a_database_account_that_only_reads():
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url, name = db_url("postgres"), f"yb_reads_{uuid.uuid4().hex[:8]}"
    _drop(url)
    open_place(url).write(b"one", None)
    engine = create_engine(url)
    reads = make_url(url).set(username=name, password="pw").render_as_string(hide_password=False)
    try:
        with engine.begin() as con:
            con.execute(text(f"CREATE ROLE {name} LOGIN PASSWORD 'pw'"))
        place = open_place(reads)
        with pytest.raises(Refused):
            place.read()
        with engine.begin() as con:
            con.execute(text(f"GRANT SELECT ON {places.TABLE} TO {name}"))
        found = place.read()
        assert found.content == b"one"
        with pytest.raises(Refused):
            place.write(b"two", found.revision)
        with engine.begin() as con:
            con.execute(text(f"REVOKE SELECT ON {places.TABLE} FROM {name}"))
        with pytest.raises(Refused):
            place.read(found.revision)
    finally:
        with engine.begin() as con:
            con.execute(text(f"DROP OWNED BY {name}"))
            con.execute(text(f"DROP ROLE {name}"))
        engine.dispose()
        _drop(url)


@pytest.mark.parametrize("kind", [pytest.param(k, marks=pytest.mark.db(k)) for k in ("postgres", "mariadb", "oracle")])
def test_a_wrong_password_is_a_refusal_and_is_not_quoted(kind):
    from sqlalchemy.engine import make_url

    with pytest.raises(Refused) as e:
        open_place(make_url(db_url(kind)).set(password="wrong-pw").render_as_string(hide_password=False)).read()
    assert "wrong-pw" not in str(e.value)


# --- without a server ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "yes"), [
    ("s3://b/k", True), ("gs://b/k", True), ("azure://a/c/n", True), ("postgresql+psycopg://h/db", True), ("mariadb+pymysql://h/db", True),
    ("oracle+oracledb://h", True), ("mssql+pyodbc:///?odbc_connect=x", True), ("reports", False), ("./s3:/x", False), ("https://x/y", False),
    ("duckdb:///x", False), ("sqlite:///x", False), ("", False), (None, False)])
def test_what_is_an_address(text, yes):
    assert places.is_address(text) is yes


@pytest.mark.parametrize("address", ["s3://b", "s3://b/", "s3://b/a/", "s3://u:p@b/k", "gs://b", "azure://a/c", "s3://b/k?versionId=3", "s3://${NOPE_X}/k"])
def test_an_address_that_cannot_be_used(address):
    with pytest.raises(Setup):
        open_place(address)


@pytest.mark.parametrize(("status", "kind"), [(400, Refused), (401, Refused), (403, Refused), (404, Missing), (301, Refused), (408, Unreachable),
                                              (429, Unreachable), (500, Unreachable), (503, Unreachable), (None, Unreachable)])
def test_what_an_answer_means(status, kind):
    """A 403 is S3's answer for an object that is gone too, to an account that may not list: closed at once."""
    assert type(places._by_status(status, "x")) is kind


def test_oracle_gets_no_sql_newer_than_19c():
    """19c itself was not tried: what is sent to it, as text."""
    from sqlalchemy.dialects import oracle
    from sqlalchemy.schema import CreateTable

    pytest.importorskip("oracledb")
    t = open_place("oracle+oracledb://yb:x@127.0.0.1:1/?service_name=X")._table
    sent = [" ".join(str(x.compile(dialect=oracle.dialect())).split()) for x in (
        CreateTable(t), t.update().where(t.c.id == 1, t.c.revision == "a").values(revision="b", content=b""))]
    assert sent[0] == ("CREATE TABLE yamlboard_deployed ( id INTEGER NOT NULL, revision VARCHAR2(64 CHAR) NOT NULL, content BLOB NOT NULL, "
                       "PRIMARY KEY (id) )")
    assert sent[1].startswith("UPDATE yamlboard_deployed SET revision=:revision, content=:content WHERE yamlboard_deployed.id = :id_1 AND")


def _nobody_listens():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("scheme", ["postgresql+psycopg", "mariadb+pymysql", "oracle+oracledb"])
def test_a_database_that_is_not_there(scheme):
    pytest.importorskip(scheme.partition("+")[2])
    with pytest.raises(Unreachable) as e:
        open_place(f"{scheme}://yb:hunter2@127.0.0.1:{_nobody_listens()}/yb").read()
    assert "hunter2" not in str(e.value)


def test_an_s3_that_is_not_there(monkeypatch):
    pytest.importorskip("boto3")
    monkeypatch.setenv("AWS_ENDPOINT_URL", f"http://127.0.0.1:{_nobody_listens()}")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with pytest.raises(Unreachable):
        open_place("s3://b/k").read()


def test_a_driver_gets_limits_and_keeps_those_it_was_given():
    assert places._limited("postgresql+psycopg://h/db?connect_timeout=9&sslmode=require").startswith(
        "postgresql+psycopg://h/db?connect_timeout=9&sslmode=require&keepalives_idle=")
    assert "read_timeout=20" in places._limited("mariadb+pymysql://h/db")
    assert places._limited("oracle+oracledb://h/db") == "oracle+oracledb://h/db"
