"""The board's own words in the reader's language, and the numbers and dates it shows (``yamlboard run --language``).

The English text is the key: ``tr("Filters")``, ``trn("{n} filter", "{n} filters", n)``. ``locales/<language>.yml`` maps
each to its translation. The author's titles and labels, and the data, are never translated: they are the ``{names}``.
What is not displayed keeps its English words: a widget's value, a saved view, a page address, an export.

A language never stops the board: a file that does not read, or an entry that is wrong, shows in English. Pure, but for
``language``.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("yamlboard")

VAR = "YAMLBOARD_LANGUAGE"
ENGLISH, FRENCH, AUTO = "en", "fr", "auto"
LANGUAGES = (ENGLISH, FRENCH)
CHOICES = (*LANGUAGES, AUTO)
# A made-up language that writes each text of the board between these: what a test finds outside them is not translatable.
# No command offers it.
PSEUDO, OPEN, CLOSE = "qps", "⟦", "⟧"
LOCALES = Path(__file__).with_name("locales")
_NAME = re.compile(r"\{([a-z_]+)\}")
# The thousands and decimal separators, a day, and a day with its time. A thin space that does not break, in French.
_NUMBERS = {ENGLISH: (",", "."), FRENCH: ("\u202f", ",")}
_DAYS = {ENGLISH: ("%Y-%m-%d", "%Y-%m-%d %H:%M"), FRENCH: ("%d/%m/%Y", "%d/%m/%Y %H:%M")}


def names(text: str) -> set[str]:
    """The ``{names}`` of a text."""
    return set(_NAME.findall(text))


@functools.lru_cache(maxsize=8)
def catalog(lang: str) -> dict[str, str]:
    """The translations of ``lang``, by English text: those that can be used. It never raises."""
    if lang not in LANGUAGES or lang == ENGLISH:
        return {}
    import yaml  # here: `yamlboard run` reads this module and waits, light

    path = LOCALES / f"{lang}.yml"
    try:
        found = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError, RecursionError) as e:  # UnicodeDecodeError is a ValueError
        log.warning("%s does not load: the board is in English. %s", path.name, e)
        return {}
    if found is not None and not isinstance(found, dict):
        log.warning("%s is not a list of texts and their translations: the board is in English", path.name)
        return {}
    good = {k: v for k, v in (found or {}).items()
            if isinstance(k, str) and isinstance(v, str) and v.strip() and names(k) == names(v)}
    if wrong := len(found or {}) - len(good):
        log.warning("%s: %d translations left out (empty, not a text, or other {names} than the English): shown in English",
                    path.name, wrong)
    return good


def _reader_locale() -> str | None:
    """The language of the reader's browser, as ``fr-CA``."""
    import streamlit as st

    return st.context.locale


_SPOKEN: ContextVar[str | None] = ContextVar("yamlboard_language", default=None)


@contextmanager
def spoken(lang: str) -> Iterator[None]:
    """The texts made here are in ``lang``, whoever reads the page."""
    token = _SPOKEN.set(lang)
    try:
        yield
    finally:
        _SPOKEN.reset(token)


def later(build: Callable[[], Any]) -> Callable[[], Any]:
    """``build`` in the language of now, wherever it runs: a download is made in a thread that knows no reader."""
    lang = language()

    def told() -> Any:
        with spoken(lang):
            return build()

    return told


def mailed() -> str:
    """The language of an email or a post: the operator's; English with ``auto``, as no browser asks."""
    asked = os.environ.get(VAR, "").strip().lower()
    return asked if asked in LANGUAGES else ENGLISH


def language() -> str:
    """The language this reader sees: the operator's, or with ``auto`` the browser's when the board has it."""
    if said := _SPOKEN.get():
        return said
    asked = os.environ.get(VAR, "").strip().lower()
    if asked == AUTO:
        asked = re.split("[-_]", (_reader_locale() or "").lower())[0]
        return asked if asked in LANGUAGES else ENGLISH
    return asked if asked in (*LANGUAGES, PSEUDO) else ENGLISH


def _fill(text: str, values: dict[str, Any]) -> str:
    """``text`` with its ``{names}``. A value is written as it is given and never read again: its own braces stay, and the
    caller escapes it as for any other text of the page."""
    return _NAME.sub(lambda m: str(values[m[1]]) if m[1] in values else m[0], text)


def tr(text: str, /, **values: Any) -> str:
    """``text``, written in English in the source, in the reader's language."""
    lang = language()
    if lang == PSEUDO:
        return OPEN + _fill(text, values) + CLOSE
    return _fill(catalog(lang).get(text, text), values)


def trn(one: str, many: str, n: int, /, **values: Any) -> str:
    """``one`` or ``many``, as ``n`` asks in the reader's language; ``{n}`` is ``n`` as that language writes it."""
    lang = language()
    texts, own = catalog(lang), {"n": number(n), **values}
    if lang == FRENCH and one in texts and many in texts:
        return _fill(texts[one if abs(n) < 2 else many], own)  # none is singular in French
    text = _fill(one if n == 1 else many, own)
    return OPEN + text + CLOSE if lang == PSEUDO else text


def mark(text: str) -> str:
    """``text`` as it is, for a table made before the language is known: ``known`` gives it in the reader's."""
    return text


def known(text: str, /, **values: Any) -> str:
    """A text given to ``mark``, in the reader's language."""
    lang = language()
    text = _fill(text if lang == PSEUDO else catalog(lang).get(text, text), values)
    return OPEN + text + CLOSE if lang == PSEUDO else text


def within(label: str) -> str:
    """A label inside a sentence: English writes ``Sum of amount`` there ``sum of amount``. Elsewhere it may start with the
    author's own words, which keep their case."""
    return label[:1].lower() + label[1:] if language() == ENGLISH else label


# In a component's script: `t("English text", {name: value})`, once its page has given it ``words(JS)`` as `words`.
SPEAK_JS = r"""
let words = {}
const t = (text, values = {}) => (words[text] ?? text).replace(/\{([a-z_]+)\}/g, (all, name) => values[name] ?? all)
"""
_SAID_JS = re.compile(r'''\bt\("((?:[^"\\]|\\.)*)"''')


def said_in(script: str) -> list[str]:
    """The texts a component's script gives to ``t``."""
    return [json.loads(f'"{text}"') for text in dict.fromkeys(_SAID_JS.findall(script))]


def words(script: str) -> dict[str, str]:
    """The translations a component's script needs, by English text."""
    return {} if language() == ENGLISH else {text: known(text) for text in said_in(script)}


def number(value: float, decimals: int = 0) -> str:
    """A number as the reader's language writes it."""
    thousands, point = _NUMBERS.get(language(), _NUMBERS[ENGLISH])
    return f"{value:,.{decimals}f}".replace(",", "\0").replace(".", point).replace("\0", thousands)


def formats() -> dict[str, str | None]:
    """The look of a figure and of a day in the reader's language (``formats.py``); None, in English: as yamlboard always wrote
    them, which is not one look."""
    if language() == FRENCH:
        return {"numbers": "1 234,56", "dates": "31/12/2026", "money": "1 €"}
    return {"numbers": None, "dates": None, "money": None}


def day(value: date) -> str:
    """A day as the reader's language writes it: 2026-12-31, 31/12/2026."""
    return value.strftime(_DAYS.get(language(), _DAYS[ENGLISH])[0])


def moment(value: datetime) -> str:
    """A day and its time, in the zone ``value`` is in."""
    return value.strftime(_DAYS.get(language(), _DAYS[ENGLISH])[1])
