"""``yamlboard compare``: what counts as the same, what does not, and what it refuses to say."""

import csv
import json
import logging
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import duckdb
import openpyxl
import pytest

from yamlboard import compare as c
from yamlboard import compare_cmd as cc
from yamlboard.cli import main
from yamlboard.compare import Column, CompareError, Kind, Reading, Side

REGION, MONTH = Column("region", ("Region",), Kind.TEXT, key=True), Column("day", ("Day",), Kind.DAY, key=True, grain="month")
AMOUNT = Column("sum_amount", ("Sum of Amount", "amount"), Kind.NUMBER)


def sides(old, new, columns=(REGION, AMOUNT), names=None, cut=(None, None), **more):
    a = Side(list(names or [x.name for x in columns]), old, file=True, cut=cut[0], lines=list(range(2, 2 + len(old))))
    return c.compare(a, Side([x.name for x in columns], new, cut=cut[1]), columns, **more)


# --- numbers and dates as files write them ---

@pytest.mark.parametrize("text, mark", [
    ("1.234,5", ","), ("1,234.5", "."), ("1.234", "?"), ("1,234", "?"), ("0.125", "."), ("0,125", ","), ("1234.567", "."), ("1.234.567", ","),
    ("1,234,567", "."), ("12", None), ("1,5", ","), ("1.234e3", "."), ("n/a", None), ("1 234,5", ","), (".125", "."), ("-1.234", "?")])
def test_the_decimal_mark_is_found_or_asked(text, mark):
    assert c.decimal_mark(text) == mark


@pytest.mark.parametrize("text, decimal, value", [
    ("1.234,5", ",", 1234.5), ("1.234", ",", 1234), ("1.234", ".", Decimal("1.234")), ("1\u202f234,50", ",", 1234.5), ("1'234.50", ".", 1234.5),
    ("(1,234.50)", ".", -1234.5), ("\u22125", ".", -5), ("€ 12.50", ".", 12.5), ("12.5 %", ".", 12.5), ("1,23,456.7", ".", Decimal("123456.7")),
    ("1.5e3", ".", 1500), ("9007199254740993", ".", 9007199254740993), ("1.2.3", ".", None), ("1,5", ".", None), ("12 34", ".", None),
    ("n/a", ".", None), ("", ".", None), ("1,234", ".", 1234), ("(-5)", ".", None)])
def test_numbers_as_people_write_them(text, decimal, value):
    assert c.number(text, decimal) == value


@pytest.mark.parametrize("raw, grain, value", [
    ("2026-03-01", None, date(2026, 3, 1)), ("2026-03-01T00:00:00Z", None, date(2026, 3, 1)), ("2026-03-01 00:00", None, date(2026, 3, 1)),
    ("2026-03-01T00:00:00+01:00", "month", date(2026, 3, 1)),  # the day as written, not the day before in UTC
    ("2026-03", "month", date(2026, 3, 1)), ("2026-W10", "week", date(2026, 3, 2)), ("Q2 2026", "quarter", date(2026, 4, 1)),
    ("2026-Q2", "quarter", date(2026, 4, 1)), ("2026", "year", date(2026, 1, 1)), (datetime(2026, 3, 1), None, date(2026, 3, 1))])
def test_days_and_periods(raw, grain, value):
    assert c.value(Kind.DAY, raw, Reading(), grain) == value


@pytest.mark.parametrize("raw, grain", [("01/03/2026", None), ("2026-03", "year"), ("2026-02-30", None), ("Total", "month"), ("2026-03", None)])
def test_a_day_that_is_not_one_is_refused(raw, grain):
    with pytest.raises(ValueError):
        c.value(Kind.DAY, raw, Reading(), grain)


AT = Column("at", ("At",), Kind.INSTANT)


@pytest.mark.parametrize("old, zone, new, same", [
    ("2026-07-01 02:00", "Europe/Paris", datetime(2026, 7, 1), True), ("2026-07-01 02:00", None, datetime(2026, 7, 1, 2), True),
    ("2026-07-01 02:00", "UTC", datetime(2026, 7, 1, 2), True), ("2026-07-01 02:00", "Europe/Paris", datetime(2026, 7, 1, 2), False),
    ("2026-07-01T02:00:00Z", "Europe/Paris", datetime(2026, 7, 1, 2), True),  # its own zone wins
    ("2026-10-25 02:30", "Europe/Paris", datetime(2026, 10, 25, 0, 30), True),  # the hour that comes twice: the file does not say
    ("2026-10-25 02:30", "Europe/Paris", datetime(2026, 10, 25, 1, 30), True),
    ("2026-10-25T02:30:00+02:00", None, datetime(2026, 10, 25, 1, 30), False)])  # this one does
def test_times_take_the_zone_they_are_given(old, zone, new, same):
    assert sides([(old, "1")], [(new, 1)], (AT, AMOUNT), whole=True, how=Reading(zone=zone)).differs is not same


@pytest.mark.parametrize("old, zone, same", [
    ("2026-07-01 02:00", None, True), ("2026-07-01T06:00:00Z", None, True), ("2026-07-01 08:00", "Europe/Paris", True),
    ("2026-07-01 06:00", "UTC", True), ("2026-07-01 02:00", "America/New_York", True), ("2026-07-01 02:00", "UTC", False)])
def test_a_field_that_holds_the_board_s_own_time(old, zone, same):
    """``local_time``: 2 am on the wall in New York, 6 am in UTC."""
    at = Column("at", (), Kind.INSTANT, local="America/New_York")
    r = sides([(old, "1")], [(datetime(2026, 7, 1, 2), 1)], (at, AMOUNT), whole=True, how=Reading(zone=zone))
    assert r.differs is not same and any("New_York" in n or "Paris" in n for n in r.notes)


def test_a_day_written_in_utc_is_one_in_the_file_s_zone():
    paris = Reading(zone="Europe/Paris")
    assert c.value(Kind.DAY, "2026-06-30T22:00:00Z", paris) == date(2026, 7, 1)  # midnight in Paris, written in UTC
    assert c.value(Kind.INSTANT, "31/12/2026 23:00", Reading(date_format="%d/%m/%Y %H:%M")) == datetime(2026, 12, 31, 23)


# --- the comparison ---

def test_the_same_whatever_the_order_and_the_types():
    r = sides([("South", "20.5"), ("North", "10")], [("North", Decimal("10.00")), ("South", 20.5)])
    assert cc.verdict(r) == (cc.SAME, "SAME: 2 rows, 2 columns")
    assert [(t.old, t.new) for t in r.totals] == [(30.5, 30.5)]


