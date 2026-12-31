"""Text that the board did not write, where Streamlit reads Markdown: a value of the data, of a link or of an error."""
import re

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$&])")
# Streamlit makes a link of a bare web address whatever is escaped in it (1.64.0): a word joiner, which does not show, after
# what it looks for breaks it.
_ADDRESS = re.compile(r"https?://|www(?=\.)", re.IGNORECASE)


def as_text(text: str) -> str:
    """``text`` where Streamlit reads Markdown: shown as it is, on one line, with no link, image or formula."""
    text = _ADDRESS.sub(lambda m: m[0] + "\u2060", " ".join(text.split()))
    return _MARKDOWN.sub(r"\\\1", text)


def without_links(text: str) -> str:
    """A message of the board that may quote such a value: its ``code`` stays, and nothing in it makes a link or an image."""
    return _ADDRESS.sub(lambda m: m[0] + "\u2060", re.sub(r"\](?=[(\[:])", "]\u2060", text))
