"""Output check against system prompt disclosure.

Rule 5 of the grounding prompt asks the model to ignore injected instructions, but small
local models sometimes comply anyway and print their instructions. This check is
deterministic: an answer that reproduces a run of ``SHINGLE`` consecutive words from the
instructions, where those words do not also appear in a retrieved source, is withheld.
Paraphrases are not caught; this narrows the leak, it does not close it.
"""

import re
from collections.abc import Iterable

SHINGLE = 8
_WORD = re.compile(r"\w+", re.UNICODE)


def _shingles(text: str, size: int = SHINGLE) -> set[tuple[str, ...]]:
    words = _WORD.findall(text.casefold())
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def discloses_instructions(answer: str, instructions: str, sources: Iterable[str]) -> bool:
    shared = _shingles(answer) & _shingles(instructions)
    if not shared:
        return False
    for source in sources:
        shared -= _shingles(source)
        if not shared:
            return False
    return True