def test_what_differs_is_listed_by_key():
    r = sides([("North", "10"), ("East", "1"), ("South", "")], [("North", 9), ("West", 2), ("South", 0)])
    assert [(row[0], cells) for row, cells in r.changed] == [("North", [(1, 10, 9)]), ("South", [(1, None, 0)])]  # no value is not 0
    assert (r.only_old, r.only_new) == ([("East", 1)], [("West", 2)])
    assert cc.verdict(r)[0] == cc.DIFFERENT
    said = "\n".join(cc.lines(r, 20))
    assert "region=North: sum_amount old 10, new 9 (-1)" in said and "old (empty), new 0" in said


def test_no_value_is_not_shown_on_demand():
    r = sides([("North", "10.25"), ("Est", "1")], [("North", 9), ("West", 2)])
    said = "\n".join(cc.lines(r, 0))
    assert not any(v in said for v in ("North", "Est", "West", "10.25", "9", "total"))
    assert "only on the old side: 1" in said


def test_whole_numbers_are_exact_and_float_noise_is_not_a_difference():
    assert sides([("a", "9007199254740993")], [("a", 9007199254740992)]).changed
    assert sides([("a", "1000000001")], [("a", 1000000000)]).changed
    assert not sides([("a", "0.3")], [("a", 0.1 + 0.2)]).differs
    assert sides([("a", "1234567890.12")], [("a", 1234567890.13)]).changed


@pytest.mark.parametrize("old, new", [
    ("12345678901.51", Decimal("12345678901.50")), ("1234567890123.51", Decimal("1234567890122.51")),
    ("12345678901234567890.52", Decimal("12345678901234567890.51")), ("12345678901234.51", Decimal("12345678901234.52")),
    ("1000000000001", Decimal("1000000000000.9")), ("0.1", Decimal("0.1000001"))])
def test_decimals_are_compared_to_the_last_digit(old, new):
    for whole in (False, True):
        assert cc.verdict(sides([("a", old)], [("a", new)], whole=whole))[0] == cc.DIFFERENT
        assert cc.verdict(sides([("a", str(new))], [("a", new)], whole=whole)) == (cc.SAME, "SAME: 1 row, 2 columns")
    totals = sides([("a", old)], [("a", new)]).totals[0]
    assert totals.old != totals.new


@pytest.mark.parametrize("old, new", [("1234567890123.51", 1234567890122.51), ("3426.0284248424843", Decimal("3426.0284248424842484")),
                                      ("0.30000000000001", 0.3)])
def test_a_rounding_that_shows_is_said(old, new):
    r = sides([("a", old)], [("a", new)])
    assert cc.verdict(r) == (cc.SAME, "SAME but for the last digits of floating-point numbers: 1 row, 2 columns")
    assert any("last digits of a floating-point number, taken as the same: 1, by" in n for n in r.notes)


@pytest.mark.parametrize("old, new", [
    ("1234567890123456", Decimal("1234567890123456.51")), ("100000000000000.1", Decimal("100000000000000.12")),
    ("100000000000000.1", 100000000000000), ("1234567890123460", Decimal("1234567890123456.51")),
    ("12345678901234.5", Decimal("12345678901234.51")), ("1234567890123456.5", Decimal("1234567890123456.51"))])
def test_long_numbers_are_compared_to_the_last_digit(old, new):
    for before, after in ((old, new), (str(new), Decimal(old))):
        for whole in (False, True):
            assert cc.verdict(sides([("a", before)], [("a", after)], whole=whole))[0] == cc.DIFFERENT


@pytest.mark.parametrize("old, new", [
    ("12345.670000000002", Decimal("12345.67")), ("0.30000000000000004", Decimal("0.3")), ("3426.02842484248", Decimal("3426.0284248424842484")),
    ("3426.0284248424843", Decimal("3426.0284248424842484"))])
def test_only_a_file_can_have_passed_through_a_float(old, new):
    assert "last digits" in cc.verdict(sides([("a", old)], [("a", new)]))[1]
    names = ["region", "sum_amount"]  # an old query: the database's own decimals
    exact = c.compare(Side(names, [("a", Decimal(old))]), Side(names, [("a", new)]), [REGION, AMOUNT])
    assert cc.verdict(exact)[0] == cc.DIFFERENT


@pytest.mark.parametrize("old, new, tolerance", [
    ([("a", "5000123.4500000123"), ("b", "2.5")], [("a", Decimal("5000123.45")), ("b", Decimal("2.5"))], "0.0000001"),
    ([("a", "4.440892098500626e-16")], [("a", Decimal("0.00"))], "0.000000000000001"),
    ([("a", "-1e-12")], [("a", Decimal(0))], "0.000000000001"), ([("a", "0.00")], [("a", 4.440892098500626e-16)], "0.000000000000001"),
    ([("a", "100000000.1000013"), ("a", "7.300000000000201")], [("a", Decimal("7.3")), ("a", Decimal("100000000.1"))], "0.00001")])
@pytest.mark.parametrize("whole", [False, True])
def test_sums_of_floats_are_said_and_the_tolerance_given_covers_them(old, new, tolerance, whole):
    code, said = cc.verdict(sides(old, new, whole=whole))
    assert code == cc.DIFFERENT and said.endswith(f"with --tolerance {tolerance} no value differs")
    assert cc.verdict(sides(old, new, whole=whole, tolerance=float(tolerance)))[0] == cc.SAME


@pytest.mark.parametrize("old, new", [
    ([("a", "5000123.4500000123"), ("b", "2.51")], [("a", Decimal("5000123.45")), ("b", Decimal("2.5"))]),  # one that is not
    ([("a", "5000123.4500000123"), ("b", "1")], [("a", Decimal("5000123.45"))]), ([("a", "5000123.4510000123")], [("a", Decimal("5000123.45"))]),
    ([("a", "2.5001")], [("a", Decimal("2.5"))]), ([("a", "0.0001")], [("a", 0)]), ([("a", "")], [("a", 0)]),
    ([("a", "5000123.45")], [("a", Decimal("5000123.4500000123"))]),  # the exact side
    # rates and shares, each a real difference below a thousandth
    ([("a", "0.1234567890123456")], [("a", Decimal("0.1239567890123456"))]), ([("a", "0.012345678901234567")], [("a", Decimal("0.0127"))]),
    ([("a", "0.000123456789012345")], [("a", Decimal("0.000987"))]), ([("a", "0")], [("a", Decimal("0.000333333333333333"))]),
    ([("a", "0.000333333333333333")], [("a", 0)]), ([("a", "0")], [("a", 0.0003333333333333333)]),
    ([("a", "1.0833333333333333")], [("a", Decimal("1.0837"))]), ([("a", "1.0833333333333333")], [("a", 1.0837)]),
    ([("a", "0.1234567890123456")], [("a", Decimal("0.1234567900"))]), ([("a", "1.23456789012345e-10")], [("a", Decimal("1.3e-10"))]),
    ([("a", "5000123.4500000123"), ("b", "0.012345678901234567")], [("a", Decimal("5000123.45")), ("b", Decimal("0.0127"))])])
