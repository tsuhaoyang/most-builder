"""AI 拆解的 MOST 端緩解（ADR-049 D6）：語意守門、相鄰重複標記、raw response 保存格式。

案例來自 2026-12-27 盲測：「Tighten screws」被 AI 拆成 m_teartape（撕除）。
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from ddm_v2.ai_integration.mapper import ISSUE_SEMANTIC_MISMATCH, map_content
from ddm_v2.ai_integration.plan_adapter import (
    _SLOT_FIELDS,
    FLAG_POSSIBLE_DUPLICATE,
    FLAG_SEMANTIC_MISMATCH,
    build_plan_from_motions,
)
from ddm_v2.ai_integration.ports import MotionSuggestion
from ddm_v2.ai_integration.provenance import _FLAG_RE, MAX_REVIEW_FLAGS, validate_provenance
from ddm_v2.ai_integration.raw_response import (
    MAX_DEPTH,
    MAX_MOTIONS,
    MAX_RAW_BYTES,
    MAX_STR_CHARS,
    build_raw_response,
)
from ddm_v2.ai_integration.semantic_guard import SEMANTIC_RULES, KeywordRule, semantic_mismatches
from ddm_v2.most_compiler.compile import allow_lists_from_rule_set
from ddm_v2.most_engine.providers import build_from_seed_v2
from ddm_v2.nlp.contracts import SourceRef

pytestmark = pytest.mark.unit

ALLOW = allow_lists_from_rule_set(build_from_seed_v2())

CM_TEAR = {
    "hand": "RH", "seq_kind": "CM", "sub_activity": "鎖螺絲", "object": "螺絲",
    "slots": {"s0_A": None, "s1_B": None, "s2_G": "g_grasp", "s3": "m_teartape", "s4": None, "s5": None, "s6_A": None},
}


def _issues(source: str, motion: dict = CM_TEAR) -> tuple[str, ...]:
    motions, _ = map_content({"motions": [copy.deepcopy(motion)]}, ALLOW, source_text=source)
    return motions[0].issues


# ═════════ 語意守門（純函式）═════════

def test_flags_teartape_when_the_sentence_has_no_tearing_word():
    assert semantic_mismatches("Tighten screws", ["m_teartape"]) == ["m_teartape"]
    assert semantic_mismatches("鎖緊兩顆螺絲", ["m_teartape"]) == ["m_teartape"]


@pytest.mark.parametrize("sentence", [
    "Remove the protective film", "peel off the liner", "Tear the tape", "PULL OFF the label", "tearing the bag open",
    "撕除保護膜", "剝開貼紙", "剥掉離型紙", "去除保護膜", "移除膠帶",
    "請先 Peel 再鎖螺絲",  # 中英夾雜
])
def test_does_not_flag_when_the_sentence_has_a_tearing_word(sentence):
    assert semantic_mismatches(sentence, ["m_teartape"]) == []


def test_english_match_is_case_insensitive_and_word_initial():
    assert semantic_mismatches("REMOVE FILM", ["m_teartape"]) == []
    # 詞首對齊：appeal／instrip 等字中間含詞幹不算
    assert semantic_mismatches("Appeal the decision", ["m_teartape"]) == ["m_teartape"]


def test_fullwidth_letters_are_normalized():
    assert semantic_mismatches("ｐｅｅｌ off film", ["m_teartape"]) == []


def test_codes_without_a_rule_and_none_are_ignored():
    assert semantic_mismatches("Scan the barcode", ["m_rotate", None, "g_grasp"]) == []


def test_multiple_codes_report_each_unsupported_one_once_in_order():
    rules = {**SEMANTIC_RULES, "m_x": KeywordRule(en=("scan",), zh=("掃",))}
    assert semantic_mismatches("Tighten screws", ["m_x", None, "m_teartape", "m_x"], rules) == ["m_x", "m_teartape"]
    assert semantic_mismatches("Scan then peel", ["m_x", "m_teartape"], rules) == []
    assert semantic_mismatches("掃描條碼", ["m_x", "m_teartape"], rules) == ["m_teartape"]


def test_rule_table_only_has_teartape_initially():
    assert set(SEMANTIC_RULES) == {"m_teartape"}


# ═════════ mapper 標記（只標，不改值）═════════

def test_mapper_marks_but_keeps_the_ai_value_for_tighten_screws():
    (m,) = map_content({"motions": [copy.deepcopy(CM_TEAR)]}, ALLOW, source_text="Tighten screws")[0]
    assert f"{ISSUE_SEMANTIC_MISMATCH}:m_teartape" in m.issues
    assert m.m3 == "m_teartape", "不丟棄、不改 AI 的值"


def test_mapper_does_not_mark_remove_the_protective_film():
    assert not [i for i in _issues("Remove the protective film") if i.startswith(ISSUE_SEMANTIC_MISMATCH)]


def test_mapper_does_not_mark_when_the_code_is_unknown_and_dropped():
    motion = copy.deepcopy(CM_TEAR)
    motion["slots"]["s3"] = "m_not_in_rule_set"
    issues = _issues("Tighten screws", motion)
    assert not [i for i in issues if i.startswith(ISSUE_SEMANTIC_MISMATCH)]
    assert any(i.startswith("unknown_code") for i in issues)


# ═════════ plan_adapter：旗標與相鄰重複 ═════════

def _m(index: int, **kw) -> MotionSuggestion:
    base = dict(index=index, hand_hint="RH", seq_kind_hint="CM", sub_activity="x", object_text="螺絲",
                a0=None, b1=None, g2="g_grasp", m3="m_push")
    base.update(kw)
    return MotionSuggestion(**base)


def _flags(motions):
    build = build_plan_from_motions(motions, source_text="鎖螺絲", normalized_text="鎖螺絲", language="zh",
                                    source_ref=SourceRef(kind="interactive"))
    return [build.labels[f"a{n}"].review_flags for n in range(1, len(motions) + 1)]


def test_adjacent_identical_motions_flag_the_later_one_only():
    assert _flags([_m(0), _m(1), _m(2)]) == [(), (FLAG_POSSIBLE_DUPLICATE,), (FLAG_POSSIBLE_DUPLICATE,)]


def test_sub_activity_wording_and_issues_do_not_break_the_match():
    assert _flags([_m(0, sub_activity="鎖第一顆"), _m(1, sub_activity="鎖第二顆", issues=("text_truncated:object",))]
                  ) == [(), (FLAG_POSSIBLE_DUPLICATE,)]


def test_non_adjacent_identical_motions_are_not_flagged():
    assert _flags([_m(0), _m(1, m3="m_rotate"), _m(2)]) == [(), (), ()]


@pytest.mark.parametrize("change", [
    {"m3": "m_rotate"}, {"g2": "g_pick_sel"}, {"b1": "b_stand"}, {"object_text": "螺絲刀"}, {"hand_hint": "LH"},
    {"x4": "x_none"}, {"seq_kind_hint": "GM", "m3": None},
])
def test_any_different_slot_object_or_hand_means_not_a_duplicate(change):
    assert _flags([_m(0), _m(1, **change)]) == [(), ()]


def test_two_empty_motions_are_not_called_duplicates():
    empty = dict(g2=None, m3=None)
    assert _flags([_m(0, **empty), _m(1, **empty)]) == [(), ()]


def test_semantic_mismatch_issue_becomes_a_flag_with_the_code():
    motions, _ = map_content({"motions": [copy.deepcopy(CM_TEAR)]}, ALLOW, source_text="Tighten screws")
    build = build_plan_from_motions(motions, source_text="Tighten screws", normalized_text="Tighten screws",
                                    language="en", source_ref=SourceRef(kind="interactive"))
    assert build.labels["a1"].review_flags == (f"{FLAG_SEMANTIC_MISMATCH}:m_teartape",)
    assert "ai_unknown_code" not in build.reasons, "只標記，不改 routing 的原因"


def test_review_flags_pass_the_provenance_allow_list_and_bad_ones_do_not():
    label = {"action_id": "a1", "review_flags": [f"{FLAG_SEMANTIC_MISMATCH}:m_teartape", FLAG_POSSIBLE_DUPLICATE]}
    validate_provenance({"motion_labels": [label], "dropped": []})
    for bad in (["<script>"], ["ai_x:" + "a" * 100], "ai_possible_duplicate", [1], ["ai_a"] * 9):
        with pytest.raises(ValueError):
            validate_provenance({"motion_labels": [{**label, "review_flags": bad}], "dropped": []})


def test_slot_fields_are_real_motion_suggestion_fields():
    assert _SLOT_FIELDS <= set(MotionSuggestion.model_fields)


def test_every_semantic_rule_code_is_a_valid_flag_suffix():
    for code in SEMANTIC_RULES:
        assert _FLAG_RE.fullmatch(f"{FLAG_SEMANTIC_MISMATCH}:{code}"), code


def test_flag_not_matching_the_provenance_format_is_dropped_not_fatal(caplog):
    m = _m(0, issues=(f"{ISSUE_SEMANTIC_MISMATCH}:bad code!",))
    with caplog.at_level("WARNING"):
        (flags,) = _flags([m])
    assert flags == () and "dropped 1 review flag" in caplog.text
    build = build_plan_from_motions([m], source_text="x", normalized_text="x", language="zh",
                                    source_ref=SourceRef(kind="interactive"))
    label = build.labels["a1"]
    labels = [{"action_id": "a1", "review_flags": list(label.review_flags)}]
    validate_provenance({"motion_labels": labels, "dropped": []})


def test_the_first_motion_is_never_a_duplicate_and_only_adjacent_pairs_count():
    assert _flags([_m(0)]) == [()]
    assert _flags([_m(0), _m(1, m3="m_rotate"), _m(2, m3="m_rotate")]) == [(), (), (FLAG_POSSIBLE_DUPLICATE,)]


def test_adjacent_motions_with_every_slot_empty_are_not_duplicates():
    empty = dict(g2=None, m3=None, b1=None, x4=None, i5=None)
    assert _flags([_m(0, **empty), _m(1, **empty), _m(2, **empty)]) == [(), (), ()]


def test_validate_provenance_rejects_too_many_flags_and_bad_format():
    label = {"action_id": "a1", "review_flags": [FLAG_POSSIBLE_DUPLICATE] * MAX_REVIEW_FLAGS}
    validate_provenance({"motion_labels": [label], "dropped": []})
    too_many = [FLAG_POSSIBLE_DUPLICATE] * (MAX_REVIEW_FLAGS + 1)
    for bad in (too_many, ["AI_upper"], ["ai_x:bad code"], ["ai_"], ["x_ai_a"]):
        with pytest.raises(ValueError):
            validate_provenance({"motion_labels": [{**label, "review_flags": bad}], "dropped": []})


_RES = Path(__file__).resolve().parents[3] / "src/frontend/src/shared/i18n/resources"


@pytest.mark.parametrize("name", ["zh-TW.ts", "en.ts"])
def test_frontend_semantic_code_copy_covers_exactly_the_rule_table(name):
    text = (_RES / name).read_text(encoding="utf-8")
    block = re.search(r"semanticCode:\s*\{(.*?)\}\s*\}\s*,", text, re.S)
    assert block, "semanticCode block not found"
    assert set(re.findall(r"(\w+):\s*\{\s*word:", block.group(1))) == set(SEMANTIC_RULES)


def test_an_external_runs_raw_is_never_read_as_an_llm_planner_run():
    from ddm_v2.services.v2.wi_ai_service import _result_from_run

    plan = build_plan_from_motions([], source_text="x", normalized_text="x", language="zh",
                                   source_ref=SourceRef(kind="interactive")).plan
    raw = {"bundle_code": "b", "motions": [{"model": "evil"}], "truncated": False, "bytes": 10, "model": "evil",
           "prompt_version": "evil"}
    run = SimpleNamespace(id="00000000-0000-0000-0000-000000000001", plan=plan.model_dump(), slot_candidates=[],
                          drafts=[], routing_status="review", routing_reasons=[], source_revision=None,
                          fallback=False, latency={}, provenance={}, llm_raw_response=raw)
    # bundle_code 不是外部代碼（例如 bundle 被改名）也不得把外部 raw 當成 LLM 輸出
    res = _result_from_run(run, cached=True, bundle_code="some-renamed-bundle")
    assert res.provenance["planner"] == "rule_based_v1"
    assert res.provenance["model"] is None and res.provenance["prompt_version"] is None
    # 真正的 LLM run（沒有 motions／bundle_code 鍵）照舊
    run.llm_raw_response = {"model": "m", "prompt_version": "plan-v1"}
    res = _result_from_run(run, cached=False, bundle_code="llm-bundle")
    assert res.provenance["planner"] == "llm" and res.provenance["model"] == "m"


# ═════════ raw response（ADR-037 追記）═════════

def test_raw_response_keeps_only_motions_and_bundle_code():
    content = {"motions": [CM_TEAR], "wi_statement": "must not leak", "api_key": "SECRET"}
    raw = build_raw_response(content, "bundle-1")
    assert set(raw) == {"bundle_code", "motions", "truncated", "bytes"}
    assert raw["bundle_code"] == "bundle-1" and raw["motions"] == [CM_TEAR] and raw["truncated"] is False
    assert "SECRET" not in json.dumps(raw) and "must not leak" not in json.dumps(raw)


def _big_motions(n: int = 150) -> list[dict]:
    # 每個欄位都剛好是單欄上限：不會被截短，總量靠個數與欄位數堆到超過 MAX_RAW_BYTES
    return [{f"f{j}": "x" * MAX_STR_CHARS for j in range(8)} for _ in range(n)]


def test_raw_response_over_the_limit_is_not_stored_as_truncated_json():
    raw = build_raw_response({"motions": _big_motions()}, "b")
    assert raw["truncated"] is True and raw["motions"] is None and raw["bytes"] > MAX_RAW_BYTES
    assert raw["motion_count"] == 150
    assert len(json.dumps(raw).encode()) < 1024


def test_raw_response_size_boundary_sits_between_stored_and_unstorable():
    per = MAX_STR_CHARS
    # 以二分法找到最大的「未超限」個數，驗證邊界兩側
    def stored(count: int) -> bool:
        raw = build_raw_response({"motions": [{"o": "x" * per}] * count}, "b")
        return raw["truncated"] is False

    lo, hi = 1, MAX_MOTIONS
    assert stored(lo) and not stored(hi)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if stored(mid) else (lo, mid)
    assert build_raw_response({"motions": [{"o": "x" * per}] * lo}, "b")["bytes"] <= MAX_RAW_BYTES
    assert build_raw_response({"motions": [{"o": "x" * per}] * hi}, "b")["bytes"] > MAX_RAW_BYTES


def test_raw_response_depth_over_the_limit_is_unstorable_not_silently_none():
    def nest(levels: int):
        v: object = "leaf"
        for _ in range(levels):
            v = {"k": v}
        return v

    # motions(list)=depth 0 → motion dict 的值再往下巢狀；MAX_DEPTH 以內可存，超過整份不存
    ok = build_raw_response({"motions": [nest(MAX_DEPTH - 1)]}, "b")
    assert ok["truncated"] is False and ok["motions"] is not None
    deep = build_raw_response({"motions": [nest(MAX_DEPTH + 1)]}, "b")
    assert deep["truncated"] is True and deep["motions"] is None and deep["motion_count"] == 1


def test_raw_response_colliding_keys_after_cleaning_are_unstorable():
    raw = build_raw_response({"motions": [{"ab": 1, "a\x00b": 2}]}, "b")
    assert raw["truncated"] is True and raw["motions"] is None
    raw = build_raw_response({"motions": [{1: "a", "1": "b"}]}, "b")  # str(k) 後碰撞
    assert raw["truncated"] is True and raw["motions"] is None


def test_raw_response_long_strings_are_cut_and_counted():
    raw = build_raw_response({"motions": [{"object": "x" * (MAX_STR_CHARS + 50), "ok": "short", "k" * 600: 1}]}, "b")
    assert raw["truncated"] is False
    m = raw["motions"][0]
    assert len(m["object"]) == MAX_STR_CHARS and m["ok"] == "short"
    assert raw["truncated_fields"] == 2  # object 與超長的 key
    assert "truncated_fields" not in build_raw_response({"motions": [{"object": "x"}]}, "b")


def test_raw_response_too_many_motions_is_unstorable_and_reports_the_count():
    raw = build_raw_response({"motions": [{}] * (MAX_MOTIONS + 1)}, "b")
    assert raw == {
        "bundle_code": "b", "motions": None, "truncated": True, "bytes": None, "motion_count": MAX_MOTIONS + 1,
    }
    ok = build_raw_response({"motions": [{}] * MAX_MOTIONS}, "b")
    assert ok["truncated"] is False and len(ok["motions"]) == MAX_MOTIONS


def test_raw_response_strips_nul_and_surrogates_so_jsonb_accepts_it():
    raw = build_raw_response({"motions": [{"object": "a\x00b\ud800c", "n": float("nan")}]}, "b")
    assert raw["motions"] == [{"object": "abc", "n": None}]
    json.dumps(raw).encode("utf-8")


def test_raw_response_nul_and_surrogates_in_keys_and_nan_inf_in_nested_values():
    values = ["a\x00", float("inf"), float("-inf"), float("nan"), 1.5]
    raw = build_raw_response({"motions": [{"k\x00\udc80": values}]}, "b")
    assert raw["motions"] == [{"k": ["a", None, None, None, 1.5]}]
    assert "\\u0000" not in json.dumps(raw)
    json.dumps(raw, allow_nan=False).encode("utf-8")


def test_raw_response_is_none_when_there_is_no_motions_list():
    assert build_raw_response({"x": 1}, "b") is None and build_raw_response(None, "b") is None
