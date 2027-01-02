"""真實 ai_service 列型（`tests/_real_ai_rows.py`）的純函式測試：解析後處理、手別、切壞的名稱、無距離。流程見 integration 的同名檔。"""
from __future__ import annotations

import uuid

import pytest
from _real_ai_rows import RUNS, RealRun, run_of

from ddm_v2.ai_integration.mapper import map_content
from ddm_v2.ai_integration.plan_adapter import build_plan_from_motions, preview_drafts
from ddm_v2.most_compiler.compile import allow_lists_from_rule_set
from ddm_v2.most_engine.providers import build_from_seed_v2
from ddm_v2.nlp.contracts import ParseRunResult, SourceRef
from ddm_v2.nlp.hands import hands_of_rows, mentions_hand
from ddm_v2.nlp.normalization import normalize
from ddm_v2.nlp.quantities import restore_tool_name
from ddm_v2.services.v2 import object_count_plan as ocp
from ddm_v2.services.v2.no_distance import zero_distances
from ddm_v2.services.v2.wi_draft_service import (
    ParsedDraft,
    apply_excel_quantity,
    apply_quantity_suggestions,
    drafts_from_parse,
    repair_names,
)

pytestmark = pytest.mark.unit
ALLOW = allow_lists_from_rule_set(build_from_seed_v2())


def _parsed(run: RealRun) -> tuple[list[ParsedDraft], ParseRunResult]:
    motions, issues = map_content({"motions": run.motions}, ALLOW, source_text=run.text)
    build = build_plan_from_motions(motions, source_text=run.text, normalized_text=normalize(run.text), language="zh",
                                    source_ref=SourceRef(kind="interactive"), result_issues=issues, known_hand=None, allow_lists=ALLOW)
    drafts = preview_drafts(build.plan, build.candidates, rule_set_code="MINIMOST_FACTORY_V2", allow_lists=ALLOW, face_hit_params=None)
    result = ParseRunResult(run_id="", plan=build.plan, slot_candidates=build.candidates, drafts=drafts, routing_status="review",
                            routing_reasons=[], provenance={"motion_labels": [
                                {"action_id": a, "object_text": lb.object_text, "from_text": lb.from_text, "to_text": lb.to_text,
                                 "component_text": lb.component_text} for a, lb in build.labels.items()]})
    result, _dropped = repair_names(result, run.text)
    parsed = drafts_from_parse(result, text=run.text, hand=run.hand, wi_group=None, ai_status="ai_service")
    parsed = apply_quantity_suggestions(parsed, result)
    return (apply_excel_quantity(parsed, result, run.quantity) if run.quantity is not None else parsed), result


