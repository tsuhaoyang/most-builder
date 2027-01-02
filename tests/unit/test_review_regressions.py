"""回歸表：真實 AI 列型這一輪三次審查中出錯過的句子，集中成一張表整批跑（操作順序的在 integration 的 `test_draft_distances.py`）。

列的寫法同 `tests/_sentence_cases.py`，另加 S＝滑出螺絲（X 格沒選動作）、C＝只碰到（拿放同列、G 是接觸）。
`notes`：提醒的列→說明（`miss`＝少了拿的那一列）；前一輪（PR #130）有提醒的句子，這裡一定要有提醒。
"""
from __future__ import annotations

import pytest
from _sentence_cases import Case
from test_object_count_plan import CYCLES, TYPES, _members

from ddm_v2.services.v2 import object_count_plan as ocp

pytestmark = pytest.mark.unit
CYCLES["C"] = {**CYCLES["D"], "g2": {"g_code": "g_touch"}}
CYCLES["S"] = {"seq": "CM", "m3": {"m_components": [{"verb_code": "m_screw"}]}, "x4": {"x_code": "x_none"}}
TYPES["S"] = "controlled_move"

FIX = "拿起子，拿螺絲，用起子鎖附螺絲，放回起子"
RETURNS = ("把 {n} 支起子歸位", "放回 {n} 支起子", "拿 {n} 支起子放回工具架", "將 {n} 支起子歸還工具架", "Return {n} screwdrivers to rack",
           "拿 {n} 支起子，放回 {n} 支起子", "拿 {n} 支起子，用完放回工具架")
ROWS = "D 起子/D 螺絲/S 螺絲/D 起子"
# 句子, 列, Excel, 各列次數, 提醒
SENTENCES: list[tuple[str, str, float | None, str, str]] = [
    # 第一次審查：拿放同一列、鎖附沒選代碼、次數寫在位置後面
    ("一次拿 4 個螺絲放到治具", "D 螺絲", None, "1", "0:adopt"), ("一次拿 4 個墊片放到治具", "D 墊片", None, "1", "0:adopt"),
    ("一次拿 4 個螺絲放到治具", "D 螺絲", 1, "1", "0:adopt"), ("一次拿 4 個螺絲放到治具", "D 螺絲", 4, "1", "0:adopt"),
    ("Pick up 4 screws at once and place on tray", "D screws", None, "1", "0:adopt"),
    (FIX, ROWS, 8, "1 8 1 1", "2:choose_fix8"),
    ("拿螺絲起子，拿螺絲，鎖附螺絲到機殼 8 次，放回螺絲起子", "D 螺絲起子/D 螺絲/S 螺絲/D 螺絲起子", None, "1 1 1 1", "1:ask 2:choose_fix"),
    ("一次拿兩個把手放到治具", "D 把手/D 把手", None, "1 1", "0:ask_rows"),
    # 第二次審查：拿放工具的兩列不是展開、別的動作的次數、漏拆拿的那一列、滑出與鎖孔
    *((FIX, ROWS, n, f"1 {n} 1 1", f"2:choose_fix{n}") for n in (2, 3, 4)), (FIX, ROWS, 1, "1 1 1 1", ""),
    ("拿墊片放到治具", "D 墊片/D 墊片", 2, "1 1", ""),
    ("鎖附螺絲第 8 次", "S 螺絲", None, "1", ""), ("鎖附螺絲後檢查 3 次", "S 螺絲", None, "1", "0:confirm"), ("鎖附螺絲後蓋上蓋子 3 次", "S 螺絲", None, "1", "0:choose_fix"), ("鎖附螺絲並擦拭 2 次", "S 螺絲", None, "1", "0:confirm"),
    ("鎖附螺絲每 8 次", "S 螺絲", None, "1", "0:choose_fix"), ("鎖附螺絲旋轉 3 次", "S 螺絲", None, "1", "0:choose_fix"),
    ("鎖附螺絲到機殼並按壓 8 次", "S 螺絲", None, "1", "0:choose_fix"), ("鎖附螺絲到機殼並按壓 8 次", "F 螺絲", None, "1", "0:ask"),
    ("拿起子，一次拿 8 顆螺絲到機殼鎖附", "D 起子/F 螺絲", None, "1 1", "0:miss 1:ask"),
    ("拿起電動起子，一次拿 3 顆螺絲鎖附到機殼，放回電動起子", "D 電動起子/F 螺絲/D 電動起子", None, "1 1 1", "0:miss 1:ask"),
    ("滑出螺絲後鎖附螺絲 8 顆", "S 螺絲", None, "1", "0:ask"), ("對準鎖孔，鎖附螺絲 8 顆", "S 螺絲", None, "1", "0:ask"),
    # 第三次審查：數的就是工具、名稱裡有動作字、只碰到的列、名稱在別處寫到的列
    ("拿 2 支起子放到治具", "D 起子/D 起子", 2, "1 1", ""), ("Pick up 2 screwdrivers and place on tray", "D screwdrivers/D screwdrivers", 2, "1 1", ""),
    ("拿 2 支起子放到治具", "P 起子/P 起子/D 起子/D 起子", 2, "1 1 1 1", ""), ("拿 2 支起子放到治具", "P 起子/D 起子", 2, "2 2", ""),
    ("拿 2 支起子放到治具", "D 起子", 2, "2", ""), ("拿 3 支起子放到治具", "D 起子/D 起子/D 起子", 3, "1 1 1", ""),
    ("拿 2 支電動起子，放回 2 支電動起子", "D 電動起子/D 電動起子", 2, "1 1", "0:ask_tool_rows"), ("拿 2 支電動起子，放回 2 支電動起子", "P 電動起子/D 電動起子", 2, "2 2", "0:confirm"),
    ("拿 2 支電動起子，放回 2 支電動起子", "/".join(["D 電動起子"] * 4), 2, "1 1 1 1", "0:confirm"),
    ("拿 2 支起子，用完放回工具架", "D 起子/D 起子", 2, "1 1", "0:ask_tool_rows"), ("拿 2 支起子放到治具，放回鑷子", "D 起子/D 起子/D 鑷子", 2, "1 1 1", "0:ask_tool_rows"),
    ("拿 2 支起子，放回 2 支起子", "P 起子/P 起子/D 起子/D 起子", 2, "1 1 1 1", "0:confirm"), ("拿 2 支起子，放 2 支起子到治具", "D 起子/D 起子", 2, "1 1", "0:ask_tool_rows"),
    # 第三輪：只有放回的句子，AI 每支一列；剛好 N 列不乘，寫了放回就請人確認。少於 N 列照乘；有放回的句子不算明確正確，乘了也請人看（ADR-049，2027-01-02）
    *((t.format(n=n), "/".join([f"D {'screwdrivers' if t.isascii() else '起子'}"] * k), n, " ".join([f"{f}"] * k), note)
      for t in RETURNS for n, k, f, note in ((2, 2, 1, "0:ask_tool_rows"), (3, 3, 1, "0:ask_tool_rows"), (3, 2, 3, "0:confirm"), (3, 1, 3, "0:confirm"))),
    ("一次拿 4 個螺絲放到治具", "C 螺絲", None, "1", "0:miss 0:ask"),
    ("拿墊片放到機殼，一次拿 4 個螺絲放到機殼", "D 墊片", None, "1", "0:miss 0:ask"),
    ("拿墊片放到機殼，一次拿 4 個螺絲放到機殼", "D 墊片/D 螺絲", None, "1 1", "0:ask"),
]
NAMES = ("壓克力板", "轉接板", "推車", "旋轉軸", "測試點", "拉手", "檢查蓋", "壓縮機", "轉子", "插件", "壓條", "推桿", "插座", "對準塊", "清潔布", "確認鈕", "後蓋", "後殼", "後板", "並排座")
LOCKS = [t.format(x) for x in NAMES for t in (*([] if x[0] == "並" else ["鎖附{}螺絲 4 顆"]),  # 名稱段不收「並」，同 PR #130
                                                     "鎖附螺絲到{}*4", "鎖附螺絲於{}上*8次", "鎖附螺絲到{} 8 次")]


