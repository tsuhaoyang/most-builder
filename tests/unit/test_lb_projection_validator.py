"""WP7 關卡：CsvContractValidator（Spec §7 不變量 ＋ ADR-044 匯出前檢查）。

「每碼一個反例」以 project_rows() 邊界為準；跨列不變量直接餵 LbTask 給 validate()。
收齊再擋：project_rows 一次回全部 E/W（note#4）。
"""
from __future__ import annotations

import pytest

from ddm_v2.lb_projection.emit import LbTask
from ddm_v2.lb_projection.errors import (
    E_ATOMIC_CROSS_GROUP,
    E_ATOMIC_QUANTITY,
    E_GENERAL_IN_GROUP,
    E_GENERAL_ROLE_ACTION_MISMATCH,
    E_GENERAL_ROLE_MISSING,
    E_GROUP_ID_RESERVED,
    E_MACHINE_IN_ATOMIC,
    E_MACHINE_QUANTITY,
    E_NARRATIVE_EN_MISSING,
    E_OFFLINE_INCONSISTENT,
    E_OFFLINE_PINNED,
    E_SEGMENT_CROSS_GROUP,
    E_TASK_GRAPH_INVALID,
    E_TMU_CONSERVATION,
    W_FLOATING_TASK,
    W_NB_UNSUPPORTED,
    W_SEGMENT_SPLIT_BY_QUANTITY,
)
from ddm_v2.lb_projection.general_dictionary import (
    GENERAL_ACTION_PREFIX,
    ROLE_CATEGORY,
    classify_general_action,
)
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.project import project_rows
from ddm_v2.lb_projection.validator import validate

pytestmark = pytest.mark.unit


def _row(n, **kw):
    base = {
        "wi_row_id": f"00000000-0000-4000-8000-{n:012d}",
        "seq_no": n,
        "key_parts": "P",
        "sub_activity": "S",
        "frequency": kw.pop("frequency", 1),
        "cycle": {
            "seq_kind": kw.pop("seq", "GM"),
            "x_seconds": kw.pop("x_seconds", 0),
            "total_tmu": kw.pop("total", 22),
            "narrative_en": kw.pop("narrative_en", "do something"),
        },
        "level": {"ascription": "main", "level": "1", **kw.pop("level", {})},
        "lb_tags": kw.pop("lb_tags", {}),
    }
    return ProjectionRow.model_validate(base)


def _t(task_id, **kw):
    return LbTask(task_id=task_id, action="a", source_wi_row_id=f"r{task_id}", action_type="op", **kw)


def _codes(result):
    return {e.code for e in result.errors}, {w.code for w in result.warnings}


def _graph_reasons(tasks):
    errors, _w = validate(tasks, [])
    return {e.params["reason"] for e in errors if e.code == E_TASK_GRAPH_INVALID}


# ── 既有碼 ──

def test_narrative_missing() -> None:
    r = _row(2, narrative_en=None)
    result = project_rows([r])
    e, _w = _codes(result)
    assert E_NARRATIVE_EN_MISSING in e
    assert any(x.wi_row_id == r.wi_row_id for x in result.errors)  # note#4：每筆帶 wi_row_id


def test_general_role_missing_and_in_group() -> None:
    r = _row(1, lb_tags={"is_general": True, "general_role": None, "worker_cub": "wcub9"})
    e, _w = _codes(project_rows([r]))
    assert E_GENERAL_ROLE_MISSING in e
    assert E_GENERAL_IN_GROUP in e


def test_collect_all_not_stop_at_first() -> None:
    """note#4：一次回傳多個 E，不拋第一個就停。"""
    r = _row(1, lb_tags={"is_general": True, "general_role": None, "worker_cub": "wcub9"})
    assert len(project_rows([r]).errors) >= 2  # ROLE_MISSING + IN_GROUP 同時回


