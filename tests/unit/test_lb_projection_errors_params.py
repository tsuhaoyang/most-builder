"""B4（ADR-035 D10）：錯誤碼的 params 非空且鍵正確（ADR-044 後剩下的碼）。"""
from __future__ import annotations

import pytest

from ddm_v2.lb_projection.emit import LbTask
from ddm_v2.lb_projection.errors import (
    E_ATOMIC_QUANTITY,
    E_GENERAL_ROLE_ACTION_MISMATCH,
    E_GROUP_ID_RESERVED,
    E_MACHINE_IN_ATOMIC,
    E_MACHINE_QUANTITY,
    E_OFFLINE_PINNED,
    E_TASK_GRAPH_INVALID,
    W_FRACTIONAL_FREQUENCY_BAKED,
)
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.quantity import plan_quantity
from ddm_v2.lb_projection.validator import validate

pytestmark = pytest.mark.unit


def _task(task_id, **kw):
    return LbTask(task_id=task_id, action="x", source_wi_row_id=f"r{task_id}", action_type="op", **kw)


def test_fractional_frequency_params() -> None:
    row = ProjectionRow.model_validate({
        "wi_row_id": "00000000-0000-4000-8000-000000000002", "seq_no": 2, "frequency": 1.5,
        "cycle": {"seq_kind": "CM", "total_tmu": 100}, "level": {"ascription": "main", "level": "1"}, "lb_tags": {}})
    w = next(w for w in plan_quantity(row).warnings if w.code == W_FRACTIONAL_FREQUENCY_BAKED)
    assert w.params == {"frequency": 1.5}


def test_task_graph_params() -> None:
    errors, _w = validate([_task(1), _task(2, predecessors=[9])], [])
    e = next(e for e in errors if e.code == E_TASK_GRAPH_INVALID)
    assert e.params == {"task_id": 2, "reason": "missing_predecessor", "predecessor": 9}
    assert e.wi_row_id == "r2"


def test_machine_atomic_pin_params() -> None:
    tasks = [
        _task(1, role_type="machine", quantity=2, atomic_group=7, duration=10, qty_scope="cyclic"),
        _task(2, offline_flag=1, fixed_station=3),
    ]
    by = {e.code: e for e in validate(tasks, [])[0]}
    assert by[E_MACHINE_QUANTITY].params == {"task_id": 1, "quantity": 2}
    assert by[E_MACHINE_IN_ATOMIC].params == {"task_id": 1, "atomic_group": 7}
    assert by[E_ATOMIC_QUANTITY].params == {"task_id": 1, "atomic_group": 7, "quantity": 2}
    assert by[E_OFFLINE_PINNED].params == {"task_id": 2, "fixed_station": 3}


def test_group_id_reserved_params() -> None:
    row = ProjectionRow.model_validate({
        "wi_row_id": "00000000-0000-4000-8000-000000000002", "seq_no": 2,
        "cycle": {"seq_kind": "CM", "total_tmu": 1}, "level": {"ascription": "main", "level": "1", "countersignature": "cub9001"}})
    e = next(e for e in validate([], [row])[0] if e.code == E_GROUP_ID_RESERVED)
    assert e.params == {"group": 9001, "limit": 9000}
    assert e.wi_row_id == row.wi_row_id


def test_general_mismatch_params() -> None:
    row = ProjectionRow.model_validate({
        "wi_row_id": "00000000-0000-4000-8000-000000000001", "seq_no": 1,
        "cycle": {"seq_kind": "GM", "total_tmu": 1, "narrative_en": "scan the label"},
        "level": {"ascription": "main", "level": "1"},
        "lb_tags": {"is_general": True, "general_role": "take_unit", "action_type": "take"}})
    t = LbTask(task_id=1, action="scan the label", source_wi_row_id=row.wi_row_id, action_type="take", general_role="take_unit")
    e = next(e for e in validate([t], [row])[0] if e.code == E_GENERAL_ROLE_ACTION_MISMATCH)
    assert e.params == {"general_role": "take_unit", "expected": "first_station_once", "got": "inbound", "action": "scan the label",
                        "matched_phrase": "scan", "classified_as": "inbound"}


def test_fixed_station_params() -> None:
    from ddm_v2.lb_projection.errors import E_GROUP_PINNED_CONFLICT, W_FIXED_STATION_NEEDS_FIXED_COUNT

    tasks = [_task(1, group=4, fixed_station=1), _task(2, group=4, fixed_station=3)]
    errors, warnings = validate(tasks, [])
    e = next(e for e in errors if e.code == E_GROUP_PINNED_CONFLICT)
    assert e.params == {"group": 4, "stations": [1, 3], "task_ids": [1, 2]} and e.wi_row_id == "r1"
    w = next(w for w in warnings if w.code == W_FIXED_STATION_NEEDS_FIXED_COUNT)
    assert w.params == {"stations": [1, 3], "task_ids": [1, 2], "wi_row_ids": ["r1", "r2"]}
    assert w.wi_row_id is None
