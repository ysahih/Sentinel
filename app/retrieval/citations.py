import re
import unicodedata

_TRANSLATE = str.maketrans(
    {
        0x2018: "'",  # left single quotation mark
        0x2019: "'",  # right single quotation mark
        0x201C: '"',
        0x201D: '"',
        0x00AB: '"',
        0x00BB: '"',
        0x2013: "-",  # en dash
        0x2014: "-",  # em dash
        0x2022: " ",  # bullet
    }
)
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…|\[\.\.\.\])\s*")
_SPACE = re.compile(r"\s+")
MIN_QUOTE_CHARS = 8


def normalize_for_match(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE).casefold()
    text = text.replace("**", "").replace("`", "")
    return _SPACE.sub(" ", text).strip()


def quote_in_source(quote: str, source: str) -> bool:
    """True if every non-elided part of the quote appears, in order, in the source text."""
    normalized_source = normalize_for_match(source)
    parts = [
        normalize_for_match(p).strip(" \"'") for p in _ELLIPSIS.split(quote.strip().strip("\"'"))
    ]
    parts = [p for p in parts if p]
    if not parts or sum(len(p) for p in parts) < MIN_QUOTE_CHARS:
        return False
    position = 0
    for part in parts:
        found = normalized_source.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return True
