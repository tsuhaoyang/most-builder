"""WI 數值／數量抽取（距離、中文數量）。

規則（spec §6.2）：保留原始單位與原值；cm 正規化值另存，band/ladder 留給 engine。
"""
from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace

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
# 這裡只**辨識句型**，不判斷怎麼套用（判斷在 `services/v2/object_count_plan.py`）：
# - `object_counts`：句子明確寫「一次拿 N 個」→ 標準 WI 一次只能拿一個，這一句可能要做 N 次（2026-12-31 裁決）；
#   寫「不可一次拿 N 個」的不算；寫了數量但讀不出是幾個的（一打、4~6 個、超過 99）n＝0；
# - `lock_counts`：「鎖 N 顆」；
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
_NOT_A_COUNT = r"(?!\s*(?:cm|mm|inch|sec|step|deg|公分|毫米|吋|秒|度|[號号]))"  # 數字後面不是單位或「號」
MAX_HITS = 20  # 一句最多看幾個命中；不只一個就當作不確定，再多沒有意義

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
PICK_VERB = rf"(?:{_ZH_PICK}用?|{_PICK_EN_VERB.pattern})"  # 拿取動詞（樣式字串；給別的模組組句型用）
_ZH_ONCE = r"(?:一次|同時|同时)"
_OBJ_ZH_A = re.compile(rf"{_ZH_ONCE}\s*(?:先)?{_ZH_PICK}\s*(?P<n>{_ZH_N})\s*(?P<noun>{_ZH_PIECE})", re.IGNORECASE)
_OBJ_ZH_B = re.compile(rf"(?P<n>{_ZH_N})\s*(?P<noun>{_ZH_PIECE})\s*{_ZH_ONCE}\s*{_ZH_PICK}", re.IGNORECASE)
# 「一次拿螺絲 4 顆」：名稱在數量前。名稱裡不能有放、到、從…，否則數到的是別的東西（孔、治具）
_OBJ_ZH_C = re.compile(
    rf"{_ZH_ONCE}\s*(?:先)?{_ZH_PICK}\s*(?P<name>(?:M\d+(?:\.\d+)?\s*)?(?![起取出一二兩两三四五六七八九十])[^\s\d,，。．.；;、第放到至從从並并後后]{{1,12}}?)"
    rf"\s*(?P<n>{_ZH_N})\s*(?P<noun>{_ZH_PIECE})", re.IGNORECASE)
_ONCE_EN = re.compile(r"\b(?:at once|at a time|in one go|in one grasp|simultaneously)\b", re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"\.(?!\d)|[;,，。；]")

_LOCK_EN_VERB = r"(?:tighten(?:ing)?|fasten(?:ing)?|secure|screw(?:ing)?|lock(?:ing)?|drive|torque)"
# 鎖附動詞（樣式字串；同上）。單獨的 screw 多半是名詞（the screws），不算
LOCK_VERB = (r"(?:鎖|拴緊|旋緊|(?<![\w-])(?:tighten(?:ing)?|fasten(?:ing)?|secure|screwing|screw (?:in|on|down)|lock(?:ing)?|drive|torque)\b)")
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
# 「鎖附螺絲 8 顆」「鎖附螺絲 x 8」「鎖附螺絲於物件上*8次」：名稱在數量前（只給 `lock_counts` 用）。
# 寫了位置就要有 x、*：「鎖附螺絲於治具 4 個孔」數的是孔
_LOCK_UNIT = r"(?:次|顆|个|個|支|粒|根|pcs|pc)"
_LOCK_NAMED = (r"(?:鎖附|鎖緊|鎖上(?!蓋)|鎖|拴緊|旋緊)\s*(?P<name>(?:M\d+(?:\.\d+)?(?:[x×*]\d+)?\s*)?"
               r"(?![附緊])(?:[^\s\d,，。．.;；、:：!！?？*×第於在到至拿取抓夾放並并後后]|[後后](?=[蓋殼板罩側方])){1,12}?)\s*")  # 後蓋、後板是名稱
