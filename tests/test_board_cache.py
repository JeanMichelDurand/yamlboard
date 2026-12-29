import pytest

pytest.importorskip("streamlit")

from yamlboard import board


def test_cache_ttl_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    assert board.cache_ttl() == 600 and board.cache_ttl(60) == 60
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")
    assert board.cache_key() is None
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "999999")
    assert board.cache_ttl() == board.MAX_CACHE_TTL


def test_the_slot_moves_with_time_and_refreshes(monkeypatch):
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "30")
    monkeypatch.setattr(board.time, "time", lambda: 95.0)
    state = {}
    monkeypatch.setattr(board.st, "session_state", state)
    assert board.cache_key() == (3, 0)
    board.refresh()
    slot, first = board.cache_key()
    assert slot == 3 and first
    monkeypatch.setattr(board.time, "time", lambda: 125.0)
    assert board.cache_key() == (4, first)
    monkeypatch.setattr(board.time, "time_ns", lambda: 5)  # the clock went back: a new refresh all the same
    board.refresh()
    assert board.cache_key() == (4, first + 1)


def test_cli_passes_the_cache_ttl(monkeypatch, tmp_path):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_streamlit", lambda app, env, *a: seen.update(env) or 0)
    assert cli.main(["run", str(tmp_path), "--cache-ttl", "15"]) == 0 and seen["YAMLBOARD_CACHE_TTL"] == "15"
    with pytest.raises(SystemExit):
        cli.main(["dev", "--cache-ttl", "-1"])


def test_cli_sets_the_clock(monkeypatch, tmp_path):
    from yamlboard import cli, times

    seen = {}
    monkeypatch.delenv(times.TODAY_VAR, raising=False)
    monkeypatch.setattr(cli, "_streamlit", lambda app, env, *a: seen.update(env) or 0)
    assert cli.main(["run", str(tmp_path), "--today", "2026-08-17"]) == 0 and seen[times.TODAY_VAR] == "2026-08-17"
    seen.clear()
    assert cli.main(["dev", "--today", "2026-08-17"]) == 0 and seen[times.TODAY_VAR] == "2026-08-17"
    seen.clear()
    assert cli.main(["run", str(tmp_path)]) == 0 and times.TODAY_VAR not in seen
    for bad in ("2026-8-17", "2026-02-30", "today"):
        with pytest.raises(SystemExit):
            cli.main(["run", str(tmp_path), "--today", bad])


def test_a_report_cache_wins_over_the_board(monkeypatch):
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "600")
    monkeypatch.setattr(board.st, "session_state", {})
    assert board.cache_ttl(own=60) == 60 and board.cache_key(own=0) is None
    assert board.cache_ttl(own=None) == 600
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")  # the operator's off switch beats every report
    assert board.cache_key(own=3600) is None


def _counted(monkeypatch):
    """board.fetch on a fake database: each call that reaches it is counted, and returns the bound reader value."""
    import pandas as pd

    calls = []

    def run(engine, statement):
        calls.append(dict(statement.binds))
        df = pd.DataFrame({"who": [statement.binds.get("reader_email")]})
        df.attrs["run_id"] = f"r{len(calls)}"
        board.logs.ran(df.attrs["run_id"])  # as engine.run does: this run reached the database
        return df

    monkeypatch.setattr(board, "run", run)
    monkeypatch.setattr(board, "engine_at", lambda place: None)
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.cached.cache_clear()
    board.st.cache_data.clear()
    return calls


def test_the_cache_never_serves_one_reader_another_readers_rows(monkeypatch, caplog):
    calls = _counted(monkeypatch)
    sql = "select * from t where owner = :reader_email"
    with caplog.at_level("INFO", logger="yamlboard"):
        assert board.fetch("x://", sql, {"reader_email": "a@x.com"}, 60)["who"][0] == "a@x.com"
        assert board.fetch("x://", sql, {"reader_email": "a@x.com"}, 60)["who"][0] == "a@x.com"
        assert board.fetch("x://", sql, {"reader_email": "b@x.com"}, 60)["who"][0] == "b@x.com"
    assert [c["reader_email"] for c in calls] == ["a@x.com", "b@x.com"]
    assert "run r1 served from the cache" in caplog.text and "run r2 served" not in caplog.text


def test_cache_off_always_runs_and_two_ttls_keep_their_results(monkeypatch):
    calls = _counted(monkeypatch)
    for _ in range(2):
        board.fetch("x://", "select 1", {}, 0)
    assert len(calls) == 2
    board.fetch("x://", "select 2", {}, 60)
    board.fetch("x://", "select 3", {}, 120)  # another TTL: its own cache, not a cleared one
    board.fetch("x://", "select 2", {}, 60)
    assert len(calls) == 4
