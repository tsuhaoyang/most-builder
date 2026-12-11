"""候選物件的名稱比對（ADR-040 D2）：正規化、同義詞、相近提示。純函式。"""
from __future__ import annotations

import pytest

from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.services.v2.vocab_candidate_service import clean_name, is_similar, names_of, normalize

pytestmark = pytest.mark.unit


def test_normalize_folds_width_case_and_spaces():
    assert normalize("  ＤＩＭＭ　 槽 ") == "dimm 槽"
    assert clean_name("  ＤＩＭＭ　 槽 ") == "DIMM 槽"
    assert clean_name("x" * 300) == "x" * 200
    assert clean_name("螺\u200b絲\u202e\x07") == "螺絲"


def test_names_include_english_and_aliases():
    v = WorkVocabItem(kind="object", name_zh="記憶體", name_en="DIMM", attributes={"aliases": ["內存", " ", 3]})
    assert names_of(v) == {"記憶體", "dimm", "內存"}


@pytest.mark.parametrize(("a", "b", "hit"), [
    ("螺絲", "m3螺絲", True),        # 包含
    ("主機板", "主板", True),         # 包含（2 字）
    ("散熱片", "散熱器", True),       # 差一字
    ("板", "主板", False),            # 太短
    ("螺絲", "螺帽", False),          # 2 字差一字不算
    ("散熱片", "散熱片", False),      # 相同不是「相近」（相同會直接對上）
    ("", "x", False),
])
def test_similar(a, b, hit):
    assert is_similar(a, b) is hit