_REPEAT_ZH_C = re.compile(
    _LOCK_NAMED + r"(?:(?:[於在到至][^\d,，。．.;；、*×]{1,12})?(?P<star>[x×*])\s*)?"
    rf"(?P<n>{_ZH_N})(?(star)(?![\d.x×*]){_NOT_A_COUNT}(?:\s*{_LOCK_UNIT})?|\s*{_LOCK_UNIT})", re.IGNORECASE)
# 寫了位置、沒有 x、*，但單位是「次」也算：「鎖附螺絲到機殼 8 次」。位置和數量中間還有別的動作（並按壓、後檢查），
# 或寫「第」「每」時，說的不一定是鎖附幾次：n＝0，請人確認
_REPEAT_ZH_AT = re.compile(_LOCK_NAMED + rf"(?P<at>[於在到至][^\d,，。．.;；、*×]{{1,12}}?)\s*(?P<n>{_ZH_N})\s*次(?!品)", re.IGNORECASE)
_OTHER_ACT = re.compile(
    r"第|每\s*$|並|并|然後|之後|[後后](?![蓋殼板罩側方])|再|檢查(?![蓋孔口窗])|確認|清潔|旋轉(?![軸座盤])|轉動|量測|對準|測試(?![治板座機點區台])"
    r"|壓(?![板條克縮])|[按擦敲貼](?![板鍵條鈕片紙])|轉(?![軸盤接子])|推(?![桿車])|拉(?![桿手])|插(?![座槽頭銷件])")
_TOOL_EN = re.compile(
    r"(?<![\w-])(?:screw ?drivers?|electric (?:screw)?drivers?|power (?:screw)?drivers?|nut ?drivers?|"
    r"torque (?:screw)?drivers?|(?:electric |power )?drill)(?![\w-])",
    re.IGNORECASE,
)
_TOOL_ZH = re.compile(r"起子|電批|电批|螺絲刀|螺丝刀|鉆子|鑽子|電鑽|电钻")


# 名稱本身就是工具：工具詞在結尾，後面只能是「組」、括號、編號或型號（起子(大)、電批T10）。電批頭、起子套筒、drill jig 是零件
_NAMES_A_TOOL = re.compile(
    r"(?:起子機?|電批|电批|螺絲刀|螺丝刀|鉆子|鑽子|電鑽|电钻|(?<!附)(?:扳手|板手)|鑷子|镊子|(?<![卡車车])(?:鉗子?|钳子?)|掃描[槍器]|扫描[枪器]|烙鐵|烙铁|剪刀|吸筆|吸笔"
    r"|(?<![a-z])(?:screw ?drivers?|(?:electric|power|nut|torque) ?drivers?|(?<!wire )drills?|wrench(?:e?s?)|tweezers?|pliers?"
    r"|(?<!fingerprint )scanners?|soldering irons?))"
    r"\s*[組组]?\s*(?:\([^()]*\))?\s*(?:[#-]?\s*(?:[a-z]{0,2}\d+[a-z]?|[a-z])\s*[號号]?)?$", re.IGNORECASE)


def names_a_tool(name: str) -> bool:
    """物件名稱是不是一把工具（給 Excel 規則 2 判斷「拿工具」用；比 `tool_word` 多幾種工具，但只看結尾）。"""
    return _NAMES_A_TOOL.search(_norm_text(name)) is not None


@dataclass(frozen=True)
class CountHint:
    """句型辨識結果。`n`：句中寫的數量；`evidence`：命中的原文片段（給審核畫面顯示）。"""

    n: int
    evidence: str
    tool: str | None = None
    # `object_counts`、`lock_counts` 專用：片段在文字裡的位置，與片段裡的名詞（「8 screws at once」的 screws、「一次拿螺絲 4 顆」的螺絲）
    start: int = 0
    end: int = 0
    noun: str = ""
    between: str = ""  # 動詞和數量中間的文字（「鎖附螺絲於物件上*8次」的「螺絲於物件上」）：片段裡還要另外看懂的部分


