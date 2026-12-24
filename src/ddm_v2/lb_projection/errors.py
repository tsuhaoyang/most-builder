"""ProjectionError 與 Spec §8.1 的 E_/W_ 錯誤碼常數。

E＝擋匯出；W＝放行、進報告（Spec §8.1）。ADR-044（2026-12-21）移除工具生命週期與拆列相關的碼
（E_TOOL_*、E_REPEAT_*、E_TMU_DECOMPOSITION、E_SPLITTABLE_CONFLICT、E_ATOMIC_ON_TOOL_MOTION、W_TOOL_*、
W_GENERAL_WITH_TOOL），新增匯出前檢查碼。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ProjectionError:
    """一筆投影錯誤／警告。code 為 Spec §8.1 的 E_/W_ 常數。"""

    code: str
    wi_row_id: str | None
    message: str
    # 加法（ADR-035 D10 B4）：使用者語言模板的插值參數（frequency/counts/task_id/group…）；
    # 既有位置引數建構不受影響（預設 None）。
    params: dict[str, Any] | None = None


# ── E 碼（擋匯出，Spec §8.1）──
E_LEVEL_INVALID = "E_LEVEL_INVALID"
E_LEVEL_DISCRETE_UNSUPPORTED = "E_LEVEL_DISCRETE_UNSUPPORTED"
E_NARRATIVE_EN_MISSING = "E_NARRATIVE_EN_MISSING"
E_SEGMENT_CROSS_GROUP = "E_SEGMENT_CROSS_GROUP"
E_ATOMIC_QUANTITY = "E_ATOMIC_QUANTITY"
E_ATOMIC_CROSS_GROUP = "E_ATOMIC_CROSS_GROUP"
E_OFFLINE_INCONSISTENT = "E_OFFLINE_INCONSISTENT"
E_GENERAL_IN_GROUP = "E_GENERAL_IN_GROUP"
E_GENERAL_ROLE_MISSING = "E_GENERAL_ROLE_MISSING"
E_GENERAL_ROLE_ACTION_MISMATCH = "E_GENERAL_ROLE_ACTION_MISMATCH"
# ADR-044 新增（LB 回覆 §8 的匯出前檢查）
E_TASK_GRAPH_INVALID = "E_TASK_GRAPH_INVALID"  # 前置圖不成立，以及 duration<0、quantity<1（同一碼，reason 區分）
E_MACHINE_QUANTITY = "E_MACHINE_QUANTITY"
E_MACHINE_IN_ATOMIC = "E_MACHINE_IN_ATOMIC"
E_OFFLINE_PINNED = "E_OFFLINE_PINNED"
E_GROUP_ID_RESERVED = "E_GROUP_ID_RESERVED"
# 2026-12-21 審查追加（LB 回覆 §7 第 8 點：General 列 quantity>1 或 role_type=machine，LB 上傳 400）
E_GENERAL_QUANTITY = "E_GENERAL_QUANTITY"
E_GENERAL_MACHINE = "E_GENERAL_MACHINE"
E_TMU_CONSERVATION = "E_TMU_CONSERVATION"
# 2026-12-21 fixed_station 檢查（LB 回覆 §7 第 5 點）：同一個 cub 的成員釘在不同站號，無解
E_GROUP_PINNED_CONFLICT = "E_GROUP_PINNED_CONFLICT"

# ── W 碼（放行、進報告，Spec §8.1）──
W_FRACTIONAL_FREQUENCY_BAKED = "W_FRACTIONAL_FREQUENCY_BAKED"
W_AUTO_GROUP_FOR_LOT = "W_AUTO_GROUP_FOR_LOT"
W_NB_UNSUPPORTED = "W_NB_UNSUPPORTED"
W_FLOATING_TASK = "W_FLOATING_TASK"
W_SIMO_COLLAPSED = "W_SIMO_COLLAPSED"
W_ACTION_TYPE_FALLBACK = "W_ACTION_TYPE_FALLBACK"
W_SEGMENT_SPLIT_BY_QUANTITY = "W_SEGMENT_SPLIT_BY_QUANTITY"  # ADR-044：cub 內混 Q，依 Q 自動分 segment
# 有列填 fixed_station：LB 只在求解請求把每線站數定死（最少＝最多）時才照辦（LB 回覆 §7 第 5 點）
W_FIXED_STATION_NEEDS_FIXED_COUNT = "W_FIXED_STATION_NEEDS_FIXED_COUNT"

# ADR-046（explicit 模式）：SIMO 從屬列或 General 列匯出時不單獨列出，接在它上面的進線／出線改接到前後動作
W_PRECEDENCE_ON_SKIPPED_ROW = "W_PRECEDENCE_ON_SKIPPED_ROW"

ALL_E_CODES = tuple(v for k, v in sorted(globals().items()) if k.startswith("E_"))
ALL_W_CODES = tuple(v for k, v in sorted(globals().items()) if k.startswith("W_"))
