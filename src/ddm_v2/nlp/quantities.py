"""WI 數值／數量抽取（距離、中文數量）。

規則（spec §6.2）：保留原始單位與原值；cm 正規化值另存，band/ladder 留給 engine。
"""
from __future__ import annotations

import re
import unicodedata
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


# ════════ 句中的「一次拿 N 個」「用 X 鎖 N 顆」（ADR-049 A3）════════
# 三分法裡 (c) 物件數量、(b) 同一次拿住動作重複，都不是「這一句做幾次」。這裡只**辨識句型**，不判斷怎麼套用：
# - `detect_object_count`：句子明確寫「一次拿 N 個」→ 物件數量（不乘工時、不是 frequency）；
# - `detect_repeat_screws`：句子寫「用起子鎖 N 顆」且句中有工具詞 → 可能是「拿一次工具、鎖附重複 N 次」（只是建議）。
# 寧可漏不可誤：只認明確句型；「Install 12 DIMMs」「Tighten K2X screws」（沒寫數量或沒有工具詞）都不算。

_EN_NUM = r"(?:\d{1,3}|two|three|four|five|six|seven|eight|nine|ten)"
_ZH_N = r"(?:\d{1,3}|[一二兩两三四五六七八九十]{1,3})"
_ZH_PIECE = r"(?:顆|个|個|件|支|片|根|條|组|組|套|只|枚|粒|張|塊|盒|包|pcs|pc)"
_EN_WORD_NUM = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
# 數字後面接的不是「被數的物件」（距離、時間、動作次數…）
_NOT_OBJECT = frozenset({
    "cm", "mm", "inch", "inches", "second", "seconds", "sec", "secs", "step", "steps", "time", "times", "minute",
    "minutes", "min", "hour", "hours", "degree", "degrees", "turn", "turns", "rotation", "rotations", "x",
})
MIN_HINT_COUNT, MAX_HINT_COUNT = 2, 99

_EN_W = r"[A-Za-z][\w.-]*"
# 只認句子明確寫「一次」的標記（at once／at a time／in one go／一次／同時）；單純「Pick up 6 labels」不算
_OBJ_EN_ONCE = re.compile(
    rf"(?<![\w.-])(?P<n>{_EN_NUM})\s+(?:(?P<noun>{_EN_W})\s+(?:{_EN_W}\s+)?)?"
    r"(?:at once|at a time|in one go|in one grasp)\b",
    re.IGNORECASE,
)
# 「simultaneously」本身不一定是拿取：同一句要有拿取動詞才算
_OBJ_EN_SIMUL = re.compile(
    rf"(?<![\w.-])(?P<n>{_EN_NUM})\s+(?:(?P<noun>{_EN_W})\s+(?:{_EN_W}\s+)?)?simultaneously\b", re.IGNORECASE,
)
_PICK_EN_VERB = re.compile(r"(?<![\w-])(?:pick(?:s|ing|ed)?(?:\s+up)?|take|takes|taking|grab|grabs|grabbing|grasp|get|gets)(?![\w-])",
                           re.IGNORECASE)
_ZH_PICK = r"(?:拿取|拿起|拿|取出|取起|取|抓取|抓起|抓|夾取|夾起|夾|吸取|吸起)"
_ZH_ONCE = r"(?:一次|同時|同时)"
_OBJ_ZH_A = re.compile(rf"{_ZH_ONCE}\s*(?:先)?{_ZH_PICK}\s*(?P<n>{_ZH_N})\s*(?P<noun>{_ZH_PIECE})", re.IGNORECASE)
_OBJ_ZH_B = re.compile(rf"(?P<n>{_ZH_N})\s*(?P<noun>{_ZH_PIECE})\s*{_ZH_ONCE}\s*{_ZH_PICK}", re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"\.(?!\d)|[;,，。；]")

