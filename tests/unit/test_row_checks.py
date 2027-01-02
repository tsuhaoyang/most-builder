"""row_checks：每條 Specification 的判斷（ADR-041 §3.4）。純函式，不連 DB。"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from ddm_v2.services.v2 import row_checks as rc

pytestmark = pytest.mark.unit

A, B = uuid.uuid4(), uuid.uuid4()


def _ctx(zoned=(), required=True, fp=None):
    ctx = rc.CheckContext(worksheet_id=uuid.uuid4(), layout_version_id=uuid.uuid4(), zoned=set(zoned),
                          distance_check_required=required)
    if fp is not None:
        ctx.current_fingerprint = lambda row: fp  # type: ignore[method-assign]
    return ctx


def _draft(**kw):
    base = dict(id=uuid.uuid4(), kind="draft", status="pending", content={})
    base.update(kw)
    if isinstance(base["content"], dict):
        base["content"] = {"hand": "RH", **base["content"]}  # 手別的檢查另外測
    return rc.RowView(**base)


def codes(row, ctx):
    return [(i.code, i.severity) for i in rc.checks(row, ctx)]


def test_object_not_zoned_blocks_unless_no_distance():
    row = _draft(content={"object_vocab_id": str(A), "to_vocab_id": str(B)}, compute_fingerprint="f")
    issues = rc.checks(row, _ctx(zoned=[A], fp="f"))
    assert [(i.code, i.field) for i in issues] == [("object_not_zoned", "to_vocab_id")]
    assert issues[0].detail == {"fields": ["to_vocab_id"], "vocab_ids": [str(B)]}
    na = _draft(content={"object_vocab_id": str(A), "to_vocab_id": str(B), "distance_status": "not_applicable"})
    assert codes(na, _ctx()) == []


def test_distance_missing_only_when_everything_is_zoned():
    row = _draft(content={"object_vocab_id": str(A)}, compute_fingerprint="f")
    assert codes(row, _ctx(zoned=[A], fp="f")) == [("distance_missing", "block")]
    assert codes(row, _ctx(fp="f")) == [("object_not_zoned", "block")]  # 先歸區，不重複報
    assert codes(_draft(content={}), _ctx()) == [("distance_missing", "block")]  # 沒有物件：要人標此動作無距離
    assert codes(_draft(content={"distance_status": "manual"}), _ctx()) == []


def test_a_row_with_distances_is_not_said_to_lack_them():
    """取消「此動作無距離」後距離回來、狀態還沒標：原因是 not_marked，畫面不可以寫「缺移動距離」。"""
    full = {"seq": "GM", "a0": {"reach_cm": 30}, "a3": {"reach_cm": 20}, "a6": {"reach_cm": 10}}
    part = {**full, "a3": {"reach_cm": 0, "foot_cm": 0}}
    press = {"seq": "CM", "a0": {"reach_cm": 30}, "m3": {"m_components": [{"verb_code": "m_push", "distance_cm": 5}]}, "a6": {"reach_cm": 1}}

    def reason(kind: str, cycle: dict) -> object:
        (issue,) = rc.checks(rc.RowView(id=uuid.uuid4(), kind=kind, status="written", content={"hand": "RH", "cycle": cycle}), _ctx())  # type: ignore[arg-type]
        assert (issue.code, issue.field, issue.severity) == ("distance_missing", "distance_status", "block"), "照樣擋"
        return issue.detail.get("reason")

    assert [reason("row", c) for c in (full, part, press, {"seq": "GM"})] == ["not_marked", "not_marked", "not_marked", None]
    assert [reason("draft", c) for c in (full, part, press, {"seq": "GM"})] == ["not_marked", None, "not_marked", None]


def test_worksheet_rows_skip_distance_and_zoning_when_not_required():
    row = rc.RowView(id=uuid.uuid4(), kind="row", status="written", content={})
    assert codes(row, _ctx(required=False)) == []
    assert codes(row, _ctx(required=True)) == [("distance_missing", "block")]
    placed = rc.RowView(id=uuid.uuid4(), kind="row", status="written", content={"to_vocab_id": str(A)})
    assert codes(placed, _ctx(required=False)) == []
    assert codes(placed, _ctx(required=True)) == [("object_not_zoned", "block")]


def test_parse_incomplete_only_for_unfilled_drafts():
    assert codes(_draft(unfilled_incomplete=True, content={"distance_status": "manual"}), _ctx()) == [
        ("parse_incomplete", "block")]
    row = rc.RowView(id=uuid.uuid4(), kind="row", status="written", content={"distance_status": "manual"},
                     unfilled_incomplete=True)
    assert codes(row, _ctx()) == []


def test_compute_stale_is_auto_and_only_for_pending_drafts():
    row = _draft(content={"distance_status": "confirmed"}, compute_fingerprint="old")
    assert codes(row, _ctx(fp="new")) == [("compute_stale", "auto")]
    assert codes(row, _ctx(fp="old")) == []
    assert codes(_draft(content={"distance_status": "confirmed"}), _ctx(fp="new")) == []  # 沒算過、沒有位置
    never = _draft(content={"from_vocab_id": str(A)})
    assert codes(never, _ctx(zoned=[A])) == [("compute_stale", "auto")]  # 有位置沒算過：確認時一起算，不報距離缺
    confirmed = _draft(status="confirmed", content={"distance_status": "confirmed"}, compute_fingerprint="old")
    assert codes(confirmed, _ctx(fp="new")) == []


def test_old_inferred_marks_in_the_snapshot_no_longer_raise_anything():
    """ADR-043 D4：`ai_inferred` 提示已移除（推定的位置不再進草稿；舊快照的標記不再有作用）。"""
    row = _draft(content={"from_vocab_id": str(A), "to_vocab_id": str(B), "distance_status": "confirmed"},
                 compute_fingerprint="f",
                 parse_snapshot={"objects": {"from_vocab_id": {"vocab_id": str(A), "inferred": True}}})
    assert codes(row, _ctx(zoned=[A, B], fp="f")) == []


def test_order_is_block_then_auto():
    row = _draft(unfilled_incomplete=True, content={"from_vocab_id": str(A)}, compute_fingerprint="old")
    assert [c for c, _s in codes(row, _ctx(fp="new"))] == ["parse_incomplete", "object_not_zoned", "compute_stale"]


def test_a_gm_without_a_destination_opens_the_to_field():
    """ADR-043 D4：句子沒寫「到哪裡」就留空，distance_missing 指向「到哪裡」讓人補。"""
    gm = _draft(content={"object_vocab_id": str(A), "cycle": {"seq": "GM"}}, compute_fingerprint="f")
    (issue,) = rc.checks(gm, _ctx(zoned=[A], fp="f"))
    assert (issue.code, issue.field, issue.detail) == ("distance_missing", "to_vocab_id", {"reason": "to_missing"})
    # CM 沒有「到哪裡」不算缺；沒有任何物件的列（例：目視確認）照舊指向距離狀態
    cm = _draft(content={"object_vocab_id": str(A), "cycle": {"seq": "CM"}}, compute_fingerprint="f")
    assert [(i.code, i.field) for i in rc.checks(cm, _ctx(zoned=[A], fp="f"))] == [("distance_missing", "distance_status")]
    bare = _draft(content={"cycle": {"seq": "GM"}})
    assert [(i.code, i.field) for i in rc.checks(bare, _ctx())] == [("distance_missing", "distance_status")]
    # 工時表列從 seq_kind 判斷
    row = rc.RowView(id=A, kind="row", status="written", content={"object_vocab_id": str(A)}, seq_kind="GM")
    assert [(i.code, i.field) for i in rc.checks(row, _ctx(zoned=[A], required=True))] == \
        [("distance_missing", "to_vocab_id")]


def test_no_distance_needs_a_destination_for_gm_only():
    """ADR-049 D5／T4：GM 缺「到哪裡」不能標無距離（與「待補：到哪裡」同形）；CM 原地動作與有目的地的 GM 照舊可標。"""
    na = {"distance_status": "not_applicable"}
    gm_no_to = _draft(content={"object_vocab_id": str(A), "cycle": {"seq": "GM"}, **na})
    (issue,) = rc.checks(gm_no_to, _ctx(zoned=[A]))
    assert (issue.code, issue.severity, issue.field, issue.detail) == \
        ("distance_missing", "block", "to_vocab_id", {"reason": "to_missing"})
    assert [i.code for i in rc.checks(_draft(content={"cycle": {"seq": "GM"}, **na}), _ctx())] == ["distance_missing"]
    # 補上目的地：通過
    gm_to = _draft(content={"object_vocab_id": str(A), "to_vocab_id": str(B), "cycle": {"seq": "GM"}, **na})
    assert codes(gm_to, _ctx()) == []
    # CM 原地動作：沒有目的地也通過
    assert codes(_draft(content={"object_vocab_id": str(A), "cycle": {"seq": "CM"}, **na}), _ctx()) == []
    # 其他狀態（手動值）不受影響
    assert codes(_draft(content={"cycle": {"seq": "GM"}, "distance_status": "manual"}), _ctx()) == []


def test_no_distance_on_written_rows_only_checked_when_required():
    row = rc.RowView(id=A, kind="row", status="written", seq_kind="GM",
                     content={"object_vocab_id": str(A), "distance_status": "not_applicable"})
    assert [(i.code, i.field) for i in rc.checks(row, _ctx(required=True))] == [("distance_missing", "to_vocab_id")]
    assert rc.checks(row, _ctx(required=False)) == []
    cm = rc.RowView(id=A, kind="row", status="written", seq_kind="CM", content={"distance_status": "not_applicable"})
    assert rc.checks(cm, _ctx(required=True)) == []


def test_no_distance_to_hand_vocab_counts_as_destination():
    """ADR-049 追記：「到手」（to 是 hand 類詞彙）與「到同一治具」一樣是 IE 明確聲明，系統不驗證詞彙類別，視為有目的地。
    規則只看 to_vocab_id 有沒有值，不看它是哪一類詞彙。"""
    hand_vocab = uuid.uuid4()
    gm = _draft(content={"to_vocab_id": str(hand_vocab), "cycle": {"seq": "GM"}, "distance_status": "not_applicable"})
    assert rc.no_distance_invalid("not_applicable", "GM", str(hand_vocab)) is False
    assert not [i for i in rc.checks(gm, _ctx(required=True)) if i.code == "distance_missing"]


def test_no_distance_invalid_helper():
    assert rc.no_distance_invalid("not_applicable", "GM", None)
    assert rc.no_distance_invalid("not_applicable", None, None)  # 沒寫類型當 GM（與 RowView.seq 一致）
    assert not rc.no_distance_invalid("not_applicable", "GM", str(B))
    assert not rc.no_distance_invalid("not_applicable", "CM", None)
    assert not rc.no_distance_invalid("manual", "GM", None)
    assert not rc.no_distance_invalid(None, "GM", None)


def test_ai_unknown_code_blocks_until_a_human_edits_the_row():
    snap = {"issues": ["ai_unknown_code"]}
    row = _draft(content={"distance_status": "manual"}, parse_snapshot=snap)
    assert codes(row, _ctx()) == [("ai_unknown_code", "block")]
    assert codes(_draft(content={"distance_status": "manual"}, parse_snapshot=snap, human_edited=True), _ctx()) == []


def test_every_specification_code_is_in_the_api_schema():
    from typing import get_args

    from ddm_v2.schemas.v2.wi_draft import IssueCode

    assert {s.code for s in rc.SPECIFICATIONS} == set(get_args(IssueCode))


def test_issue_detail_only_holds_ids_and_codes():
    row = _draft(content={"from_vocab_id": str(A), "to_vocab_id": str(B)},
                 parse_snapshot={"objects": {"from_vocab_id": {"vocab_id": str(A), "inferred": True}}})
    for i in rc.checks(row, _ctx(fp="x")):
        for v in i.detail.values():
            assert isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))


# ═════════ ADR-049 D6：AI 拆解的提示（hint，不擋確認）═════════

def _ai_draft(issues, **kw):
    return _draft(content={"distance_status": "manual"}, parse_snapshot={"issues": issues}, **kw)


def test_semantic_mismatch_is_a_hint_with_the_code_and_does_not_block():
    row = _ai_draft(["ai_candidate_preview", "ai_semantic_mismatch:m_teartape"])
    issues = rc.checks(row, _ctx())
    assert [(i.code, i.severity, i.field) for i in issues] == [("ai_semantic_mismatch", "hint", "cycle")]
    assert issues[0].detail == {"codes": ["m_teartape"]}
    assert rc.blocking(issues) == [], "只提示，不擋確認"


def test_possible_duplicate_is_a_hint_and_does_not_block():
    issues = rc.checks(_ai_draft(["ai_possible_duplicate"]), _ctx())
    assert [(i.code, i.severity) for i in issues] == [("ai_possible_duplicate", "hint")]
    assert rc.blocking(issues) == []


def test_ai_hints_go_away_once_a_human_edited_the_row_and_never_apply_to_written_rows():
    both = ["ai_semantic_mismatch:m_teartape", "ai_possible_duplicate"]
    assert codes(_ai_draft(both, human_edited=True), _ctx()) == []
    written = rc.RowView(id=uuid.uuid4(), kind="row", status="written", content={"distance_status": "manual"},
                         parse_snapshot={"issues": ["ai_possible_duplicate"]})
    assert codes(written, _ctx(required=False)) == []


def test_ai_hints_ignore_look_alike_codes():
    assert codes(_ai_draft(["ai_possible_duplicate_x", "x_ai_semantic_mismatch:m_teartape"]), _ctx()) == []


# ── ADR-049 A3／A4：數量提示（hint，不擋確認）──

def _qty_draft(snapshot, **kw):
    content = {"distance_status": "manual", "cycle": {"seq": "CM", "x4": {"x_code": "x_screw_fix"}}, **kw.pop("content", {})}
    return _draft(content=content, parse_snapshot=snapshot, **kw)


_NOTE = {"n": 4, "advice": "adopt", "reason": None, "screw_fix": False, "frequency": 1.0, "repeat": 1, "evidence": ["一次拿 4 個"]}
_REPEAT = {"repeat_suggestion": {"n": 8, "slot": "x4", "evidence": "用起子鎖 8 顆"}}


def test_repeat_suggestion_and_object_count_are_hints():
    issues = rc.checks(_qty_draft(_REPEAT), _ctx())
    assert [(i.code, i.severity, i.field, i.detail) for i in issues] == [
        ("repeat_suggestion", "hint", "cycle", {"n": 8, "slot": "x4", "evidence": "用起子鎖 8 顆"})]
    count = rc.checks(_qty_draft({}, count_note=_NOTE), _ctx())
    assert [(i.code, i.severity, i.field, i.detail) for i in count] == [("object_count", "hint", None, _NOTE)]
    assert rc.checks(_qty_draft({}, count_note={**_NOTE, "screw_fix": True}), _ctx())[0].field == "cycle"
    assert rc.blocking([*issues, *count]) == []


def test_repeat_suggestion_only_goes_away_when_the_quantity_itself_was_touched_or_dismissed():
    hint = [("repeat_suggestion", "hint")]
    assert codes(_qty_draft(_REPEAT, human_edited=True), _ctx()) == hint, "改了別的欄位不代表看過次數"
    for gone in ({"frequency_touched": True}, {"fix_repeat_touched": True},
                 {"content": {"cycle": {"seq": "CM", "x4": {"x_code": "x_press"}}}}):  # 那一格已改選別的動作
        assert codes(_qty_draft(_REPEAT, **gone), _ctx()) == [], gone
    assert codes(_qty_draft({**_REPEAT, "dismissed": ["object_count"]}), _ctx()) == hint
    assert codes(_qty_draft({**_REPEAT, "dismissed": ["repeat_suggestion"]}), _ctx()) == []


def test_object_count_does_not_repeat_what_the_repeat_suggestion_says_and_skips_written_rows():
    assert codes(_qty_draft(_REPEAT, count_note=_NOTE), _ctx()) == [("repeat_suggestion", "hint")]
    assert codes(_qty_draft(_REPEAT, count_note=_NOTE, frequency_touched=True), _ctx()) == [("object_count", "hint")]
    written = rc.RowView(id=uuid.uuid4(), kind="row", status="written", content={"distance_status": "manual"}, parse_snapshot=_REPEAT,
                         count_note=_NOTE)
    assert codes(written, _ctx(required=False)) == []


@pytest.mark.parametrize("bad", [None, "x", 3, {}, {"n": "8"}, {"n": 1}, {"n": True}, {"n": 8}])
def test_quantity_hints_ignore_malformed_snapshot(bad):
    assert codes(_qty_draft({"repeat_suggestion": bad}), _ctx()) == []


# ── ADR-049 追記 2026-12-31：選了「拿取(收集)」（一次拿多個）──

def _pick(code="g_pick_collect", seq="GM", **kw):
    return _draft(content={"distance_status": "manual", "cycle": {"seq": seq, "g2": {"g_code": code}}}, **kw)


@pytest.mark.parametrize("kw", [
    {},  # 手動新增：沒有解析快照
    {"human_edited": True},
    {"parse_snapshot": {"complete": True, "issues": []}, "human_edited": True},  # AI 列、人改過
    {"parse_snapshot": {"complete": True, "issues": ["ai_candidate_preview"]}},
    {"status": "confirmed"},
    {"seq": "CM"},
])
def test_multi_pickup_hint_looks_at_the_current_motion_not_at_who_chose_it(kw):
    issues = rc.checks(_pick(**kw), _ctx())
    assert [(i.code, i.severity, i.field) for i in issues] == [("multi_pickup", "hint", "cycle")]
    assert rc.blocking(issues) == [] and rc.needs_ai_review(issues) is True


def test_multi_pickup_goes_away_when_dismissed_or_changed_and_skips_written_rows():
    assert codes(_pick(parse_snapshot={"dismissed": ["multi_pickup"]}), _ctx()) == []
    assert codes(_pick(parse_snapshot={"dismissed": ["object_count"]}), _ctx()) == [("multi_pickup", "hint")]
    for other in ("g_pick_sel", "g_pick_small", "g_grasp", None):
        assert codes(_pick(other), _ctx()) == [], other
    written = rc.RowView(id=uuid.uuid4(), kind="row", status="written",
                         content={"distance_status": "manual", "cycle": {"seq": "GM", "g2": {"g_code": "g_pick_collect"}}})
    assert codes(written, _ctx(required=False)) == []


@pytest.mark.parametrize("cycle", [None, "x", {}, {"g2": None}, {"g2": "g_pick_collect"}, {"g2": {}}])
def test_multi_pickup_ignores_malformed_cycles(cycle):
    assert rc.picks_multiple({"cycle": cycle}) is False


def test_multi_pickup_and_object_count_can_both_show():
    row = _pick(count_note=_NOTE)
    assert codes(row, _ctx()) == [("object_count", "hint"), ("multi_pickup", "hint")]


# ── ADR-041 追記 2026-12-30：審核提示算入「待處理」──

_HINT_SNAPSHOTS = {
    "ai_semantic_mismatch": {"issues": ["ai_semantic_mismatch:m_teartape"]},
    "ai_possible_duplicate": {"issues": ["ai_possible_duplicate"]},
    "repeat_suggestion": {"repeat_suggestion": {"n": 8, "slot": "x4", "evidence": "e"}},
    "object_count": {},
}


@pytest.mark.parametrize("code", sorted(_HINT_SNAPSHOTS))
def test_each_ai_hint_alone_needs_review(code):
    issues = rc.checks(_qty_draft(_HINT_SNAPSHOTS[code], count_note=_NOTE if code == "object_count" else None), _ctx())
    assert [i.code for i in issues] == [code]
    assert rc.needs_ai_review(issues) is True


def test_no_issue_block_and_auto_do_not_need_review():
    assert rc.needs_ai_review([]) is False
    others = [rc.Issue(s.code, s.severity) for s in rc.SPECIFICATIONS if s.severity != "hint"]
    assert others and rc.needs_ai_review(others) is False


def test_ai_review_codes_are_exactly_the_hint_specifications():
    """新增 hint 檢查時必須決定它算不算「待處理」：漏加會在這裡失敗。"""
    assert rc.AI_REVIEW_CODES == {s.code for s in rc.SPECIFICATIONS if s.severity == "hint"} - {"hand_missing"}
    assert "hand_missing" in {s.code for s in rc.SPECIFICATIONS}, "只讓人看得出來，不算待處理"


def _hand(hand, said=None, unclear=False, source=None, dismissed=(), **kw):
    return [c for c, _s in codes(_draft(content={"hand": hand, "distance_status": "manual"}, compute_fingerprint="f",
                                        parse_snapshot={"hand": {"source": source, "said": said, "unclear": unclear},
                                                        "dismissed": list(dismissed)}, **kw), _ctx(fp="f"))]


def test_a_missing_hand_is_shown_and_a_hand_that_differs_from_the_sentence_is_pointed_out():
    assert _hand(None) == ["hand_missing"] and _hand("RH") == []
    assert _hand(None, unclear=True) == ["hand_unclear"] and _hand("RH", unclear=True) == []
    assert _hand("RH", said="LH", source="given") == ["hand_differs"]
    assert _hand("LH", said="LH", source="given") == [] == _hand("RH", said="LH", source="sentence")
    assert _hand("RH", said="LH", source="given", human_edited=True) == [], "人改過內容就不再顯示"
    assert _hand("RH", said="LH", source="given", dismissed=["hand_differs"]) == []
    assert _hand(None, unclear=True, dismissed=["hand_unclear"]) == []


def test_a_cut_off_name_is_shown_until_the_field_is_filled():
    snap = {"name_fragment": {"to": "子鎖"}}
    row = lambda **c: [x for x, _s in codes(_draft(content={"distance_status": "manual", **c}, compute_fingerprint="f",  # noqa: E731
                                                   parse_snapshot=snap), _ctx(fp="f"))]
    assert "name_fragment" in row() and "name_fragment" not in row(to_vocab_id=str(A))


def test_ai_review_codes_match_the_frontend_list():
    """前端 `logic.ts` 的 AI_REVIEW_CODES 要與後端一致：不一致時頁首數字與「待處理」篩選會對不上。"""
    path = Path(__file__).resolve().parents[2] / "src/frontend/src/features/wi-workbench/drafts/logic.ts"
    m = re.search(r"export const AI_REVIEW_CODES = \[([^\]]*)\]", path.read_text(encoding="utf-8"))
    assert m, f"{path} 找不到 AI_REVIEW_CODES"
    frontend = re.findall(r"""['"]([^'"]+)['"]""", m.group(1))
    assert len(frontend) == len(set(frontend)), "前端清單有重複"
    assert set(frontend) == rc.AI_REVIEW_CODES