def test_atomic_quantity_and_machine_in_atomic() -> None:
    # wcub 成員 Q>1（frequency=8）→ E_ATOMIC_QUANTITY
    r = _row(2, frequency=8, lb_tags={"worker_cub": "wcub5"})
    e, _w = _codes(project_rows([r]))
    assert E_ATOMIC_QUANTITY in e
    # machine（CM、X≥1 s、IE 答「不用顧」）在 wcub → E_MACHINE_IN_ATOMIC
    m = _row(3, seq="CM", x_seconds=2.0, lb_tags={"worker_cub": "wcub5", "machine_unattended": True})
    e2, _w2 = _codes(project_rows([m]))
    assert E_MACHINE_IN_ATOMIC in e2


def test_machine_quantity() -> None:
    m = _row(3, seq="CM", x_seconds=2.0, frequency=3, lb_tags={"machine_unattended": True})
    result = project_rows([m])
    assert E_MACHINE_QUANTITY in _codes(result)[0]
    assert result.tasks[0].role_type == "machine" and result.tasks[0].quantity == 3
    # 反例：machine 且 Q=1、不在 wcub → 兩碼都不出
    ok = project_rows([_row(3, seq="CM", x_seconds=2.0, lb_tags={"machine_unattended": True})])
    assert not ({E_MACHINE_QUANTITY, E_MACHINE_IN_ATOMIC} & _codes(ok)[0])


def test_offline_pinned() -> None:
    r = _row(2, lb_tags={"offline": True, "station_pin": 3})
    assert E_OFFLINE_PINNED in _codes(project_rows([r]))[0]
    assert E_OFFLINE_PINNED not in _codes(project_rows([_row(2, lb_tags={"offline": True})]))[0]
    assert E_OFFLINE_PINNED not in _codes(project_rows([_row(2, lb_tags={"station_pin": 3})]))[0]


def test_group_id_reserved() -> None:
    def cub(n):
        return _row(2, level={"countersignature": f"cub{n}", "order": 1})

    assert E_GROUP_ID_RESERVED in _codes(project_rows([cub(9000)]))[0]
    assert E_GROUP_ID_RESERVED in _codes(project_rows([cub(9500)]))[0]
    assert E_GROUP_ID_RESERVED not in _codes(project_rows([cub(8999)]))[0]


def test_offline_inconsistent_in_cub() -> None:
    tasks = [_t(1, group=7, offline_flag=1), _t(2, group=7, offline_flag=0)]
    errors, _w = validate(tasks, [])
    assert E_OFFLINE_INCONSISTENT in {e.code for e in errors}


def test_nb_unsupported_warning() -> None:
    """nb ascription 丟棄 → W_NB_UNSUPPORTED（直接測 validator，避開 level gate）。"""
    r = _row(2, level={"ascription": "nb", "level": "1"})
    _e, w = validate([], [r])
    assert W_NB_UNSUPPORTED in {x.code for x in w}


def test_floating_task_warning() -> None:
    """單一非 general standalone motion，無前後 → W_FLOATING_TASK。"""
    _e, w = _codes(project_rows([_row(2)]))
    assert W_FLOATING_TASK in w


def test_segment_cross_group_uses_ie_segment_only() -> None:
    def r(seq, group, seg):
        return _row(seq, level={"countersignature": f"cub{group}", "order": 1}, lb_tags={"segment": seg})

    # 同一個 IE segment 跨兩個 cub → 擋
    t1, t2 = _t(1, group=30, segment="s1"), _t(2, group=40, segment="s1")
    t1.source_wi_row_id, t2.source_wi_row_id = r(1, 30, "s1").wi_row_id, r(2, 40, "s1").wi_row_id
    errors, _w = validate([t1, t2], [r(1, 30, "s1"), r(2, 40, "s1")])
    assert E_SEGMENT_CROSS_GROUP in {e.code for e in errors}
    # MOST 依數量合成的 `q8` 各 group 自成一組，不算跨 group
    a, b = _t(1, group=30, segment="q8"), _t(2, group=40, segment="q8")
    errors2, _w2 = validate([a, b], [_row(1), _row(2)])
    assert E_SEGMENT_CROSS_GROUP not in {e.code for e in errors2}


