"""Text that the board did not write, where Streamlit reads Markdown: a value of the data, of a link or of an error."""
import re

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$&])")
# Streamlit replaces these in the text once read, whatever is escaped in them (1.61 to 1.69): a word joiner, which does not show,
# breaks them. A web address and an email address become links; `:material/delete:`, `:smile:` or `:streamlit:` a picture, after which two
# values can look alike; `->`, `--` or `>=` between spaces another sign.
_JOINER = "\u2060"
_REPLACED = re.compile(r"(https?://|www(?=\.)|(?<=[\w.+\-])@(?=\w)|:(?=[^\W\d_]|[\w+\-]+:)|(?:(?<=\s)|^)[<>~\-](?=(?:-|=|->|>)(?:\s|$)))", re.IGNORECASE)
# As Markdown reads it: from a run of backticks to the next run as long. Read otherwise, a link could pass for code.
_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
# What starts a link, an image, an entity, a formula or an emphasis; a colon only against a word, as in `https:` or `:smile:`.
_LINK = re.compile(r"([\\\[\]<>&$*~]|:(?=\S))")


def as_text(text: str) -> str:
    """``text`` where Streamlit reads Markdown: shown as it is, on one line, with no link, image or formula."""
    return _MARKDOWN.sub(r"\\\1", _kept(" ".join(text.split())))


def _kept(text: str) -> str:
    return _REPLACED.sub(lambda m: m[0] + _JOINER, text)


# What formats the label of a widget, and no more: a screen reader is given the label as it is written, backslashes too.
_LABEL = re.compile(r"([\\`*\[\]<>&$~|]|(?<![^\W_])_|_(?![^\W_])|^[#+\-](?=\s|#|$)|(?<=^\d)[.)](?=\s|$)|(?<=^\d\d)[.)](?=\s|$))")


def as_label(text: str) -> str:
    """``as_text`` for a widget's label, with as few backslashes as will do."""
    return _LABEL.sub(r"\\\1", _kept(" ".join(text.split())))


def without_links(text: str) -> str:
    """A message of the board that may quote such a value: its ``code`` stays, and nothing else in it is formatted or makes a
    link or an image."""
    out, at, text = [], 0, " ".join(text.split())
    for code in _CODE.finditer(text):
        out += [_unlinked(text[at:code.start()]), code[0]]
        at = code.end()
    return "".join([*out, _unlinked(text[at:])])


def _unlinked(text: str) -> str:
    return _LINK.sub(r"\\\1", _kept(text))
