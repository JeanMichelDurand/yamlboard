"""The email that brings a dashboard to one person: ``dashboard_figures``' tables, as HTML and as text.

Every text comes from the database, the report's author or whoever made the dashboard: the HTML escapes them all, and
its only link is the board's own address. No image and nothing loaded from elsewhere: opening it tells nobody.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from html import escape

from yamlboard.channels import Message
from yamlboard.dashboard_figures import Panel
from yamlboard.formats import SIGNS
from yamlboard.i18n import language, tr

_FONT = "font-family:Segoe UI,Roboto,Helvetica,Arial,sans-serif"
_MONEY = re.compile(rf"^([+-]?)(?:{'|'.join(re.escape(s) for s in SIGNS.values())}|[A-Z]{{3}}(?=\u00a0))\s?")  # before a number
_CELL = "padding:4px 10px;border-bottom:1px solid #dde4ec"


@dataclass(frozen=True)
class DashboardMail(Message):
    """``title``: the dashboard's name. ``link``: the dashboard on the board. ``why``: who sends it, and when."""

    description: str = ""
    why: str = ""
    repeats: bool = True
    panels: tuple[Panel, ...] = field(default=())

    def subject(self) -> str:
        return f"[test for {self.test_for}] {self.title}" if self.test_for else self.title

    def _foot(self) -> str:
        return f"{self.why} " + tr("The figures are those your own rights on the board let you see.") + (
            " " + tr("To stop these messages, open any dashboard there, then *Send this dashboard*.") if self.repeats else "")

    def text(self) -> str:
        out = [self.title, *([self.description] if self.description else [])]
        for p in self.panels:
            out.append("\n".join(x for x in (p.title, p.about, _aligned(p), p.note) if x))
        if self.link:
            out.append(tr("Open the dashboard: {link}", link=self.link))
        out.append(self._foot().replace("*", '"'))
        return "\n\n".join(out)

    def html(self) -> str:
        parts = [f'<h1 style="font-size:20px;margin:0 0 4px">{escape(self.title)}</h1>']
        if self.description:
            parts.append(f'<p style="margin:0 0 8px;color:#4a5563">{escape(self.description)}</p>')
        parts += [_section(p) for p in self.panels]
        if self.link:
            parts.append(f'<p style="margin:24px 0"><a href="{escape(self.link)}" style="color:#174d98">'
                         f"{escape(tr('Open the dashboard'))}</a></p>")
        foot = re.sub(r"\*([^*]+)\*(?=[^*]*$)", r"<em>\1</em>", escape(self._foot())) if self.repeats else escape(self._foot())
        parts.append(f'<p style="margin:24px 0 0;font-size:12px;color:#4a5563">{foot}</p>')
        return (f'<!doctype html><html lang="{language()}"><head><meta charset="utf-8"><title>{escape(self.title)}</title></head>'
                f'<body style="margin:0;padding:16px;background:#ffffff;color:#0b0b0b;font-size:14px;{_FONT}">'
                + "\n".join(parts) + "</body></html>")


@dataclass(frozen=True)
class DashboardPost(Message):
    """A shared dashboard in a Slack or Teams channel: its name, its description and who shares it
    (``note``), and its link. No figure: a channel has many readers, and nobody's rights to compute them with."""

    def subject(self) -> str:
        return self.title

    def text(self) -> str:
        return "\n".join(x for x in (self.title, self.note, tr("Open the dashboard: {link}", link=self.link)) if x)


def _section(p: Panel) -> str:
    out = [f'<h2 style="font-size:16px;margin:24px 0 2px">{escape(p.title)}</h2>']
    if p.about:
        out.append(f'<p style="margin:0 0 6px;font-size:12px;color:#4a5563">{escape(p.about)}</p>')
    if p.rows:
        numbers = _numeric(p)

        def row(tag: str, cells: Sequence[str], style: str) -> str:
            return "<tr>" + "".join(
                f'<{tag}{" scope=col" if tag == "th" else ""} style="{_CELL};{style}text-align:'
                f'{"right" if n else "left"}">{escape(c)}</{tag}>' for c, n in zip(cells, numbers, strict=True)) + "</tr>"

        out.append('<table style="border-collapse:collapse;font-size:14px">' + row("th", p.header, "background:#eef3f8;")
                   + "".join(row("td", r, "") for r in p.rows) + "</table>")
    if p.note:
        out.append(f'<p style="margin:6px 0 0;font-size:12px;color:#4a5563">{escape(p.note)}</p>')
    return "\n".join(out)


def _numeric(p: Panel) -> list[bool]:
    """Which columns hold numbers, by what they show."""
    def number(text: str) -> bool:
        return text == "–" or any(c.isdigit() for c in _MONEY.sub("", text)[:2])

    return [i > 0 and all(number(r[i]) for r in p.rows) for i in range(len(p.header))]


def _aligned(p: Panel) -> str:
    if not p.rows:
        return ""
    lines, numbers = [p.header, *p.rows], _numeric(p)
    lines = [tuple(" ".join(c.split()) for c in line) for line in lines]
    widths = [max(len(line[i]) for line in lines) for i in range(len(p.header))]
    return "\n".join("  ".join(c.rjust(w) if n else c.ljust(w) for c, w, n in zip(line, widths, numbers, strict=True)).rstrip()
                     for line in lines)