def _hint_n(raw: str) -> int | None:
    token = raw.strip().lower()
    n = int(token) if token.isdigit() else _EN_WORD_NUM.get(token)
    if n is None:
        n = zh_to_int(token.replace("两", "兩"))
    return n if n is not None and MIN_HINT_COUNT <= n <= MAX_HINT_COUNT else None


def _norm_text(text: str) -> str:
    return re.sub(r"第\s+(?=\d)", "第", re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip())


# 否定只認明確的詞，而且要緊接在數量片語前（英文中間可以隔拿取動詞）；「禁止區」「不良品」「不同」不是否定
_NEGATED = re.compile(
    r"(?:不可以?|不能|不得|不要|不[應应][該该]?|不宜|不准|不[許许]|不允[許许]|勿|[嚴严]?禁止|[嚴严]禁)\s*$"
    rf"|\b(?:(?:do|does|must|should|can|may) ?not|(?:do|does|must|should|ca)n['’]t|never)\s+(?:{_PICK_EN_VERB.pattern}\s+(?:the\s+)?)?$",
    re.IGNORECASE)
_CLAUSE = re.compile(r"(?:[^，,。．；;、\n.]|\.(?=\d))+")

# 句子寫了「一次拿」和某個數量，但上面的句型讀不出是幾個：只用來提醒，不猜數字。明寫「一次拿一個」的不算
_PICK_ONCE_ZH = re.compile(rf"{_ZH_ONCE}\s*(?:先)?{_ZH_PICK}(?!\s*[起取出]?\s*(?:1|一)\s*{_ZH_PIECE})", re.IGNORECASE)
_SOME_ZH = re.compile(  # 中文數字前不能緊接中文數字：每段只從頭起算一次，否則長句是平方級
    rf"(?<![A-Za-z\d.第])(?:[2-9](?!\d)|\d{{2,}}){_NOT_A_COUNT}|(?<![第二兩两三四五六七八九十百千])[二兩两三四五六七八九十百千]+\s*(?:{_ZH_PIECE}|[~～至到打對对雙双把排串])"
    rf"|一\s*[打對对雙双把些排串]|[幾几數数多]\s*{_ZH_PIECE}|半打|全部|所有", re.IGNORECASE)
_ONE_EN = re.compile(rf"\b(?:one|1)\b(?!\s+(?:pair|dozen|couple))(?:\s+[\w-]+){{0,3}}\s+(?:{_ONCE_EN.pattern})", re.IGNORECASE)
_SOME_EN = re.compile(
    rf"(?<![\w.-])(?:[2-9]|\d{{2,}})(?!\w){_NOT_A_COUNT}|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|pair|couple|"
    r"dozen|several|few|multiple|many|both|all)\b", re.IGNORECASE)


# 名稱說的是好幾個（數量、範圍、全部、其餘），或看不出是一個。DIMM2、M3x8、DDR5、第一治具、十字起子、六角螺絲不算
_ORDINARY_NUMERAL = re.compile(r"第[一二三四五六七八九十]+(?![一二三四五六七八九十\d、~～\-到至])|[十一]字|六角(?=螺|起子|扳|頭|套)")
_MANY_ZH = re.compile(
    rf"[{_ZH_NUM_CHARS.replace('一', '')}两千每各共再雙双多幾几~～、和與与及跟至到&+/,，]|(?<!安)全|若干|複數|陣列|群|逐|重[複覆]|總|其[餘他它]|剩[餘下]|左右|上下|前後|半[數打排盒箱]|整[排組列盤箱盒批套]")
_MANY_EN = re.compile(
    r"(?<![a-z\d.])\d|(?<![a-z\d])[x×*]\s*\d|[a-z]\d+\s*-\s*[a-z]\d|\b(?:and|or|to|each|every|total|again|repeat|remaining|remainder|others?|rest|"
    r"half|dual|double|twin|triple|quad|another|various?|through|thru|rows? of|hundred|\w+teen)\b", re.IGNORECASE)