def test_another_difference_is_not_said_to_be_a_sum_of_floats(old, new):
    for whole in (False, True):
        assert cc.verdict(sides(old, new, whole=whole)) == (cc.DIFFERENT, "DIFFERENT")


def test_an_infinite_number_does_not_make_the_others_inexact():
    old = [("a", "Infinity"), ("b", "1234567890123.51")]
    assert cc.verdict(sides(old, [("a", float("inf")), ("b", Decimal("1234567890122.51"))]))[0] == cc.DIFFERENT


def test_a_rounding_that_does_not_show_is_not():
    assert cc.verdict(sides([("a", "0.3"), ("b", "0.1")], [("a", 0.1 + 0.2), ("b", 0.1)]))[1] == "SAME: 2 rows, 2 columns"
    assert cc.verdict(sides([("a", 0.1 + 0.2)], [("a", Decimal("0.3"))]))[1] == "SAME: 1 row, 2 columns"  # an Excel file's number


def test_the_tolerance_is_said():
    old, new = [("a", "10.33"), ("b", "5.00")], [("a", 10.333333), ("b", 5.02)]
    assert len(sides(old, new).changed) == 2
    r = sides(old, new, tolerance=0.005)
    assert [row[0] for row, _ in r.changed] == ["b"] and r.tolerated == 1 and any("by 0.003333 at most" in n for n in r.notes)
    r = sides([("a", "10.33")], [("a", 10.335)], tolerance=0.005)  # the bound is within
    assert cc.verdict(r) == (cc.SAME, "SAME within the tolerance: 1 row, 2 columns")


def test_rows_alike_are_counted():
    r = sides([("a", "1"), ("a", "1"), ("b", "2")], [("a", 1), ("b", 2), ("b", 2)], whole=True)
    assert (r.only_old, r.only_new) == ([("a", 1)], [("b", 2)]) and r.certain
    assert not sides([("a", "1"), ("a", "1")], [("a", 1), ("a", 1)], whole=True).differs


def test_rows_alike_but_for_a_rounding_are_paired():
    old = [("a", "1.33"), ("a", "2.67"), ("a", "9")]
    assert not sides(old, [("a", 9), ("a", 2.6666), ("a", 1.3333)], whole=True, tolerance=0.005).differs
    assert len(sides(old, [("a", 9), ("a", 2.6666), ("a", 1.3333)], whole=True).only_old) == 2


def test_a_key_with_several_rows_is_said():
    r = sides([("a", "1"), ("a", "2")], [("a", 2), ("a", 1)])
    assert not r.differs and any("keys with several rows: 1 on the old side, 1 in the report" in n for n in r.notes)


@pytest.mark.parametrize("old, new, cut, code", [
    (["a"], ["a", "b"], ("cut", None), cc.NOT_PROVED), (["a", "b"], ["a"], ("cut", None), cc.DIFFERENT),
    (["a", "b"], ["a"], (None, "cut"), cc.NOT_PROVED), (["a"], ["a"], ("cut", None), cc.NOT_PROVED), (["a"], ["a"], (None, "cut"), cc.NOT_PROVED),
    ([], [], (None, None), cc.NOT_PROVED), (["a"], [], (None, None), cc.DIFFERENT)])
def test_a_cut_side_is_never_the_same(old, new, cut, code):
    assert cc.verdict(sides([(v, "1") for v in old], [(v, 1) for v in new], cut=cut))[0] == code


def test_a_cut_side_without_a_key_proves_no_changed_value():
    """The row with 1 may be among those left out: 2 is only the nearest of what is there."""
    assert cc.verdict(sides([("a", "1")], [("a", 2)], cut=(None, "cut"), whole=True))[0] == cc.NOT_PROVED
    assert cc.verdict(sides([("a", "1")], [("a", 2)], cut=(None, "cut")))[0] == cc.DIFFERENT  # the group's own figure


@pytest.mark.parametrize("n, cut", [(1000, True), (999, False), (1001, False), (150_000, True), (1_048_575, True), (50, False), (100, True), (1100, False)])
def test_counts_that_look_like_a_limit(n, cut):
    assert c.looks_cut(n) is cut


def test_columns_are_paired_by_name_label_or_hand():
    assert c.match(["REGION", "Sum of amount"], [REGION, AMOUNT], {}) == {0: 0, 1: 1}
    assert c.match(["Zone", "amount"], [REGION, AMOUNT], {"Zone": "region"}) == {0: 0, 1: 1}
    both = [Column("sum_x", ("X",)), Column("avg_x", ("X",))]
    assert c.match(["x"], both, {}) == {}  # which one is not guessed
    with pytest.raises(CompareError, match="no column 'zone'"):
        c.match(["Zone"], [REGION], {"zone": "region"})


def test_a_column_without_a_match_is_not_the_same_until_it_is_ignored():
    names, old, new = ["region", "sum_amount", "margin"], [("a", "1", "5")], [("a", 1)]
    r = sides(old, new, names=names)
    assert cc.verdict(r)[0] == cc.NOT_PROVED and "margin" in r.reasons()[0]
    assert cc.verdict(sides(old, new, names=names, ignored=["margin"]))[0] == cc.SAME
    with pytest.raises(CompareError, match="--ignore nope"):
        sides(old, new, names=names, ignored=["nope"])


def test_a_number_that_reads_two_ways_is_asked():
    with pytest.raises(CompareError) as e:
        sides([("a", "1.234")], [("a", 1234)])
    assert "1.234" in e.value.said(True) and "1.234" not in e.value.said(False) and "--decimal" in e.value.said(False)
    assert not sides([("a", "1.234")], [("a", 1234)], how=Reading(",")).differs
    assert not sides([("a", "1.234"), ("b", "0,5")], [("a", 1234), ("b", 0.5)]).differs  # another number of the file tells
    with pytest.raises(CompareError, match="same way"):
        sides([("a", "1.25"), ("b", "0,5")], [("a", 1.25), ("b", 0.5)])


def test_a_value_that_cannot_be_read_names_its_line():
    with pytest.raises(CompareError, match="line 3, column sum_amount: not a number"):
        sides([("a", "1"), ("b", "n/a")], [("a", 1), ("b", None)])
    assert not sides([("a", "1"), ("b", "n/a")], [("a", 1), ("b", None)], how=Reading(empty=frozenset({"n/a"}))).differs


