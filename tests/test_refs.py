"""``${VAR}`` and ``${file:/path}``: values read from the environment or a file, and kept out of every message."""

import pytest

from yamlboard import channels, dev_datasources, discover, refs, rest
from yamlboard import engine as eng
from yamlboard.engine import DB_ERRORS, Statement, engine_for, error_text, expand_env, run, shown_url


@pytest.fixture(autouse=True)
def forgotten(monkeypatch):
    """The values these tests read are taken out of no other test's messages."""
    monkeypatch.setattr(eng, "_SECRETS", {})
    monkeypatch.setattr(rest, "_HELD", {})


@pytest.fixture
def secret(tmp_path):
    """``secret(text)``: a file mounted with it, as the reference to write."""
    def write(text, name="db.password"):
        path = tmp_path / name
        path.write_bytes(text.encode() if isinstance(text, str) else text)
        return f"${{file:{path}}}"
    return write


@pytest.mark.parametrize(("held", "value"), [("p", "p"), ("p\n", "p"), ("p\r\n", "p"), ("p\n\n", "p\n"), (" p ", " p ")])
def test_one_line_end_is_dropped(secret, held, value):
    assert expand_env(secret(held)) == value


def test_a_url_takes_the_file_s_text_as_it_is(secret):
    """A mounted password is not percent-encoded, as the database has the same file; a variable's is, as before."""
    from sqlalchemy.engine import make_url

    ref = secret("p@ss/w:rd?#%41+ é")
    for url in (f"postgresql+psycopg://u:{ref}@db:5432/w", f"postgresql+psycopg://db/w?password={ref}"):
        full = make_url(expand_env(url))
        assert (full.password or full.query["password"]) == "p@ss/w:rd?#%41+ é" and full.host == "db"
    assert expand_env(f"{ref}-{ref}") == "p@ss/w:rd?#%41+ é-p@ss/w:rd?#%41+ é"       # not in a URL
    whole = secret("postgresql://u:a%40b@db/w", "url")
    assert expand_env(whole) == "postgresql://u:a%40b@db/w"


def test_what_cannot_be_read_is_named_and_not_quoted(tmp_path, secret):
    for name, held, why in (("empty", b"\n", "empty"), ("latin", b"S3cr\xe9t", "not UTF-8 text"),
                            ("long", b"S3cret" * 20_000, "larger than 64 KB")):
        with pytest.raises(ValueError, match=why) as e:
            expand_env(secret(held, name))
        assert str(tmp_path / name) in str(e.value) and "S3cr" not in str(e.value)
    for ref, why in ((f"${{file:{tmp_path}/none}}", "no such file"), (f"${{file:{tmp_path}}}", "not a file"),
                     ("${file:run/secrets/x}", "whole path"), ("${file:}", "whole path")):
        with pytest.raises(ValueError, match=why):
            expand_env(ref)


def test_a_changed_file_is_read_at_the_next_use(secret):
    url = f"duckdb:///:memory:?threads={secret('1')}"
    one = engine_for(url)
    assert engine_for(url) is one
    secret("2\n")
    two = engine_for(url)
    assert two is not one and run(two, Statement("select current_setting('threads') as n", {}))["n"][0] == 2


def test_a_file_s_secret_is_in_no_log_and_no_error(secret, caplog):
    caplog.set_level("INFO", logger="yamlboard")
    ref = secret("fi@leS3cret\n")
    with pytest.raises(DB_ERRORS) as failed:
        run(engine_for(f"duckdb:///:memory:?threads={ref}"), Statement("select 1", {}))
    assert "fi@leS3cret" in str(failed.value)   # the driver quotes it
    assert "S3cret" not in error_text(failed.value) and ref in error_text(failed.value)
    assert "S3cret" not in caplog.text and f"?threads={ref}\n" in caplog.text
    assert eng.redact("fi%40leS3cret") == ref


def test_only_the_password_and_the_options_of_a_url_are_secret(secret):
    host, pw = secret("localhost", "host"), secret("pwS3cret", "pw")
    url = f"postgresql://u:{pw}@{host}:5432/db"
    assert eng._secret_names(url) == {pw[2:-1]}
    assert shown_url(url) == f"postgresql://u:***@{host}:5432/db"


def test_the_password_of_a_whole_url_is_secret_alone(secret):
    ref = secret("postgresql://u:wh0le%40S3cret@db/w", "url")
    eng._remember_secrets(ref)
    assert "S3cret" not in eng.redact("password wh0le@S3cret refused, or wh0le%40S3cret")


def test_an_api_reads_its_token_and_its_address_from_files(secret):
    token, path = secret("T0kenS3cret\n", "token"), secret("hookS3cret9", "path")
    source = rest.ApiSource.parse("crm", {"api": f"https://crm.example.com/{path}", "auth": {"type": "bearer", "token": token}})
    client = rest._Client(source, rest.Request.model_validate({"path": "/x"}))
    assert client.headers["Authorization"] == "Bearer T0kenS3cret" and client.api == "https://crm.example.com/hookS3cret9"
    assert client.where.endswith("on crm.example.com")
    assert "S3cret" not in client.clean("T0kenS3cret hookS3cret9") + eng.redact("T0kenS3cret hookS3cret9")
    before = source.identity
    secret("0therS3cret", "token")
    assert source.identity != before   # its rows are loaded again
    missing = rest.ApiSource.parse("crm", {"api": "https://crm.example.com", "auth": {"type": "bearer", "token": "${file:/none/t}"}})
    with pytest.raises(rest.RestError, match="auth.token: secret file /none/t: no such file"):
        rest._Client(missing, rest.Request.model_validate({"path": "/x"}))


def test_a_channel_reads_its_webhook_from_a_file(secret, monkeypatch):
    from yamlboard.senders import slack

    ref = secret("https://hooks.example.com/T0/hookS3cret\n")
    sent = channels.Channels({"ops": {"type": "slack", "webhook": ref}})
    assert not sent.problems()

    def refuse(self, message):
        raise OSError(f"no answer from {self.webhook}, /T0/hookS3cret")

    monkeypatch.setattr(slack.Slack, "send", refuse)
    with pytest.raises(channels.DeliveryError) as e:
        sent.deliver("ops", None)
    assert "S3cret" not in str(e.value) and "no answer from" in str(e.value)


def test_the_dev_app_keeps_the_reference(secret):
    ref = secret("p@S3cret")
    url = f"postgresql+psycopg://u:{ref}@db/w"
    assert dev_datasources.without_secrets(url, "pg") == (url, ())
    assert discover.to_url(f"jdbc:postgresql://db/w?user=u&password={ref}") == url


def test_validate_reads_no_file(tmp_path, capsys):
    from yamlboard.cli import main

    (tmp_path / "datasources.yml").write_text('default: "postgresql+psycopg://u:${file:/none/pw}@db/w"\n', encoding="utf-8")
    (tmp_path / "r.yml").write_text("id: r\ntitle: R\nsql: select 1 as a\nfields: [{name: a}]\n", encoding="utf-8")
    assert main(["validate", str(tmp_path)]) == 0
    assert main(["check", str(tmp_path)]) == 1
    assert "secret file /none/pw: no such file" in capsys.readouterr().err


def test_a_value_that_looks_like_a_reference_is_not_read_again(secret):
    assert refs.expand(secret("${HOME} ybvar0x")) == "${HOME} ybvar0x"
