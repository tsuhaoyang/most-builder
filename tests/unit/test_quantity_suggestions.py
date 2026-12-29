"""ADR-049 A3：句中「一次拿 N 個」「用 X 鎖 N 顆」的辨識與 Excel 數量的配合（純函式）。"""
from __future__ import annotations

import pytest

from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult, PlannedAction, RoleValue, SourceRef, WorkInstructionPlan
from ddm_v2.nlp.quantities import detect_object_count, detect_repeat_screws
from ddm_v2.services.v2.wi_draft_service import apply_excel_quantity, apply_quantity_suggestions, drafts_from_parse

pytestmark = pytest.mark.unit

GM = {"seq": "GM", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"}}
CM_FIX = {"seq": "CM", "x4": {"x_code": "x_screw_fix"}}
CM_OTHER = {"seq": "CM", "x4": {"x_code": "x_press"}}


@pytest.mark.parametrize("text,n", [
    ("Pick up 6 labels at once", 6), ("Grab 3 screws at once", 3), ("Take two screws at a time", 2),
    ("Place 4 screws at once", 4), ("Pick up 5 labels in one go", 5), ("Pick up 4 labels simultaneously", 4),
    ("一次拿 4 個螺絲", 4), ("同時取兩顆螺絲", 2), ("一次拿取12顆", 12), ("6顆一次拿", 6),
])
def test_object_count_hits(text, n):
    hit = detect_object_count(text)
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
    assert detect_object_count(text) is None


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


def test_object_count_recorded_on_acquire_row_and_not_prefilled():
    r = _result("Pick up 6 screws at once", [("move_place", "x"), ("acquire", "screws")], [GM, GM])
    out = _run(r, 6)
    assert "object_count" not in out[0].snapshot
    assert out[1].snapshot["object_count"]["n"] == 6
    assert [p.item.content.frequency for p in out] == [1, 1]
    q = out[1].snapshot["quantity"]
    assert (q["applied"], q["reason"]) == (False, "object_count_not_frequency")


def test_object_count_without_excel_only_records():
    out = _run(_result("一次拿 4 個螺絲", [("acquire", "螺絲")], [GM]))
    assert out[0].snapshot["object_count"] == {"n": 4, "evidence": "一次拿 4 個"}
    assert "quantity" not in out[0].snapshot


def test_object_count_without_acquire_row_is_not_recorded():
    out = _run(_result("一次拿 4 個螺絲", [("move_place", "螺絲")], [GM]))
    assert all("object_count" not in p.snapshot for p in out)


def test_object_count_different_excel_is_not_the_rule_5_path():
    """B2：Excel 數量不等於句中 N 時不走規則 5（與 repeat_suggestion 一致）；維持規則 4 或 A2 預填。"""
    out = _run(_result("Pick up 2 screws at once", [("acquire", "screws")], [GM]), 12)
    q = out[0].snapshot["quantity"]
    assert out[0].snapshot["object_count"]["n"] == 2  # 建議仍記著，只是不擋預填
    assert (out[0].item.content.frequency, q["applied"], q["rule"], q["reason"]) == (1, False, "4", "sentence_quantity_differs")
    out = _run(_result("Grab 2 screws at once, install 12 DIMMs", [("acquire", "screws"), ("move_place", "DIMMs")], [GM, GM]), 12)
    assert all(p.snapshot["quantity"]["rule"] != "5" for p in out)
    assert [p.item.content.frequency for p in out] == [1, 12]  # A2 預填落在放置 DIMMs 那一列


def test_repeat_suggestion_on_the_screw_fix_row_and_excel_left_blank():
    r = _result("Tighten 8 screws with screwdriver", [("acquire", "screwdriver"), ("process", "screws")], [GM, CM_FIX])
    out = _run(r, 8)
    assert "repeat_suggestion" not in out[0].snapshot
    assert out[1].snapshot["repeat_suggestion"] == {
        "n": 8, "slot": "x4", "evidence": "Tighten 8 screws", "tool": "screwdriver"}
    assert [p.item.content.frequency for p in out] == [1, 1]
    assert out[1].snapshot["quantity"]["reason"] == "repeat_suggested"
    assert out[1].item.content.cycle.x4.repeat_count is None  # 只建議，不套用


def test_repeat_suggestion_excel_differs_uses_rule_4():
    r = _result("用起子鎖 8 顆", [("process", "螺絲")], [CM_FIX])
    out = _run(r, 12)
    assert out[0].snapshot["repeat_suggestion"]["n"] == 8
    assert out[0].snapshot["quantity"]["reason"] != "repeat_suggested"


@pytest.mark.parametrize("cycles", [[CM_OTHER], [CM_FIX, CM_FIX], [GM]])
def test_repeat_suggestion_needs_exactly_one_screw_fix_motion(cycles):
    r = _result("用起子鎖 8 顆", [("process", "螺絲")] * len(cycles), cycles)
    assert all("repeat_suggestion" not in p.snapshot for p in _run(r))


def test_no_tool_word_no_suggestion_and_a2_prefill_unchanged():
    r = _result("Tighten K2X screws", [("process", "K2X screws")], [CM_FIX])
    out = _run(r, 12)
    assert "repeat_suggestion" not in out[0].snapshot
    assert out[0].item.content.frequency == 12 and out[0].snapshot["quantity"]["rule"] == "2"


def test_install_n_dimms_is_not_object_count_and_prefills_as_before():
    r = _result("Install 12 DIMMs", [("move_place", "DIMMs")], [GM])
    out = _run(r, 12)
    assert "object_count" not in out[0].snapshot and out[0].item.content.frequency == 12


def test_tool_role_in_plan_enables_suggestion_without_tool_word():
    r = _result("鎖 8 顆螺絲", [("process", "螺絲")], [CM_FIX], tool_role=True)
    assert _run(r)[0].snapshot["repeat_suggestion"]["n"] == 8
