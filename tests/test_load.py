"""The load test (tests/load/load.py), small: its numbers are only as good as what it counts."""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

SCRIPT = Path(__file__).parent / "load" / "load.py"
spec = importlib.util.spec_from_file_location("yamlboard_load", SCRIPT)
load = importlib.util.module_from_spec(spec)
spec.loader.exec_module(load)


@pytest.mark.skipif(sys.platform != "linux", reason="it reads /proc")
@pytest.mark.skipif(not os.environ.get("YAMLBOARD_TEST_LOAD"), reason="YAMLBOARD_TEST_LOAD not set: 16 s, run by one CI job")
def test_two_readers_get_the_periods_they_ask_for(capsys):
    code = load.main(["--readers", "2", "--duration", "4", "--think", "0.5", "--rows", "1000", "--cpus", "0"])
    out, err = capsys.readouterr()
    assert code == 0, err
    cells = [c.strip() for c in out.splitlines()[-1].strip("|").split("|")]
    assert cells[0] == "2" and cells[-1] == "0"  # no error
    assert float(cells[1]) > 0 and re.fullmatch(r"\d+\.\d\d s", cells[2])


def test_an_answer_for_another_period_is_an_error():
    reader = load.Reader(0, seed=1)
    reader.grain = "Day"
    reader.check("**Sum of Amount by Order date (day), split by Region**\nvega_lite_chart")
    for shown in ("**Sum of Amount by Order date (month), split by Region**\nvega_lite_chart",
                  "**Sum of Amount by Order date (day), split by Region**",
                  "**Sum of Amount by Order date (day), split by Region**\nvega_lite_chart\nexception"):
        with pytest.raises(ValueError, match="asked for Day"):
            reader.check(shown)


def test_the_line_counts_the_slowest_five_in_a_hundred():
    times = [n / 100 for n in range(1, 101)]
    r = {"readers": 7, "times": times, "rate": 2.0, "cpu": 0.5, "memory": 300, "errors": ["x"]}
    assert load.line(r) == "| 7 | 2.0 | 0.51 s | 0.95 s | 1.00 s | 50% | 300 MiB | 1 |"


@pytest.mark.parametrize("name", ["explore", "explore_support"])
def test_a_measure_never_fills_nor_deletes_a_file_that_exists(name, tmp_path):
    """It drops its table and deletes its file at the end: of someone's own file, nothing would be left."""
    file = tmp_path / "mine.duckdb"
    con = duckdb.connect(str(file))
    con.execute("create table kept as select 1 as n")
    con.close()
    command = [sys.executable, str(SCRIPT.parent / f"{name}.py"), "--on", "duckdb", "--rows", "1000", "--file"]
    done = subprocess.run([*command, str(file)], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode and "exists" in done.stderr
    con = duckdb.connect(str(file))
    assert con.execute("show tables").fetchall() == [("kept",)]
    con.close()
