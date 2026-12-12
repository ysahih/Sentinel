import io
import zipfile

import pytest

from app.ingestion import loaders
from app.ingestion.loaders import UnsupportedDocumentError, detect_format, load_document
from tests.conftest import PACKS_DIR

PM_034 = PACKS_DIR / "it_ops/data/postmortem/PM-2026-034-pgw-pool-config.pdf"
PRO_SST_02 = PACKS_DIR / "qhse/data/procedure/PRO-SST-02-consignation-loto.docx"
RB_001 = PACKS_DIR / "it_ops/data/runbook/RB-001-pgw-db-pool-exhaustion.md"


def test_pdf_keeps_pages_headings_and_tables() -> None:
    doc = load_document(PM_034.name, PM_034.read_bytes())
    assert doc.format == "pdf"
    assert doc.page_count == 3
    assert doc.title
    assert doc.title.startswith("PM-2026-034")
    headings = [(b.level, b.text) for b in doc.blocks if b.kind == "heading"]
    assert headings[0][0] == 1
    assert headings[0][1].endswith("after a configuration change")
    assert (2, "Root cause") in headings
    root_cause = next(b for b in doc.blocks if b.kind == "heading" and b.text == "Root cause")
    assert root_cause.page == 3
    table = next(b for b in doc.blocks if b.kind == "table")
    assert "Incident ID | PM-2026-034" in table.text
    bullets = [b.text for b in doc.blocks if b.text.startswith("•")]
    assert any("RB-001 step 3" in b for b in bullets)


def test_pdf_drops_running_footer() -> None:
    doc = load_document(PM_034.name, PM_034.read_bytes())
    assert not any("- page" in b.text for b in doc.blocks)


def test_docx_headings_tables_and_lists() -> None:
    doc = load_document(PRO_SST_02.name, PRO_SST_02.read_bytes())
    assert doc.format == "docx"
    assert doc.page_count is None
    assert doc.title == "PRO-SST-02 Consignation des énergies (LOTO)"
    headings = [b.text for b in doc.blocks if b.kind == "heading"]
    assert "2. Étapes de la consignation" in headings
    steps = next(b for b in doc.blocks if b.text.startswith("- Préparer"))
    assert steps.text.count("\n- ") == 5
    assert any(b.kind == "table" and "Version | 2" in b.text for b in doc.blocks)


def test_markdown_structure() -> None:
    doc = load_document(RB_001.name, RB_001.read_bytes())
    assert doc.format == "md"
    assert doc.title is not None
    assert doc.title.startswith("RB-001")
    assert [b.text for b in doc.blocks if b.kind == "heading"][1:] == [
        "Symptoms",
        "Procedure",
        "Escalation",
    ]
    table = next(b for b in doc.blocks if b.kind == "table")
    assert table.text.splitlines()[1] == "Runbook ID | RB-001"
    assert "**" not in doc.text


def test_markdown_front_matter_skipped() -> None:
    doc = load_document("a.md", b"---\ntitle: x\n---\n# Hello\n\nBody text\n")
    assert [b.text for b in doc.blocks] == ["Hello", "Body text"]


@pytest.mark.parametrize(
    ("name", "content", "error"),
    [
        ("a.exe", b"MZ", "unsupported file type"),
        ("noext", b"x", "unsupported file type"),
        ("a.pdf", b"not a pdf", "not a PDF"),
        ("a.docx", b"not a zip", "not DOCX"),
        ("a.md", b"bin\x00ary", "binary"),
    ],
)
def test_detect_format_rejects_mismatched_content(name: str, content: bytes, error: str) -> None:
    with pytest.raises(UnsupportedDocumentError, match=error):
        detect_format(name, content)


def test_zip_that_is_not_word_rejected() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "hi")
    with pytest.raises(UnsupportedDocumentError, match="not a Word document"):
        detect_format("a.docx", buffer.getvalue())


def _word_zip(**parts: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "<w:document/>")
        for name, data in parts.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_docx_that_expands_too_far_is_rejected() -> None:
    bomb = _word_zip(**{"word/media/zeros.bin": bytes(loaders.MAX_DOCX_UNCOMPRESSED)})
    assert len(bomb) < 1024 * 1024  # a small upload...
    with pytest.raises(UnsupportedDocumentError, match="expands beyond 100 MiB"):
        detect_format("a.docx", bomb)  # ...refused before python-docx inflates it


def test_docx_with_too_many_parts_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loaders, "MAX_DOCX_ENTRIES", 2)
    with pytest.raises(UnsupportedDocumentError, match="more than 2 parts"):
        detect_format("a.docx", _word_zip(a=b"1", b=b"2"))


def test_pdf_page_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loaders, "MAX_PDF_PAGES", 1)
    with pytest.raises(UnsupportedDocumentError, match="more than 1 pages"):
        load_document(PM_034.name, PM_034.read_bytes())


def test_corrupt_pdf_rejected() -> None:
    with pytest.raises(UnsupportedDocumentError, match="cannot parse PDF"):
        load_document("a.pdf", b"%PDF-1.4 garbage")


def test_non_utf8_markdown_rejected() -> None:
    with pytest.raises(UnsupportedDocumentError, match="UTF-8"):
        load_document("a.md", "café".encode("latin-1"))


def test_empty_document_rejected() -> None:
    with pytest.raises(UnsupportedDocumentError, match="no extractable text"):
        load_document("a.md", b"   \n\n")
