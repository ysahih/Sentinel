"""Render each pack's Markdown corpus into the sample documents under ``data/``.

Sources live in ``packs/<pack>/corpus/<document_type>/<id>.md`` with a YAML front matter
giving ``title`` and ``format`` (md, pdf or docx). Output goes to
``packs/<pack>/data/<document_type>/<id>.<format>``; ``data/`` is regenerated from scratch.
Supported Markdown: #/##/### headings, paragraphs, - and 1. lists, pipe tables,
**bold**, _italic_, `code`, and ``<!-- pagebreak -->``.

Usage: uv run python scripts/render_corpus.py [pack_dir ...]
"""

import html
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from docx.shared import Pt
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

PAGEBREAK = "<!-- pagebreak -->"
INLINE = re.compile(r"(\*\*[^*]+\*\*|_[^_]+_|`[^`]+`)")


@dataclass
class Block:
    kind: str  # heading | para | bullets | numbers | table | pagebreak
    level: int = 0
    text: str = ""
    items: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


def split_front_matter(source: str) -> tuple[dict[str, Any], str]:
    if not source.startswith("---\n"):
        raise ValueError("missing front matter")
    _, meta, body = source.split("---\n", 2)
    return yaml.safe_load(meta), body.lstrip("\n")


def parse_blocks(body: str) -> list[Block]:
    blocks: list[Block] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            blocks.append(Block("para", text=" ".join(para)))
            para.clear()

    for raw in body.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush()
        elif stripped == PAGEBREAK:
            flush()
            blocks.append(Block("pagebreak"))
        elif m := re.match(r"^(#{1,3}) (.+)$", stripped):
            flush()
            blocks.append(Block("heading", level=len(m.group(1)), text=m.group(2)))
        elif stripped.startswith("|"):
            flush()
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                continue
            if not blocks or blocks[-1].kind != "table":
                blocks.append(Block("table"))
            blocks[-1].rows.append(cells)
        elif m := re.match(r"^(- |\d+\. )(.+)$", stripped):
            flush()
            kind = "bullets" if m.group(1) == "- " else "numbers"
            if not blocks or blocks[-1].kind != kind:
                blocks.append(Block(kind))
            blocks[-1].items.append(m.group(2))
        elif line.startswith("  ") and blocks and blocks[-1].kind in ("bullets", "numbers"):
            blocks[-1].items[-1] += " " + stripped
        else:
            para.append(stripped)
    flush()
    return blocks


def inline_pdf(text: str) -> str:
    out = []
    for part in INLINE.split(text):
        if part.startswith("**") and part.endswith("**"):
            out.append(f"<b>{html.escape(part[2:-2])}</b>")
        elif part.startswith("_") and part.endswith("_") and len(part) > 2:
            out.append(f"<i>{html.escape(part[1:-1])}</i>")
        elif part.startswith("`") and part.endswith("`"):
            out.append(f'<font face="Courier">{html.escape(part[1:-1])}</font>')
        else:
            out.append(html.escape(part))
    return "".join(out)


def render_pdf(meta: dict[str, Any], blocks: list[Block], target: Path) -> None:
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    heading = {1: styles["Heading1"], 2: styles["Heading2"], 3: styles["Heading3"]}
    story: list[Any] = []
    for b in blocks:
        if b.kind == "heading":
            story.append(Paragraph(inline_pdf(b.text), heading[b.level]))
        elif b.kind == "para":
            story.append(Paragraph(inline_pdf(b.text), body))
        elif b.kind in ("bullets", "numbers"):
            items = [ListItem(Paragraph(inline_pdf(i), body)) for i in b.items]
            story.append(ListFlowable(items, bulletType="bullet" if b.kind == "bullets" else "1"))
        elif b.kind == "table":
            data = [[Paragraph(inline_pdf(c), body) for c in row] for row in b.rows]
            table = Table(data, hAlign="LEFT", repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF4")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                )
            )
            story += [table, Spacer(1, 0.3 * cm)]
        elif b.kind == "pagebreak":
            story.append(PageBreak())

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.drawString(2 * cm, 1.2 * cm, f"{meta['title']} - page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(target),
        pagesize=A4,
        title=meta["title"],
        author="Synthetic sample",
        invariant=1,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def add_docx_runs(paragraph: Any, text: str) -> None:
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("_") and part.endswith("_") and len(part) > 2:
            paragraph.add_run(part[1:-1]).italic = True
        elif part.startswith("`") and part.endswith("`"):
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Courier New"
            run.font.size = Pt(10)
        else:
            paragraph.add_run(part)


def render_docx(meta: dict[str, Any], blocks: list[Block], target: Path) -> None:
    document = Document()
    document.core_properties.title = meta["title"]
    document.core_properties.author = "Synthetic sample"
    for b in blocks:
        if b.kind == "heading":
            add_docx_runs(document.add_heading(level=b.level), b.text)
        elif b.kind == "para":
            add_docx_runs(document.add_paragraph(), b.text)
        elif b.kind in ("bullets", "numbers"):
            style = "List Bullet" if b.kind == "bullets" else "List Number"
            for item in b.items:
                add_docx_runs(document.add_paragraph(style=style), item)
        elif b.kind == "table":
            table = document.add_table(rows=len(b.rows), cols=len(b.rows[0]))
            table.style = "Table Grid"
            for r, row in enumerate(b.rows):
                for c, cell in enumerate(row):
                    add_docx_runs(table.cell(r, c).paragraphs[0], cell)
        elif b.kind == "pagebreak":
            document.add_page_break()
    document.save(str(target))


def render_pack(pack_dir: Path) -> int:
    corpus, data = pack_dir / "corpus", pack_dir / "data"
    if data.exists():
        shutil.rmtree(data)
    count = 0
    for source in sorted(corpus.glob("*/*.md")):
        meta, body = split_front_matter(source.read_text(encoding="utf-8"))
        fmt = meta.get("format", "md")
        target = data / source.parent.name / f"{source.stem}.{fmt}"
        target.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "md":
            target.write_text(body, encoding="utf-8")
        elif fmt == "pdf":
            render_pdf(meta, parse_blocks(body), target)
        elif fmt == "docx":
            render_docx(meta, parse_blocks(body), target)
        else:
            raise ValueError(f"{source}: unknown format {fmt!r}")
        count += 1
    return count


def main(argv: list[str]) -> None:
    root = Path(__file__).resolve().parent.parent
    pack_dirs = [Path(a) for a in argv] or sorted(p.parent for p in root.glob("packs/*/corpus"))
    for pack_dir in pack_dirs:
        print(f"{pack_dir.name}: {render_pack(pack_dir)} documents")


if __name__ == "__main__":
    main(sys.argv[1:])