def says_how_many(name: str) -> bool:
    """名稱裡有數量、範圍、全部或其餘這類字：和句子用同一套數量詞，另加名稱才會遇到的寫法。"""
    name = _ORDINARY_NUMERAL.sub(" ", _norm_text(name))
    return any(rx.search(name) for rx in (_SOME_ZH, _SOME_EN, _MANY_ZH, _MANY_EN))


def _unreadable(clause: str) -> bool:
    if (m := _PICK_ONCE_ZH.search(clause)) is not None:
        return _NEGATED.search(clause[: m.start()]) is None and _SOME_ZH.search(clause) is not None
    verb = _PICK_EN_VERB.search(clause)
    return (verb is not None and _ONCE_EN.search(clause) is not None and _NEGATED.search(clause[: verb.start()]) is None
            and _ONE_EN.search(clause) is None and _SOME_EN.search(clause) is not None)


def _noun(m: re.Match[str]) -> str:
    if "name" in m.re.groupindex:
        return m.group("name").strip()
    if m.re in (_OBJ_EN_ONCE, _OBJ_EN_SIMUL, _REPEAT_EN_A):
        return _ONCE_EN.split(m.string[m.end("n"): m.end()])[0].strip()
    return ""


def _count_hits(norm: str, matches: Iterable[tuple[re.Match[str], int]]) -> tuple[list[CountHint], list[int]]:
    """（比對結果, 位移）→（沒被否定的命中，依出現順序, 被否定的位置）；同一個數字只算一次。"""
    hits: dict[int, CountHint] = {}
    denied = []
    for m, at in matches:
        if len(hits) >= MAX_HITS:
            break
        n, start = _hint_n(m.group("n")), at + m.start()
        if n is None or (m.groupdict().get("noun") or "").lower() in _NOT_OBJECT:
            continue
        if _NEGATED.search(norm[:start]):
            denied.append(start)
            continue
        hits.setdefault(at + m.start("n"), CountHint(n, m.group(0), start=start, end=at + m.end(), noun=_noun(m),
                                                      between=m.string[m.start("name"): m.start("star" if m.groupdict().get("star") else "n")] if m.re in (_REPEAT_ZH_C, _REPEAT_ZH_AT) else ""))
    return [hits[k] for k in sorted(hits)], denied


def object_counts(text: str) -> list[CountHint]:
    """「一次拿 N 個」：只認句子明確寫「一次」的標記（N … at once／at a time／in one go、一次拿 N 個、同時取 N 顆、
    N 顆一次拿、一次拿螺絲 N 顆）；「simultaneously」同句要有拿取動詞。單純「Pick up 6 labels」不算。N 為 2–99；
    數字後面是距離、時間、動作次數（cm、seconds、steps、times）的不算（所有句型）；否定句（不可一次拿 N 個）不算。
    寫了數量但讀不出是幾個（一打、a pair of、4~6 個、100 個…）：n＝0，片段是那個子句。"""
    norm = _norm_text(text)
    found = [(m, 0) for rx in (_OBJ_EN_ONCE, _OBJ_ZH_A, _OBJ_ZH_B, _OBJ_ZH_C) for m in rx.finditer(norm)]
    offset = 0
    for sentence in re.split(r"([.;。；](?!\d))", norm):  # 保留分隔符，才算得出原位置
        if _PICK_EN_VERB.search(sentence):
            found += [(m, offset) for m in _OBJ_EN_SIMUL.finditer(sentence)]
        offset += len(sentence)
    hits, denied = _count_hits(norm, found)
    read = [h.start for h in hits] + denied
    vague = [CountHint(0, c.group(0).strip()[:40], start=c.start(), end=c.end()) for c in _CLAUSE.finditer(norm)
             if not any(c.start() <= at < c.end() for at in read) and _unreadable(c.group(0))]
    return sorted([*hits, *vague], key=lambda h: h.start)[:MAX_HITS]


