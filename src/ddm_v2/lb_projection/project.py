"""project：編排 level gate → precedence → quantity → emit → validator → report。

資料流不可重排（實作書 §1）。公開 project_rows(rows, slot_inputs_by_row=None)。
ADR-046：工時表是 explicit 模式（列的 `precedence_mode`）時，precedence 改走 `project_explicit_precedence`。
ADR-044：一個 motion 一列（SIMO 從屬列 0 列），沒有工具拆列。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ddm_v2.lb_projection import mappers
from ddm_v2.lb_projection.emit import LbTask, write_csv
from ddm_v2.lb_projection.errors import E_TASK_GRAPH_INVALID, ProjectionError
from ddm_v2.lb_projection.general_dictionary import general_action
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.precedence import (
    Chain,
    PrecedenceError,
    build_chains,
    project_explicit_precedence,
    project_precedence,
)
from ddm_v2.lb_projection.quantity import normalize_group_quantities, plan_quantity
from ddm_v2.lb_projection.validator import validate


@dataclass
class ProjectionResult:
    csv_text: str
    tasks: list[LbTask]
    errors: list[ProjectionError] = field(default_factory=list)
    warnings: list[ProjectionError] = field(default_factory=list)
    chains: list[Chain] = field(default_factory=list)  # 報告 builder 的 hints 用


def project_rows(
    rows: list[ProjectionRow],
    slot_inputs_by_row: dict[str, dict] | None = None,
) -> ProjectionResult:
    errors: list[ProjectionError] = []
    warnings: list[ProjectionError] = []
    slot_inputs_by_row = slot_inputs_by_row or {}

    # ── precedence：task_id 編號 ──
    # level gate（E_LEVEL_INVALID）與離散 level（E_LEVEL_DISCRETE_UNSUPPORTED）對編號是致命的
    # （無法產 task_id）→ 收進 errors 後早返（此時 tasks 為空）。其餘 E 走「收齊再擋」。
    # ADR-046：explicit 模式直接用每列的 preds（不跑 level gate、沒有 chain）；level 模式行為不變。
    modes = {r.precedence_mode for r in rows}
    if len(modes) > 1:  # 同一份工時表的列必須同一個模式（adapter 由工時表帶入）；混用代表呼叫端有 bug
        raise ValueError(f"rows 的 precedence_mode 不一致：{sorted(modes)}")
    explicit = modes == {"explicit"}
    try:
        task_id_map, edges = project_explicit_precedence(rows) if explicit else project_precedence(rows)
    except PrecedenceError as pe:
        errors.append(pe.err)
        return ProjectionResult(csv_text="", tasks=[], errors=errors, warnings=warnings)

    # Kahn 因環剝不完時 task_id_map 缺節點：回 E_TASK_GRAPH_INVALID(reason=cycle)，不讓後面 KeyError。
    stuck = [r for r in rows if not r.simo_group_id and r.wi_row_id not in task_id_map]
    if stuck:
        first = min(stuck, key=lambda r: (r.seq_no, r.wi_row_id))
        errors.append(ProjectionError(
            E_TASK_GRAPH_INVALID, first.wi_row_id,
            f"前置關係有環，涉及 {len(stuck)} 列：{sorted(r.wi_row_id for r in stuck)}",
            params={"reason": "cycle", "wi_row_ids": sorted(r.wi_row_id for r in stuck)},
        ))
        return ProjectionResult(csv_text="", tasks=[], errors=errors, warnings=warnings)

    preds_by_task: dict[int, set[int]] = defaultdict(set)
    for a, b in edges:
        preds_by_task[task_id_map[b]].add(task_id_map[a])

    # ── 逐 motion 組 LbTask（SIMO 從屬列 0 列）──
    tasks: list[LbTask] = []
    for row in rows:
        if row.simo_group_id:
            continue
        tid = task_id_map[row.wi_row_id]
        q = plan_quantity(row)
        warnings.extend(q.warnings)
        at, at_warns = mappers.action_type(row, slot_inputs_by_row.get(row.wi_row_id))
        warnings.extend(at_warns)
        grp, g_warns = mappers.group_id(row, q.quantity)
        warnings.extend(g_warns)
        tasks.append(LbTask(
            task_id=tid,
            action=(general_action(row.lb_tags.general_role, row.cycle.narrative_en)
                    if row.lb_tags.is_general else (row.cycle.narrative_en or "")),  # 缺 → ''，由 validator 報 E_NARRATIVE_EN_MISSING
            source_wi_row_id=row.wi_row_id,
            action_type=at,
            offline_flag=1 if row.lb_tags.offline else 0,
            quantity=q.quantity,
            role_type=mappers.role_type(row),
            part_id=mappers.part_id(row),
            group=grp,
            atomic_group=mappers.atomic_id(row),
            duration=mappers.duration_ms(q.duration_tmu),
            predecessors=sorted(preds_by_task.get(tid, set())),
            station_name=row.sub_activity,
            fixed_station=row.lb_tags.station_pin,
            segment=row.lb_tags.segment,
            qty_scope=q.qty_scope,
            duration_basis=q.duration_basis,
            general_role=row.lb_tags.general_role if row.lb_tags.is_general else None,
        ))
    tasks.sort(key=lambda t: t.task_id)

    # ── cub 內混 Q 的改寫（segment／duration_basis）──
    warnings.extend(normalize_group_quantities(tasks))

    # ── validator：Spec §7 跨列不變量 ＋ 匯出前檢查（收齊全部，不早停）──
    v_errors, v_warnings = validate(tasks, rows)
    errors.extend(v_errors)
    warnings.extend(v_warnings)

    # 有 E 碼時不寫 CSV（csv_text=''）：違規值（例如 duration<0、task_id 重複）會讓 write_csv 丟 ValueError，
    # 而有 E 碼的結果本來就不會被匯出（擋匯出）；tasks 仍回傳供報告／預覽使用。
    csv_text = "" if errors else write_csv(tasks)
    return ProjectionResult(
        csv_text=csv_text, tasks=tasks, errors=errors, warnings=warnings,
        chains=[] if explicit else build_chains(rows),
    )


__all__ = ["ProjectionResult", "project_rows"]