def _read(run: RealRun) -> ocp.Reading:
    parsed, result = _parsed(run)
    labels = result.provenance["motion_labels"]
    members = [ocp.Member(uuid.uuid4(), {**p.item.content.model_dump(mode="json"),
                                         "object_vocab_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, n)) if n else None}, names=ocp.names_of([n]),
                          other_names=ocp.names_of([lb["from_text"], lb["to_text"], lb["component_text"]]))
               for p, lb in zip(parsed, labels, strict=True) for n in [lb["object_text"]]]
    reasons = {(p.snapshot.get("quantity") or {}).get("reason") for p in parsed}
    return ocp.read(members, ocp.Wording(run.text), excel=run.quantity, withheld=bool(reasons & ocp.WITHHELD_FIX),
                    canonical=lambda v: v, kind_of=lambda _v: None)


ADOPT = {"一次拿 4 個螺絲放到治具": 4, "一次拿 4 個墊片放到治具": 4, "一次拿 5 個墊片放到治具": 5, "一次拿 3 個螺絲放到治具": 3,
         "Pick up 4 screws at once and place on tray": 4}


@pytest.mark.parametrize("run", [r for r in RUNS if r.motions], ids=lambda r: r.id)
def test_which_real_sentences_can_be_adopted(run):
    plan = _read(run).plan
    assert (plan.n if plan else None) == ADOPT.get(run.text)


def test_excel_is_not_multiplied_into_a_fastening_row_the_ai_did_not_recognise():
    parsed, _ = _parsed(run_of("拿起子，拿螺絲，用起子鎖附螺絲，放回起子", 8))
    assert [p.item.content.frequency for p in parsed] == [1, 8, 1, 1]
    assert parsed[2].snapshot["quantity"]["reason"] == ocp.SCREW_FIX_UNCHOSEN
    assert parsed[2].item.content.cycle.x4.x_code in (None, "x_none"), "不自動改代碼"


@pytest.mark.parametrize("text,objects,hands", [
    ("左手扶住機殼，右手鎖附螺絲", ["機殼", "螺絲"], ["LH", "RH"]),
    ("右手拿螺絲，左手放到治具", ["螺絲"], [None]),
    ("左手拿螺絲，右手拿螺絲", ["螺絲", "螺絲"], [None, None]),
    ("一手拿螺絲，另一手拿墊片", ["螺絲", "墊片"], [None, None]),
    ("右手拿螺絲，放到治具", ["螺絲", "螺絲"], ["RH", None]), ("右手拿螺絲，放到治具", ["螺絲"], ["RH"]),
    ("Pick up the screw with the left hand", ["screw"], ["LH"]), ("Hold it with both hands", [None], ["BH"]),
    ("從左手邊料架拿手套", ["手套"], [None]), ("拿螺絲", ["螺絲"], [None]),
    # 寫了手別的那個子句才填；單列、單一子句照填
    ("左手扶住機殼，鎖附 4 顆螺絲", ["機殼", "螺絲"], ["LH", None]), ("左手扶住機殼，鎖附 4 顆螺絲", ["螺絲"], [None]),
    ("左手拿起蓋板，放到治具上", ["蓋板"], ["LH"]), ("左手拿起蓋板放到治具上", ["蓋板", "蓋板"], ["LH", "LH"]),
    ("用左手，拿起蓋板放到治具上", ["蓋板", "蓋板"], ["LH", "LH"]), ("右手拿螺絲起子，鎖附螺絲", ["螺絲起子", "螺絲"], ["RH", None]),
    ("左手扶住機殼，鎖附 4 顆螺絲", ["機殼", "機殼"], ["LH", None]), ("左手扶住機殼，鎖附螺絲", ["零件", "螺絲"], [None, None]),
])
def test_hands_written_in_the_sentence(text, objects, hands):
    assert hands_of_rows(text, objects) == hands


def test_unclear_only_when_a_hand_is_mentioned():
    assert [mentions_hand(t) for t in ("拿螺絲", "從右手旁拿螺絲", "戴左手手套", "一手拿一個螺絲", "不可用左手拿")] == [False, False, False, True, True]


@pytest.mark.parametrize("text,hand", [
    ("左手把螺絲放到治具", "LH"), ("左手同時扶住機殼", "LH"), ("右手從料盒拿螺絲", "RH"), ("拿螺絲(左手)", "LH"), ("右手拿零件放到治具", "RH"), ("右手放到工位", "RH"),
    ("兩手抓住主板", "BH"), ("雙手同時拿主板", "BH"), ("Left hand picks the screw", "LH"), ("左手拿起右手旁的螺絲", "LH"), ("右手推治具", "RH"),
])
def test_a_hand_followed_by_its_motion_is_read(text, hand):
    assert hands_of_rows(text, ["x"]) == [hand]


@pytest.mark.parametrize("text,asked", [
    # 位置、零件側別、手套：沒有寫用哪隻手
    ("右手旁拿螺絲", False), ("左手下方拿螺絲", False), ("從右手區拿螺絲", False), ("拿左手件", False), ("戴左手手套", False), ("Pick up left hand side cover", False),
    # 名稱的一部分、看不出來的：請人確認
    ("拿右手螺絲", True), ("左手把手拆下", True), ("拿左手把手", True), ("Take left hand bracket", True), ("右手推車到工位", True), ("左手夾具", True), ("左手輕輕按壓", True), ("左手拿右手件", True),
    ("左手取料區拿螺絲", True), ("右手放置區拿螺絲", True), ("右手操作台", True), ("左手安裝件", True),
    # 交接的起點、終點
    ("把螺絲放到左手", True), ("從左手接過螺絲", True), ("把螺絲交給右手", True), ("把螺絲放在左手拿的治具上", True), ("Put it in the left hand", True),
    # 兩隻手
    ("左、右手拿螺絲", True), ("左／右手拿螺絲", True), ("左手和右手拿螺絲", True), ("右、左手拿螺絲", True), ("雙手各拿一個螺絲", True), ("雙手分別拿螺絲", True),
])
def test_a_hand_that_is_not_clearly_doing_it_is_left_empty(text, asked):
    assert hands_of_rows(text, ["x"]) == [None] and mentions_hand(text) is asked


@pytest.mark.parametrize("name,text,out", [
    ("子", "拿起子，拿螺絲", ("起子", False)), ("子鎖", "拿起子鎖 4 顆螺絲", (None, True)), ("子", "左手拿夾子", ("子", False)),
    ("夾子", "拿起子和夾子", ("夾子", False)), ("起子", "拿起子", ("起子", False)), ("螺絲", "拿螺絲起子，拿螺絲", ("螺絲", False)),
    ("螺絲", "拿起子鎖螺絲", ("螺絲", False)), ("螺絲", "拿螺絲刀", ("螺絲", False)),
    ("子", "拿起子，放到盒子", (None, True)), ("子", "拿起子，用夾子夾住", (None, True)), ("子放", "拿起子放到盒子放好", (None, True)),
    ("子", "拿起子頭裝上", (None, True)), ("子", "拿起子套裝上", (None, True)), ("子", "從起子架拿螺絲", (None, True)),
    ("批頭", "拿電批頭，裝到電批", ("批頭", False)), ("起子頭", "拿起子頭裝到起子", ("起子頭", False)), ("driver", "Pick up the screwdriver", ("screwdriver", False)), ("治具", "拿螺絲", ("治具", False)),
])
def test_names_cut_out_of_a_tool_word(name, text, out):
    assert restore_tool_name(name, text) == out


@pytest.mark.parametrize("name", ["子", "起子", "螺絲起子"])  # 切壞的與完整的工具名稱
@pytest.mark.parametrize("n,want", [(1, [1, 1, 1, 1]), (2, [1, 2, 1, 1]), (3, [1, 3, 1, 1]), (4, [1, 4, 1, 1])])
def test_picking_up_and_returning_the_tool_is_not_an_expansion(name, n, want):
    """拿起子＋放回起子剛好兩列：不可以當成 AI 已經把數量 2 展開。"""
    from dataclasses import replace

    run = run_of("拿起子，拿螺絲，用起子鎖附螺絲，放回起子", 8)
    text = run.text.replace("起子", "螺絲起子") if name == "螺絲起子" else run.text
    motions = [{**m, "object": name if i in (0, 3) else m["object"]} for i, m in enumerate(run.motions)]
    run = replace(run, text=text, motions=motions, quantity=n)
    parsed, _ = _parsed(run)
    assert [p.item.content.frequency for p in parsed] == want
    notes = [x for x in _read(run).notes.values() if x["advice"] == "choose_fix"]
    assert [x["n"] for x in notes] == ([n] if n > 1 else [])


def test_rows_the_ai_really_expanded_are_still_not_multiplied():
    gm = run_of("一次拿 4 個墊片放到治具").motions[0]
    parsed, _ = _parsed(RealRun("拿墊片放到治具", [gm, gm], "RH", 2))
    assert [p.item.content.frequency for p in parsed] == [1, 1] and parsed[0].snapshot["quantity"]["rule"] == "3"


@pytest.mark.parametrize("cycle", [
    {"seq": "CM", "m3": {"m_components": [{"verb_code": "m_push", "distance_cm": 30}]}}, {"seq": "GM", "a3": {"reach_cm": 30}, "a0": {"foot_cm": 60}}])
def test_distance_zero_is_zero_tmu(cycle):
    from ddm_v2.most_engine.calculate import compute_cycle
    from ddm_v2.schemas.v2.most import CycleIn, cycle_in_to_engine

    def tmu(c):
        return compute_cycle(cycle_in_to_engine(CycleIn.model_validate(c)), build_from_seed_v2()).total_tmu

    assert tmu(cycle) > 0 and tmu(zero_distances(cycle)) == 0


@pytest.mark.parametrize("text,picks", [
    ("拿起子，一次拿 8 顆螺絲到機殼鎖附", (8, "螺絲")), ("拿起電動起子，一次拿 3 顆螺絲鎖附到機殼，放回電動起子", (3, "螺絲"))])
def test_a_missing_pick_row_is_pointed_out(text, picks):
    reading = _read(run_of(text))
    assert reading.missing is not None and (reading.missing[1]["n"], reading.missing[1]["name"]) == picks


@pytest.mark.parametrize("run", [r for r in RUNS if r.motions and not ("一次拿" in r.text and "鎖附" in r.text)], ids=lambda r: r.id)
def test_no_other_real_sentence_misses_a_pick_row(run):
    assert _read(run).missing is None


def test_no_distance_clears_only_the_distances():
    c = {"seq": "CM", "a0": {"reach_cm": 30, "twist_deg": 90, "foot_cm": 10}, "a6": {"reach_cm": 0, "foot_cm": 0},
         "g2": {"g_code": "g_grasp", "repeat_count": 2},
         "m3": {"m_components": [{"verb_code": "m_push", "distance_cm": 12, "angle_deg": 30}, {"verb_code": "m_screw"}], "manual_override": 9}}
    out = zero_distances(c)
    assert out["a0"] == {"reach_cm": 0, "twist_deg": 90, "foot_cm": 0} and out["a6"] == c["a6"] and out["g2"] == c["g2"]
    assert out["m3"] == {"m_components": [{"verb_code": "m_push", "distance_cm": 0, "angle_deg": 30}, {"verb_code": "m_screw"}], "manual_override": 9}
    assert c["a0"]["reach_cm"] == 30, "不改原本的"
    assert zero_distances(out) == out
