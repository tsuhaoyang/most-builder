"""匯出前檢查「擋＋不擋」成對測試（ADR-044 追記、LB 回覆 §7／§8）。

每個 v1.3 檢查碼至少一個會擋的例子與一個不會擋的例子，並對 fixed_station 新檢查
（E_GROUP_PINNED_CONFLICT、W_FIXED_STATION_NEEDS_FIXED_COUNT）完整覆蓋。
直接餵 LbTask 給 validate()，或經 project_rows() 邊界。
"""
from __future__ import annotations

import pytest

from ddm_v2.lb_projection.emit import LbTask
from ddm_v2.lb_projection.errors import (
    E_ATOMIC_CROSS_GROUP,
    E_ATOMIC_QUANTITY,
    E_GENERAL_IN_GROUP,
    E_GENERAL_MACHINE,
    E_GENERAL_QUANTITY,
    E_GENERAL_ROLE_ACTION_MISMATCH,
    E_GENERAL_ROLE_MISSING,
    E_GROUP_ID_RESERVED,
    E_GROUP_PINNED_CONFLICT,
    E_MACHINE_IN_ATOMIC,
    E_MACHINE_QUANTITY,
    E_NARRATIVE_EN_MISSING,
    E_OFFLINE_INCONSISTENT,
    E_OFFLINE_PINNED,
    E_TASK_GRAPH_INVALID,
    E_TMU_CONSERVATION,
    W_FIXED_STATION_NEEDS_FIXED_COUNT,
    W_SEGMENT_SPLIT_BY_QUANTITY,
)
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.project import project_rows
from ddm_v2.lb_projection.validator import validate

pytestmark = pytest.mark.unit


def _row(n, **kw):
    return ProjectionRow.model_validate({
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
    })


def _t(task_id, **kw):
    return LbTask(task_id=task_id, action="a", source_wi_row_id=f"r{task_id}", action_type="op", **kw)


def _e(result_or_tuple):
    errs = result_or_tuple.errors if hasattr(result_or_tuple, "errors") else result_or_tuple[0]
    return {e.code for e in errs}


def _w(result_or_tuple):
    ws = result_or_tuple.warnings if hasattr(result_or_tuple, "warnings") else result_or_tuple[1]
    return {w.code for w in ws}


def _reasons(tasks):
    return {e.params["reason"] for e in validate(tasks, [])[0] if e.code == E_TASK_GRAPH_INVALID}


def _cub(n, order=1, **extra):
    return {"countersignature": f"cub{n}", "order": order, **extra}


# ── fixed_station（LB 回覆 §7 第 5 點）──

def test_group_pinned_conflict_blocks_different_stations_in_one_cub() -> None:
    tasks = [_t(1, group=7, fixed_station=1), _t(2, group=7, fixed_station=2)]
    errors, _w_ = validate(tasks, [])
    e = next(e for e in errors if e.code == E_GROUP_PINNED_CONFLICT)
    assert e.params == {"group": 7, "stations": [1, 2], "task_ids": [1, 2]}
    assert e.wi_row_id == "r1"


def test_group_pinned_conflict_through_project_rows_blocks_csv() -> None:
    a = _row(2, level=_cub(7, 1), lb_tags={"station_pin": 1})
    b = _row(3, level=_cub(7, 2, ascription=None, level=None), lb_tags={"station_pin": 2})
    result = project_rows([a, b])
    assert E_GROUP_PINNED_CONFLICT in _e(result) and result.csv_text == ""


def test_group_pinned_conflict_not_raised_for_same_station_or_partial_pin_or_other_groups() -> None:
    same = [_t(1, group=7, fixed_station=2), _t(2, group=7, fixed_station=2)]
    assert E_GROUP_PINNED_CONFLICT not in _e(validate(same, []))
    partial = [_t(1, group=7, fixed_station=2), _t(2, group=7)]  # 只釘一個成員：LB 會讓整組跟著走
    assert E_GROUP_PINNED_CONFLICT not in _e(validate(partial, []))
    other_groups = [_t(1, group=7, fixed_station=1), _t(2, group=8, fixed_station=2)]
    assert E_GROUP_PINNED_CONFLICT not in _e(validate(other_groups, []))
    no_group = [_t(1, fixed_station=1), _t(2, fixed_station=2)]
    assert E_GROUP_PINNED_CONFLICT not in _e(validate(no_group, []))


def test_fixed_station_warning_raised_once_with_all_pinned_tasks() -> None:
    tasks = [_t(1, fixed_station=3), _t(2), _t(3, group=5, fixed_station=1)]
    errors, warnings = validate(tasks, [])
    ws = [w for w in warnings if w.code == W_FIXED_STATION_NEEDS_FIXED_COUNT]
    assert len(ws) == 1
    assert ws[0].params["stations"] == [1, 3] and ws[0].params["task_ids"] == [1, 3]
    assert E_GROUP_PINNED_CONFLICT not in {e.code for e in errors}  # 提醒、不擋


def test_fixed_station_warning_does_not_block_csv() -> None:
    result = project_rows([_row(2, lb_tags={"station_pin": 2})])
    assert W_FIXED_STATION_NEEDS_FIXED_COUNT in _w(result)
    assert not result.errors and result.csv_text != ""


