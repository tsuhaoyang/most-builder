"""QuantityProjector：§3.2 矩陣（一個 motion 一列）＋ cub 內混 Q 的改寫（ADR-044、Howard 2026-12-21）。"""
from __future__ import annotations

import pytest

from ddm_v2.lb_projection.emit import LbTask
from ddm_v2.lb_projection.errors import W_FRACTIONAL_FREQUENCY_BAKED, W_SEGMENT_SPLIT_BY_QUANTITY
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.quantity import normalize_group_quantities, plan_quantity

pytestmark = pytest.mark.unit


def _row(seq=2, frequency=1.0, total=100):
    return ProjectionRow.model_validate({
        "wi_row_id": f"00000000-0000-4000-8000-{seq:012d}",
        "seq_no": seq,
        "frequency": frequency,
        "cycle": {"seq_kind": "CM", "total_tmu": total},
        "level": {"ascription": "main", "level": "1"},
        "lb_tags": {},
    })


def test_frequency_one_is_q1_no_scope() -> None:
    q = plan_quantity(_row(frequency=1, total=190))
    assert (q.quantity, q.qty_scope, q.duration_basis, q.duration_tmu) == (1, None, None, 190)  # slot repeat 已在 total
    assert q.warnings == []


def test_integer_frequency_cyclic_once() -> None:
    q = plan_quantity(_row(frequency=8, total=66))
    assert (q.quantity, q.qty_scope, q.duration_basis, q.duration_tmu) == (8, "cyclic", "once", 66)


def test_fractional_frequency_baked_warn() -> None:
    q = plan_quantity(_row(frequency=1.5, total=100))
    assert W_FRACTIONAL_FREQUENCY_BAKED in {w.code for w in q.warnings}
    assert next(w for w in q.warnings).params == {"frequency": 1.5}
    assert (q.quantity, q.qty_scope, q.duration_basis) == (1, None, None)
    assert q.duration_tmu == 150  # 100 × 1.5 燙進


# ── normalize_group_quantities ──

def _t(task_id, *, group, quantity=1, segment=None, scope=None, basis=None):
    return LbTask(
        task_id=task_id, action="a", source_wi_row_id=f"r{task_id}", action_type="op", group=group, quantity=quantity,
        segment=segment, qty_scope=scope or ("cyclic" if quantity > 1 else None), duration_basis=basis or ("once" if quantity > 1 else None),
    )


def test_mixed_q_in_one_segment_split_by_quantity_and_basis_once() -> None:
    tasks = [_t(1, group=5), _t(2, group=5, quantity=3), _t(3, group=5, quantity=8), _t(4, group=5)]
    warns = normalize_group_quantities(tasks)
    assert [t.segment for t in tasks] == ["q1", "q3", "q8", "q1"]
    assert [t.duration_basis for t in tasks] == ["once"] * 4  # Q=1 也填 once
    assert [t.qty_scope for t in tasks] == [None, "cyclic", "cyclic", None]  # Q=1 的 qty_scope 仍空
    assert len(warns) == 1 and warns[0].code == W_SEGMENT_SPLIT_BY_QUANTITY
    assert warns[0].params["group"] == 5 and warns[0].params["quantities"] == [1, 3, 8]


def test_ie_segment_is_kept_as_prefix() -> None:
    tasks = [_t(1, group=5, segment="dimm"), _t(2, group=5, segment="dimm", quantity=8)]
    normalize_group_quantities(tasks)
    assert [t.segment for t in tasks] == ["dimm-q1", "dimm-q8"]


def test_same_q_in_segment_not_split_but_basis_still_once_for_whole_group() -> None:
    # segment dimm 內 Q 一致（8）；segment 空白內 Q 一致（1）→ 不分 segment，但 group 有 Q>1 → 全 group once
    tasks = [_t(1, group=5, segment="dimm", quantity=8), _t(2, group=5, segment="dimm", quantity=8), _t(3, group=5)]
    warns = normalize_group_quantities(tasks)
    assert [t.segment for t in tasks] == ["dimm", "dimm", None]
    assert [t.duration_basis for t in tasks] == ["once", "once", "once"]
    assert warns == []


def test_only_the_mixed_segment_is_split() -> None:
    tasks = [
        _t(1, group=5, segment="a", quantity=2), _t(2, group=5, segment="a", quantity=3),
        _t(3, group=5, segment="b", quantity=4),
    ]
    normalize_group_quantities(tasks)
    assert [t.segment for t in tasks] == ["a-q2", "a-q3", "b"]


def test_all_q1_group_untouched_and_ungrouped_rows_untouched() -> None:
    tasks = [_t(1, group=5), _t(2, group=5), _t(3, group=None)]
    warns = normalize_group_quantities(tasks)
    assert [t.segment for t in tasks] == [None, None, None]
    assert [t.duration_basis for t in tasks] == [None, None, None]
    assert warns == []


def test_groups_are_independent() -> None:
    tasks = [_t(1, group=5, quantity=2), _t(2, group=6), _t(3, group=6)]
    normalize_group_quantities(tasks)
    assert [t.duration_basis for t in tasks] == ["once", None, None]