def test_empty_text_and_no_value():
    r = sides([("a", ""), ("", "2")], [("a", None), (None, 2)])
    assert not r.differs
    said = sides([("", "2")], [("", 2)])
    assert not said.differs and any("no value count as the same" in n for n in said.notes)
    a, b = (Side(["region", "sum_amount"], [(v, 2)]) for v in ("", None))
    assert c.compare(a, b, [REGION, AMOUNT]).differs  # two databases do tell them apart


@pytest.mark.parametrize("old, new, first, said", [
    ("2026-03-01", date(2026, 3, 1), 6, None), ("2026-03-02", date(2026, 3, 2), 0, None),
    ("2026-03-02", date(2026, 3, 1), 6, "named by a Monday, and the board's start on Sunday")])
def test_weeks_follow_the_board(old, new, first, said):
    week = Column("day", ("Day",), Kind.DAY, key=True, grain="week")
    r = sides([(old, "1")], [(new, 1)], (week, AMOUNT), first_day=first)
    assert r.differs is bool(said) and (not said or any(said in n for n in r.notes))


def test_weeks_that_start_on_sunday_are_named():
    week = Column("day", ("Day",), Kind.DAY, key=True, grain="week")
    r = sides([("2026-03-01", "1")], [(date(2026, 3, 2), 1)], (week, AMOUNT))
    assert r.differs and any("Sunday" in n for n in r.notes)


def test_times_are_compared_to_the_second_when_the_old_side_stops_there():
    at = Column("at", ("At",), Kind.INSTANT)
    new = [(datetime(2026, 3, 1, 8, 0, 1, 250_000), 1)]
    r = sides([("2026-03-01 08:00:01", "1")], new, (at, AMOUNT), whole=True)
    assert not r.differs and any("to the second" in n for n in r.notes) and any("read in UTC" in n for n in r.notes)
    assert sides([("2026-03-01 08:00:01.5", "1")], new, (at, AMOUNT), whole=True).differs


def test_a_text_column_that_holds_numbers_is_compared_as_numbers():
    assert not sides([("a", "1.50")], [("a", Decimal("1.5"))], (REGION, Column("x", (), Kind.TEXT, adds_up=False))).differs
    assert sides([("07", "1")], [("7", 1)]).differs  # a text is


def test_many_rows_that_all_differ_end():
    n = 20_000
    r = sides([("a", f"{i}.5") for i in range(n)], [("a", i + 0.25) for i in range(n)], whole=True)
    assert len(r.only_old) == len(r.only_new) == n


# --- the files ---

def read(tmp_path, data, name="old.csv", most=100, **more):
    (tmp_path / name).write_bytes(data)
    return c.read_file(tmp_path / name, most, **more)


@pytest.mark.parametrize("data", [
    b"a,b\n1,2\n", b"a;b\n1;2\n", b"a\tb\n1\t2\n", b"\xef\xbb\xbfa,b\r\n1,2\r\n", b"sep=;\r\na;b\r\n1;2\r\n", "a\tb\r\n1\t2\r\n".encode("utf-16"),
    b"a,b,\n1,2,\n", b"\n\na,b\n\n1,2\n\n"])
def test_csv_files_of_many_tools(tmp_path, data):
    side = read(tmp_path, data)
    assert (side.columns, side.rows) == (["a", "b"], [("1", "2")])


def test_a_decimal_comma_does_not_pass_for_a_separator(tmp_path):
    assert read(tmp_path, b"region;net\nNorth;1,5\nSouth;2,5\n").rows == [("North", "1,5"), ("South", "2,5")]


def test_an_old_encoding_is_said(tmp_path):
    side = read(tmp_path, "région,n\nÉté,1\n".encode("cp1252"))
    assert side.columns[0] == "région" and side.rows[0][0] == "Été" and any("Windows-1252" in n for n in side.notes)


@pytest.mark.parametrize("data, why", [(b"", "empty"), (b"a,b\n1\n", "line 2 has 1 values for 2"), (b"a,a\n1,2\n", "two columns"),
                                       (b"a,b\n\0\1,2\n", "not a CSV")])
def test_a_file_that_is_not_a_table_is_refused(tmp_path, data, why):
    with pytest.raises(CompareError, match=why):
        read(tmp_path, data)


def test_lines_are_numbered_as_an_editor_does(tmp_path):
    assert read(tmp_path, b'a,b\n"x\ny",1\n\nz,2\n').lines == [2, 5]


def test_a_row_whose_values_are_all_empty_is_a_row(tmp_path):
    side = read(tmp_path, b"region,sum_amount\nN,10\n,\n\n")
    assert side.rows == [("N", "10"), ("", "")] and side.lines == [2, 3] and "empty lines left out: 1" in side.notes
    both = [("N", 10), (None, None)]
    for whole in (False, True):
        lone, pair = (c.compare(side, Side(["region", "sum_amount"], new), [REGION, AMOUNT], whole=whole) for new in (both[:1], both))
        assert cc.verdict(lone)[0] == cc.DIFFERENT and lone.only_old == [(None, None)]
        assert cc.verdict(pair)[0] == cc.SAME
    assert read(tmp_path, b"a\n1\n\n2\n").rows == [("1",), (None,), ("2",)]  # of one column: an empty line may be its empty value


def test_an_empty_row_in_a_sheet(tmp_path):
    """In the middle it is a row; under the last one, it is only the rest of the sheet."""
    book = openpyxl.Workbook()
    for row in (["region", "sum_amount"], ["N", 10], [None, None], ["S", 5], [None, None], ["", None]):
        book.active.append(row)
    book.active["A9"].number_format = "0.00"
    book.save(tmp_path / "old.xlsx")
    side = c.read_file(tmp_path / "old.xlsx", 100)
    assert side.rows == [("N", 10), (None, None), ("S", 5)] and any("empty rows at the end left out" in n for n in side.notes)
    new = Side(["region", "sum_amount"], [("N", 10), ("S", 5)])
    assert cc.verdict(c.compare(side, new, [REGION, AMOUNT], whole=True))[0] == cc.DIFFERENT


