"""ADR-049 A3：句中「一次拿 N 個」「用 X 鎖 N 顆」的辨識與 Excel 數量的配合（純函式）。"""
from __future__ import annotations

import time
import uuid

import pytest

from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult, PlannedAction, RoleValue, SourceRef, WorkInstructionPlan
from ddm_v2.nlp.quantities import detect_repeat_screws, lock_counts, names_a_tool, object_counts
from ddm_v2.services.v2.wi_draft_service import apply_excel_quantity, apply_quantity_suggestions, drafts_from_parse

pytestmark = pytest.mark.unit

GM = {"seq": "GM", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"}}
CM_FIX = {"seq": "CM", "x4": {"x_code": "x_screw_fix"}}
CM_OTHER = {"seq": "CM", "x4": {"x_code": "x_press"}}


def _first(text):
    return next(iter(object_counts(text)), None)


@pytest.mark.parametrize("text,n", [
    ("Pick up 6 labels at once", 6), ("Grab 3 screws at once", 3), ("Take two screws at a time", 2),
    ("Place 4 screws at once", 4), ("Pick up 5 labels in one go", 5), ("Pick up 4 labels simultaneously", 4),
    ("一次拿 4 個螺絲", 4), ("同時取兩顆螺絲", 2), ("一次拿取12顆", 12), ("6顆一次拿", 6),
    # 邊、角、手是名稱的一部分：照樣是數量
    ("Pick up 2 corner brackets at once", 2), ("Take 2 hand tools at once", 2), ("一次拿 2 個角鐵", 2), ("同時拿兩個端子", 2), ("一次拿 4 個角落墊片", 4),
])
def test_object_count_hits(text, n):
    hit = _first(text)
    assert hit is not None and hit.n == n and hit.evidence


@pytest.mark.parametrize("text", [
    "Install 12 DIMMs", "Pick up screws", "Pick up the electric screwdriver", "Pick up 1 screw", "Take 2 steps",
    "Take 3 times", "Loosen 10 thumbscrews", "Tighten K2X screws", "Rotate 180 degrees", "拿 5 個螺絲", "鎖 8 顆螺絲",
    "Install K2X*6", "Pick up Bonsai24 SN Label", "",
    # 沒有明確的「一次」標記：只寫拿幾個不算
    "Pick up 6 labels", "pick up 2 pcs of screws", "Take two screws", "Grab 3 screws", "6顆一起拿",
    # simultaneously 要同句有拿取動詞；數字後面是單位或次數不算（所有句型）
    "Install 4 screws simultaneously", "Pick up the tray. Press 4 buttons simultaneously", "2 cm at once",
    "Move 3 seconds at once", "Rotate 4 times at once", "一次拿 2 cm", "2顆一起拿",
])
def test_object_count_misses(text):
    assert _first(text) is None


@pytest.mark.parametrize("text,ns", [
    ("不可一次拿 4 個螺絲", []), ("請勿同時取兩顆", []), ("Do not pick up 4 screws at once", []), ("Don't take 4 screws at a time", []),
    ("禁止一次拿 4 個", []), ("不允許一次拿 4 個", []), ("Never take 4 screws at a time", []), ("must not take 4 screws at a time", []),
    # 否定只認緊接在前面的明確詞；其他寫法照樣當成數量，由「整句看得懂」擋下採用（test_object_count_plan）
    ("一次拿 4 個是不允許的", [4]), ("別一次拿 4 個", [4]), ("從禁止區一次拿 4 個", [4]), ("不良品一次拿 4 個", [4]),
    # 名稱在數量前；讀不出是幾個的是 0
    ("一次拿螺絲 4 顆", [4]), ("一次拿一打螺絲", [0]), ("一次拿 4~6 個", [0]), ("一次拿三四個", [0]), ("一次拿 120 個", [0]),
    ("Pick up a pair of screws at once", [0]), ("take a dozen screws at a time", [0]), ("不可一次拿一打", []), ("一次拿一個", []),
    ("分別一次拿 4 個", [4]), ("從不鏽鋼盒一次拿 4 個", [4]), ("不要掉落，一次拿 4 個", [4]), ("一次拿 4 個，不可掉落", [4]),
    ("不可一次拿 4 個，一次拿 2 個", [2]), ("一次拿 4 個，一次拿 2 個", [4, 2]), ("4 screws at once, 2 covers at once", [4, 2]),
])
def test_negation_and_several_counts(text, ns):
    assert [h.n for h in object_counts(text)] == ns


def test_positions_cover_the_phrase_and_the_number_of_hits_is_capped():
    text = "拿盤，一次拿 4 個螺絲"
    (h,) = object_counts(text)
    assert text[h.start:h.end] == "一次拿 4 個" and text[h.end:] == "螺絲"
    (h,) = object_counts("Pick up 8 M3 screws at once")
    assert (h.noun, h.end) == ("M3 screws", 27)
    assert 1 < len(object_counts("一次拿 4 個，" * 500)) <= 20


@pytest.mark.parametrize("text,n,noun", [
    ("鎖附螺絲 8 顆", 8, "螺絲"), ("鎖附螺絲 x 8", 8, "螺絲"), ("鎖附螺絲於物件上*8次", 8, "螺絲"), ("鎖緊 M3x8 螺絲十二顆", 12, "M3x8 螺絲"),
    ("鎖上蓋 x 4", 4, "上蓋"),
])
def test_lock_count_after_the_name(text, n, noun):
    (h,) = lock_counts(text)
    assert (h.n, h.noun, h.end) == (n, noun, len(text))


@pytest.mark.parametrize("text", ["鎖附螺絲 M3x8", "鎖附螺絲於 4 個孔", "鎖附螺絲後拿墊片 4 顆", "鎖附螺絲，墊片 4 顆", "鎖附螺絲 x 8 mm", "鎖附螺絲 8 秒"])
def test_not_a_lock_count(text):
    assert lock_counts(text) == []


def test_long_sentences_are_read_without_quadratic_work():
    """2000 個中文數字接在「一次拿」後面：每段數字只從頭起算一次（原本每個位置都重掃，時間是長度的平方）。"""
    from ddm_v2.nlp import quantities as q

    run = "二" * 2000
    assert [m.start() for m in map(lambda i: q._SOME_ZH.match(run + "個", i), range(2000)) if m] == [0]
    began = time.perf_counter()
    for text in ("一次拿" + run, "一次拿" + run + "個螺絲", "一次拿 4 個" * 400, "鎖附螺絲" * 500, "鎖附" + run, "Pick up " + "one " * 500 + "at once"):
        object_counts(text), lock_counts(text)
    assert time.perf_counter() - began < 5


def test_lock_counts_do_not_need_a_tool_word():
    assert [h.n for h in lock_counts("拿起子，鎖 8 顆螺絲")] == [8] and [h.n for h in lock_counts("Tighten cover screws x 6")] == [6]
    assert lock_counts("不可鎖 8 顆") == [] and lock_counts("鎖附螺絲") == []


@pytest.mark.parametrize("text,n,tool", [
    ("Tighten 8 screws with screwdriver", 8, "screwdriver"),
    ("Use the screwdriver to tighten 8 M3 screws", 8, "screwdriver"),
    ("tighten Plastic cover screws x 6 using electric screwdriver", 6, "electric screwdriver"),
    ("用起子鎖 8 顆", 8, "起子"), ("用電動起子鎖附12顆螺絲", 12, "起子"), ("用電批鎖緊兩顆", 2, "電批"),
])
def test_repeat_hits(text, n, tool):
    hit = detect_repeat_screws(text)
    assert hit is not None and (hit.n, hit.tool) == (n, tool)


@pytest.mark.parametrize("text", [
    "Tighten K2X screws", "Tighten Plastic cover screws x 6", "Tighten M3 screws with screwdriver", "鎖 8 顆螺絲",
    "Loosen 10 thumbscrews with screwdriver", "Install 12 DIMMs with screwdriver", "Tighten 1 screw with screwdriver",
    "Pick up the electric screwdriver",
    # S1：工具詞與鎖附片段不在同一子句
    "Pick up the screwdriver, tighten 8 screws", "拿起子，鎖 8 顆螺絲", "Use screwdriver. Tighten 8 screws",
    # S3：間隔太遠（動詞到數字、數字到 screws 各最多 2 個詞）
    "Tighten the cover then install 8 plastic cover bracket screws with screwdriver",
    "Tighten the plastic cover and the 8 screws with screwdriver",
    "Tighten 8 plastic cover bracket screws with screwdriver",
])
def test_repeat_misses(text):
    assert detect_repeat_screws(text) is None


def test_repeat_tool_in_plan_replaces_tool_word():
    assert detect_repeat_screws("Tighten 8 screws") is None
    hit = detect_repeat_screws("Tighten 8 screws", tool_in_plan=True)
    assert hit is not None and hit.n == 8


def _result(text, actions, cycles, tool_role=False):
    plan_actions = [
        PlannedAction(action_id=f"a{i}", action_type=t, sequence_order=i,  # type: ignore[arg-type]
                      roles=({"object": RoleValue(text=o)} if o else {}) | ({"tool": RoleValue(text="x")} if tool_role else {}))
        for i, (t, o) in enumerate(actions, 1)
    ]
    return ParseRunResult(
        run_id="", plan=WorkInstructionPlan(source_text=text, normalized_text=text, source_ref=SourceRef(kind="import_row"),
                                            actions=plan_actions),
        slot_candidates=[], drafts=[CycleDraft(action_id=f"a{i}", cycle=dict(c), complete=True, engine_result={"t": 1})
                                    for i, c in enumerate(cycles, 1)],
        routing_status="review", routing_reasons=[], provenance={},
    )


def _run(result, qty=None):
    parsed = drafts_from_parse(result, text=result.plan.source_text, hand=None, wi_group=None, ai_status="rule_based")
    parsed = apply_quantity_suggestions(parsed, result)
    return apply_excel_quantity(parsed, result, qty) if qty is not None else parsed


@pytest.mark.parametrize("text,actions", [
    ("Pick up 6 screws at once", [("move_place", "x"), ("acquire", "screws")]),
    ("一次拿 6 個螺絲", [("move_place", "螺絲")]),  # 沒有拿取動作也一樣
    ("一次拿 6 個螺絲", [("move_place", "螺絲")] * 6 + [("move_place", "治具")]),  # AI 已拆開：再乘就多算
])
def test_excel_equal_to_the_at_once_n_is_not_prefilled(text, actions):
    out = _run(_result(text, actions, [GM] * len(actions)), 6)
    assert {p.item.content.frequency for p in out} == {1}
    assert {(p.snapshot["quantity"]["applied"], p.snapshot["quantity"]["reason"]) for p in out} == {(False, "object_count_not_frequency")}


def test_a_forbidden_at_once_is_one_at_a_time_so_excel_is_prefilled():
    out = _run(_result("不可一次拿 4 個螺絲", [("acquire", "螺絲")], [GM]), 4)
    assert (out[0].item.content.frequency, out[0].snapshot["quantity"]["rule"]) == (4, "1")


def test_a_driver_bit_still_counts_as_a_driver_when_reading_the_sentence():
    hit = detect_repeat_screws("用起子頭鎖 8 顆")
    assert hit is not None and hit.n == 8, "用起子頭鎖就是用起子；只有「物件叫起子頭」時才不是工具"


def test_excel_that_differs_from_the_at_once_n_is_not_the_rule_5_path():
    """B2：Excel 數量不等於句中 N 時不走規則 5（與 repeat_suggestion 一致）；維持規則 4 或 A2 預填。"""
    out = _run(_result("Pick up 2 screws at once", [("acquire", "screws")], [GM]), 12)
    q = out[0].snapshot["quantity"]
    assert (out[0].item.content.frequency, q["applied"], q["rule"], q["reason"]) == (1, False, "4", "sentence_quantity_differs")
    out = _run(_result("Grab 2 screws at once, install 12 DIMMs", [("acquire", "screws"), ("move_place", "DIMMs")], [GM, GM]), 12)
    assert all(p.snapshot["quantity"]["rule"] != "5" for p in out)
    assert [p.item.content.frequency for p in out] == [1, 12]  # A2 預填落在放置 DIMMs 那一列


# ── 用起子鎖附：Excel 規則 1 不預填整句次數，改成建議（ADR-037 D6、ADR-049）──

@pytest.mark.parametrize("text,objects", [
    ("拿起子，鎖 8 顆螺絲", ["起子", "螺絲"]), ("用電批安裝 8 顆螺絲", [None, "螺絲"]),
    ("Pick up the screwdriver, install 8 screws", ["screwdriver", "screws"]),
])
def test_excel_is_not_prefilled_on_a_screw_fix_row_driven_by_a_tool(text, objects):
    out = _run(_result(text, [("acquire", objects[0]), ("process", objects[1])], [GM, CM_FIX]), 8)
    fix = out[1]
    assert [p.item.content.frequency for p in out] == [1, 1] and fix.item.content.cycle.x4.repeat_count is None
    assert fix.snapshot["quantity"] == {"excel": 8, "rule": "1", "applied": False, "reason": "screw_fix_repeat"}
    assert (fix.snapshot["repeat_suggestion"]["n"], fix.snapshot["repeat_suggestion"]["slot"]) == (8, "x4")


def test_excel_on_the_picked_screws_is_still_prefilled_next_to_a_driver_fix():
    out = _run(_result("拿起子，安裝 8 顆螺絲", [("acquire", "起子"), ("acquire", "螺絲"), ("process", "螺絲")], [GM, GM, CM_FIX]), 8)
    assert [p.item.content.frequency for p in out] == [1, 8, 1]


def test_screw_fix_rows_are_never_prefilled_with_the_whole_sentence_count():
    """鎖附一律是電動（D3-024）：不看有沒有寫工具；明寫徒手的連建議都不給。"""
    for text, suggested in (("安裝 8 顆螺絲", True), ("鎖 8 顆螺絲", True), ("徒手鎖 8 顆螺絲", False)):
        out = _run(_result(text, [("process", "螺絲")], [CM_FIX]), 8)
        assert (out[0].item.content.frequency, "repeat_suggestion" in out[0].snapshot) == (1, suggested), text


def test_two_driver_fix_rows_get_no_single_suggestion():
    out = _run(_result("拿起子，安裝 8 顆螺絲", [("process", "螺絲")] * 2, [CM_FIX, CM_FIX]), 8)
    assert [(p.item.content.frequency, p.snapshot["quantity"]["reason"], "repeat_suggestion" in p.snapshot) for p in out] == [
        (1, "screw_fix_repeat", False)] * 2


def test_repeat_suggestion_on_the_screw_fix_row_and_excel_left_blank():
    r = _result("Tighten 8 screws with screwdriver", [("acquire", "screwdriver"), ("process", "screws")], [GM, CM_FIX])
    out = _run(r, 8)
    assert "repeat_suggestion" not in out[0].snapshot
    assert out[1].snapshot["repeat_suggestion"] == {
        "n": 8, "slot": "x4", "evidence": "Tighten 8 screws", "tool": "screwdriver"}
    assert [p.item.content.frequency for p in out] == [1, 1]
    assert out[1].snapshot["quantity"]["reason"] == "repeat_suggested"
    assert out[1].item.content.cycle.x4.repeat_count is None  # 只建議，不套用


def test_the_noun_screws_is_not_fastening_again():
    (out,) = _run(_result("Take the screws, tighten 8 screws with screwdriver", [("process", "螺絲")], [CM_FIX]))
    assert out.snapshot["repeat_suggestion"]["n"] == 8


@pytest.mark.parametrize("text", ["用起子鎖附 12 顆螺絲，鎖緊螺絲", "鎖附 12 顆螺絲，鎖緊螺絲"])
@pytest.mark.parametrize("excel", [None, 12])
def test_fastened_again_gets_no_repeat_suggestion(text, excel):
    """句子又再鎖一次：重複幾次不確定，不記建議（由 `object_count` 請人確認）；Excel 也不預填。"""
    (out,) = _run(_result(text, [("process", "螺絲")], [CM_FIX]), excel)
    assert "repeat_suggestion" not in out.snapshot and out.item.content.frequency == 1


@pytest.mark.parametrize("text,excel,reason", [
    ("鎖附螺絲*8", 8, "quantity_target_unclear"), ("鎖附螺絲*8", 4, "sentence_quantity_differs"), ("Tighten screws * 6", 6, "quantity_target_unclear"),
])
def test_a_lock_count_written_with_a_star_is_a_quantity_in_the_sentence(text, excel, reason):
    """句子有寫數量：不是「句子沒寫」的規則 2，不預填到所有列。"""
    out = _run(_result(text, [("acquire", "螺絲"), ("process", "螺絲")], [GM, CM_FIX]), excel)
    assert [(p.item.content.frequency, p.snapshot["quantity"]["rule"], p.snapshot["quantity"]["reason"]) for p in out] == [(1, "4", reason)] * 2


def test_repeat_suggestion_excel_differs_uses_rule_4():
    r = _result("用起子鎖 8 顆", [("process", "螺絲")], [CM_FIX])
    out = _run(r, 12)
    assert out[0].snapshot["repeat_suggestion"]["n"] == 8
    assert out[0].snapshot["quantity"]["reason"] != "repeat_suggested"


@pytest.mark.parametrize("cycles", [[CM_OTHER], [CM_FIX, CM_FIX], [GM]])
def test_repeat_suggestion_needs_exactly_one_screw_fix_motion(cycles):
    r = _result("用起子鎖 8 顆", [("process", "螺絲")] * len(cycles), cycles)
    assert all("repeat_suggestion" not in p.snapshot for p in _run(r))


def _rule_2(out):
    assert {p.snapshot["quantity"]["rule"] for p in out} == {"2"}
    return [(p.item.content.frequency, p.snapshot["quantity"]["reason"]) for p in out]


def _suggested(out):
    return [(p.snapshot.get("repeat_suggestion") or {}).get("n") for p in out]


def test_rule_2_keeps_the_tool_and_the_fastening_at_one():
    """Q3＝A（Howard 2027-01-01）：數量只寫在 Excel。起子拿 1 次、螺絲拿 8 次、鎖附整句 1 次並建議那一格重複 8 次。"""
    r = _result("拿起子,拿螺絲,用起子鎖附螺絲", [("acquire", "起子"), ("acquire", "螺絲"), ("process", "螺絲")], [GM, GM, CM_FIX])
    assert _run(r)[0].snapshot.get("quantity") is None
    out = _run(r, 8)
    assert _rule_2(out) == [(1, "tool_row"), (8, None), (1, "screw_fix_repeat")] and _suggested(out) == [None, None, 8]
    # 句子沒寫數量：沒有片段可以引用，畫面改說「Excel 數量是 8」
    assert out[2].snapshot["repeat_suggestion"] == {"n": 8, "slot": "x4", "evidence": "", "tool": "起子"}


def test_rule_2_keeps_putting_the_tool_back_at_one():
    """Howard 2027-01-01「2A」：拿起子，拿螺絲，用起子鎖附螺絲，放回起子，Excel 8 → 1、8、1（建議鎖附重複 8）、1。"""
    place = {**GM, "p5": {"p_base_code": "p_place_none"}}
    out = _run(_result("拿起子,拿螺絲,用起子鎖附螺絲,放回起子", [("acquire", "起子"), ("acquire", "螺絲"), ("process", "螺絲"), ("move_place", "起子")],
                       [GM, GM, CM_FIX, place]), 8)
    assert _rule_2(out) == [(1, "tool_row"), (8, None), (1, "screw_fix_repeat"), (1, "tool_row")] and _suggested(out) == [None, None, 8, None]


def test_rule_2_without_a_tool_word_still_suggests_the_repeat():
    """鎖附一律是電動（D3-024）：句子沒寫工具也一樣。"""
    out = _run(_result("Tighten K2X screws", [("process", "K2X screws")], [CM_FIX]), 12)
    assert _rule_2(out) == [(1, "screw_fix_repeat")] and _suggested(out) == [12]


@pytest.mark.parametrize("text,cycles,n", [
    ("徒手鎖附螺絲", [CM_FIX], 8), ("鎖附螺絲，鎖緊螺絲", [CM_FIX], 8), ("鎖附螺絲", [CM_FIX, CM_FIX], 8), ("鎖附螺絲", [CM_FIX], 5000),
])
def test_rule_2_uncertain_fastening_is_held_back_without_a_number(text, cycles, n):
    """徒手、又鎖一次、鎖附拆成好幾列、數量大得不合理：一樣不預填，也不建議數字（由 `object_count` 請人確認）。"""
    out = _run(_result(text, [("process", "螺絲")] * len(cycles), cycles), n)
    assert _rule_2(out) == [(1, "screw_fix_repeat")] * len(cycles) and _suggested(out) == [None] * len(cycles)


@pytest.mark.parametrize("action,name,cycle,want", [
    ("acquire", "電動起子", GM, 1), ("acquire", "Electric screwdriver", GM, 1), ("acquire", "電批", GM, 1),
    ("move_place", "起子", {**GM, "p5": {"p_base_code": "p_hold"}}, 1),  # 拿著（拿放合一）
    ("composite_unknown", "起子", {**GM, "p5": {"p_base_code": "p_hold"}}, 1),
    ("move_place", "起子", {**GM, "p5": {"p_base_code": "p_place_none"}}, 1), ("move_place", "Electric screwdriver", {**GM, "p5": {"p_base_code": "p_place_none"}}, 1),  # 放下、放回（Howard 2A）
    ("release_return", "起子", GM, 1), ("release_return", "螺絲", GM, 8),
    # 對工具做別的動作、不是工具，或分不出是不是工具：照舊帶入
    ("process", "起子", CM_OTHER, 8), ("controlled_move", "起子", CM_OTHER, 8), ("move_place", "螺絲", {**GM, "p5": {"p_base_code": "p_place_none"}}, 8), ("move_place", None, {**GM, "p5": {"p_base_code": "p_place_none"}}, 8),
    ("acquire", "起子頭", GM, 8), ("acquire", "起子座", GM, 8), ("acquire", "真空棒", GM, 8), ("acquire", None, GM, 8),
])
def test_rule_2_which_rows_count_as_handling_a_tool(action, name, cycle, want):
    out = _run(_result("拿取", [(action, name)], [cycle]), 8)
    assert _rule_2(out) == [(want, "tool_row" if want == 1 else None)]


@pytest.mark.parametrize("name,tool,want", [("真空棒", True, 1), ("電動起子", False, 8)])
def test_rule_2_uses_the_linked_object_before_the_name(name, tool, want):
    """已由連到的詞彙判斷出是不是工具：不再看名稱。"""
    vid = uuid.uuid4()
    r = _result("拿取,拿標籤", [("acquire", name), ("acquire", "標籤")], [GM, GM])
    parsed = drafts_from_parse(r, text="x", hand=None, wi_group=None, ai_status="rule_based")
    parsed[0].item.content.object_vocab_id = vid
    assert [f for f, _r in _rule_2(apply_excel_quantity(parsed, r, 8, vocab_tools={vid: tool}))] == [want, 8]


@pytest.mark.parametrize("name", ["電批頭", "電批座", "電鑽鑽頭", "螺絲刀頭", "起子套筒", "起子電池", "起子治具", "帶起子孔上蓋", "screwdriver bits",
                                  "drill bit", "drill guide", "drill jig", "screwdriver holder", "扳手架", "scanner cable", "烙鐵頭", "掃描槍座",
                                  "卡鉗", "煞車鉗", "fingerprint scanner", "wire drill", "附扳手", "上蓋(附扳手)", "起子頭 T10", "電批座A"])
def test_a_part_with_a_tool_word_in_its_name_is_not_a_tool(name):
    assert not names_a_tool(name)
    assert _rule_2(_run(_result("拿取", [("acquire", name)], [GM]), 8)) == [(8, None)]


@pytest.mark.parametrize("name", ["起子", "電動起子", "起子機", "電動起子 2 號", "電批", "螺絲刀", "電鑽", "Phillips screwdriver", "electric screwdrivers",
                                  "cordless drill", "torque driver", "六角扳手", "鑷子", "尖嘴鉗", "鉗子", "掃描槍", "烙鐵", "torque wrench", "wrenches",
                                  "tweezers", "needle-nose pliers", "barcode scanner", "soldering iron",
                                  "起子A", "起子(大)", "起子（大）", "電批T10", "電批 #2", "screwdriver T10", "起子組", "起子組(小)", "剪刀", "板手", "吸筆"])
def test_a_name_that_ends_with_a_tool_word_is_a_tool(name):
    assert names_a_tool(name)
    assert _rule_2(_run(_result("拿取", [("acquire", name)], [GM]), 8)) == [(1, "tool_row")]


def test_install_n_dimms_is_not_object_count_and_prefills_as_before():
    r = _result("Install 12 DIMMs", [("move_place", "DIMMs")], [GM])
    out = _run(r, 12)
    assert out[0].item.content.frequency == 12


def test_tool_role_in_plan_enables_suggestion_without_tool_word():
    r = _result("鎖 8 顆螺絲", [("process", "螺絲")], [CM_FIX], tool_role=True)
    assert _run(r)[0].snapshot["repeat_suggestion"]["n"] == 8
