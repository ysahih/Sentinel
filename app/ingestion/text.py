import re
import unicodedata
from collections.abc import Iterator

_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACES = re.compile(r"[ \t\u00a0\u2009\u202f]+")

_STOPWORDS = {
    "fr": frozenset(
        [
            "le",
            "la",
            "les",
            "des",
            "du",
            "de",
            "un",
            "une",
            "et",
            "est",
            "sont",
            "pour",
            "dans",
            "sur",
            "avec",
            "par",
            "au",
            "aux",
            "ne",
            "pas",
            "que",
            "qui",
            "ce",
            "cette",
            "ces",
            "il",
            "elle",
            "ont",
            "été",
            "être",
            "sous",
            "lors",
            "leur",
        ]
    ),
    "en": frozenset(
        [
            "the",
            "and",
            "is",
            "are",
            "for",
            "in",
            "on",
            "with",
            "by",
            "to",
            "of",
            "a",
            "an",
            "not",
            "that",
            "which",
            "this",
            "these",
            "it",
            "was",
            "were",
            "be",
            "been",
            "has",
            "have",
            "from",
            "at",
            "as",
            "or",
        ]
    ),
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL.sub("", text)
    lines = [_SPACES.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def token_spans(text: str) -> Iterator[tuple[int, int]]:
    for match in _TOKEN.finditer(text):
        yield match.start(), match.end()


def count_tokens(text: str) -> int:
    """Approximate, tokenizer-independent token count (words and punctuation)."""
    return sum(1 for _ in _TOKEN.finditer(text))


def detect_language(text: str, default: str = "en") -> str:
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", text.lower())
    scores = {lang: sum(w in stops for w in words) for lang, stops in _STOPWORDS.items()}
    best = max(scores, key=lambda lang: scores[lang])
    return best if scores[best] > 0 else default