def test_fixed_station_warning_absent_without_any_pin() -> None:
    assert W_FIXED_STATION_NEEDS_FIXED_COUNT not in _w(validate([_t(1), _t(2)], []))
    assert W_FIXED_STATION_NEEDS_FIXED_COUNT not in _w(project_rows([_row(2)]))


def test_offline_with_pin_blocks_and_either_alone_passes() -> None:
    assert E_OFFLINE_PINNED in _e(project_rows([_row(2, lb_tags={"offline": True, "station_pin": 3})]))
    assert E_OFFLINE_PINNED not in _e(project_rows([_row(2, lb_tags={"offline": True})]))
    assert E_OFFLINE_PINNED not in _e(project_rows([_row(2, lb_tags={"station_pin": 3})]))


# ── E_TASK_GRAPH_INVALID：每個 reason 一擋一不擋 ──

@pytest.mark.parametrize("reason,bad,good", [
    ("duplicate_id", [_t(1), _t(1)], [_t(1), _t(2)]),
    ("missing_predecessor", [_t(1), _t(2, predecessors=[9])], [_t(1), _t(2, predecessors=[1])]),
    ("predecessor_not_smaller", [_t(1), _t(2, predecessors=[3]), _t(3)], [_t(1), _t(2, predecessors=[1])]),
    ("negative_duration", [_t(1, duration=-1)], [_t(1, duration=0)]),
    ("quantity_below_one", [_t(1, quantity=0)], [_t(1, quantity=1)]),
    ("group_mixed_quantity",
     [_t(1, group=1, segment="s", quantity=1), _t(2, group=1, segment="s", quantity=2, qty_scope="cyclic")],
     [_t(1, group=1, segment="s", quantity=2, qty_scope="cyclic"),
      _t(2, group=1, segment="s", quantity=2, qty_scope="cyclic")]),
    ("group_mixed_duration_basis",
     [_t(1, group=1, duration_basis="once"), _t(2, group=1)],
     [_t(1, group=1, duration_basis="once"), _t(2, group=1, duration_basis="once")]),
])
def test_task_graph_reason_blocks_and_clean_passes(reason, bad, good) -> None:
    assert reason in _reasons(bad)
    assert reason not in _reasons(good)
    assert not _reasons(good)


def test_task_graph_cycle_blocks_and_acyclic_passes() -> None:
    assert "cycle" in _reasons([_t(2, predecessors=[1]), _t(1, predecessors=[2])])
    assert "cycle" not in _reasons([_t(1), _t(2, predecessors=[1]), _t(3, predecessors=[1, 2])])


def test_group_mixed_quantity_different_segments_passes() -> None:
    tasks = [_t(1, group=1, segment="q1", duration_basis="once"),
             _t(2, group=1, segment="q3", quantity=3, qty_scope="cyclic", duration_basis="once")]
    assert not _reasons(tasks)


# ── 機台／wcub／offline／cub 編號 ──

def test_machine_quantity_blocks_and_q1_passes() -> None:
    m3 = _row(3, seq="CM", x_seconds=2.0, frequency=3, lb_tags={"machine_unattended": True})
    m1 = _row(3, seq="CM", x_seconds=2.0, lb_tags={"machine_unattended": True})
    assert E_MACHINE_QUANTITY in _e(project_rows([m3]))
    assert E_MACHINE_QUANTITY not in _e(project_rows([m1]))


def test_machine_in_atomic_blocks_and_human_in_atomic_passes() -> None:
    m = _row(3, seq="CM", x_seconds=2.0, lb_tags={"worker_cub": "wcub5", "machine_unattended": True})
    h = _row(3, lb_tags={"worker_cub": "wcub5"})
    assert E_MACHINE_IN_ATOMIC in _e(project_rows([m]))
    assert E_MACHINE_IN_ATOMIC not in _e(project_rows([h]))


def test_atomic_quantity_blocks_and_q1_passes() -> None:
    assert E_ATOMIC_QUANTITY in _e(project_rows([_row(2, frequency=8, lb_tags={"worker_cub": "wcub5"})]))
    assert E_ATOMIC_QUANTITY not in _e(project_rows([_row(2, lb_tags={"worker_cub": "wcub5"})]))
    # Q>1 但不在 wcub：不擋
    assert E_ATOMIC_QUANTITY not in _e(project_rows([_row(2, frequency=8)]))


def test_atomic_cross_group_blocks_and_same_group_passes() -> None:
    assert E_ATOMIC_CROSS_GROUP in _e(validate([_t(1, atomic_group=20, group=30), _t(2, atomic_group=20, group=40)], []))
    assert E_ATOMIC_CROSS_GROUP not in _e(validate([_t(1, atomic_group=20, group=30), _t(2, atomic_group=20, group=30)], []))