_ONE = {"一": 1, "one": 1, "a": 1, "an": 1}
_PLAIN_ZH = re.compile(
    rf"{_ZH_PICK}用?\s*(?P<name>(?:M\d+(?:\.\d+)?\s*)?(?![起取出一二兩两三四五六七八九十])[^\s\d,，。．.;；、第各放到至從从並并後后]{{1,12}}?\s*)?各?\s*"
    rf"(?<![第\d])(?P<n>{_ZH_N})\s*(?:{_ZH_PIECE}|[隻把台對对雙双])", re.IGNORECASE)
_PLAIN_EN = re.compile(rf"{_PICK_EN_VERB.pattern}\s+(?:the\s+)?(?P<n>{_EN_NUM}|one|an?)(?=\s+(?P<unit>{_EN_W}))", re.IGNORECASE)


def plain_picks(text: str) -> list[CountHint]:
    """「拿 N 個」，不管有沒有寫「一次」，N 從 1 起：只用來看雙手是不是各拿一個（`object_count_plan`）。否定句不算。"""
    norm = _norm_text(text)
    out: list[CountHint] = []
    for m in (*_PLAIN_ZH.finditer(norm), *_PLAIN_EN.finditer(norm)):
        raw, unit = m.group("n").lower(), (m.groupdict().get("unit") or "").lower()
        n = _ONE.get(raw) or (1 if raw == "1" else _hint_n(raw))
        if n is not None and unit not in _NOT_OBJECT and not _NEGATED.search(norm[: m.start()]) and len(out) < MAX_HITS:
            out.append(CountHint(n, norm[m.start(): m.end()], start=m.start(), end=m.end(), noun=(m.groupdict().get("name") or "").strip()))
    return out


def lock_counts(text: str) -> list[CountHint]:
    """「鎖 N 顆」（tighten N screws、screws x N、鎖附螺絲 N 顆／x N／*N 次）：不管句子有沒有寫工具；要工具的版本是 `detect_repeat_screws`。
    「鎖附螺絲到機殼並按壓 8 次」看不出是哪個動作的次數：n＝0。"""
    norm = _norm_text(text)
    hits = _count_hits(norm, [(m, 0) for rx in (_REPEAT_EN_A, _REPEAT_EN_B, _REPEAT_ZH, _REPEAT_ZH_C, _REPEAT_ZH_AT)
                              for m in rx.finditer(norm)])[0]
    unsure = {m.start() for m in _REPEAT_ZH_AT.finditer(norm) if _OTHER_ACT.search(m.group("at"))}
    return [replace(h, n=0) if h.start in unsure else h for h in hits]


# ════════ 沒寫「一次」的數量（Howard 2027-01-02 裁決第 2 題）════════
# 「拿 3 個把手」「按壓 3 次」「拿四張標籤」「擦拭 2 次」：只用來請人確認次數，不推測、不自動改。
# 只認「數字＋量詞（或次、下）」；尺寸、時間、編號、名稱的一部分（A3 支架、二次側、三片式）、人數、否定與上限、「每 N 個」都不算。
_NOT_UNIT_ZH = {  # 量詞後面接這些字時是別的詞
    "次": "側|元|數|品|級|加工|料|膠|電池", "個": r"人|月|小時|鐘|工作天|步驟|階段|手指|指頭|體|別|性|手(?![把機套環])", "支": "架|撐|援|臂",
    "條": "碼|件|形", "張": "力", "包": "裝|材|覆", "片": "狀", "台": "面|車|階|座", "臺": "面|車|階|座", "套": "件|筒|管|環|裝", "根": "部|據", "塊": "狀",
    "只": "要|能|有|需|可|手", "組": "裝|合|件|立|長", "對": "準|齊|位|角|接|應|面|著|照", "雙": "手|面|層|頭|色|人", "件": "號|數|組", "粒": "狀|子",
    "盒": "蓋", "顆": "粒", "枚": "舉", "把": "手", "隻": "手", "捲": "料機|軸", "瓶": "蓋|口", "罐": "蓋|口",
    "卷": "料機|軸", "袋": "口", "箱": "蓋|體|門", "份": "量", "遍": "佈|布", "回": "到|去|來|收|原|復|流|彈|路|轉",
    "下": "方|面|層|蓋|壓|料|殼|板|一|個|來|緣|表|降|緊",
}
_STATED_ZH = re.compile(
    rf"(?<![第\d.A-Za-z每{_ZH_NUM_CHARS}])(?P<n>\d{{1,4}}|[{_ZH_NUM_CHARS}]{{1,4}})\s*"
    "(?P<unit>" + "|".join(rf"{u}(?!\s*(?:{no}|式|型|裝(?![入到在上進])))" for u, no in _NOT_UNIT_ZH.items()) + ")")
