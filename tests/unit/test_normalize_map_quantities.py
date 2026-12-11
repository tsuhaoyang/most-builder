"""normalize_with_map / quantities 單元測試（L0）。"""
from __future__ import annotations

import pytest

from ddm_v2.nlp.normalization import normalize, normalize_with_map
from ddm_v2.nlp.quantities import extract_counts, extract_distances

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "hello",
        "  hello   world  ",
        "Ａ１２３",
        "測试机器",
        "取料 SMT 壓合",
        "拿起DIMM，插入插座",
        "伸手 30cm 拿取",
    ],
)
def test_normalize_with_map_equals_normalize(raw: str):
    norm, offset_map = normalize_with_map(raw)
    assert norm == normalize(raw)
    assert len(offset_map) == len(norm)
    for i in range(1, len(offset_map)):
        assert offset_map[i] >= offset_map[i - 1]
    if raw and norm:
        assert 0 <= offset_map[0] < len(raw)
        assert offset_map[-1] < len(raw)


def test_extract_distances_mm_and_inch():
    dists = extract_distances("移動 20mm 再推 1吋")
    assert len(dists) >= 2
    mm = next(d for d in dists if d.unit.lower() == "mm")
    assert mm.value == pytest.approx(20.0)
    assert mm.normalized_cm == pytest.approx(2.0)
    inch = next(d for d in dists if "吋" in d.unit or d.unit.lower() == "inch")
    assert inch.normalized_cm == pytest.approx(2.54)


def test_extract_counts_zh_and_x():
    counts = extract_counts("鎖附兩顆螺絲 x2")
    values = {c.value for c in counts}
    assert 2.0 in values


# ═════════ BL-ENG-29：extract_item_counts ═════════

@pytest.mark.parametrize(("text", "want"), [
    ("插入十六條DIMM", [(16.0, "條")]),
    ("兩支起子、二十顆螺絲", [(2.0, "支"), (20.0, "顆")]),
    ("insert 16 DIMMs", [(16.0, "pcs")]),
    ("12 pcs and 3 times", [(12.0, "pcs"), (3.0, "次")]),
    ("鎖附螺絲x4", [(4.0, "count")]),
    ("放到第一台機器", []),          # 序數
    ("安裝第十六台主機", []),
    ("安裝第16台主機", []),
    ("一百二十顆螺絲", []),          # 三位數以上不猜
    ("插入16 DIMMs", [(16.0, "pcs")]),  # 中文緊貼數字
    ("fix 3 screws", [(3.0, "pcs")]),   # 「fix」的 x 不是 ×N
    ("max4 N", []),
    ("lift 5 kgs", []),
    ("一組合件", []),
    ("依序一組裝入", []),            # 「組裝」是動詞
    ("move 30 cms", []),            # 距離單位不是件數
    ("一二三顆", []),               # 不是一個數
])
def test_extract_item_counts(text, want):
    from ddm_v2.nlp.quantities import extract_item_counts

    assert [(q.value, q.unit) for q in extract_item_counts(text)] == want


def test_item_count_span_for_english_noun_stops_at_the_number():
    from ddm_v2.nlp.quantities import extract_item_counts

    (q,) = extract_item_counts("insert 16 DIMMs")
    assert "insert 16 DIMMs"[q.start:q.end] == "16"
