"""`/search` 可查的類型必須等於實際有索引的類型（ADR-047 5b 審查 S4）。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from ddm_v2.api.routes.v2.search import VALID_TYPES

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _indexed_doc_types() -> set[str]:
    found: set[str] = set()
    for path in [*(ROOT / "src" / "ddm_v2").rglob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"INSERT INTO search_documents.*?VALUES\s*\(gen_random_uuid\(\),\s*'(\w+)'", text, re.S):
            found.add(m.group(1))
    return found


def test_valid_types_are_exactly_the_indexed_doc_types():
    indexed = _indexed_doc_types()
    assert indexed, "沒掃到任何 search_documents 寫入點，掃描邏輯可能失效"
    assert VALID_TYPES == indexed


def test_valid_types_pinned():
    assert VALID_TYPES == {"motion_module"}