def test_offline_inconsistent_blocks_and_consistent_passes() -> None:
    assert E_OFFLINE_INCONSISTENT in _e(validate([_t(1, group=7, offline_flag=1), _t(2, group=7)], []))
    assert E_OFFLINE_INCONSISTENT not in _e(validate([_t(1, group=7, offline_flag=1), _t(2, group=7, offline_flag=1)], []))
    assert E_OFFLINE_INCONSISTENT not in _e(validate([_t(1, group=7, offline_flag=1), _t(2, group=8)], []))


def test_group_id_reserved_boundary() -> None:
    def cub(n):
        return _row(2, level=_cub(n))

    assert E_GROUP_ID_RESERVED in _e(project_rows([cub(9000)]))
    assert E_GROUP_ID_RESERVED not in _e(project_rows([cub(8999)]))


# ── TMU 守恆 ──

def test_tmu_conservation_blocks_wrong_and_passes_within_rounding() -> None:
    r = _row(1, total=100)  # 3600 ms
    for dur, blocked in [(3000, True), (3601, True), (3600, False)]:
        t = _t(1, duration=dur)
        t.source_wi_row_id = r.wi_row_id
        assert (E_TMU_CONSERVATION in _e(validate([t], [r]))) is blocked, dur


def test_tmu_conservation_cyclic_multiplies_quantity() -> None:
    r = _row(2, frequency=3, total=10, level=_cub(4))  # 360 ms × 3
    result = project_rows([r])
    assert E_TMU_CONSERVATION not in _e(result)
    t = result.tasks[0]
    t.duration = 360 * 3  # 忘了 cyclic 會再乘 Q → 守恆應失敗
    assert E_TMU_CONSERVATION in _e(validate(result.tasks, [r]))


# ── General ──

def _gen(n=1, role="take_unit", text="grasp the chassis", **kw):
    return _row(n, narrative_en=text, lb_tags={"is_general": True, "general_role": role, **kw.pop("tags", {})}, **kw)


def test_general_quantity_blocks_and_q1_passes() -> None:
    assert E_GENERAL_QUANTITY in _e(project_rows([_gen(frequency=2)]))
    assert E_GENERAL_QUANTITY not in _e(project_rows([_gen()]))


def test_general_machine_blocks_and_human_passes() -> None:
    m = _gen(seq="CM", x_seconds=5, tags={"machine_unattended": True})
    assert E_GENERAL_MACHINE in _e(project_rows([m]))
    assert E_GENERAL_MACHINE not in _e(project_rows([_gen()]))


def test_general_role_missing_blocks_and_role_set_passes() -> None:
    assert E_GENERAL_ROLE_MISSING in _e(project_rows([_row(1, lb_tags={"is_general": True})]))
    assert E_GENERAL_ROLE_MISSING not in _e(project_rows([_gen()]))


def test_general_in_group_blocks_and_plain_general_passes() -> None:
    assert E_GENERAL_IN_GROUP in _e(project_rows([_gen(level=_cub(5))]))
    assert E_GENERAL_IN_GROUP not in _e(project_rows([_gen()]))


def test_general_role_action_mismatch_blocks_and_matching_passes() -> None:
    assert E_GENERAL_ROLE_ACTION_MISMATCH in _e(project_rows([_gen(role="scanner", text="put it on the conveyor")]))
    assert E_GENERAL_ROLE_ACTION_MISMATCH not in _e(project_rows([_gen(role="scanner", text="read the label")]))


def test_narrative_missing_blocks_but_general_and_simo_dependent_pass() -> None:
    assert E_NARRATIVE_EN_MISSING in _e(project_rows([_row(2, narrative_en=None)]))
    assert E_NARRATIVE_EN_MISSING not in _e(project_rows([_row(2)]))
    assert E_NARRATIVE_EN_MISSING not in _e(project_rows([_gen(text=None)]))


# ── cub 內數量：全 once／按 Q 分 segment ──

def test_cub_mixed_q_splits_segments_and_warns() -> None:
    a = _row(2, level=_cub(7, 1))
    b = _row(3, frequency=3, level=_cub(7, 2, ascription=None, level=None))
    result = project_rows([a, b])
    assert not result.errors
    assert [t.segment for t in result.tasks] == ["q1", "q3"]
    assert [t.duration_basis for t in result.tasks] == ["once", "once"]
    assert W_SEGMENT_SPLIT_BY_QUANTITY in _w(result)


def test_cub_all_q1_not_split_and_no_once() -> None:
    a = _row(2, level=_cub(7, 1))
    b = _row(3, level=_cub(7, 2, ascription=None, level=None))
    result = project_rows([a, b])
    assert [t.segment for t in result.tasks] == [None, None]
    assert [t.duration_basis for t in result.tasks] == [None, None]
    assert W_SEGMENT_SPLIT_BY_QUANTITY not in _w(result)


def test_cub_all_same_q_gt1_once_without_split() -> None:
    a = _row(2, frequency=3, level=_cub(7, 1))
    b = _row(3, frequency=3, level=_cub(7, 2, ascription=None, level=None))
    result = project_rows([a, b])
    assert [t.segment for t in result.tasks] == [None, None]
    assert [t.duration_basis for t in result.tasks] == ["once", "once"]
    assert W_SEGMENT_SPLIT_BY_QUANTITY not in _w(result)
