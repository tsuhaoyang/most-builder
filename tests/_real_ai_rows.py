"""真實 ai_service（bundle poc007）對盲測假句子回的 motions（2027-01-01 取自盲測複本庫；都是測試時自己編的句子，沒有真實 WI）。

先前的測試資料是自己想的列型（「拿」「放」各一列），和真實 AI 不同：真實 AI 多半把拿和放寫在同一列、常把鎖附回成
`m_screw`＋`x_none`、沒寫手別時多回 BH，所以「採用」在真實資料從沒出現過（ADR-049 2027-01-02 追記）。改判斷規則時兩份都要過。
`tests/fixtures/real_ai_rows.json`：`text` 原句、`excel`（有＝從 Excel 匯入）、`motions` 原樣；`motions` 空＝當時 AI 失敗、改用規則解析。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class RealRun:
    text: str
    motions: list[dict[str, Any]]
    hand: str | None  # Excel 的手別；單句輸入沒有
    quantity: float | None

    @property
    def id(self) -> str:
        return f"{self.text}|{self.quantity}"


RUNS: tuple[RealRun, ...] = tuple(
    RealRun(r["text"], r["motions"], (r.get("excel") or {}).get("hand"), (r.get("excel") or {}).get("quantity"))
    for r in json.loads((Path(__file__).parent / "fixtures" / "real_ai_rows.json").read_text(encoding="utf-8")))


def run_of(text: str, quantity: float | None = None) -> RealRun:
    return next(r for r in RUNS if r.text == text and r.quantity == quantity)
