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


# ═════════ B 的高度建議（ADR-040 D3，V3）═════════

@pytest.mark.parametrize(("z", "current", "status", "code"), [
    (30, "b_none", "suggested", "b_bend"),
    (49.9, None, "suggested", "b_bend"),
    (50, "b_bend", "suggested", "b_none"),     # 等於門檻不算低於
    (100, "b_eye", "unchanged", None),        # 範圍內的其他代碼不動
    (150, "b_none", "unchanged", None),
    (150.1, "b_bend", "needs_ie", None),
])
def test_suggest_b_by_height(z, current, status, code):
    from ddm_v2.services.v2.distance_service import Endpoint
    from ddm_v2.services.v2.draft_distance_service import suggest_b

    r = suggest_b("b1", Endpoint("from", point=(0, 0, z)), current, bend_below=50, overhead_above=150)
    assert (r["status"], r["b_code"]) == (status, code)


def test_suggest_b_without_point_is_unavailable():
    from ddm_v2.services.v2.distance_service import Endpoint
    from ddm_v2.services.v2.draft_distance_service import suggest_b

    r = suggest_b("b4", Endpoint("to", reason="not_assigned"), "b_bend", bend_below=50, overhead_above=150)
    assert (r["status"], r["reason"]) == ("unavailable", "not_assigned")