def test_atomic_cross_group_direct() -> None:
    tasks = [_t(1, atomic_group=20, group=30), _t(2, atomic_group=20, group=40)]
    errors, _w = validate(tasks, [])
    assert E_ATOMIC_CROSS_GROUP in {e.code for e in errors}


def test_auto_group_for_lot_warning() -> None:
    """Q>1（frequency=8）無 cub → W_AUTO_GROUP_FOR_LOT（mappers 擁有；project_rows 邊界）。"""
    from ddm_v2.lb_projection.errors import W_AUTO_GROUP_FOR_LOT

    result = project_rows([_row(2, frequency=8)])
    assert W_AUTO_GROUP_FOR_LOT in _codes(result)[1]
    assert result.tasks[0].group == 9002  # 合成 group = 9000 + seq_no


def test_level_invalid_gate() -> None:
    """level.validate 有 issue → E_LEVEL_INVALID 收進 result.errors（project_rows 捕捉 PrecedenceError；收齊再擋）。"""
    from ddm_v2.lb_projection.errors import E_LEVEL_INVALID

    a = _row(5, level={"countersignature": "cub7", "order": 1, "level": "1", "ascription": "sub"})
    result = project_rows([a])
    assert E_LEVEL_INVALID in _codes(result)[0]
    assert result.tasks == []  # 編號致命 → 無 task


def test_simo_dependent_row_outputs_zero_tasks() -> None:
    """SIMO 從屬列 0 列（Spec §2）＋ W_SIMO_COLLAPSED；TMU 守恆不計它。"""
    from ddm_v2.lb_projection.errors import W_SIMO_COLLAPSED

    main = _row(1)
    dep = _row(2).model_copy(update={"simo_group_id": "simo1"})
    result = project_rows([main, dep])
    assert [t.source_wi_row_id for t in result.tasks] == [main.wi_row_id]
    assert W_SIMO_COLLAPSED in _codes(result)[1]
    assert E_TMU_CONSERVATION not in _codes(result)[0]


# ── E_TASK_GRAPH_INVALID（ADR-044 決策 4）──

def test_task_graph_valid_chain_has_no_error() -> None:
    assert _graph_reasons([_t(1), _t(2, predecessors=[1]), _t(3, predecessors=[1, 2])]) == set()


def test_task_graph_duplicate_id() -> None:
    assert _graph_reasons([_t(1), _t(1)]) == {"duplicate_id"}


def test_task_graph_missing_predecessor() -> None:
    assert _graph_reasons([_t(1), _t(2, predecessors=[7])]) == {"missing_predecessor"}


def test_task_graph_predecessor_not_smaller() -> None:
    assert "predecessor_not_smaller" in _graph_reasons([_t(1, predecessors=[2]), _t(2)])
    assert "predecessor_not_smaller" in _graph_reasons([_t(1), _t(2, predecessors=[2])])  # 自己


def test_task_graph_cycle() -> None:
    # 環一定違反「前置 id 小於自己」，所以兩條原因同時出現；cycle 是另外抓漏網的保險
    reasons = _graph_reasons([_t(2, predecessors=[1]), _t(1, predecessors=[2])])
    assert "cycle" in reasons and "predecessor_not_smaller" in reasons


def test_task_graph_negative_duration_and_quantity_below_one() -> None:
    assert _graph_reasons([_t(1, duration=-1)]) == {"negative_duration"}
    assert _graph_reasons([_t(1, quantity=0)]) == {"quantity_below_one"}
    assert _graph_reasons([_t(1, duration=0, quantity=1)]) == set()


def test_task_graph_error_carries_task_id_and_chinese_message() -> None:
    errors, _w = validate([_t(1), _t(2, predecessors=[7])], [])
    e = next(e for e in errors if e.code == E_TASK_GRAPH_INVALID)
    assert e.params["task_id"] == 2 and "不在本檔" in e.message


# ── General：模擬 LB 字典分類 ──

def _general(role, text, action_type=None):
    r = _row(1, narrative_en=text, lb_tags={"is_general": True, "general_role": role, "action_type": action_type})
    return project_rows([r])


