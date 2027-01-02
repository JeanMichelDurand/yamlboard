"""Text that the board did not write, where Streamlit reads Markdown: a value of the data, of a link or of an error."""
import re

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$&])")
# Streamlit replaces these in the text once read, whatever is escaped in them (1.61 to 1.69): a bare web address becomes a link, and `->`, `--` or
# `>=` between spaces another sign. A word joiner, which does not show, breaks them. It goes with a text that is copied, so it is put nowhere else.
_JOINER = "\u2060"
_REPLACED = re.compile(r"(https?://|www(?=\.)|:streamlit(?=:streamlit:)|(?:(?<=\s)|^)[<>~\-](?=(?:-|=|->|>)(?:\s|$)))", re.IGNORECASE)
# The name of a picture, as in `:smile:`: a backslash before its second colon is enough, and for `:material/delete:` one before its slash. The
# minutes of 10:30:15 too: left alone, a picture's name further on is replaced in spite of its backslash.
_NAMED = re.compile(r":(?=[\w+\-]+(:))|:material(/)")
# As Markdown reads it: from a run of backticks to the next run as long. Read otherwise, a link could pass for code.
_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
# What starts a link, an image, an entity, a formula or an emphasis; a colon only against a word, as in `https:` or `:smile:`.
_LINK = re.compile(r"([\\\[\]<>&$*~]|:(?=\S))")


def as_text(text: str) -> str:
    """``text`` where Streamlit reads Markdown: shown as it is, on one line, with no link to a page, image or formula. An email address may
    still be a link, to what it says."""
    return _escaped(_MARKDOWN, _kept(" ".join(text.split())))


def _kept(text: str) -> str:
    return _REPLACED.sub(lambda m: m[0] + _JOINER, text)


def _escaped(special: re.Pattern[str], text: str) -> str:
    """``text`` with a backslash before each of its ``special`` characters, and of its pictures' names."""
    at = {m.start() for m in special.finditer(text)} | {m.start(m.lastindex or 0) for m in _NAMED.finditer(text)}
    at -= {m.start() for m in re.finditer(":streamlit:", text)}  # with one more before its first colon, it is a picture again
    return "".join(f"\\{c}" if i in at else c for i, c in enumerate(text))


# What formats the label of a widget, and no more: a screen reader is given the label as it is written, backslashes too. A colon only in a web
# address, which is a link otherwise, and before the names that Streamlit gives a colour or a size to.
_STYLES = r"(?:red|orange|yellow|green|blue|violet|gray|grey|rainbow|primary|small)(?:-background|-badge)?(?![\w-])"
_LABEL = re.compile(r"([\\`*\[\]<>&$~|]|(?<![^\W_])_|_(?![^\W_])|^[#+\-](?=\s|#|$)|(?<=^\d)[.)](?=\s|$)|(?<=^\d\d)[.)](?=\s|$)|(?:(?<=http)|(?<=https)):(?=//)|:(?=" + _STYLES + "))", re.IGNORECASE)


def as_label(text: str) -> str:
    """``as_text`` for a widget's label, with as few backslashes as will do."""
    return _escaped(_LABEL, _kept(" ".join(text.split())))


def without_links(text: str) -> str:
    """A message of the board that may quote such a value: its ``code`` stays, and nothing else in it is formatted or makes a
    link or an image."""
    out, at, text = [], 0, " ".join(text.split())
    for code in _CODE.finditer(text):
        out += [_unlinked(text[at:code.start()]), code[0]]
        at = code.end()
    return "".join([*out, _unlinked(text[at:])])


def _unlinked(text: str) -> str:
    return _escaped(_LINK, _kept(text))
