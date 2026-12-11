"""Structure-aware chunking: split by headings first, then by token budget with overlap."""

import re
from dataclasses import dataclass, field

from app.ingestion.loaders import Block, LoadedDocument
from app.ingestion.text import count_tokens, detect_language, token_spans

_WORDS = re.compile(r"\w+")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    section_path: list[str]
    page: int | None
    page_end: int | None
    token_count: int
    language: str

    def context(self, title: str | None) -> str:
        path = list(self.section_path)
        if title and path and _same_heading(title, path[0]):
            path = path[1:]
        return " > ".join(filter(None, [title, *path]))

    def embedding_input(self, title: str | None) -> str:
        """Text sent to the embedding model: chunk prefixed with its document context."""
        header = self.context(title)
        return f"{header}\n\n{self.text}" if header else self.text


@dataclass
class _Section:
    path: list[str]
    blocks: list[Block] = field(default_factory=list)


def chunk_document(
    document: LoadedDocument, *, max_tokens: int = 350, overlap_ratio: float = 0.12
) -> list[Chunk]:
    overlap_tokens = int(max_tokens * overlap_ratio)
    pieces: list[tuple[list[str], str, int | None, int | None]] = []
    for section in _sections(document.blocks):
        pieces.extend(_split_section(section, max_tokens, overlap_tokens))
    default_language = detect_language(document.text)
    return [
        Chunk(
            index=i,
            text=text,
            section_path=path,
            page=page,
            page_end=page_end,
            token_count=count_tokens(text),
            language=detect_language(text, default=default_language),
        )
        for i, (path, text, page, page_end) in enumerate(pieces)
    ]


def _sections(blocks: list[Block]) -> list[_Section]:
    sections: list[_Section] = []
    stack: list[tuple[int, str]] = []
    current = _Section(path=[])
    for block in blocks:
        if block.kind == "heading":
            if current.blocks:
                sections.append(current)
            stack = [(lvl, txt) for lvl, txt in stack if lvl < block.level]
            stack.append((block.level, block.text))
            current = _Section(path=[txt for _, txt in stack])
        else:
            current.blocks.append(block)
    if current.blocks:
        sections.append(current)
    return sections


def _split_section(
    section: _Section, max_tokens: int, overlap_tokens: int
) -> list[tuple[list[str], str, int | None, int | None]]:
    units: list[Block] = []
    for block in section.blocks:
        units.extend(_split_block(block, max_tokens))

    out: list[tuple[list[str], str, int | None, int | None]] = []
    current: list[Block] = []
    current_tokens = 0
    has_new_content = False
    for unit in units:
        tokens = count_tokens(unit.text)
        if has_new_content and current_tokens + tokens > max_tokens:
            out.append(_emit(section.path, current))
            tail = _tail(current[-1], overlap_tokens)
            current = [tail] if tail else []
            current_tokens = count_tokens(tail.text) if tail else 0
        current.append(unit)
        current_tokens += tokens
        has_new_content = True
    if has_new_content:
        out.append(_emit(section.path, current))
    return out


def _emit(path: list[str], blocks: list[Block]) -> tuple[list[str], str, int | None, int | None]:
    pages = [b.page for b in blocks if b.page is not None]
    text = "\n\n".join(b.text for b in blocks)
    return list(path), text, (min(pages) if pages else None), (max(pages) if pages else None)


def _split_block(block: Block, max_tokens: int) -> list[Block]:
    """Split an oversized block at line, then token boundaries, keeping original text."""
    if count_tokens(block.text) <= max_tokens:
        return [block]
    if block.kind == "table" or "\n" in block.text:
        lines = block.text.split("\n")
        header = lines[0] if block.kind == "table" else None
        parts: list[Block] = []
        buffer: list[str] = []
        for line in lines[1:] if header else lines:
            candidate = "\n".join(([header] if header else []) + buffer + [line])
            if buffer and count_tokens(candidate) > max_tokens:
                parts.append(
                    Block(
                        block.kind,
                        "\n".join(([header] if header else []) + buffer),
                        page=block.page,
                    )
                )
                buffer = []
            buffer.append(line)
        if buffer:
            parts.append(
                Block(block.kind, "\n".join(([header] if header else []) + buffer), page=block.page)
            )
        if len(parts) > 1:
            return [p for part in parts for p in _split_block(part, max_tokens)]
    spans = list(token_spans(block.text))
    out = []
    for start in range(0, len(spans), max_tokens):
        window = spans[start : start + max_tokens]
        out.append(Block(block.kind, block.text[window[0][0] : window[-1][1]], page=block.page))
    return out


def _tail(block: Block, overlap_tokens: int) -> Block | None:
    if overlap_tokens <= 0:
        return None
    spans = list(token_spans(block.text))
    if len(spans) <= overlap_tokens:
        return block
    start = spans[-overlap_tokens][0]
    return Block(block.kind, block.text[start:], page=block.page)


def _same_heading(a: str, b: str) -> bool:
    """True when a document title and its first heading say the same thing."""
    words_a, words_b = set(_WORDS.findall(a.lower())), set(_WORDS.findall(b.lower()))
    return bool(words_a and words_b) and len(words_a & words_b) / len(words_a | words_b) >= 0.6