def test_general_take_unit_matches_first_station_once() -> None:
    assert E_GENERAL_ROLE_ACTION_MISMATCH not in _codes(_general("take_unit", "take chassis from cart onto conveyor", "take"))[0]
    assert E_GENERAL_ROLE_ACTION_MISMATCH not in _codes(_general("take_unit", "Place it ON THE CONVEYOR", "take"))[0]


def test_general_take_unit_with_grasp_only_passes_thanks_to_prefix() -> None:
    # 引擎敘事只含 grasp（單獨會被分到進站）；加了「Take the unit from the cart: 」前綴後分到首站一次
    result = _general("take_unit", "RH: grasp the chassis reaching ~40 cm", "take")
    assert E_GENERAL_ROLE_ACTION_MISMATCH not in _codes(result)[0]
    assert result.tasks[0].action == "Take the unit from the cart: RH: grasp the chassis reaching ~40 cm"


def test_general_prefix_per_role_classifies_to_role_category() -> None:
    for role, text in [("take_unit", "grasp the chassis"), ("scanner", "read the label"),
                       ("transport", "push the unit")]:
        result = _general(role, text, None)
        assert E_GENERAL_ROLE_ACTION_MISMATCH not in _codes(result)[0], role
        t = result.tasks[0]
        assert t.action.startswith(GENERAL_ACTION_PREFIX[role]) and t.action.endswith(text)
        assert classify_general_action(t.action) == ROLE_CATEGORY[role]


def test_general_scanner_with_high_priority_phrase_still_blocked() -> None:
    # 前綴「Scan: 」是進站；narrative 的 on the conveyor 是首站一次（優先序更高）→ 仍擋
    r = _general("scanner", "label the unit on the conveyor", "scan")
    e = next(e for e in r.errors if e.code == E_GENERAL_ROLE_ACTION_MISMATCH)
    assert e.params["got"] == "first_station_once" and e.params["expected"] == "inbound"
    r2 = _general("scanner", "transfer the unit to next station", "scan")
    assert E_GENERAL_ROLE_ACTION_MISMATCH in _codes(r2)[0]


def test_general_transport_with_first_station_phrase_still_blocked() -> None:
    # transport 前綴是出站；narrative 含 on the conveyor（首站一次，優先序更高）→ 仍擋
    r = _general("transport", "put it on the conveyor", "transport")
    assert E_GENERAL_ROLE_ACTION_MISMATCH in _codes(r)[0]


def test_general_priority_outbound_over_inbound() -> None:
    # 「take the scanner … next station」同時命中進站與出站，出站優先
    r = _general("transport", "take the scanner to the next station", "transport")
    assert E_GENERAL_ROLE_ACTION_MISMATCH not in _codes(r)[0]


def test_general_blank_narrative_uses_prefix_only() -> None:
    # 敘事空白（general 不擋 E_NARRATIVE_EN_MISSING）→ action 只剩前綴，仍命中自己的類別
    for role in ("take_unit", "scanner", "transport"):
        r = _general(role, "", None)
        assert E_GENERAL_ROLE_ACTION_MISMATCH not in _codes(r)[0], role
        assert r.tasks[0].action == GENERAL_ACTION_PREFIX[role].rstrip(": ")


# ── 數量改寫的報告 ──

def test_mixed_q_in_cub_split_and_warned_through_project_rows() -> None:
    a = _row(2, level={"countersignature": "cub7", "order": 1})
    b = _row(3, frequency=8, level={"countersignature": "cub7", "order": 2, "ascription": None, "level": None})
    result = project_rows([a, b])
    assert [t.segment for t in result.tasks] == ["q1", "q8"]
    assert [t.duration_basis for t in result.tasks] == ["once", "once"]
    assert [t.qty_scope for t in result.tasks] == [None, "cyclic"]
    assert W_SEGMENT_SPLIT_BY_QUANTITY in _codes(result)[1]
    assert not result.errors


# ── TMU 守恆 ──