_TIMES_ZH = frozenset("次下遍回")  # 做幾次；其他量詞是件數
# 「二次」多半是「再一次」或名稱（二次確認、二次側）：只有說完就結束才當次數
_TWICE_ENDS = re.compile(r"\s*(?:$|[^\w\s]|[後並即再])")
_STATED_X = re.compile(r"(?<=[\u4e00-\u9fff])\s*[x×*]\s*(?P<n>\d{1,3})(?![\d.a-z])(?=\s*(?:$|[^\w\s]|次))", re.IGNORECASE)
_STATED_EN_TIMES = re.compile(rf"(?<![\w.-])(?P<n>{_EN_NUM})\s+times?\b|\b(?P<twice>twice)\b", re.IGNORECASE)
# 英文件數：緊接在動詞後（take 4 screws），或明寫 pcs。句子先去掉複數的 s，press 會變成 pres，兩種都認
_STATED_EN = re.compile(
    rf"(?:{_PICK_EN_VERB.pattern}|(?<![\w-])(?:place|return|put|install|insert|press?|push|pull|wipe|clean|attach|apply|remove|fasten|tighten|move|hold|align"
    rf"|check|inspect|scan|peel|stick|open|close|tap))\s+(?:the\s+|all\s+)?(?P<n>{_EN_NUM})\s+(?P<noun>[a-z][\w-]*)"
    rf"|(?<![\w.-])(?P<n2>{_EN_NUM})\s*(?:pcs?|pieces?|ea)\b", re.IGNORECASE)
_NOT_STATED_EN = frozenset({
    *_NOT_OBJECT, "hand", "hands", "finger", "fingers", "people", "person", "persons", "operator", "operators", "pin", "ply", "way", "layer", "port", "bit",
    "core", "wire", "position", "point", "n", "nm", "kg", "kgf", "g", "gram", "grams", "lb", "lbs", "ms", "m", "volt", "volts", "watt", "watts", "newton",
    "newtons", "day", "days", "more", "gb", "tb", "mb", "kb", "v", "kv", "mv", "u", "a", "ma", "w", "kw", "hz", "khz", "mhz", "ghz", "meter", "metre", "foot", "feet",
    "ft", "yard", "phase", "sided", "inche", "psi", "bar", "ohm", "amp", "amps",
})
# 否定、上限、條件：說的不是這一句要做幾次
_NOT_ASKED = re.compile(r"每\s*$|不可|不能|不得|不要|不准|不超過|不足|少於|超過|最多|勿|禁|避免|若|如果|\b(?:not|never|at most|up to|if|every|per)\b|n['’]t\b", re.IGNORECASE)


@dataclass(frozen=True)
class StatedCount:
    """句子寫的數量。`times`：說的是動作次數（3 次、3 下、x3），不是件數；`end`：數量片語的結尾（後面接被數的名稱）。"""

    n: int
    times: bool
    start: int
    end: int


