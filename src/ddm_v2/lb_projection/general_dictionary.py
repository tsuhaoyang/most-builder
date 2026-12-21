"""模擬 LB 的 General 動作分類（LB ADR-051 D1／D2／D9；LB 回覆 Q7）。

LB 不讀 `general_role` 欄，而是把 General 列的 `action` 文字（空白時用 `action_type`）拿去比對字典，
分成 `first_station_once`／`outbound`／`inbound`。MOST 在匯出前用同一份字典算一次，結果必須等於我們要輸出的
`general_role`，否則 LB 會把列歸到別的類別（或整份 400）。

字典檔 `lb_general_action_dictionary.json` 是 LB 檔案的逐字複本：
  來源 `src/optimization/features/general_task/general_action_dictionary.json`，LB master commit `354ab287`（2026-12-21）。
`tests/contract/lb/test_general_action_dictionary_copy.py` 在 LB 目錄存在時比對內容；LB 加詞時重抄複本。

比對規則（照該 JSON 的 `_description`，與 LB `classifier.py` 相同）：不分大小寫；文字與片語都以字母數字切詞
（其餘字元當分隔）；片語的詞在文字中連續出現才算命中；同時命中多類時依 `priority`
（first_station_once > outbound > inbound）。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DICTIONARY_PATH = Path(__file__).with_name("lb_general_action_dictionary.json")

# MOST `general_role` → LB 類別
ROLE_CATEGORY: dict[str, str] = {
    "take_unit": "first_station_once",
    "scanner": "inbound",
    "transport": "outbound",
}

# General 列 `action` 的固定前綴（依 general_role）。
# 理由：LB（ADR-051 D1／D2／D9）依 `action` 文字分類，`general_role` 欄只供參考；而 MOST 的 narrative_en 是引擎組的句子，
# 幾乎比不到字典片語。主 context 依 LB 回覆 Q7 建議決定：前綴＋原 narrative_en。前綴各自命中對應類別的字典片語；
# 後面接的 narrative 若含更高優先序片語（例如 scanner 列含 on the conveyor）仍由 E_GENERAL_ROLE_ACTION_MISMATCH 擋下。
GENERAL_ACTION_PREFIX: dict[str, str] = {
    "take_unit": "Take the unit from the cart: ",
    "scanner": "Scan: ",
    "transport": "Transfer to the next station: ",
}


def general_action(role: str | None, narrative: str | None) -> str:
    """General 列輸出的 `action`：角色前綴＋narrative_en（無前綴角色或 narrative 空白時照原樣）。"""
    text = (narrative or "").strip()
    prefix = GENERAL_ACTION_PREFIX.get(role or "")
    if not prefix:
        return narrative or ""
    return prefix + text if text else prefix.rstrip(": ").rstrip()


_WORD_RE = re.compile(r"[a-z0-9]+")

_Phrases = tuple[tuple[str, ...], ...]


def _words(text: str) -> tuple[str, ...]:
    return tuple(_WORD_RE.findall(text.lower()))


def _contains_phrase(words: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    size = len(phrase)
    return any(words[i:i + size] == phrase for i in range(len(words) - size + 1))


@lru_cache(maxsize=1)
def _load() -> tuple[tuple[str, _Phrases], ...]:
    """依 priority 排序的 (類別, 片語詞組) 清單。字典檔壞掉＝部署錯誤，直接丟例外。"""
    raw = json.loads(DICTIONARY_PATH.read_text(encoding="utf-8"))
    ordered: list[tuple[str, _Phrases]] = []
    for name in raw["priority"]:
        phrases = tuple(_words(p) for p in raw["categories"][name]["phrases"])
        if not phrases or any(not p for p in phrases):
            raise ValueError(f"General 字典類別 {name} 有空片語")
        ordered.append((name, phrases))
    return tuple(ordered)


def general_action_text(action: str | None, action_type: str | None) -> str:
    """LB 分類用的文字：`action`；空白時用 `action_type`。"""
    text = (action or "").strip()
    return text if text else (action_type or "").strip()


def match_general_action(text: str) -> tuple[str, str] | None:
    """文字 → (LB 類別, 命中的字典片語)；比不到任何片語回 None。"""
    words = _words(text)
    if not words:
        return None
    for category, phrases in _load():
        for p in phrases:
            if _contains_phrase(words, p):
                return category, " ".join(p)
    return None


def classify_general_action(text: str) -> str | None:
    """文字 → LB 類別；比不到任何片語回 None。"""
    hit = match_general_action(text)
    return hit[0] if hit else None


__all__ = ["DICTIONARY_PATH", "GENERAL_ACTION_PREFIX", "ROLE_CATEGORY", "general_action", "classify_general_action", "general_action_text", "match_general_action"]