def test_small_tables_against_a_plain_count_of_their_rows(tmp_path):
    """Any table, written and read back: the same when, and only when, the two have the same rows as many times each."""
    pick = random.Random(7)
    values = {"region": [None, "", "a", "b", " a", "07"], "day": [None, date(2026, 3, 1), date(2026, 3, 2)],
              "x": [None, 0, 1, Decimal("2.50"), Decimal("-0.01")], "y": [None, 0.5, 3.0]}
    kinds = {"region": Kind.TEXT, "day": Kind.DAY, "x": Kind.NUMBER, "y": Kind.NUMBER}
    seen = Counter()
    for _ in range(4_000):
        names = pick.sample(list(values), pick.randint(1, 4))
        row = lambda names=names: tuple(pick.choice(values[n]) if pick.random() > .3 else None for n in names)
        new = [row() for _ in range(pick.randint(0, 5))]
        old = pick.sample(new, len(new))
        change = pick.choice(["none", "none", "add", "empty", "drop", "one"])
        if change in ("add", "empty"):
            old.insert(pick.randint(0, len(old)), row() if change == "add" else (None,) * len(names))
        elif change == "drop" and old:
            old.pop()
        elif change == "one" and old:
            old[0] = row()
        excel = pick.random() < .05
        path = tmp_path / ("t.xlsx" if excel else "t.csv")
        if excel:
            book = openpyxl.Workbook()
            for r in (names, *old):
                book.active.append(r)
            book.save(path)
            while old and all(v in (None, "") for v in old[-1]):  # nothing tells them from the rest of the sheet
                old.pop()
        else:
            with open(path, "w", newline="", encoding="utf-8") as f:
                csv.writer(f, delimiter=pick.choice(",;\t"), lineterminator=pick.choice(["\n", "\r\n"])).writerows([names, *old])
        columns = [Column(n, (), kinds[n]) for n in names]
        r = c.compare(c.read_file(path, 100), Side(names, new), columns, whole=True, how=Reading("."))
        plain = [Counter(tuple(None if v == "" else v for v in t) for t in rows) for rows in (old, new)]
        want = cc.DIFFERENT if plain[0] != plain[1] else cc.SAME if old else cc.NOT_PROVED
        assert cc.verdict(r)[0] == want, (path.read_bytes() if not excel else old, new)
        seen[want] += 1
    assert min(seen.values()) > 100


def test_a_file_past_the_limit_is_cut(tmp_path):
    side = read(tmp_path, b"a\n" + b"1\n" * 5, most=3)
    assert len(side.rows) == 3 and "first 3 rows" in side.cut
    assert read(tmp_path, b"a\n" + b"1\n" * 3, most=3).cut is None


def test_an_excel_file(tmp_path):
    book = openpyxl.Workbook()
    book.active.append(["day", "region", "amount"])
    book.active.append([datetime(2026, 3, 1), "North", 12.5])
    book.active.append([datetime(2026, 4, 1), "South", None])
    book.create_sheet("Other").append(["x"])
    book.save(tmp_path / "old.xlsx")
    side = c.read_file(tmp_path / "old.xlsx", 100)
    assert side.columns == ["day", "region", "amount"] and side.rows[1] == (datetime(2026, 4, 1), "South", None)
    assert any("Other" in n for n in side.notes)
    with pytest.raises(CompareError, match="no sheet 'Nope'"):
        c.read_file(tmp_path / "old.xlsx", 100, "Nope")
    (tmp_path / "bad.xlsx").write_bytes(b"not a zip")
    with pytest.raises(CompareError, match="not an Excel workbook"):
        c.read_file(tmp_path / "bad.xlsx", 100)


# --- the command ---

REPORT = """\
id: {id}
title: Orders
{extra}
sql: select region, order_date, amount, channel, "CreatedAt" as at from sales.orders where region <> :skip
parameters: [{{name: skip, default: West}}]
result_columns:
  - {{name: region, label: Zone, groupable: true, filterable: true}}
  - {{name: order_date, type: date, groupable_rows: true, grains: [month, week]}}
  - {{name: amount, label: Net, type: number, measures: [sum, avg]}}
  - {{name: channel, visible: false}}
  - {{name: at, type: timestamp}}
view: {{rows: [order_date], columns: [region], measures: [{{field: amount, aggregation: sum}}], grains: {{order_date: month}}}}
"""
GROUPS = "select date_trunc('month', order_date) as month, region as zone, sum(amount) as net from sales.orders where region <> 'West' group by 1, 2"


@pytest.fixture
def folder(tmp_path, warehouse_url):
    (tmp_path / "datasources.yml").write_text(f"default: '{warehouse_url}'\n")
    (tmp_path / "orders.yml").write_text(REPORT.format(id="orders", extra=""))
    return tmp_path


def old_csv(folder, warehouse_url, sql=GROUPS, name="old.csv", options=""):
    out = folder / name
    with duckdb.connect(warehouse_url.removeprefix("duckdb:///").partition("?")[0], read_only=True) as con:
        con.execute(f"copy ({sql}) to '{out}' (header{options})")
    return out


def run(capsys, folder, old, *extra):
    code = main(["compare", "orders", str(old), "--reports", str(folder), *extra])
    said = capsys.readouterr()
    return code, said.out + said.err


def test_the_old_export_of_a_migrated_report(folder, warehouse_url, capsys):
    old = old_csv(folder, warehouse_url)
    code, said = run(capsys, folder, old)
    assert code == 0 and said.startswith("SAME: 12 rows, 3 columns")
    assert "month = order_date" in said and "net = sum_amount" in said and "skip=West (not given: its default)" in said
    assert "Not compared:" in said and "filters and the period of the old file" in said
    old.write_text(old.read_text().replace("North", "Nord"))
    code, said = run(capsys, folder, old, "--show", "0")
    assert code == 1 and "Nord" not in said and "North" not in said and "only on the old side: 4" in said


def test_a_localised_export(folder, warehouse_url, capsys):
    sql = ("select strftime(month, '%d/%m/%Y') as \"Mois\", zone as \"Zone\", replace(cast(net as varchar), '.', ',') as \"Net (€)\" "
           f"from ({GROUPS})")
    old = old_csv(folder, warehouse_url, sql, options=", delimiter ';'")
    assert run(capsys, folder, old, "--column", "Mois=order_date")[0] == 2  # 01/02/2026 is asked, not guessed
    code, said = run(capsys, folder, old, "--column", "Mois=order_date", "--date-format", "%d/%m/%Y")
    assert code == 0, said


def test_another_grouping_measure_and_filter(folder, warehouse_url, capsys):
    old = old_csv(folder, warehouse_url, "select date_trunc('week', order_date) as week, avg(amount) as a, count(*) as count from sales.orders "
                  "where region = 'North' group by 1")
    code, said = run(capsys, folder, old, "--by", "order_date:week", "--measure", "amount:avg", "--measure", "count", "--filter", "region=North",
                     "--column", "a=avg_amount")
    assert code == 0, said
    assert "filters: region in North" in said and "total     count" in said and "total     avg_amount" not in said
    code, said = run(capsys, folder, old_csv(folder, warehouse_url, "select 1 as net"), "--by", "none")
    assert code == 1 and "the only row: sum_amount old 1" in said


