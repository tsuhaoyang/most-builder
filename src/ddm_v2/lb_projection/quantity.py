"""QuantityProjector：frequency → (quantity, qty_scope, duration_basis)（Spec §3.2，唯一權威）。

ADR-044：一個 motion 一列，slot 的 `repeat_count` 已算進 `total_tmu`，不再拆成 setup／cyclic 列；
只剩 `frequency` 這一個乘數。

另有一個跨列的後處理 `normalize_group_quantities`（Howard 2026-12-21 裁決，LB 回覆 §7 第 1 點）：
LB 規定同一個 `(group, segment)` 的 `quantity` 必須相同、整個 group 的 `duration_basis` 必須一致，
所以 cub 內混 Q 時由 MOST 改寫 `segment` 與 `duration_basis`。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ddm_v2.lb_projection.emit import LbTask
from ddm_v2.lb_projection.errors import W_FRACTIONAL_FREQUENCY_BAKED, W_SEGMENT_SPLIT_BY_QUANTITY, ProjectionError
from ddm_v2.lb_projection.models import ProjectionRow


@dataclass(frozen=True)
class RowQuantity:
    """一個輸出列的量化欄位。`duration_tmu`＝LB `duration` 的 TMU 值（cyclic 時是單次）。"""

    quantity: int
    qty_scope: str | None  # cyclic/None(Q=1)
    duration_basis: str | None  # once/None
    duration_tmu: float
    warnings: list[ProjectionError] = field(default_factory=list)


def _is_int(f: float) -> bool:
    return abs(f - round(f)) < 1e-9


def plan_quantity(row: ProjectionRow) -> RowQuantity:
    """依 §3.2 矩陣產量化欄位。"""
    freq = row.frequency or 1.0
    total = row.cycle.total_tmu
    # 非整數 frequency → 燙進 duration，Q=1
    if not _is_int(freq):
        warn = ProjectionError(
            W_FRACTIONAL_FREQUENCY_BAKED, row.wi_row_id, f"非整數 frequency {freq} 燙進 duration", params={"frequency": freq}
        )
        return RowQuantity(1, None, None, total * freq, [warn])
    f = int(round(freq))
    if f > 1:
        # Q=F cyclic，duration=單次（含 slot repeat，已在 total）
        return RowQuantity(f, "cyclic", "once", total)
    # F==1：Q=1，repeat 已燙進 duration（total）
    return RowQuantity(1, None, None, total)


def normalize_group_quantities(tasks: list[LbTask]) -> list[ProjectionError]:
    """cub 內混 Q 的改寫（就地修改 tasks）；回 W_SEGMENT_SPLIT_BY_QUANTITY（每個被分的 group 一筆）。

    1. 同一個 `(group, segment)` 內 `quantity` 不只一種 → 該組每一列（含 Q=1）改 segment：
       `(IE segment + '-' 若有) + 'q{Q}'`。
    2. group 內任一列 `quantity > 1` → 該 group 所有列（含 Q=1）`duration_basis='once'`。
    Q=1 列的 `qty_scope` 維持空。沒有 group 的列不動（Q>1 必有 group，Q=1 無 group 無從衝突）。
    """
    by_group: dict[int, list[LbTask]] = defaultdict(list)
    for t in tasks:
        if t.group is not None:
            by_group[t.group].append(t)

    warns: list[ProjectionError] = []
    for group, members in by_group.items():
        by_segment: dict[str, list[LbTask]] = defaultdict(list)
        for t in members:
            by_segment[t.segment or ""].append(t)
        split_segments = sorted(seg for seg, ts in by_segment.items() if len({t.quantity for t in ts}) > 1)
        affected = [t for seg in split_segments for t in by_segment[seg]]
        for t in affected:
            t.segment = f"{t.segment}-q{t.quantity}" if t.segment else f"q{t.quantity}"
        if affected:
            warns.append(ProjectionError(
                W_SEGMENT_SPLIT_BY_QUANTITY, None,
                f"cub {group} 內數量不一致（{sorted({t.quantity for t in affected})}），依數量分 segment",
                params={
                    "group": group,
                    "quantities": sorted({t.quantity for t in affected}),
                    "task_ids": sorted(t.task_id for t in affected),
                    "wi_row_ids": sorted({t.source_wi_row_id for t in affected}),
                },
            ))
        if any(t.quantity > 1 for t in members):
            for t in members:
                t.duration_basis = "once"
    return warns


__all__ = ["RowQuantity", "plan_quantity", "normalize_group_quantities"]
