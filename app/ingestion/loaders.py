import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

import docx
import pdfplumber
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

from app.core.errors import ValidationFailedError
from app.ingestion.text import normalize

DocumentFormat = Literal["pdf", "docx", "md"]
BlockKind = Literal["heading", "text", "table"]

EXTENSIONS: dict[str, DocumentFormat] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".md": "md",
    ".markdown": "md",
    ".txt": "md",
}


# Parser limits for untrusted files. A DOCX is a zip archive: its declared uncompressed size
# is checked before anything is inflated, so a small upload cannot expand into gigabytes.
MAX_DOCX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_DOCX_ENTRIES = 2_000
MAX_PDF_PAGES = 500


class UnsupportedDocumentError(ValidationFailedError):
    code = "unsupported_document"


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    level: int = 0
    page: int | None = None


@dataclass
class LoadedDocument:
    format: DocumentFormat
    blocks: list[Block]
    title: str | None = None
    page_count: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n\n".join(b.text for b in self.blocks)


def detect_format(filename: str, content: bytes) -> DocumentFormat:
    suffix = filename[filename.rfind(".") :].lower() if "." in filename else ""
    fmt = EXTENSIONS.get(suffix)
    if fmt is None:
        raise UnsupportedDocumentError(
            f"unsupported file type {suffix or '(none)'}; expected one of {sorted(EXTENSIONS)}"
        )
    if fmt == "pdf" and not content.startswith(b"%PDF-"):
        raise UnsupportedDocumentError("file has a .pdf extension but is not a PDF")
    if fmt == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                if "word/document.xml" not in {e.filename for e in entries}:
                    raise UnsupportedDocumentError("archive is not a Word document")
                if len(entries) > MAX_DOCX_ENTRIES:
                    raise UnsupportedDocumentError(
                        f"archive has more than {MAX_DOCX_ENTRIES} parts"
                    )
                if sum(e.file_size for e in entries) > MAX_DOCX_UNCOMPRESSED:
                    raise UnsupportedDocumentError(
                        f"document expands beyond {MAX_DOCX_UNCOMPRESSED // 2**20} MiB"
                    )
        except zipfile.BadZipFile as exc:
            raise UnsupportedDocumentError("file has a .docx extension but is not DOCX") from exc
    if fmt == "md" and b"\x00" in content:
        raise UnsupportedDocumentError("text file contains binary data")
    return fmt


def load_document(filename: str, content: bytes) -> LoadedDocument:
    fmt = detect_format(filename, content)
    loader = {"pdf": load_pdf, "docx": load_docx, "md": load_markdown}[fmt]
    document = loader(content)
    if not document.blocks:
        raise UnsupportedDocumentError("no extractable text (scanned PDFs need OCR)")
    return document


# --- PDF ---------------------------------------------------------------------------------

_PAGE_MARKER = re.compile(r"(\bpage\s*\d+\b|^\d+$|^\d+\s*/\s*\d+$)", re.IGNORECASE)
_BULLET = re.compile(r"^([\u2022\-\u2013\u25cf]|\d+[.)])\s")
_GLYPH = re.compile(r"\(cid:\d+\)")


@dataclass
class _Line:
    text: str
    size: float
    top: float
    bottom: float
    page: int
    in_margin: bool


