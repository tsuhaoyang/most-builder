"""RowEmitter：LbTask → 20 欄 dict；CSV 輸出（\\n、UTF-8、無 BOM）。

表頭順序與名稱由 `tests/unit/test_lb_projection_contract_freeze.py` 鎖定——
任何變動＝升 `CONTRACT_VERSION`＋同步 LB 契約（Spec §10、實作書 §6 禁止事項#5）。

出處：Spec §6（20 欄順序凍結）、§10（版本規則）；ADR-044。
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from decimal import Decimal

# Spec §0：v1.0 → v1.1 新增 `general_role`；v1.1 → v1.2（2026-12-17）表頭逐字逐序對齊 LB 的上傳格式
# （`TASK_CSV_COLUMN_DEFS`，`p2` 改名 `freeze_worker_count`）；v1.2 → v1.3（2026-12-21，ADR-044）不再拆工具列，
# 拿掉 LB 已退役的 `adjustable`／`tool_id`／`tool_action`／`divisible`，剩 20 欄。
# 以 Spec 標題宣告的版本為準（權威順序 Spec ＞ 實作書）。
CONTRACT_VERSION = "most-lb-csv-v1.3"
# `duration` 欄的單位。MOST 不在 CSV 上傳單位，LB 依部署設定 CSV_INPUT_TIME_UNIT 解讀（須為 ms）；
# 匯出報告以固定欄 `duration_unit` 寫明（LB 回覆 §7 第 6 點）。
DURATION_UNIT = "ms"

# Spec §6：輸出 20 欄，順序與名稱＝LB `src/shared/domain/task_csv_columns.py` 的 TASK_CSV_COLUMN_DEFS。
# MOST 端的複本在 tests/contract/lb/lb_task_csv_columns.json（含 LB 來源 commit），測試逐字比對。
COLUMNS: tuple[str, ...] = (
    "task_id",
    "action",
    "part_id",
    "group",
    "atomic_group",
    "duration",
    "predecessors",
    "station_name",
    "action_type",
    "complexity_level",
    "fixed_station",
    "offline_flag",
    "freeze_worker_count",
    "quantity",
    "segment",
    "qty_scope",
    "duration_basis",
    "source_wi_row_id",
    "general_role",
    "role_type",
)

__all__ = ["CONTRACT_VERSION", "DURATION_UNIT", "COLUMNS", "LbTask", "to_row", "write_csv"]


@dataclass
class LbTask:
    """一個輸出列（20 欄）。空值以 None 表示，to_row 轉 ''。"""

    task_id: int
    action: str
    source_wi_row_id: str
    action_type: str
    offline_flag: int = 0
    quantity: int = 1
    role_type: str = "human"
    part_id: str | None = None
    group: int | None = None
    atomic_group: int | None = None
    duration: int = 0
    predecessors: list[int] = field(default_factory=list)
    station_name: str | None = None
    fixed_station: int | None = None
    segment: str | None = None
    qty_scope: str | None = None
    duration_basis: str | None = None
    general_role: str | None = None
    complexity_level: str | None = None  # 恆空
    freeze_worker_count: int | None = None  # 恆空（LB ADR-032；原 p2，人數交 solver 決定，ADR-035 D10）


def _int_text(name: str, v: object) -> str:
    """整數欄一律以 int 寫出（LB 讀整數欄不接受 `3.0`）。

    接受 int，以及整數值的 float／Decimal；bool、非整數值、其他型別一律丟 ValueError
    （這是投影層自己的 bug，不是使用者資料問題，所以不收集成 E 碼）。
    """
    if isinstance(v, bool):
        raise ValueError(f"{name} 不可為布林值：{v!r}")
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, Decimal) and v.is_finite() and v == v.to_integral_value():
        return str(int(v))
    raise ValueError(f"{name} 必須是整數：{v!r}")


def _opt_int_text(name: str, v: object) -> str:
    return "" if v is None else _int_text(name, v)


def _id_text(name: str, v: object) -> str:
    """task_id／前置 id：正整數（LB 的 task_id 自 1 起）。"""
    text = _int_text(name, v)
    if int(text) < 1:
        raise ValueError(f"{name} 必須是正整數：{v!r}")
    return text


def _cell(v: object) -> str:
    return "" if v is None else str(v)


def to_row(task: LbTask) -> dict[str, str]:
    """LbTask → 20 欄 dict（鍵＝COLUMNS）。空值→''、predecessors→逗號串；整數欄嚴格轉 int。"""
    preds = ",".join(_id_text("predecessors", p) for p in task.predecessors)
    values = {
        "task_id": _id_text("task_id", task.task_id),
        "action": _cell(task.action),
        "part_id": _cell(task.part_id),
        "group": _opt_int_text("group", task.group),
        "atomic_group": _opt_int_text("atomic_group", task.atomic_group),
        "duration": _int_text("duration", task.duration),
        "predecessors": preds,
        "station_name": _cell(task.station_name),
        "action_type": _cell(task.action_type),
        "complexity_level": _cell(task.complexity_level),
        "fixed_station": _opt_int_text("fixed_station", task.fixed_station),
        "offline_flag": _int_text("offline_flag", task.offline_flag),
        "freeze_worker_count": _opt_int_text("freeze_worker_count", task.freeze_worker_count),
        "quantity": _int_text("quantity", task.quantity),
        "segment": _cell(task.segment),
        "qty_scope": _cell(task.qty_scope),
        "duration_basis": _cell(task.duration_basis),
        "source_wi_row_id": _cell(task.source_wi_row_id),
        "general_role": _cell(task.general_role),
        "role_type": _cell(task.role_type),
    }
    return {c: values[c] for c in COLUMNS}


def write_csv(tasks: list[LbTask]) -> str:
    """20 欄 CSV 文字（lineterminator='\\n'、fieldnames=COLUMNS、無 BOM）。"""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    for t in tasks:
        writer.writerow(to_row(t))
    return buf.getvalue()