_LOCK_EN_VERB = r"(?:tighten(?:ing)?|fasten(?:ing)?|secure|screw(?:ing)?|lock(?:ing)?|drive|torque)"
_REPEAT_EN_A = re.compile(  # 動詞到數字、數字到 screws 之間各最多 2 個詞
    rf"(?<![\w-]){_LOCK_EN_VERB}\b(?:\s+[\w.-]+){{0,2}}?\s+(?<![\w.-])(?P<n>{_EN_NUM})\s+(?:[\w.-]+\s+){{0,2}}?"
    r"(?:screws?|bolts?|nuts?|fasteners?)\b",
    re.IGNORECASE,
)
_REPEAT_EN_B = re.compile(
    rf"(?<![\w-]){_LOCK_EN_VERB}\b[^.;,，。；\n]{{0,60}}?(?:screws?|bolts?|nuts?)\s*[x×*]\s*(?P<n>\d{{1,3}})(?![\d.])",
    re.IGNORECASE,
)
_REPEAT_ZH = re.compile(
    rf"(?:鎖附|鎖緊|鎖上|鎖|拴緊|旋緊)\s*(?P<n>{_ZH_N})\s*(?:顆|个|個|支|粒|根|pcs|pc)", re.IGNORECASE
)
_TOOL_EN = re.compile(
    r"(?<![\w-])(?:screw ?drivers?|electric (?:screw)?drivers?|power (?:screw)?drivers?|nut ?drivers?|"
    r"torque (?:screw)?drivers?|(?:electric |power )?drill)(?![\w-])",
    re.IGNORECASE,
)
_TOOL_ZH = re.compile(r"起子|電批|电批|螺絲刀|螺丝刀|鉆子|鑽子|電鑽|电钻")


@dataclass(frozen=True)
class CountHint:
    """句型辨識結果。`n`：句中寫的數量；`evidence`：命中的原文片段（給審核畫面顯示）。"""

    n: int
    evidence: str
    tool: str | None = None


def _hint_n(raw: str) -> int | None:
    token = raw.strip().lower()
    n = int(token) if token.isdigit() else _EN_WORD_NUM.get(token)
    if n is None:
        n = zh_to_int(token.replace("两", "兩"))
    return n if n is not None and MIN_HINT_COUNT <= n <= MAX_HINT_COUNT else None


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


def detect_object_count(text: str) -> CountHint | None:
    """「一次拿 N 個」：只認句子明確寫「一次」的標記（N … at once／at a time／in one go、一次拿 N 個、同時取 N 顆、
    N 顆一次拿）；「simultaneously」同句要有拿取動詞。單純「Pick up 6 labels」不算。N 為 2–99；
    數字後面是距離、時間、動作次數（cm、seconds、steps、times）的不算（所有句型）。多個命中時取最前面的一個。"""
    norm = _norm_text(text)
    hits: list[tuple[int, CountHint]] = []

    def add(m: re.Match[str]) -> None:
        n = _hint_n(m.group("n"))
        noun = (m.groupdict().get("noun") or "").lower()
        if n is not None and noun not in _NOT_OBJECT:
            hits.append((m.start(), CountHint(n, m.group(0))))

    for rx in (_OBJ_EN_ONCE, _OBJ_ZH_A, _OBJ_ZH_B):
        for m in rx.finditer(norm):
            add(m)
    offset = 0
    for sentence in re.split(r"([.;。；](?!\d))", norm):  # 保留分隔符，才算得出原位置
        if _PICK_EN_VERB.search(sentence):
            for m in _OBJ_EN_SIMUL.finditer(sentence):
                n = _hint_n(m.group("n"))
                if n is not None and (m.group("noun") or "").lower() not in _NOT_OBJECT:
                    hits.append((offset + m.start(), CountHint(n, m.group(0))))
        offset += len(sentence)
    return min(hits, key=lambda h: h[0])[1] if hits else None


def tool_word(text: str) -> str | None:
    """句中的工具詞（起子、電批、screwdriver…）；沒有回 None。"""
    norm = _norm_text(text)
    m = _TOOL_EN.search(norm) or _TOOL_ZH.search(norm)
    return m.group(0) if m else None


def detect_repeat_screws(text: str, *, tool_in_plan: bool = False) -> CountHint | None:
    """「用 X 鎖 N 顆」：句中有鎖附動詞＋N 顆螺絲（或 screws x N），**而且**工具詞與鎖附片段在同一子句
    （以 `. ; , ，。；` 切分；例：『Pick up the screwdriver, tighten 8 screws』不算）。
    沒有工具詞回 None：沒拿工具就沒有「同一次拿住」可重複（例：『Tighten K2X screws』）。
    `tool_in_plan`：拆解結果有動作帶工具物件（句子沒寫工具詞時的依據，不限子句）。"""
    norm = _norm_text(text)
    hits: list[tuple[int, CountHint]] = []
    pos = 0
    for clause in _CLAUSE_SPLIT.split(norm):
        start = norm.find(clause, pos)
        pos = start + len(clause)
        tool = tool_word(clause) or ("tool" if tool_in_plan else None)
        if tool is None:
            continue
        for rx in (_REPEAT_EN_A, _REPEAT_EN_B, _REPEAT_ZH):
            for m in rx.finditer(clause):
                n = _hint_n(m.group("n"))
                if n is not None:
                    hits.append((start + m.start(), CountHint(n, m.group(0), tool)))
    return min(hits, key=lambda h: h[0])[1] if hits else None
