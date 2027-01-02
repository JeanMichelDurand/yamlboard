"""``charts._on_grid``, by position, against the join it stands for."""

import datetime
import decimal
import random

import pandas as pd
import pytest

from yamlboard import charts

KINDS = {
    "text": lambda n: [f"S{i:02}" for i in range(n)], "integer": lambda n: list(range(n)), "number": lambda n: [i / 4 for i in range(n)],
    "decimal": lambda n: [decimal.Decimal(i) / 4 for i in range(n)], "boolean": lambda n: [True, False][:n],
    "date": lambda n: [datetime.date(2026, 1, i + 1) for i in range(n)], "timestamp": lambda n: [datetime.datetime(2026, 1, 1, i) for i in range(n)],
    "instant": lambda n: list(pd.date_range("2026-01-01", periods=n, tz="UTC")),
}


def joined(rows, x, xs, color, colors):
    keys = [x, color] if color else [x]
    grid = (pd.MultiIndex.from_product([xs, colors], names=keys).to_frame(index=False) if color else
            xs.rename(x).reset_index(drop=True).to_frame())
    out = grid.merge(rows, on=keys, how="left", indicator=True)
    return out, (out.pop("_merge") == "left_only").tolist()


@pytest.mark.parametrize("split", [*KINDS, None])
@pytest.mark.parametrize("kind", KINDS)
def test_rows_by_position_are_those_of_the_join(kind, split):
    chance = random.Random(f"{kind} {split}")
    for _ in range(25):
        xs = KINDS[kind](chance.randint(1, 8)) + [None] * chance.choice([0, 0, 1])
        colors = (KINDS[split](chance.randint(1, 5)) + [None] * chance.choice([0, 0, 1])) if split else [None]
        cells = [(a, b) for a in xs for b in colors]
        chance.shuffle(cells)
        cells = cells[:max(1, int(len(cells) * chance.choice([1, 1, 0.6, 0.2])))] + cells[:1] * chance.choice([0, 0, 0, 1])  # one twice
        columns = {"x": [a for a, _ in cells], "c": [b for _, b in cells], "n": [chance.randint(0, 9) for _ in cells],
                   "f": [chance.choice([1.5, None]) for _ in cells], "t": [chance.choice(["a", None]) for _ in cells]}
        order = [c for c in columns if c != "c" or split]
        chance.shuffle(order)
        rows = pd.DataFrame({c: columns[c] for c in order})
        if kind == "instant":
            rows["x"] = pd.to_datetime(rows["x"], utc=True)
        asked = (rows, "x", rows["x"].drop_duplicates(), "c" if split else None, rows["c"].drop_duplicates() if split else None)
        (made, added), (wanted, absent) = charts._on_grid(*asked), joined(*asked)
        pd.testing.assert_frame_equal(made, wanted)
        assert added.tolist() == absent