@pytest.mark.parametrize("extra, why", [
    (["--by", "nope"], "not a field"), (["--by", "order_date:day"], "cannot be grouped by day"), (["--by", "amount"], "cannot be grouped"),
    (["--measure", "amount:median"], "not allowed"), (["--measure", "amount"], "FIELD:AGG"), (["--filter", "amount=1"], "not filterable"),
    (["--column", "x"], "OLD=NEW"), (["--timezone", "Nowhere/X"], "not a zone"), (["--view", "detail", "--by", "region"], "aggregate view"),
    (["--key", "nope"], "--key nope"), (["-p", "nope=1"], "nope"), (["--rights", "x"], "no access.yml"), (["--sheet", "x"], "Excel")])
def test_what_the_report_does_not_allow_is_refused(folder, warehouse_url, capsys, extra, why):
    code, said = run(capsys, folder, old_csv(folder, warehouse_url), *extra)
    assert code == 2 and why in said, said


def test_the_rows_of_a_report(folder, warehouse_url, capsys):
    rows = "select region, order_date, amount, \"CreatedAt\" as at from sales.orders where region <> 'West'"
    old = old_csv(folder, warehouse_url, rows + " order by amount")
    code, said = run(capsys, folder, old, "--view", "detail")
    assert code == 0 and "SAME: 180 rows, 4 columns" in said and "hidden fields: channel" in said and "none, whole rows" in said
    code, said = run(capsys, folder, old_csv(folder, warehouse_url, rows + " limit 100"), "--view", "detail")
    assert code == 3 and "exactly 100 rows looks like a limit" in said
    code, said = run(capsys, folder, old, "--view", "detail", "--old-complete")
    assert code == 1 and "only in the report: 80" in said


def test_a_report_cut_at_the_limit_is_not_the_same(folder, warehouse_url, capsys, monkeypatch):
    monkeypatch.setattr(cc, "MAX_ROWS", 50)
    rows = "select region, order_date, amount, \"CreatedAt\" as at from sales.orders where region <> 'West'"
    code, said = run(capsys, folder, old_csv(folder, warehouse_url, rows), "--view", "detail")
    assert code == 3 and "only 50 rows were read" in said


def test_groups_past_the_limit_are_not_the_same(folder, warehouse_url, capsys, monkeypatch):
    monkeypatch.setattr(cc.q, "MAX_GROUPS", 5)
    code, said = run(capsys, folder, old_csv(folder, warehouse_url, GROUPS + " order by 1, 2 limit 5"))
    assert code == 3 and "only 5 groups were read" in said


def test_a_query_and_another_report(folder, capsys):
    (folder / "old.sql").write_text(GROUPS.replace("'West'", ":skip") + ";\n")
    assert run(capsys, folder, folder / "old.sql")[0] == 0
    code, said = run(capsys, folder, folder / "old.sql", "-p", "skip=North")
    assert code == 0 and "skip=North" in said and "not given" not in said  # both sides take it
    (folder / "before.yml").write_text(REPORT.format(id="before", extra="").replace("amount, channel", "amount + 1 as amount, channel"))
    code, said = run(capsys, folder, folder / "before.yml")
    assert code == 1 and "report before" in said
    (folder / "old.sql").write_text("select :other as x")
    assert run(capsys, folder, folder / "old.sql")[0] == 2
    assert run(capsys, folder, folder / "old.sql", "--decimal", ",")[0] == 2


def test_the_access_rules_hold(folder, warehouse_url, capsys):
    old = old_csv(folder, warehouse_url)
    (folder / "access.yml").write_text("providers: [x]\nrights: {finance: {emails: [a@example.com]}}\n")
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="rights: [finance]"))
    code, said = run(capsys, folder, old)
    assert code == 2 and "--rights" in said
    assert run(capsys, folder, old, "--rights", "finance")[0] == 0


def test_nothing_goes_to_a_log(folder, warehouse_url, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("YAMLBOARD_LOG_DIR", str(tmp_path / "logs"))
    said, log = [], logging.getLogger("yamlboard")
    before = list(log.handlers)
    monkeypatch.setattr(logging.lastResort, "emit", lambda record: said.append(record))
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="").replace("order_date, amount", "order_date, cast('zorro' as int) as amount"))
    code, out = run(capsys, folder, old_csv(folder, warehouse_url))
    assert code == 2 and "the database failed" in out and "zorro" in out
    code, out = run(capsys, folder, folder / "old.csv", "--show", "0")
    assert code == 2 and "zorro" not in out
    assert not said and not (tmp_path / "logs").exists() and log.handlers == before


def test_no_header_is_not_a_leak(folder, warehouse_url, capsys):
    """The first row of data then stands for the names: with --show 0, columns that match nothing are named by letter."""
    old = old_csv(folder, warehouse_url)
    old.write_text("zorro,order_date,sum_amount\n" + "\n".join(f"{r},{d},{n}" for d, r, n in (x.split(",") for x in old.read_text().splitlines()[1:])))
    code, said = run(capsys, folder, old, "--show", "0")
    assert "zorro" not in said and "without a match in the report: 1, at A" in said, said
    assert "zorro" in run(capsys, folder, old)[1]
    old.write_text("zorro,12.5\nNorth,3\n")
    for extra in ((), ("--column", "x=region")):
        code, said = run(capsys, folder, old, "--show", "0", *extra)
        assert code == 2 and "zorro" not in said and "12.5" not in said and "--column" in said
    old.write_text("zorro,zorro\n1,2\n")
    assert "zorro" not in run(capsys, folder, old, "--show", "0")[1]


def test_letters_as_a_spreadsheet_has_them():
    assert [c.letter(i) for i in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]


@pytest.mark.parametrize("sql", ["delete from sales.orders", "drop table sales.orders", "select 1 as x; delete from sales.orders"])
def test_a_sql_file_runs_inside_a_select(folder, capsys, monkeypatch, sql):
    """A rollback does not undo a statement on ClickHouse and Trino: it is never sent bare."""
    sent, execute = [], cc.execute
    monkeypatch.setattr(cc, "execute", lambda e, s, r: sent.append(s.sql) or execute(e, s, r))
    (folder / "old.sql").write_text(sql)
    assert run(capsys, folder, folder / "old.sql")[0] == 2
    assert all(s.startswith("SELECT") for s in sent) and sql in sent[-1] and "LIMIT 200001" in sent[-1]


