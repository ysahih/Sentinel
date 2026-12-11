from pathlib import Path

import pytest
import yaml

from app.packs.registry import PackRegistry
from tests.conftest import PACKS_DIR

PACKS = list(PackRegistry.discover([PACKS_DIR]))


def _front_matter(path: Path) -> dict[str, str]:
    meta: dict[str, str] = yaml.safe_load(path.read_text(encoding="utf-8").split("---\n")[1])
    return meta


@pytest.mark.parametrize("pack", PACKS, ids=lambda p: p.name)
def test_rendered_data_matches_corpus(pack: object) -> None:
    root: Path = pack.root  # type: ignore[attr-defined]
    expected = {
        f"{src.parent.name}/{src.stem}.{_front_matter(src).get('format', 'md')}"
        for src in (root / "corpus").glob("*/*.md")
    }
    actual = {
        p.relative_to(root / "data").as_posix() for p in (root / "data").glob("*/*") if p.is_file()
    }
    assert actual == expected, "run `make corpus` to re-render sample documents"
    for md in (root / "data").glob("*/*.md"):
        source = (root / "corpus" / md.parent.name / md.name).read_text(encoding="utf-8")
        assert source.split("---\n", 2)[2].lstrip("\n") == md.read_text(encoding="utf-8")


@pytest.mark.parametrize("pack", PACKS, ids=lambda p: p.name)
def test_sample_corpus_shape(pack: object) -> None:
    root: Path = pack.root  # type: ignore[attr-defined]
    files = [p for p in (root / "data").glob("*/*") if p.is_file()]
    assert len(files) >= 15
    assert {p.suffix for p in files} == {".md", ".pdf", ".docx"}
    assert all(_front_matter(src)["title"] for src in (root / "corpus").glob("*/*.md"))
