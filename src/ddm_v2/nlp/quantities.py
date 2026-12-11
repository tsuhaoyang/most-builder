"""WI 數值／數量抽取（距離、中文數量）。

規則（spec §6.2）：保留原始單位與原值；cm 正規化值另存，band/ladder 留給 engine。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

UNIT_TO_CM: dict[str, float] = {
    "cm": 1.0,
    "公分": 1.0,
    "mm": 0.1,
    "毫米": 0.1,
    "吋": 2.54,
    "英寸": 2.54,
    "inch": 2.54,
}

ZH_NUM: dict[str, int] = {
    "一": 1,
    "兩": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_DIST_RE = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>cm|公分|mm|毫米|吋|英寸|inch)",
    re.IGNORECASE,
)
_COUNT_RE = re.compile(
    r"(?P<zh>[一二兩二三四五六七八九十])\s*(?P<unit>顆|件|個|次)"
    r"|(?P<num>\d+)\s*(?P<unit2>顆|件|個|次)"
    r"|(?:[x×*]\s*(?P<xnum>\d+))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ExtractedQuantity:
    value: float
    unit: str
    normalized_cm: float | None
    start: int
    end: int
    text: str
    kind: str  # "distance" | "count"


def extract_distances(norm: str) -> list[ExtractedQuantity]:
    out: list[ExtractedQuantity] = []
    for m in _DIST_RE.finditer(norm):
        raw = float(m.group("value"))
        unit = m.group("unit").lower()
        # 公分／毫米保持原字；ascii unit 已小寫
        unit_key = m.group("unit")
        factor = UNIT_TO_CM.get(unit, UNIT_TO_CM.get(unit_key, 1.0))
        out.append(
            ExtractedQuantity(
                value=raw,
                unit=unit_key,
                normalized_cm=raw * factor,
                start=m.start(),
                end=m.end(),
                text=m.group(0),
                kind="distance",
            )
        )
    return out


def extract_counts(norm: str) -> list[ExtractedQuantity]:
    out: list[ExtractedQuantity] = []
    for m in _COUNT_RE.finditer(norm):
        if m.group("zh"):
            value = float(ZH_NUM[m.group("zh")])
            unit = m.group("unit")
        elif m.group("num"):
            value = float(m.group("num"))
            unit = m.group("unit2")
        else:
            value = float(m.group("xnum"))
            unit = "count"
        out.append(
            ExtractedQuantity(
                value=value,
                unit=unit,
                normalized_cm=None,
                start=m.start(),
                end=m.end(),
                text=m.group(0),
                kind="count",
            )
        )
    return out


# ════════ 件數（Excel 數量權威用；BL-ENG-29）════════
# `extract_counts` 只認 顆／件／個／次／xN、中文數字只吃一個字，它的產出會進編譯器的證據判讀（policies），
# 改它的語意屬另一票。Excel 數量的歸屬判斷（ADR-037 D6）另用這支較寬的抽取：
# - 量詞：顆 件 個 次 條 支 片 根 組 套 台 只 枚 粒 張 塊 盒 包 對 雙 pcs／pc／pieces／piece／ea；
# - 中文數字 1–99（十六、二十、二十四、兩）；
# - 英文：「16 DIMMs」（數字＋複數名詞，名詞本身就是被數的物件）、「3 times」（重複次數）、「x16」。
# 排除：「第一台」（序數）、「一組裝」（動詞「組裝」）、距離單位（cm、mm…由 extract_distances 處理）。

_ITEM_UNITS = "顆|件|個|次|條|支|片|根|組|套|台|只|枚|粒|張|塊|盒|包|對|雙"
_ZH_NUM_CHARS = "一二兩三四五六七八九十百"
# 數字前不能緊接數字、序數「第」或小數點：每段數字只從頭起算一次（「第十六台」不會從「六」重新起頭，也避免 O(n²) 掃描）
_ITEM_ZH_RE = re.compile(
    rf"(?<![第\d.{_ZH_NUM_CHARS}])(?P<num>\d+|[{_ZH_NUM_CHARS}]+)\s*(?P<unit>{_ITEM_UNITS})(?!裝|合|件)"
)
# 只排除 ASCII 字母數字（中文緊貼數字的「插入16 DIMMs」要認得；Python 的 \w 含中文）
_ITEM_EN_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<num>\d+)\s*(?P<unit>pcs|pc|pieces|piece|ea|times|time)\b"
    r"|(?<![A-Za-z0-9_.])(?P<num2>\d+)\s+(?P<noun>[A-Za-z][A-Za-z-]*s)\b"
    r"|(?<![A-Za-z0-9_])[x×]\s*(?P<xnum>\d+)(?![\d.])",
    re.IGNORECASE,
)
_EN_NOT_NOUNS = frozenset({
    "cms", "mms", "inches", "seconds", "secs", "mins", "minutes", "hours", "degrees", "steps",
    "grams", "kgs", "lbs", "gs", "ms", "hands", "times", "newtons", "volts", "watts",
})
_ZH_DIGIT = {ch: n for ch, n in ZH_NUM.items() if n < 10}


def zh_to_int(token: str) -> int | None:
    """「六」「十」「十六」「二十」「二十五」「兩」→ int（1–99）；其他（「一二三」、含「百」）→ None。"""
    if "百" in token:
        return None  # 三位數以上不猜：交給呼叫端的保守偵測（規則 4）
    if "十" not in token:
        return _ZH_DIGIT.get(token)
    head, _, tail = token.partition("十")
    if "十" in tail:
        return None
    h = 1 if head == "" else _ZH_DIGIT.get(head)
    t = 0 if tail == "" else _ZH_DIGIT.get(tail)
    if h is None or t is None:
        return None
    return h * 10 + t


def extract_item_counts(norm: str) -> list[ExtractedQuantity]:
    """句中的件數與重複次數。`unit` 值域：中文量詞原字（`_ITEM_UNITS`）、英文件數 `pcs`、重複次數 `次`、xN `count`
    （下游 `_REPEAT_UNITS = {次, count}` 依此判斷重複次數）。
    英文「數字＋複數名詞」的 span 只到數字為止（名詞就是被數的物件，留給呼叫端比對）。"""
    out: list[ExtractedQuantity] = []
    for m in _ITEM_ZH_RE.finditer(norm):
        raw = m.group("num")
        value = int(raw) if raw.isdigit() else zh_to_int(raw)
        if value is None or value <= 0:
            continue
        out.append(ExtractedQuantity(float(value), m.group("unit"), None, m.start(), m.end(), m.group(0), "count"))
    for m in _ITEM_EN_RE.finditer(norm):
        if m.group("num"):
            unit = m.group("unit").lower()
            u = "次" if unit in ("times", "time") else "pcs"
            out.append(ExtractedQuantity(float(m.group("num")), u, None, m.start(), m.end(), m.group(0), "count"))
        elif m.group("num2"):
            if m.group("noun").lower() in _EN_NOT_NOUNS:
                continue
            end = m.start("num2") + len(m.group("num2"))
            out.append(ExtractedQuantity(float(m.group("num2")), "pcs", None, m.start(), end, m.group(0), "count"))
        else:
            out.append(ExtractedQuantity(float(m.group("xnum")), "count", None, m.start(), m.end(), m.group(0), "count"))
    out.sort(key=lambda q: q.start)
    return out