def stated_counts(text: str) -> list[StatedCount]:
    """句中「數字＋量詞」的數量（2 以上），不管有沒有寫「一次」。輸入是已正規化的句子（位置對得回去）。看不懂的不列。"""
    found: dict[int, StatedCount] = {}

    def add(raw: str, times: bool, start: int, end: int) -> None:
        token = raw.lower()
        n = int(token) if token.isdigit() else _EN_WORD_NUM.get(token) or zh_to_int(token)
        clause = max((c.start() for c in _CLAUSE.finditer(text) if c.start() <= start), default=0)
        if n is not None and n >= MIN_HINT_COUNT and not _NOT_ASKED.search(text[clause:start]):
            found.setdefault(start, StatedCount(n, times, start, end))

    for m in itertools.islice(_STATED_ZH.finditer(text), MAX_HITS):
        if m.group("unit") == "次" and m.group("n") == "二" and not _TWICE_ENDS.match(text, m.end()):
            continue
        add(m.group("n"), m.group("unit") in _TIMES_ZH, m.start("n"), m.end())
    for m in itertools.islice(_STATED_X.finditer(text), MAX_HITS):
        add(m.group("n"), True, m.start("n"), m.end())
    for m in itertools.islice(_STATED_EN_TIMES.finditer(text), MAX_HITS):
        add(m.group("n") or "two", True, m.start(), m.end())
    for m in itertools.islice(_STATED_EN.finditer(text), MAX_HITS):
        if m.group("n2"):
            add(m.group("n2"), False, m.start("n2"), m.end())
        elif m.group("noun").lower() not in _NOT_STATED_EN:
            add(m.group("n"), False, m.start("n"), m.end("n"))
    return [found[k] for k in sorted(found)][:MAX_HITS]


# 本身就是名稱、只是和工具詞共用字的：不是切壞的片段
_PART_OF_TOOL = frozenset("頭套架座盒")  # 起子頭、起子套、起子架…：是零件或放工具的地方，不是工具
_REAL_NAMES = frozenset({"螺絲", "批頭", "電批頭", "起子頭"})


def restore_tool_name(name: str, text: str) -> tuple[str | None, bool]:
    """AI 回的名稱是不是原句工具詞被切壞的片段。回（名稱, 是不是切壞的片段）：

    - 工具詞的尾段（「拿起子」→「子」）→ 補回工具詞（「起子」）；
    - 跨到旁邊的字（「子鎖」）、只剩前段、對到兩種工具詞，句中別處也有同一個字（「夾子」的「子」），或工具詞後面接著頭、套、架（「起子頭」是零件）→ （None, True）：不知道是什麼，留空；
    - 句中也有單獨出現的完整名稱、名稱本身就是工具詞或已知的零件（`_REAL_NAMES`）、或句中沒有 → 原樣。"""
    norm, part = _norm_text(text).lower(), _norm_text(name).lower()
    tools = [m for rx in (_TOOL_EN, _TOOL_ZH) for m in rx.finditer(norm)]
    if not part or not tools or part in _REAL_NAMES or any(rx.search(part) for rx in (_TOOL_EN, _TOOL_ZH)):
        return name, False
    whole: set[str] = set()
    broken = alone = False
    for m in re.finditer(f"(?={re.escape(part)})", norm):
        start, end = m.start(), m.start() + len(part)
        tool = next((t for t in tools if t.start() < end and start < t.end()), None)
        if tool is None:
            alone = True
        elif start >= tool.start() and tool.group(0).isascii() and norm[start - 1: start] == " ":
            return name, False  # 英文完整的一個字
        elif end == tool.end() and start > tool.start() and norm[end: end + 1] not in _PART_OF_TOOL:
            whole.add(tool.group(0))
        else:
            broken = True
    if not whole and not broken:
        return name, False
    if alone and len(part) > 1 and not part.startswith(tuple(t.group(0)[-1] for t in tools)):
        return name, False  # 兩個字以上、另外單獨出現過
    if broken or alone or len(whole) > 1:
        return None, True
    return whole.pop(), False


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