def test_a_parameter_the_sql_file_does_not_use_is_said(folder, capsys):
    (folder / "old.sql").write_text(GROUPS + " -- as it was")
    code, said = run(capsys, folder, folder / "old.sql")
    assert code == 0 and "parameters that old.sql does not use, and so does not apply: skip" in said


def _trail(path):
    keys = ("event", "outcome", "reason", "channel", "report", "view", "rows")
    return [tuple(json.loads(line)[k] for k in keys) for line in path.read_text().splitlines()]


def test_the_audit_trail_has_what_was_read(folder, warehouse_url, capsys):
    trail, old = folder / "audit.jsonl", old_csv(folder, warehouse_url)
    (folder / "old.sql").write_text(GROUPS)
    assert run(capsys, folder, old, "--audit", str(trail))[0] == 0
    assert run(capsys, folder, folder / "old.sql", "--show", "0", "--audit", str(trail))[0] == 0
    assert _trail(trail) == [("read", "ok", None, "command", "orders", v, 12) for v in ("aggregate", "aggregate", "query")]
    trail.unlink()
    old.write_text("Mois,x\n1,2\n")  # read, then nothing to compare: one line
    assert run(capsys, folder, old, "--audit", str(trail))[0] == 2 and len(_trail(trail)) == 1
    trail.unlink()
    (folder / "access.yml").write_text("providers: [x]\nrights: {finance: {emails: [a@example.com]}}\n")
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="rights: [finance]"))
    assert run(capsys, folder, old, "--audit", str(trail))[0] == 2
    assert _trail(trail) == [("read", "refused", "rights", "command", "orders", "aggregate", None)]
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="").replace("sales.orders", "sales.nope"))
    assert run(capsys, folder, old, "--audit", str(trail))[0] == 2 and _trail(trail)[-1][1:3] == ("failed", "database")


@pytest.mark.parametrize("fails", ["at once", "later"])
def test_nothing_is_shown_that_cannot_be_recorded(folder, warehouse_url, capsys, monkeypatch, fails):
    old = old_csv(folder, warehouse_url)
    trail = folder / "missing" / "a" if fails == "at once" else folder / "a"
    if fails == "later":
        monkeypatch.setattr(cc.audit, "_to_file", lambda path, data: (_ for _ in ()).throw(OSError("disk full")))
    code, said = run(capsys, folder, old, "--audit", str(trail))
    assert code == 2 and "nothing is shown" in said and "SAME" not in said and "total" not in said


def test_the_report_s_own_limit_is_not_proved_until_it_is_meant(folder, warehouse_url, capsys):
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="").replace(":skip", ":skip limit 1000"))
    old = old_csv(folder, warehouse_url)
    code, said = run(capsys, folder, old)
    assert code == 3 and "the report: its SQL has a row limit" in said and "--report-complete" in said
    assert run(capsys, folder, old, "--report-complete")[0] == 0


def test_the_limit_of_an_old_query_or_report_is_not_proved(folder, capsys):
    """The first rows of the two match: what the limit left out was never seen."""
    (folder / "old.sql").write_text(GROUPS + " order by 1, 2 limit 12")
    code, said = run(capsys, folder, folder / "old.sql")
    assert code == 3 and "old.sql: its SQL has a row limit" in said and "--old-complete" in said
    assert run(capsys, folder, folder / "old.sql", "--old-complete")[0] == 0
    (folder / "before.yml").write_text(REPORT.format(id="before", extra="").replace(":skip", ":skip limit 1000"))
    assert run(capsys, folder, folder / "before.yml")[0] == 3
    assert run(capsys, folder, folder / "before.yml", "--old-complete")[0] == 0
    rows = "select region, order_date, amount, \"CreatedAt\" as at from (select *, row_number() over (order by order_id) i from sales.orders where region <> 'West')"
    (folder / "old.sql").write_text(rows + " where i <= 100")  # a limit it does not see, but a count that looks like one
    (folder / "orders.yml").write_text(REPORT.format(id="orders", extra="").replace(
        "from sales.orders where region <> :skip", "from (select *, row_number() over (order by order_id) i from sales.orders where region <> :skip) where i <= 100"))
    code, said = run(capsys, folder, folder / "old.sql", "--view", "detail")
    assert code == 3 and "exactly 100 rows" in said


def test_a_cut_that_was_read_is_not_settled_by_an_option(folder, warehouse_url, capsys, monkeypatch):
    monkeypatch.setattr(cc.q, "MAX_GROUPS", 5)
    old = old_csv(folder, warehouse_url, GROUPS + " order by 1, 2 limit 5")
    assert run(capsys, folder, old, "--old-complete", "--report-complete")[0] == 3


@pytest.mark.parametrize("sql, limited", [
    ("select 1 limit 10", True), ("select 1\nLIMIT :n", True), ("select top 10 a from t", True), ("select top (:n) a from t", True),
    ("select 1 fetch first 5 rows only", True), ("select 1 where rownum <= 5", True), ("select a from t tablesample bernoulli (1)", True),
    ("select 'limit 10' as a -- limit 5", False), ('select "limit", stop, topic from t', False), ("select unlimited from t", False),
    ("select c.limit, c.top from c", False), ('select "c".limit from c', False), ("select 1 limit all", False), ("select 1 LIMIT NULL", False),
    ("select 1 limit all offset 10", True), ("select 1 offset :n", True), ("select 1 offset 0", False), ("select c.limit from c limit 5", True),
    ("select a from t sample (10)", True), ("select a from t sample row (:n rows)", True), ("select a from t sample block (0.5)", True),
    ("select a from t SAMPLE 0.1", True), ("select sample, top from t", False), ("select sample::int, top::int from t", False),
    ("select t.sample from t", False), ("select 1 offset (5)", True), ("select 1 offset ( 0 )", False), ("select 1 offset @n rows", True),
    ("select 1 offset $1", True), ("select 1 offset ?", True), ("select top (@n) a from t", True), ("select top ? a from t", True),
    ("select first 10 a from t", True), ("select skip 5 first 10 a from t", True), ("select skip 5 a from t", True),
    ("select 1 fetch 5 rows only", True), ("select first, skip, fetch, a from t", False), ("select first(a) from t", False),
    ("select a.first, offset from a", False)])
def test_row_limits_are_seen_in_sql(sql, limited):
    assert cc.has_limit(sql) is limited