def load_pdf(content: bytes) -> LoadedDocument:
    items: list[_Line | Block] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise UnsupportedDocumentError(f"PDF has more than {MAX_PDF_PAGES} pages")
            title = (pdf.metadata or {}).get("Title")
            for number, page in enumerate(pdf.pages, start=1):
                items.extend(_pdf_page_items(page, number))
            page_count = len(pdf.pages)
    except (PdfminerException, PDFSyntaxError, ValueError) as exc:
        raise UnsupportedDocumentError(f"cannot parse PDF: {exc}") from exc

    lines = [i for i in items if isinstance(i, _Line)]
    lines_kept = _drop_running_headers(lines, page_count)
    kept_ids = {id(line) for line in lines_kept}
    body_size = _body_font_size(lines_kept)
    heading_levels = _heading_levels(lines_kept, body_size)

    blocks: list[Block] = []
    paragraph: list[_Line] = []

    def flush() -> None:
        if paragraph:
            text = _join_lines([ln.text for ln in paragraph])
            blocks.append(Block("text", normalize(text), page=paragraph[0].page))
            paragraph.clear()

    prev_line: _Line | None = None
    prev_line_level: int | None = None
    for item in items:
        if isinstance(item, Block):
            flush()
            blocks.append(item)
            prev_line = None
            continue
        if id(item) not in kept_ids:
            continue
        level = heading_levels.get(round(item.size, 1))
        if level is not None:
            flush()
            prev_block = blocks[-1] if blocks else None
            if (
                prev_line is not None
                and prev_line_level == level
                and prev_block is not None
                and prev_block.kind == "heading"
                and prev_line.page == item.page
                and item.top - prev_line.bottom < item.size * 0.6
            ):
                text = normalize(f"{prev_block.text} {item.text}")
                blocks[-1] = Block("heading", text, level=level, page=prev_block.page)
            else:
                blocks.append(Block("heading", normalize(item.text), level=level, page=item.page))
            prev_line, prev_line_level = item, level
            continue
        prev_line, prev_line_level = item, None
        if paragraph:
            prev = paragraph[-1]
            gap = item.top - prev.bottom
            if item.page != prev.page or gap > prev.size * 0.9 or _BULLET.match(item.text):
                flush()
        paragraph.append(item)
    flush()

    blocks = [b for b in blocks if b.text]
    first_heading = next((b.text for b in blocks if b.kind == "heading"), None)
    return LoadedDocument(
        format="pdf",
        blocks=blocks,
        title=str(title) if title else first_heading,
        page_count=page_count,
    )


def _pdf_page_items(page: Any, number: int) -> list["_Line | Block"]:
    tables = page.find_tables()
    table_boxes = [t.bbox for t in tables]

    def in_table(word: dict[str, Any]) -> bool:
        return any(
            x0 <= word["x0"] and word["x1"] <= x1 and top <= word["top"] and word["bottom"] <= bot
            for x0, top, x1, bot in table_boxes
        )

    words = [
        w
        for w in page.extract_words(
            extra_attrs=["size"], use_text_flow=True, keep_blank_chars=False
        )
        if not in_table(w)
    ]
    rows: dict[float, list[dict[str, Any]]] = {}
    for word in words:
        key = next((k for k in rows if abs(k - word["top"]) < 2.5), word["top"])
        rows.setdefault(key, []).append(word)

    height = float(page.height)
    items: list[tuple[float, _Line | Block]] = []
    for top, row in rows.items():
        row.sort(key=lambda w: w["x0"])
        text_words = [w for w in row if not _GLYPH.fullmatch(w["text"])] or row
        sizes: Counter[float] = Counter()
        for w in text_words:
            sizes[round(float(w["size"]), 1)] += len(w["text"])
        items.append(
            (
                top,
                _Line(
                    text=_GLYPH.sub("\u2022", " ".join(w["text"] for w in row)),
                    size=sizes.most_common(1)[0][0],
                    top=top,
                    bottom=max(float(w["bottom"]) for w in row),
                    page=number,
                    in_margin=top < height * 0.05 or top > height * 0.92,
                ),
            )
        )
    for table in tables:
        text = "\n".join(
            " | ".join(normalize(cell or "").replace("\n", " ") for cell in row)
            for row in table.extract()
        )
        if text.strip():
            items.append((float(table.bbox[1]), Block("table", text, page=number)))
    items.sort(key=lambda pair: pair[0])
    return [item for _, item in items]


def _drop_running_headers(lines: list[_Line], page_count: int) -> list[_Line]:
    """Drop page numbers and headers/footers repeated in the page margins."""

    def signature(line: _Line) -> str:
        return re.sub(r"\d+", "#", line.text.lower())

    margin_counts = Counter(signature(ln) for ln in lines if ln.in_margin)
    repeated = {sig for sig, n in margin_counts.items() if page_count > 1 and n >= page_count / 2}
    return [
        ln
        for ln in lines
        if not (ln.in_margin and (signature(ln) in repeated or _PAGE_MARKER.search(ln.text)))
    ]


