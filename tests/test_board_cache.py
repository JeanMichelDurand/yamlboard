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
    now = [95.0]
    monkeypatch.setattr(board.time, "time", lambda: now[0])
    monkeypatch.setattr(board.time, "time_ns", lambda: int(now[0] * 1e9))
    state = {}
    monkeypatch.setattr(board.st, "session_state", state)
    assert board.cache_key() == (3, 0)
    board.refresh()
    first = int(95e9)
    assert board.cache_key() == (3, first)
    now[0] = 94.0  # the clock went back: a new refresh all the same
    board.refresh()
    assert board.cache_key() == (3, first + 1)
    now[0] = 119.0
    board.refresh(10)  # a timer: rounded down, the same for every viewer
    assert board.cache_key() == (3, int(110e9))
    now[0] = 125.0
    assert board.cache_key() == (4, 0)  # the next slot is newer than the refresh: shared again
    board.refresh()
    board.refresh(30)
    assert board.cache_key() == (4, int(125e9))  # a timer does not go back before the button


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


def _clock(monkeypatch, start):
    now = [start]
    monkeypatch.setattr(board.time, "time", lambda: now[0])
    monkeypatch.setattr(board.time, "time_ns", lambda: int(now[0] * 1e9))
    return now


def test_viewers_on_auto_refresh_share_one_run(monkeypatch):
    calls, now = _counted(monkeypatch), _clock(monkeypatch, 6000.0)
    for viewers in (1, 10):
        sessions, seen = [{} for _ in range(viewers)], []
        for _ in range(3):
            now[0] = (now[0] // 600 + 1) * 600 + 100
            for tick in range(5):
                calls.clear()
                for s in sessions:
                    monkeypatch.setattr(board.st, "session_state", s)
                    now[0] += 1
                    board.refresh(30)
                    board.fetch("x://", "select 1", {}, 600)
                seen.append(len(calls))
                now[0] += 30 - viewers + (30 if tick == 2 else 0)
        assert seen == [1] * 15, viewers


def test_a_refresh_separates_two_readers_for_the_slot_only(monkeypatch):
    calls, now = _counted(monkeypatch), _clock(monkeypatch, 6000.0)
    a, b = {}, {}

    def look(session):
        monkeypatch.setattr(board.st, "session_state", session)
        return board.fetch("x://", "select 1", {}, 60).attrs["run_id"]

    assert look(a) == look(b) == "r1"
    now[0] += 5
    board.refresh()  # b
    assert look(b) == "r2" and look(a) == "r1" and look(b) == "r2"
    now[0] += 60
    assert look(a) == look(b) == "r3" and len(calls) == 3


def test_the_cache_never_serves_one_reader_another_readers_rows(monkeypatch, caplog, midday):
    calls = _counted(monkeypatch)
    sql = "select * from t where owner = :reader_email"
    with caplog.at_level("INFO", logger="yamlboard"):
        assert board.fetch("x://", sql, {"reader_email": "a@x.com"}, 60)["who"][0] == "a@x.com"
        assert board.fetch("x://", sql, {"reader_email": "a@x.com"}, 60)["who"][0] == "a@x.com"
        assert board.fetch("x://", sql, {"reader_email": "b@x.com"}, 60)["who"][0] == "b@x.com"
    assert [c["reader_email"] for c in calls] == ["a@x.com", "b@x.com"]
    assert "run r1 served from the cache" in caplog.text and "run r2 served" not in caplog.text


def test_cache_off_always_runs_and_two_ttls_keep_their_results(monkeypatch, midday):
    calls = _counted(monkeypatch)
    for _ in range(2):
        board.fetch("x://", "select 1", {}, 0)
    assert len(calls) == 2
    board.fetch("x://", "select 2", {}, 60)
    board.fetch("x://", "select 3", {}, 120)  # another TTL: its own cache, not a cleared one
    board.fetch("x://", "select 2", {}, 60)
    assert len(calls) == 4
