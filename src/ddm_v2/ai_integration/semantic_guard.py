"""AI 選的 code 與原句語意明顯不符的守門（ADR-049 D6 緩解 1）。

背景：盲測（ai_service `wi-motion-parse-poc007`，`qwen2.5:7b`）常把「Tighten screws」的 M 選成 `m_teartape`（撕除）。
MOST 對 AI 的 code 只做白名單檢查（ADR-037 D3），白名單內但語意錯的 code 會被當成正常結果。

本模組只做一件事：**選了某個 code，原句卻沒有該 code 需要的任何關鍵字** → 回報給呼叫端標「需要審核」。
刻意**不**做反向（句中有「鎖」「screw」卻沒選鎖附相關 code）：反向規則會把大量正常結果標成需要審核。

只標記：不丟棄 AI 結果、不改任何值、不擋確認（嚴重度 hint）。純函式、不碰 DB，規則表是常數（要加 code 只加一列）。
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class KeywordRule:
    """原句必須含其中之一，這個 code 才算有語意依據。

    `en`：英文詞幹，比對時詞首對齊（`\\bpeel` 會中 peel、peeling、peeled，不會中 appeal）。
    `zh`：中文子字串（簡繁都列）。"""

    en: tuple[str, ...]
    zh: tuple[str, ...]


# code → 原句需要出現的關鍵字。code 來自目標 rule-set 的 allow-list（MOST 自己的代碼，不是外部字串）。
# m_teartape（撕除）：只要句中有撕／剝／去除／移除、tear／peel／remove／strip／pull off／take off 之一就有依據。
# 「remove」不要求後接 film：句子已寫了移除，「撕除」就不算離譜；要求更窄會把「Remove the label」誤標。
SEMANTIC_RULES: Mapping[str, KeywordRule] = {
    "m_teartape": KeywordRule(
        en=("tear", "torn", "peel", "remove", "strip", "pull off", "pull away", "take off", "detach", "lift off"),
        zh=("撕", "剝", "剥", "去除", "移除", "除去", "揭", "掀開", "拆除"),
    ),
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).casefold()


def _has_keyword(norm_text: str, rule: KeywordRule) -> bool:
    if any(k in norm_text for k in rule.zh):
        return True
    return any(re.search(rf"\b{re.escape(k)}", norm_text) for k in rule.en)


def semantic_mismatches(
    source_text: str,
    codes: Iterable[str | None],
    rules: Mapping[str, KeywordRule] = SEMANTIC_RULES,
) -> list[str]:
    """回傳「被選中、但原句沒有任何必要關鍵字」的 code（去重，依 `codes` 出現順序）。

    不在規則表的 code 一律放行（回傳空）。`source_text` 是使用者的原句，不是模型輸出。"""
    norm = _norm(source_text or "")
    out: list[str] = []
    for code in codes:
        if code is None or code in out:
            continue
        rule = rules.get(code)
        if rule is not None and not _has_keyword(norm, rule):
            out.append(code)
    return out