def _body_font_size(lines: list[_Line]) -> float:
    weights: Counter[float] = Counter()
    for line in lines:
        weights[round(line.size, 1)] += len(line.text)
    return weights.most_common(1)[0][0] if weights else 10.0


def _heading_levels(lines: list[_Line], body_size: float) -> dict[float, int]:
    sizes = sorted(
        {round(ln.size, 1) for ln in lines if ln.size >= body_size * 1.15 and len(ln.text) <= 160},
        reverse=True,
    )
    return {size: min(level, 6) for level, size in enumerate(sizes, start=1)}


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        if not out:
            out = line
        elif out.endswith("-") and line[:1].islower():
            out = out[:-1] + line
        else:
            out += " " + line
    return out


# --- DOCX --------------------------------------------------------------------------------

_HEADING_STYLE = re.compile(r"^(Heading|Titre)\s*(\d)$", re.IGNORECASE)


def load_docx(content: bytes) -> LoadedDocument:
    try:
        document = docx.Document(io.BytesIO(content))
    except Exception as exc:  # python-docx raises several unrelated types
        raise UnsupportedDocumentError(f"cannot parse DOCX: {exc}") from exc
    blocks: list[Block] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = DocxParagraph(child, document)
            text = normalize(paragraph.text)
            if not text:
                continue
            style = paragraph.style.name if paragraph.style is not None else ""
            if match := _HEADING_STYLE.match(style or ""):
                blocks.append(Block("heading", text, level=int(match.group(2))))
            elif style == "Title":
                blocks.append(Block("heading", text, level=1))
            elif style and style.startswith("List"):
                blocks.append(Block("text", f"- {text}"))
            else:
                blocks.append(Block("text", text))
        elif tag == "tbl":
            table = DocxTable(child, document)
            rows = [" | ".join(normalize(c.text) for c in row.cells) for row in table.rows]
            if any(rows):
                blocks.append(Block("table", "\n".join(rows)))
    blocks = _merge_list_items(blocks)
    title = document.core_properties.title or next(
        (b.text for b in blocks if b.kind == "heading"), None
    )
    return LoadedDocument(format="docx", blocks=blocks, title=title)


def _merge_list_items(blocks: list[Block]) -> list[Block]:
    merged: list[Block] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if (
            prev is not None
            and block.kind == "text"
            and prev.kind == "text"
            and block.text.startswith("- ")
            and prev.text.split("\n")[-1].startswith("- ")
        ):
            merged[-1] = Block("text", f"{prev.text}\n{block.text}", page=prev.page)
        else:
            merged.append(block)
    return merged


# --- Markdown ----------------------------------------------------------------------------

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_MD_INLINE = re.compile(r"\*\*|`")


def load_markdown(content: bytes) -> LoadedDocument:
    try:
        source = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UnsupportedDocumentError("Markdown files must be UTF-8") from exc
    if source.startswith("---\n") and "\n---\n" in source[4:]:
        source = source[4:].split("\n---\n", 1)[1]

    blocks: list[Block] = []
    buffer: list[str] = []
    buffer_kind: BlockKind = "text"

    def flush() -> None:
        nonlocal buffer_kind
        if buffer:
            text = normalize(_MD_INLINE.sub("", "\n".join(buffer)))
            if text:
                blocks.append(Block(buffer_kind, text))
            buffer.clear()
        buffer_kind = "text"

    for raw in source.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if match := _MD_HEADING.match(stripped):
            flush()
            text = normalize(_MD_INLINE.sub("", match.group(2)))
            blocks.append(Block("heading", text, level=len(match.group(1))))
        elif stripped.startswith("|"):
            if buffer_kind != "table":
                flush()
                buffer_kind = "table"
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                buffer.append(" | ".join(cells))
        elif not stripped:
            flush()
        else:
            if buffer_kind == "table":
                flush()
            buffer.append(stripped)
    flush()
    title = next((b.text for b in blocks if b.kind == "heading"), None)
    return LoadedDocument(format="md", blocks=blocks, title=title)
