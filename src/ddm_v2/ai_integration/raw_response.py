"""ai_service 回應原文的保存格式（`ai_parse_runs.llm_raw_response`；ADR-049 D6 緩解 3、ADR-037 追記）。

目的：之後向 ai_service 回報語意錯誤時可附原文，並能事後重現「模型到底回了什麼」。

只存**通過 schema 驗證（mapper 已能解讀）的 `motions` 區塊**與 `bundle_code`。不存 request、`wi_statement`、
金鑰、員工編號、ai_service 的 error 訊息、provenance 以外的 header。語句本身已在 `ai_parse_runs.raw_text`。
`motions` 是模型輸出的自由文字（`object`、`sub_activity` 等），未經 mapper 清理——這份只供維運與回報查看：
**前端不顯示、不回 API、不進任何計算與重播**（`_result_from_run` 對外部 run 只讀 `provenance`）。

關於「額外欄位」：`schemas/*.schema.json` 的 motion 物件都寫 `additionalProperties: false`，但那份 schema 是**送給
ai_service 做約束解碼**用的，MOST 收到回應後並不用它再驗一次（`mapper` 只讀認得的欄位、忽略其餘）。所以回應可能帶
不在 schema 的欄位，這裡不能假設沒有；因此用下列上限保護，而不是信任 schema。
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any

logger = logging.getLogger(__name__)

# 64KB 是**估算值**（20 個 motion 的正常回應遠小於此），不是資料庫硬上限：JSONB 實際可存遠大於這個數字。
# 設限的目的是讓「不正常的大回應」不佔 DB，而不是 DB 放不下。
MAX_RAW_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_STR_CHARS = 500  # 單一字串欄位上限（超過截斷）
MAX_MOTIONS = 200  # mapper 只收 20 個（MAX_MOTIONS）；這裡放寬一些，只擋明顯異常的量


class _Unstorable(Exception):
    """深度超限或 dict key 清理後碰撞：整份不存。"""


class _Stats:
    __slots__ = ("truncated_fields",)

    def __init__(self) -> None:
        self.truncated_fields = 0


def _clean_str(value: str, stats: _Stats) -> str:
    out = "".join(c for c in value if c != "\x00" and not 0xD800 <= ord(c) <= 0xDFFF)
    if len(out) > MAX_STR_CHARS:
        stats.truncated_fields += 1
        out = out[:MAX_STR_CHARS]
    return out


def _clean(value: Any, stats: _Stats, depth: int = 0) -> Any:
    """只留 JSON 型別；字串去掉 NUL 與孤立 surrogate（PostgreSQL JSONB 寫不進 `\\u0000`，UTF-8 編不出 surrogate）。

    深度超過 `MAX_DEPTH`、或 dict key 清理後互相碰撞（會悄悄丟值）→ `_Unstorable`。"""
    if depth > MAX_DEPTH:
        raise _Unstorable("depth")
    if isinstance(value, str):
        return _clean_str(value, stats)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = _clean_str(str(k), stats)
            if key in out:
                raise _Unstorable("key_collision")
            out[key] = _clean(v, stats, depth + 1)
        return out
    if isinstance(value, list):
        return [_clean(v, stats, depth + 1) for v in value]
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None  # NaN／Inf 寫不進 JSONB
    return None


def build_raw_response(content: Any, bundle_code: str | None) -> dict[str, Any] | None:
    """回傳要存進 `llm_raw_response` 的 dict；content 沒有 `motions` list 時回 None。

    不可存（motions 個數超過 `MAX_MOTIONS`、深度或 key 碰撞、序列化後超過 `MAX_RAW_BYTES`）：
    不截斷（截斷的 JSON 不能用），改存 `{"motions": None, "truncated": true, "bytes": N | None, "motion_count": M}`，
    讓人知道有這筆但沒存內容。字串欄位超過 `MAX_STR_CHARS` 會截斷，並以 `truncated_fields` 記有幾個欄位被截。"""
    if not isinstance(content, dict) or not isinstance(content.get("motions"), list):
        return None
    raw_motions: list[Any] = content["motions"]
    base: dict[str, Any] = {"bundle_code": bundle_code if isinstance(bundle_code, str) else None}
    count = len(raw_motions)
    if count > MAX_MOTIONS:  # 先限個數再處理，避免對異常大的輸入做完整清理
        return {**base, "motions": None, "truncated": True, "bytes": None, "motion_count": count}
    stats = _Stats()
    try:
        motions = _clean(raw_motions, stats)
    except _Unstorable as exc:
        logger.warning("ai_service raw response not stored (%s), motion_count=%d", exc, count)
        return {**base, "motions": None, "truncated": True, "bytes": None, "motion_count": count}
    size = len(json.dumps(motions, ensure_ascii=False).encode("utf-8"))
    if size > MAX_RAW_BYTES:
        return {**base, "motions": None, "truncated": True, "bytes": size, "motion_count": count}
    out: dict[str, Any] = {**base, "motions": motions, "truncated": False, "bytes": size}
    if stats.truncated_fields:
        out["truncated_fields"] = stats.truncated_fields
    return out
