"""原話三欄的純函式（v2_0064）：content_hash 不含三欄；Excel 列原話的取法。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ddm_v2.services.v2.wi_draft_service import import_row_text
from ddm_v2.services.v2.worksheet_revision import content_hash_from_read

pytestmark = pytest.mark.unit


def _read(**src):
    return {"allowance_percent": None, "rows": [{
        "wi_row_id": "r1", "seq_no": 1, "hand": "RH", "frequency": 1, "wi_group": "g",
        "cycle": {"slot_inputs": {"seq": "GM"}}, "level": None, **src}]}


def test_content_hash_ignores_the_source_columns():
    base = content_hash_from_read(_read())
    assert content_hash_from_read(_read(source_text="Scan Sled SN*6", source_group_key="k", source_row_no=3)) == base


def test_import_row_text_prefers_normalized_then_raw_and_ignores_blank():
    row = lambda n, r: SimpleNamespace(normalized_data=n, raw_data=r)  # noqa: E731
    assert import_row_text(row({"description": "  Top cover "}, {"description": "x"})) == "Top cover"
    assert import_row_text(row({"description": "  "}, {"description": "Raw text"})) == "Raw text"
    assert import_row_text(row({}, None)) is None
    assert len(import_row_text(row({"description": "a" * 5000}, None)) or "") == 2000
