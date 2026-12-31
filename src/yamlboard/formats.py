"""How the board writes a number and a date: ``numbers`` and ``dates`` of a report, else of its ``board.yml``, else its
language's, else as yamlboard always did (docs/design/region.md).

Only on screen and in emails. Inside, a day stays ISO text (``2026-03-01``, ``2026-03``), the key of a colour, of a click and
of the order of the bands: ``say`` turns it into the board's at the last moment, and ``vega`` does the same in a chart.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from yamlboard import times
from yamlboard.i18n import tr

# How a number reads, by its look: the thousands separator, the decimal point. The space is a narrow no-break one,
# so a number never wraps.
NUMBER_STYLES = {"1 234.56": ("\u202f", "."), "1,234.56": (",", "."), "1 234,56": ("\u202f", ","),
                 "1234.56": ("", "."), "1.234,56": (".", ","), "1'234.56": ("'", ".")}
# How a day reads, by its look: the order of its parts, and what is between them.
DATE_STYLES = {"2026-12-31": ("ymd", "-"), "31/12/2026": ("dmy", "/"), "31.12.2026": ("dmy", "."), "31-12-2026": ("dmy", "-"),
               "12/31/2026": ("mdy", "/"), "2026/12/31": ("ymd", "/")}
# Where the sign of a currency goes, by its look: before the number, and whether a space is between them.
MONEY_STYLES = {"€1": (True, False), "€ 1": (True, True), "1 €": (False, True)}
# The signs that name one currency (``$`` is the US dollar's here). Another is written by its code: CAD, CHF, SEK.
SIGNS = {"EUR": "€", "USD": "$", "GBP": "£", "JPY": "¥", "INR": "₹", "KRW": "₩", "ILS": "₪", "UAH": "₴", "TRY": "₺", "VND": "₫",
         "BRL": "R$"}
Sign = tuple[str, str]  # what goes before a number and after it
NO_SIGN: Sign = ("", "")
# The tables' keys, for the schemas.
MoneyStyle = Literal["€1", "€ 1", "1 €"]
NumberStyle = Literal["1 234.56", "1,234.56", "1 234,56", "1234.56", "1.234,56", "1'234.56"]
DateStyle = Literal["2026-12-31", "31/12/2026", "31.12.2026", "31-12-2026", "12/31/2026", "2026/12/31"]
_DAY, _MONTH = r"^(\d{4})-(\d\d)-(\d\d)(?=$|[ T])", r"^(\d{4})-(\d\d)$"
_PART = {"y": 1, "m": 2, "d": 3}


@dataclass(frozen=True)
class Formats:
    """``numbers``: a key of ``NUMBER_STYLES``; ``dates``: one of ``DATE_STYLES``; ``money``: one of ``MONEY_STYLES``. None: as
    yamlboard writes them, the sign of a currency before its number."""

    numbers: str | None = None
    dates: str | None = None
    money: str | None = None

    def sign(self, currency: str | None) -> Sign:
        """What a currency (``EUR``) puts before a number and after it. A code always has its space."""
        if not currency:
            return NO_SIGN
        first, spaced = MONEY_STYLES[self.money or "€1"]
        sign = SIGNS.get(currency, currency)
        space = "\u00a0" if spaced or sign == currency else ""
        return (sign + space, "") if first else ("", space + sign)

    def restyle(self, text: str) -> str:
        """A number written by Python (``1,234.5``) with the board's separators."""
        if self.numbers is None:
            return text
        thousands, point = NUMBER_STYLES[self.numbers]
        return text.replace(",", "\0").replace(".", point).replace("\0", thousands)

    def number(self, value: Any, otherwise: str) -> str:
        """A value with the board's separators, to 12 digits as a chart's tooltip; ``otherwise``: what is shown when the board
        has none, or when it is no number."""
        if self.numbers is None or isinstance(value, bool) or not isinstance(value, int | float | Decimal) or math.isnan(value):
            return otherwise
        return self.restyle(f"{value:,}" if isinstance(value, int) else f"{value:,.12g}")

    def _order(self, month: bool = False) -> list[str]:
        order = DATE_STYLES[self.dates or "2026-12-31"][0]
        return [p for p in order if p != "d"] if month else list(order)

    def _pattern(self, group: str, month: bool = False) -> str:
        """The replacement of a day (or a month) by its groups, ``group`` being what comes before their number."""
        return DATE_STYLES[self.dates or "2026-12-31"][1].join(f"{group}{_PART[p]}" for p in self._order(month))

    def say(self, text: str) -> str:
        """A day or a month in ISO (``2026-03-01``, ``2026-03-01 08:00``, ``2026-03``) as the board writes it. Any other text as
        it is: ``2026-W10``, ``2026-Q1``, ``(empty)``."""
        if self.dates is None:
            return text
        return re.sub(_MONTH, self._pattern("\\", True), re.sub(_DAY, self._pattern("\\"), text))

    def day(self, value: date) -> str:
        """A day, or an instant to the minute."""
        return self.say(f"{value:%Y-%m-%d %H:%M}" if isinstance(value, datetime) else value.isoformat())

    def span(self, name: str, lo: date, hi: date) -> str:
        """The dates a period (``times.PERIODS``) covers, its two bounds as the board's clock shows them: one day alone, and the
        time only of the last hour."""
        if isinstance(lo, datetime) and isinstance(hi, datetime) and name != "last_hour":
            lo, hi = lo.date(), hi.date()
        return self.day(lo) if lo == hi else tr("{start} to {end}", start=self.day(lo), end=self.day(hi))

    def period(self, name: str, lo: date, hi: date) -> str:
        """A period and the dates it covers now: ``Last 7 days (2026-05-03 to 2026-05-10)``."""
        return f"{times.period_name(name)} ({self.span(name, lo, hi)})"

    # --- in a chart ---------------------------------------------------------------------------------------------------

    def vega(self, value: str) -> str:
        """``say`` as a Vega expression on ``value``, a text."""
        def regex(pattern: str) -> str:
            return "regexp('" + pattern.replace("\\", "\\\\") + "')"

        return (f"replace(replace({value}, {regex(_DAY)}, '{self._pattern('$')}'), {regex(_MONTH)}, "
                f"'{self._pattern('$', True)}')")

    def d3(self, pattern: str) -> str:
        """A d3 time format of ISO text (``%Y-%m-%d %H:%M``, ``%Y-%m``) in the board's order. A week's, a quarter's: itself."""
        if self.dates is None:
            return pattern
        between = DATE_STYLES[self.dates][1]

        def ordered(month: bool) -> str:
            return between.join({"y": "%Y", "m": "%m", "d": "%d"}[p] for p in self._order(month))

        if pattern.startswith("%Y-%m-%d"):
            return ordered(False) + pattern.removeprefix("%Y-%m-%d")
        return ordered(True) if pattern == "%Y-%m" else pattern

    @property
    def locale(self) -> dict[str, Any]:
        """Vega's locale of the numbers."""
        thousands, point = NUMBER_STYLES[self.numbers or "1,234.56"]
        return {"number": {"decimal": point, "thousands": thousands, "grouping": [3], "currency": ["", ""]}}

    @property
    def separators(self) -> str:
        """Plotly's: the decimal point, then the thousands separator."""
        thousands, point = NUMBER_STYLES[self.numbers or "1,234.56"]
        return point + thousands

    # --- what a reader types and picks ----------------------------------------------------------------------------------

    @property
    def date_box(self) -> dict[str, str]:
        """The option of ``st.date_input`` that writes its days as the board does."""
        return {} if self.dates is None else {
            "format": DATE_STYLES[self.dates][1].join({"y": "YYYY", "m": "MM", "d": "DD"}[p] for p in self._order())}

    def typed(self, text: str) -> str:
        """A number typed by a reader, as Python reads it. ``1,234`` is one thousand on a board that writes it so; where no
        board says, a lone comma is a decimal one."""
        text = re.sub(r"[\s\u202f\u00a0]", "", text)
        thousands, point = NUMBER_STYLES[self.numbers] if self.numbers else ("", "")
        if thousands in (",", ".", "'") and re.fullmatch(rf"[+-]?\d{{1,3}}(\{thousands}\d{{3}})+(\{point}\d+)?", text):
            return text.replace(thousands, "").replace(point, ".")
        return text.replace(",", ".") if "." not in text else text


PLAIN = Formats()


def signed(text: str, sign: Sign) -> str:
    """A number's text with its currency, the minus first: ``-€5``."""
    before, after = sign
    return f"-{before}{text[1:]}{after}" if text.startswith("-") else f"{before}{text}{after}"


def of(report: Any) -> Formats:
    """A report's formats: its own keys, its board's (which ``schema.parse_report`` wrote there), else the reader's language's."""
    from yamlboard import i18n

    own: Mapping[str, str | None] = i18n.formats()
    return Formats(report.numbers or own["numbers"], report.dates or own["dates"], report.money or own["money"])
