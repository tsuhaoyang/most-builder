"""詞彙（物件）的類別與每一格可選的類別（ADR-043 D1、D2）。

物件只按「它是什麼東西」分三類，另有「手」：

| 類別 | 是什麼 | 可歸的區域類型 |
|---|---|---|
| `part` 零件 | 會被拿取、被組裝的東西（含原本的元件） | 只能拿料區 |
| `tool` 工具 | 拿來操作的器具 | 只能工具區 |
| `place` 地點 | 放東西或作業的位置、設備、容器 | 任何區 |
| `hand` 手 | 「交到左手」的手 | 不歸區、不是座標 |

目標物／元件／從哪裡／到哪裡是「這一列裡的角色」，不是類別；每一格可選哪些類別見 `FIELD_KINDS`。
舊類別（`object`、`component`、`from`、`to`）只在輸入時接受並換成新類別（`canonical`，ADR-043 §5 第 5 項，過渡一個版本）。
"""
from __future__ import annotations

import re
import unicodedata

from ddm_v2.models.v2.vocab import LEGACY_KINDS

PART, TOOL, PLACE, HAND = "part", "tool", "place", "hand"
KINDS: tuple[str, ...] = (PART, TOOL, PLACE, HAND)
# 同名就是同一個東西（比對、候選同名檢查用）：零件、地點、工具一組；手自己一組。
# 唯一索引只涵蓋零件與地點（v2_0063；工具不與零件、地點合併，避免改變 LB 的工具持有判定）。
MATCH_GROUP: tuple[str, ...] = (PART, PLACE, TOOL)
INPUT_KINDS: tuple[str, ...] = KINDS + tuple(LEGACY_KINDS)

# 列上的格 → 可選的類別（第一個是建新物件時的預設類別）
FIELD_KINDS: dict[str, tuple[str, ...]] = {
    "object_vocab_id": (PART, TOOL),
    "component_vocab_id": (PART,),
    "from_vocab_id": (PLACE, PART, TOOL, HAND),
    "to_vocab_id": (PLACE, PART, TOOL, HAND),
    "tool_vocab_id": (TOOL,),
}
ROW_FIELDS: tuple[str, ...] = tuple(FIELD_KINDS)

# 類別 → 可歸的區域類型（None＝任何區；空集合＝不歸區）
_ZONE_TYPES: dict[str, frozenset[str] | None] = {
    PART: frozenset({"pick"}),
    TOOL: frozenset({"tool"}),
    PLACE: None,
    HAND: frozenset(),
}

# 「手」類名稱（正規化後比）：從哪裡／到哪裡出現這些字時建成 `hand`
_HAND_NAMES = frozenset({"手", "左手", "右手", "雙手", "hand", "hands", "left hand", "right hand", "both hands",
                         "the other hand", "other hand"})
_SPACES = re.compile(r"\s+")


def canonical(kind: str) -> str:
    """輸入的類別（新或舊）→ 新類別。不認得的原樣回傳，交給呼叫端或 DB CHECK 擋。"""
    return LEGACY_KINDS.get(kind, kind)


def group_of(kind: str) -> tuple[str, ...]:
    return (HAND,) if canonical(kind) == HAND else MATCH_GROUP


def tool_flip(before: str, after: str) -> bool:
    """改到或改離工具：LB 匯出的工具持有判定看 `kind == 'tool'`。"""
    return (canonical(before) == TOOL) != (canonical(after) == TOOL)


def default_kind(field: str, name: str = "") -> str:
    """這一格建新物件時的類別：名稱是「手」類詞且這格可選手 → `hand`，否則該格的第一個類別。"""
    kinds = FIELD_KINDS[field]
    if HAND in kinds and is_hand_name(name):
        return HAND
    return kinds[0]


def allowed(field: str, kind: str) -> bool:
    return canonical(kind) in FIELD_KINDS.get(field, ())


def zone_allowed(kind: str, zone_type: str) -> bool:
    rule = _ZONE_TYPES.get(canonical(kind), frozenset())
    return True if rule is None else zone_type in rule


def zonable(kind: str) -> bool:
    return _ZONE_TYPES.get(canonical(kind), frozenset()) != frozenset()


def is_hand_name(name: str) -> bool:
    s = _SPACES.sub(" ", unicodedata.normalize("NFKC", name or "")).strip().casefold()
    return s in _HAND_NAMES


def uses_fixture(kind: str | None, role: str, seq: str) -> bool:
    """零件在這個角色是不是「已在產品上」（ADR-043 D2）：除了 GM 的目標物（去拿它）以外都是，座標用治具區。"""
    return canonical(kind or "") == PART and not (role == "object" and seq != "CM")
