"""build_report：投影結果 → 報告 dict（ADR-035 D10 B4）。

`lb_export_report`（已存檔）與 `lb_preview_report`（dry-run）都呼叫本函式；既有鍵與值不變（回歸），
加法欄位 `rows[]`（每列摘要）、`hints[]`（確定性提示，§7.2）、`params`（errors/warnings 內）、
`tasks[]`（include_tasks 時）。只用投影資料，不看敘述文字。
"""
from __future__ import annotations

from typing import Any

from ddm_v2.lb_projection.emit import CONTRACT_VERSION, DURATION_UNIT, to_row
from ddm_v2.lb_projection.errors import ProjectionError
from ddm_v2.lb_projection.hints import hints as _hints
from ddm_v2.lb_projection.models import ProjectionRow


def _err_dict(e: ProjectionError) -> dict[str, Any]:
    return {"code": e.code, "wi_row_id": e.wi_row_id, "message": e.message, "params": e.params}


def _row_summaries(result: Any, rows: list[ProjectionRow]) -> list[dict[str, Any]]:
    """每個 motion（wi_row）一筆摘要：task、Q、qty_scope、x_seconds、總 ms。

    ADR-044 起一個 motion 一列：`parts` 恆 `["single"]`、`tool_id`／`repeat_n` 恆 None
    （恒值、保留為加法相容，ADR-011；鍵不刪以免既有消費端壞掉）。SIMO 從屬列沒有 task。
    """
    task_by_wi = {t.source_wi_row_id: t for t in result.tasks}

    out: list[dict[str, Any]] = []
    for r in rows:
        t = task_by_wi.get(r.wi_row_id)
        out.append({
            "wi_row_id": r.wi_row_id,
            "task_ids": [t.task_id] if t else [],
            "tool_id": None,
            "parts": ["single"],
            "repeat_n": None,
            "frequency": r.frequency,
            "quantity": t.quantity if t else 1,
            "qty_scope": t.qty_scope if t else None,
            "x_seconds": r.cycle.x_seconds,
            "is_general": r.lb_tags.is_general,
            "general_role": r.lb_tags.general_role,
            # cyclic 乘 quantity
            "duration_ms_total": t.duration * (t.quantity if t.qty_scope == "cyclic" else 1) if t else 0,
        })
    return out


def build_report(result: Any, rows: list[ProjectionRow], *, include_tasks: bool = False) -> dict[str, Any]:
    groups: dict[str, list[int]] = {}
    atomic: dict[str, list[int]] = {}
    for t in result.tasks:
        if t.group is not None:
            groups.setdefault(str(t.group), []).append(t.task_id)
        if t.atomic_group is not None:
            atomic.setdefault(str(t.atomic_group), []).append(t.task_id)

    report: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        # 加法（ADR-011）：CSV 的 duration 單位；LB 部署的 CSV_INPUT_TIME_UNIT 必須是 ms，否則會再乘 1000
        "duration_unit": DURATION_UNIT,
        "tasks_out": len(result.tasks),
        "groups": groups,
        "atomic_groups": atomic,
        "tool_episodes": [],  # ADR-044 起恆 []（工具拆列移除；維持既有形狀，ADR-011）
        "errors": [_err_dict(e) for e in result.errors],
        "warnings": [_err_dict(w) for w in result.warnings],
        "rows": _row_summaries(result, rows),
        "hints": [h.as_dict() for h in _hints(result, rows)],
    }
    if include_tasks:
        report["tasks"] = [to_row(t) for t in result.tasks]
    return report


__all__ = ["build_report"]
