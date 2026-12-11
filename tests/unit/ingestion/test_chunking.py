import itertools

from app.ingestion.chunking import chunk_document
from app.ingestion.loaders import Block, LoadedDocument, load_document
from app.ingestion.text import count_tokens
from tests.conftest import PACKS_DIR


def _doc(*blocks: Block) -> LoadedDocument:
    return LoadedDocument(format="md", blocks=list(blocks), title="Doc")


def _words(n: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


def test_sections_follow_heading_hierarchy() -> None:
    doc = _doc(
        Block("heading", "Title", level=1),
        Block("text", "intro"),
        Block("heading", "A", level=2),
        Block("heading", "A.1", level=3),
        Block("text", "deep"),
        Block("heading", "B", level=2),
        Block("text", "bee"),
    )
    chunks = chunk_document(doc)
    assert [(c.section_path, c.text) for c in chunks] == [
        (["Title"], "intro"),
        (["Title", "A", "A.1"], "deep"),
        (["Title", "B"], "bee"),
    ]
    assert [c.index for c in chunks] == [0, 1, 2]


def test_long_section_split_with_overlap_and_budget() -> None:
    doc = _doc(
        Block("heading", "H", level=1), *[Block("text", _words(40, f"p{i}_")) for i in range(10)]
    )
    chunks = chunk_document(doc, max_tokens=100, overlap_ratio=0.1)
    assert len(chunks) > 3
    assert all(c.token_count <= 100 + 10 for c in chunks)
    for prev, nxt in itertools.pairwise(chunks):
        assert prev.text.split()[-1] in nxt.text.split()[:12]


def test_no_overlap_when_ratio_zero() -> None:
    doc = _doc(*[Block("text", _words(60, f"p{i}_")) for i in range(4)])
    chunks = chunk_document(doc, max_tokens=100, overlap_ratio=0.0)
    total = sum(count_tokens(c.text) for c in chunks)
    assert total == 4 * 60


def test_oversized_block_split_at_token_boundaries() -> None:
    text = _words(250)
    chunks = chunk_document(_doc(Block("text", text)), max_tokens=100, overlap_ratio=0.0)
    assert [c.token_count for c in chunks] == [100, 100, 50]
    assert " ".join(c.text for c in chunks) == text


def test_large_table_split_repeats_header() -> None:
    rows = "\n".join(f"{i} | {_words(8)}" for i in range(40))
    chunks = chunk_document(
        _doc(Block("table", f"# | Action\n{rows}")), max_tokens=120, overlap_ratio=0.0
    )
    assert len(chunks) > 1
    assert all(c.text.startswith("# | Action\n") for c in chunks)


def test_page_range_tracked() -> None:
    doc = _doc(Block("text", "one", page=1), Block("text", "two", page=2))
    (chunk,) = chunk_document(doc)
    assert (chunk.page, chunk.page_end) == (1, 2)


def test_embedding_input_has_context_header() -> None:
    (chunk,) = chunk_document(_doc(Block("heading", "Sec", level=1), Block("text", "body")))
    assert chunk.embedding_input("Doc") == "Doc > Sec\n\nbody"
    assert chunk.embedding_input(None) == "Sec\n\nbody"


def test_real_documents_chunk_cleanly() -> None:
    for path in sorted(PACKS_DIR.glob("*/data/*/*")):
        doc = load_document(path.name, path.read_bytes())
        chunks = chunk_document(doc, max_tokens=350, overlap_ratio=0.12)
        assert chunks, path
        assert all(0 < c.token_count <= 350 + 42 for c in chunks), path
        assert all(c.language in {"fr", "en"} for c in chunks)
    fr = load_document(
        "x.pdf",
        (
            PACKS_DIR / "it_ops/data/postmortem/PM-2026-038-notification-hub-panne-sms.pdf"
        ).read_bytes(),
    )
    assert {c.language for c in chunk_document(fr)} == {"fr"}
