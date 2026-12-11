"""Architecture guards: the core must stay domain-agnostic."""

import ast
import re
from pathlib import Path

from tests.conftest import REPO_ROOT

APP_DIR = REPO_ROOT / "app"
FORBIDDEN_IMPORT_ROOTS = {"packs", "sentinel_packs"}
DOMAIN_WORDS = re.compile(
    r"\b(incidents?|capas?|runbooks?|postmortems?|sites?|services?|sev[1-4]|iso ?\d{4,5})\b",
    re.IGNORECASE,
)


def _app_files() -> list[Path]:
    return sorted(p for p in APP_DIR.rglob("*.py") if "migrations/versions" not in p.as_posix())


def test_app_never_imports_packs() -> None:
    offenders = []
    for path in _app_files():
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            offenders += [
                f"{path.relative_to(REPO_ROOT)}: {n}"
                for n in names
                if n.split(".")[0] in FORBIDDEN_IMPORT_ROOTS
            ]
    assert offenders == []


def test_app_contains_no_domain_vocabulary() -> None:
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{lineno}: {line.strip()}"
        for path in _app_files()
        for lineno, line in enumerate(path.read_text().splitlines(), start=1)
        if DOMAIN_WORDS.search(line)
    ]
    assert offenders == []