def read_case(text: str, rows: str, excel: float | None) -> tuple[str, str]:
    """（各列次數, 提醒）"""
    members, snaps = _members(Case(text, tuple(rows.split("/")), False, (), (), excel, to="tray" if text.isascii() else "治具"))
    q = [s["quantity"] for s in snaps if "quantity" in s]
    r = ocp.read(members, ocp.Wording(text), excel=q[0]["excel"] if q else None, canonical=lambda v: v, kind_of=lambda _v: None,
                 withheld=any(x["reason"] in (ocp.SCREW_FIX_REPEAT, "screw_fix_unchosen") for x in q),
                 tool_rows={m.id for m, s in zip(members, snaps, strict=True) if s.get("quantity", {}).get("reason") == ocp.TOOL_ROWS_UNSURE})
    at = {m.id: i for i, m in enumerate(members)}
    missing = getattr(r, "missing", None)
    notes = [(at[missing[0]], -1, "miss")] if missing else []
    notes += [(at[k], 0, d["advice"] + (f"{d['n']:g}" if d["advice"] == "choose_fix" and d["n"] else "")) for k, d in r.notes.items()]
    return " ".join(f"{m.frequency:g}" for m in members), " ".join(f"{i}:{a}" for i, _o, a in sorted(notes))


@pytest.mark.parametrize("text,rows,excel,freqs,notes", SENTENCES, ids=str)
def test_sentences_that_went_wrong_before(text, rows, excel, freqs, notes):
    assert read_case(text, rows, excel) == (freqs, notes)


@pytest.mark.parametrize("text", LOCKS)
@pytest.mark.parametrize("kind", ["F", "S"])
def test_a_count_after_a_name_with_a_motion_word_is_never_silent(text, kind):
    _freqs, notes = read_case(text, f"{kind} 螺絲", None)
    assert notes, "HEAD 有提醒的不可變成沒有"


def test_adopting_and_a_missing_row_are_never_shown_together():
    for text, rows, excel, _f, notes in SENTENCES:
        assert not ("adopt" in notes and "miss" in notes), (text, rows, excel)


def test_the_tool_row_question_stops_when_every_row_is_changed_or_one_is_skipped():
    from dataclasses import replace

    members, _ = _members(Case("放回 2 支起子", ("D 起子", "D 起子"), False, (), (), 2))

    def asked(rows):
        r = ocp.read(rows, ocp.Wording("放回 2 支起子"), excel=2, canonical=lambda v: v, kind_of=lambda _v: None, tool_rows={m.id for m in rows})
        assert r.plan is None and all(d["n"] is None for d in r.notes.values())
        return [next(i for i, m in enumerate(rows) if m.id == k) for k in r.notes]

    a, b = members
    assert asked([a, b]) == [0] and asked([replace(a, frequency_touched=True), b]) == [1]
    assert asked([replace(m, frequency_touched=True) for m in members]) == [] == asked([a, replace(b, dismissed=True)])
