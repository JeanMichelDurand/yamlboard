"""Text that the board did not write, where Streamlit reads Markdown: a value of the data, of a link or of an error."""
import re

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$&])")
# Streamlit makes a link of a bare web address whatever is escaped in it (1.64.0): a word joiner, which does not show, after
# what it looks for breaks it.
_ADDRESS = re.compile(r"https?://|www(?=\.)", re.IGNORECASE)
# As Markdown reads it: from a run of backticks to the next run as long. Read otherwise, a link could pass for code.
_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
# What starts a link, an image, an entity, a formula or an emphasis; a colon only against a word, as in `https:` or `:smile:`.
_LINK = re.compile(r"([\\\[\]<>&$*~]|:(?=\S))")


def as_text(text: str) -> str:
    """``text`` where Streamlit reads Markdown: shown as it is, on one line, with no link, image or formula."""
    text = _ADDRESS.sub(lambda m: m[0] + "\u2060", " ".join(text.split()))
    return _MARKDOWN.sub(r"\\\1", text)


# What formats the label of a widget, and no more: a screen reader is given the label as it is written, backslashes too.
_LABEL = re.compile(r"([\\`*\[\]<>&$~|]|(?<![^\W_])_|_(?![^\W_])|:(?=\S)|^[#+\-](?=\s|#|$)|(?<=^\d)[.)](?=\s|$)|(?<=^\d\d)[.)](?=\s|$))")


def as_label(text: str) -> str:
    """``as_text`` for a widget's label, with as few backslashes as will do."""
    return _LABEL.sub(r"\\\1", _ADDRESS.sub(lambda m: m[0] + "\u2060", " ".join(text.split())))


def without_links(text: str) -> str:
    """A message of the board that may quote such a value: its ``code`` stays, and nothing else in it is formatted or makes a
    link or an image."""
    out, at, text = [], 0, " ".join(text.split())
    for code in _CODE.finditer(text):
        out += [_unlinked(text[at:code.start()]), code[0]]
        at = code.end()
    return "".join([*out, _unlinked(text[at:])])


def _unlinked(text: str) -> str:
    return _LINK.sub(r"\\\1", _ADDRESS.sub(lambda m: m[0] + "\u2060", text))