def test_an_error_nobody_expected_is_not_a_difference(folder, warehouse_url, capsys, monkeypatch):
    """Python would exit with 1."""
    monkeypatch.setattr(cc.compare, "compare", lambda *a, **k: 1 / 0)
    old, trail = old_csv(folder, warehouse_url), folder / "audit.jsonl"
    code, said = run(capsys, folder, old, "--audit", str(trail))
    assert code == 2 and "unexpected ZeroDivisionError: division by zero" in said
    code, said = run(capsys, folder, old, "--show", "0")
    assert code == 2 and "ZeroDivisionError" in said and "division" not in said
    monkeypatch.setattr(cc.compare, "compare", lambda *a, **k: int("zorro"))
    code, said = run(capsys, folder, old, "--show", "0")
    assert code == 2 and "ValueError" in said and "zorro" not in said


def test_a_number_past_all_numbers(folder, warehouse_url, capsys):
    old = folder / "old.csv"
    old.write_text("order_date,region,sum_amount\n2026-01-01,North,1e99999999999999999999\n")
    code, said = run(capsys, folder, old)
    assert code == 2 and "line 2, column sum_amount: not a number" in said
    assert sides([("a", "1e5000")], [("a", Decimal("1e6000"))]).changed and sides([("a", "1e-5000")], [("a", 0)]).changed


# --- a board with its own days ---

NY = "America/New_York"
CLOCK = """\
id: orders
title: Orders
sql: select created, wall, n from t
result_columns:
  - {name: created, type: timestamp, groupable: true, filterable: true, grains: [hour, day, week, month]}
  - {name: wall, type: timestamp, local_time: true, groupable: true, grains: [hour, day, week]}
  - {name: n, type: integer, measures: [sum]}
view: {rows: [created], measures: [{field: n, aggregation: sum}], grains: {created: day}}
"""


@pytest.fixture
def ny(tmp_path):
    """A row every 20 minutes, across both changes of the clock of New York in 2026 (8 March, 1 November); ``wall`` is what it showed."""
    first = [datetime(2026, 3, 5) + timedelta(minutes=20 * i) for i in range(6 * 72)]
    rows = [(at, at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(NY)).replace(tzinfo=None), i % 7 + 1)
            for i, at in enumerate([*first, *(t + timedelta(days=238) for t in first)])]
    with duckdb.connect(str(tmp_path / "w.duckdb")) as con:
        con.execute("create table t(created timestamp, wall timestamp, n integer)")
        con.executemany("insert into t values (?, ?, ?)", rows)
    (tmp_path / "datasources.yml").write_text(f"default: 'duckdb:///{tmp_path / 'w.duckdb'}'\n")
    (tmp_path / "orders.yml").write_text(CLOCK)
    (tmp_path / "board.yml").write_text(f"time_zone: {NY}\nfirst_day: sunday\n")
    return tmp_path, rows


def old_periods(folder, rows, start, name="old.csv"):
    """The old tool's file: the sum of n by the period that ``start`` gives of a row's wall clock, computed in Python alone."""
    total = {}
    for _, wall, n in rows:
        total[start(wall)] = total.get(start(wall), 0) + n
    (folder / name).write_text("created,n\n" + "".join(f"{k},{v}\n" for k, v in total.items()))
    return folder / name


def sunday(at):
    return at.date() - timedelta(days=(at.weekday() + 1) % 7)


@pytest.mark.parametrize("by", ["created", "wall"])
@pytest.mark.parametrize("grain, start", [("day", datetime.date), ("week", sunday)])
def test_the_days_and_weeks_of_the_board(ny, capsys, by, grain, start):
    folder, rows = ny
    old = old_periods(folder, rows, start)
    more = ["--column", "created=wall"] if by == "wall" else []
    code, said = run(capsys, folder, old, "--by", f"{by}:{grain}", *more)
    assert code == 0 and f"days: counted in {NY}, weeks start on Sunday" in said, said
    (folder / "board.yml").unlink()  # the same file against UTC days, and Mondays
    code, said = run(capsys, folder, old, "--by", f"{by}:{grain}", *more)
    assert code == (0 if (by, grain) == ("wall", "day") else 1) and "days: counted in UTC, weeks start on Monday" in said
    if grain == "week":
        assert "each old week is named by a Sunday, and the board's start on Monday" in said


def test_the_rows_of_a_new_york_board(ny, capsys):
    """Times as three old tools write them: in UTC, with their offset, and as the clock showed, which needs --timezone."""
    folder, rows = ny
    offset = lambda at: at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(NY)).isoformat()
    for name, write, more in (("utc", lambda at: f"{at}Z", []), ("offset", offset, []), ("bare", lambda at: offset(at)[:19], ["--timezone", NY]),
                              ("paris", lambda at: at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Europe/Paris")).isoformat()[:19],
                               ["--timezone", "Europe/Paris"])):
        old = folder / f"{name}.csv"
        old.write_text("created,wall,n\n" + "".join(f"{write(at)},{wall if name != 'paris' else write(at)},{n}\n" for at, wall, n in rows))
        code, said = run(capsys, folder, old, "--view", "detail", *more)
        assert code == 0, (name, said)
    code, said = run(capsys, folder, folder / "bare.csv", "--view", "detail")
    assert code == 1 and "name no zone: read in UTC" in said and " -05:00" in said  # shown as the board shows it


def test_an_hour_that_comes_twice(ny, capsys):
    folder, rows = ny
    hours = {}
    for at, _, n in rows:
        hours[at.replace(minute=0)] = hours.get(at.replace(minute=0), 0) + n
    old = folder / "old.csv"
    old.write_text("created,n\n" + "".join(f"{k}Z,{v}\n" for k, v in hours.items()))
    assert run(capsys, folder, old, "--by", "created:hour")[0] == 0
    # A tool that groups by the time on the wall has one row for the two hours: a real difference, and it is shown
    code, said = run(capsys, folder, old_periods(folder, rows, lambda w: w.replace(minute=0)), "--by", "created:hour", "--timezone", NY)
    assert code == 1 and "only on the old side: 1, only in the report: 2" in said and "2026-11-01 01:00:00" in said, said
    assert run(capsys, folder, old_periods(folder, rows, lambda w: w.replace(minute=0)), "--by", "wall:hour", "--column", "created=wall")[0] == 0


def test_a_wrong_board_file_stops_it(ny, capsys):
    folder, rows = ny
    old = old_periods(folder, rows, datetime.date)
    (folder / "board.yml").write_text("first_day: friday\n")
    code, said = run(capsys, folder, old)
    assert code == 2 and "board.yml" in said


def test_a_time_with_a_zone_is_read_in_utc():
    assert cc._utc(datetime(2026, 7, 1, 2, tzinfo=ZoneInfo("Europe/Paris"))) == datetime(2026, 7, 1)
    assert cc._utc(datetime(2026, 7, 1, tzinfo=timezone.utc)) == datetime(2026, 7, 1)
