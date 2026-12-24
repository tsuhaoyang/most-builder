"""工序關係（明確前置圖）契約（ADR-046）。

形狀刻意用 id（wi_row_id）而不是序號：使用者在圖上拉線，線連的是動作，不是第幾排。
group／atomic 的 key 格式與編號範圍（1..8999）不在這裡驗，由服務層驗並回具名錯誤碼（PRECEDENCE_GROUP_INVALID）。
"""
from __future__ import annotations

import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PrecedenceModeOut = Literal["level", "explicit"]

# 畫面位置的上限：避免把這個欄位當成任意 JSON 倉庫
MAX_LAYOUT_CARDS = 5000
MAX_CARD_KEY_LEN = 100
MAX_COORD = 1_000_000.0

# PUT 的規模上限（防止一個請求塞爆記憶體／資料庫）；key 最長 `wcub8999`＝8 字，留到 12
MAX_EDGES = 50_000
MAX_GROUPS = 9_000
MAX_MEMBERS = 5_000
MAX_KEY_LEN = 12
MAX_REVISION_NO = 2_147_483_647  # int4 上限；超過會在資料庫層炸 500

# 卡片 key：group／atomic 編號 1..9999（服務層再限 1..8999），或單一動作 `row:<uuid>`
_CARD_KEY_RE = re.compile(
    r"(?:(?:cub|wcub)[0-9]{1,4}|row:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


class PrecedenceEdge(BaseModel):
    """`wi_row_id` 要等 `pred_wi_row_id` 做完才能做。"""

    wi_row_id: uuid.UUID
    pred_wi_row_id: uuid.UUID


class PrecedenceGroup(BaseModel):
    """group＝cub（同站）。key 形如 `cub3`。"""

    key: str = Field(max_length=MAX_KEY_LEN)
    members: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_MEMBERS)


class PrecedenceAtomic(BaseModel):
    """atomic group＝wcub（同一個人一口氣做完）。key 形如 `wcub2`；成員必須都在 `group` 裡。

    `group` 在讀取時可為 null：level 模式推導時，成員不在任何 cub 內（或跨 cub）就沒有可歸屬的 group，
    存檔會被擋（ATOMIC_CROSS_GROUP），使用者必須先把它放進一個 group。
    """

    key: str = Field(max_length=MAX_KEY_LEN)
    group: str | None = Field(default=None, max_length=MAX_KEY_LEN)
    members: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_MEMBERS)
    # 讀取時的提示：成員分散在不同 cub（或部分不在任何 cub）。僅輸出用；PUT 時忽略
    mixed_groups: bool = False


class CardPos(BaseModel):
    x: float = Field(ge=-MAX_COORD, le=MAX_COORD)
    y: float = Field(ge=-MAX_COORD, le=MAX_COORD)


class PrecedenceLayout(BaseModel):
    """畫面位置。卡片 key：`cubN`（group）、`wcubN`（atomic）、`row:<wi_row_id>`（沒有 group 的單一動作）。"""

    cards: dict[str, CardPos] = Field(default_factory=dict, max_length=MAX_LAYOUT_CARDS)

    @field_validator("cards")
    @classmethod
    def _key_length(cls, v: dict[str, CardPos]) -> dict[str, CardPos]:
        too_long = [k[:20] for k in v if len(k) > MAX_CARD_KEY_LEN]
        if too_long:
            raise ValueError(f"卡片 key 超過 {MAX_CARD_KEY_LEN} 字：{too_long[:3]}")
        bad = [k[:20] for k in v if _CARD_KEY_RE.fullmatch(k) is None]
        if bad:
            raise ValueError(f"卡片 key 格式不對（只接受 cubN、wcubN、row:<id>）：{bad[:3]}")
        return v


class PrecedenceOut(BaseModel):
    mode: PrecedenceModeOut
    edges: list[PrecedenceEdge]
    groups: list[PrecedenceGroup]
    atomics: list[PrecedenceAtomic]
    layout: PrecedenceLayout | None = None
    revision_no: int
    # level 模式推導邊失敗時（例如 level 有錯）填 LB 投影錯誤碼，此時 edges 為空；其餘情況為 null
    derive_issue: str | None = None


class PrecedencePut(BaseModel):
    """整份取代。`expected_revision_no` 是讀到的 `revision_no`；不符回 409 WORKSHEET_REVISION_CONFLICT。"""

    expected_revision_no: int = Field(ge=1, le=MAX_REVISION_NO)
    edges: list[PrecedenceEdge] = Field(default_factory=list, max_length=MAX_EDGES)
    groups: list[PrecedenceGroup] = Field(default_factory=list, max_length=MAX_GROUPS)
    atomics: list[PrecedenceAtomic] = Field(default_factory=list, max_length=MAX_GROUPS)


class PrecedenceLayoutPut(BaseModel):
    layout: PrecedenceLayout


class PrecedenceLayoutOut(BaseModel):
    layout: PrecedenceLayout