def test_tmu_conservation_detects_a_wrong_duration() -> None:
    r = _row(1, total=100)  # 3600 ms
    ok = _t(1, duration=3600)
    ok.source_wi_row_id = r.wi_row_id
    assert E_TMU_CONSERVATION not in {e.code for e in validate([ok], [r])[0]}
    bad = _t(1, duration=3000)
    bad.source_wi_row_id = r.wi_row_id
    assert E_TMU_CONSERVATION in {e.code for e in validate([bad], [r])[0]}


# ── 2026-12-21 審查追加：General 數量／機台、輸出面組內重驗、matched_phrase、cycle ──

def test_general_quantity_and_machine_blocked() -> None:
    from ddm_v2.lb_projection.errors import E_GENERAL_MACHINE, E_GENERAL_QUANTITY

    r = _row(1, narrative_en="grasp the chassis", frequency=2, seq="CM", x_seconds=5,
             lb_tags={"is_general": True, "general_role": "take_unit", "machine_unattended": True})
    result = project_rows([r])
    by = {e.code: e for e in result.errors}
    assert by[E_GENERAL_QUANTITY].params == {"task_id": 1, "quantity": 2}
    assert by[E_GENERAL_MACHINE].params == {"task_id": 1}
    assert result.csv_text == ""  # 有 E 碼不寫 CSV


def test_general_quantity_one_human_passes() -> None:
    from ddm_v2.lb_projection.errors import E_GENERAL_MACHINE, E_GENERAL_QUANTITY

    result = _general("take_unit", "grasp the chassis", "take")
    e, _w = _codes(result)
    assert E_GENERAL_QUANTITY not in e and E_GENERAL_MACHINE not in e


def test_group_mixed_quantity_in_same_segment_blocked() -> None:
    # 合成 segment q2 與 IE 既有 segment「q2」同名 → 同 (group, segment) 混 Q
    tasks = [
        _t(1, group=1, segment="q2", quantity=1),
        _t(2, group=1, segment="q2", quantity=2, qty_scope="cyclic", duration_basis="once"),
    ]
    errors, _w = validate(tasks, [])
    e = next(e for e in errors if e.params and e.params.get("reason") == "group_mixed_quantity")
    assert e.code == E_TASK_GRAPH_INVALID
    assert e.params["group"] == 1 and e.params["quantities"] == [1, 2]


def test_group_mixed_duration_basis_blocked_and_empty_counts() -> None:
    tasks = [_t(1, group=1, duration_basis="once"), _t(2, group=1, duration_basis=None)]
    assert "group_mixed_duration_basis" in _graph_reasons(tasks)
    ok = [_t(1, group=1, duration_basis=None), _t(2, group=1, duration_basis=None)]
    assert "group_mixed_duration_basis" not in _graph_reasons(ok)


def test_mismatch_params_matched_phrase_and_classified_as() -> None:
    r = _general("scanner", "label the unit on the conveyor", "scan")
    e = next(e for e in r.errors if e.code == E_GENERAL_ROLE_ACTION_MISMATCH)
    assert e.params["classified_as"] == "first_station_once"
    assert e.params["matched_phrase"] == "on the conveyor"
    from ddm_v2.lb_projection.general_dictionary import match_general_action

    assert match_general_action("zzz nothing") is None


def test_cycle_dropped_by_kahn_returns_error_not_keyerror(monkeypatch) -> None:
    import ddm_v2.lb_projection.project as proj

    rows = [_row(1), _row(2)]
    monkeypatch.setattr(proj, "project_precedence", lambda rs: ({rows[0].wi_row_id: 1}, []))
    result = project_rows(rows)
    e = result.errors[0]
    assert e.code == E_TASK_GRAPH_INVALID and e.params["reason"] == "cycle"
    assert e.wi_row_id == rows[1].wi_row_id and result.csv_text == ""


def test_role_sets_are_consistent() -> None:
    from typing import get_args

    from ddm_v2.lb_projection.models import GeneralRole

    assert set(get_args(GeneralRole)) == set(ROLE_CATEGORY) == set(GENERAL_ACTION_PREFIX)
