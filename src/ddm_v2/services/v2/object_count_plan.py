"""句子寫了數量（「一次拿 N 個」「鎖 N 顆」）時，同一句的各列要做幾次（ADR-049 2026-12-31、2027-01-01 追記）。純函式，不碰資料庫。

標準 WI 一次只能拿一個。拿、放同一個零件的列用「這一句做幾次」（frequency）；鎖附（X 格 `x_screw_fix`）一律是電動，
只乘鎖附那一格（x4.repeat_count），不看句子有沒有寫工具（D3-024、ADR-049）；拿工具的列不動。句子寫鎖附、AI 卻沒選「鎖附」的那一列（`unchosen_fix`）也當鎖附列：不乘整句，提醒 IE 先選「鎖附」。

- **採用**（`Reading.plan`）是白名單：`_Sentence.adoption` 的條件全部成立才給，任何一條不確定就只提醒。句子要「整句看得懂」：
  除了那一個「一次拿 N 個」，只剩這一句的名稱與 `_KNOWN` 的動詞、連接詞；多出任何字（共 8 顆、重複、每個、4 個孔…）都不給。
- **提醒**（`Reading.notes`）由目前內容推算，不存：拿放、其他動作、鎖附三類各自一次只提醒第一個可能少算的列；
  次數對了、人改過次數，或按過「略過」就換下一列，全部處理完才消失。同一個動作有好幾列時一律請人確認：
  從句子分不出是「N 個各一列」還是「再做一次」。
"""
from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any, Literal

from ddm_v2.nlp.normalization import normalize
from ddm_v2.nlp.quantities import (
    LOCK_VERB,
    MAX_HINT_COUNT,
    PICK_VERB,
    CountHint,
    extract_item_counts,
    lock_counts,
    object_counts,
    plain_picks,
    says_how_many,
    tool_word,
)
from ddm_v2.services.v2 import vocab_kinds as vk

SCREW_FIX_X_CODE = "x_screw_fix"  # 規則集唯一的「鎖附」代碼（X 格）
# Excel 規則 1、2 不把數量預填到鎖附列、拿工具列時，`parse_snapshot.quantity.reason` 的值
SCREW_FIX_REPEAT = "screw_fix_repeat"
TOOL_ROW = "tool_row"
# 句子寫鎖附、這一列卻是「滑出螺絲」而且 X 格沒選動作（`unchosen_fix`）：數量同樣不乘整句
SCREW_FIX_UNCHOSEN = "screw_fix_unchosen"
# 句子數的是工具、AI 剛好回 N 列，但句子也寫了放回：每支一列，或拿、放各一列，分不出來
TOOL_ROWS_UNSURE = "tool_rows_unsure"
_CONTACT_G = frozenset({"g_touch", "g_tap", "g_pat"})  # G 格選了接觸：手碰到，不是拿起來
WITHHELD_FIX = frozenset({SCREW_FIX_REPEAT, SCREW_FIX_UNCHOSEN})

# 提醒的內容。adopt：可以按「採用」；repeat：鎖附那一格重複 N 次；ask：請 IE 確認，不建議數字；
# ask_rows：同上，而且同一個動作有好幾列，每一列都要確認；choose_fix：句子寫鎖附但 X 格沒選「鎖附」；
# ask_tool_rows：同一把工具有 N 列，分不出是每支一列還是拿、放各一列
Advice = Literal["adopt", "repeat", "ask", "ask_rows", "ask_tool_rows", "choose_fix"]
# 為什麼不能採用
BlockReason = Literal["sentence", "both_hands", "other_hand", "object", "row_object", "several_rows", "row_quantity", "excel_differs"]
# 句中的雙手在做什麼：拿這個數量的東西、別的動作、分不清楚
HandsOn = Literal["this", "other", "unsure"]
# 採用時，同一句的其他列為什麼不改
KeepReason = Literal["screw_fix", "tool", "different_object", "unknown_object"]

Canonical = Callable[[uuid.UUID], uuid.UUID]
KindOf = Callable[[uuid.UUID], str | None]


# ── 名稱與句子 ──

_PLURAL = re.compile(r"([a-z]{2,})s\b")
_NOT_A_TOOL = re.compile(r"起子[頭座架盒]")
_BY_HAND = re.compile(
    r"徒手|用手(?!持?[電動])|手動|(?<!動)扳手|(?<![左右雙兩单單扳])手[鎖旋]|\b(?:by|with) (?:hand|finger)s?\b|\bmanually\b"
    r"|\b(?:hand|finger)[- ]?tight", re.IGNORECASE)
_HANDS = re.compile(
    r"[雙兩]手|[雙兩]隻手|左右手|[左右]手?\s*[、和與及跟]\s*[左右]手|每[隻個]?手|(?<![第同])一手|\b(?:both|two|each|left and right|right and left) hand\b", re.IGNORECASE)
_EACH = re.compile(r"各|分別|每|一手|\beach\b", re.IGNORECASE)
# 手在做什麼：拿取以外的動作
_HAND_VERB = re.compile(
    rf"{PICK_VERB}|[握扶托捧按壓推拉搬移放置插貼鎖轉旋撕]|安裝|組裝|對準|對齊"
    r"|\b(?:hold|grip|press|push|pull|move|place|put|install|insert|align|support|carry|lift|turn|rotate|open|close|tighten|fasten|attach)(?:ing)?\b",
    re.IGNORECASE)
_HAND_CLAUSE = re.compile(r"(?:[^,，。;；]|\.(?=\d))+")
# 螺絲規格：M3、M3x8。不是數量
_SPEC = r"(?<![a-z\d.])m\d+(?:\.\d+)?(?:[x×*]\d+(?:\.\d+)?)?(?:mm)?(?![a-z\d.*×])"


def _glue(s: str) -> str:
    """中文旁邊的空白沒有意義：「M3 螺絲」＝「M3螺絲」。"""
    return re.sub(r"\s+(?=[^\x00-\x7f])|(?<=[^\x00-\x7f])\s+", "", s.strip())


def _norm(s: str) -> str:
    """比對用：正規化（同解析：NFKC、繁體、小寫）、換行當標點、去掉英文複數。"""
    return re.sub(r"第\s+(?=\d)", "第", _PLURAL.sub(r"\1", " ".join(normalize(s).replace("\n", "；").split())))


def names_of(texts: Iterable[Any]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(n for t in texts if isinstance(t, str) and (n := _glue(_norm(t)))))


def _bare(name: str) -> str:
    return _glue(re.sub(_SPEC, " ", name))


def is_tool_name(names: Iterable[str]) -> bool:
    return any(tool_word(_NOT_A_TOOL.sub(" ", n)) for n in names)


def by_hand(text: str) -> bool:
    """句子明寫徒手鎖附。產線目前沒有（D3-024），遇到就請 IE 確認，不套用電動的算法。"""
    return _BY_HAND.search(text) is not None


# 看得懂的字：動詞、連接詞、方位、手、工具詞、螺絲規格。不在這裡、也不是這一句名稱的字一律當作看不懂。
# 只收不影響「做幾次」的字；「再、又、每、各、共、重複、次、both、的」這類不可以加進來
_ZH_KNOWN = ("拿取 拿起 拿 取出 取起 取 抓取 抓起 抓 夾取 夾起 夾 放置 放入 放到 放在 放 置於 裝入 裝到 安裝 組裝 插入 插 貼到 貼上 貼 "
             "移動 移至 移到 對準 對齊 對位 鎖附 鎖緊 鎖上 鎖入 鎖 固定 使用 用 從 由 到 至 於 在 並且 並 然後 後 把 將 上 裡 內 "
             "徒手 用手 雙手 電動").split()
_EN_KNOWN = ("pick up take grab grasp get place put insert install align move tighten fasten secure then and the a an to into onto on in "
             "with from using use it them by hand").split()
_WORD = ("(?:" + "|".join(sorted(_ZH_KNOWN, key=len, reverse=True))
         + r"|\b(?:" + "|".join(sorted({_norm(w) for w in _EN_KNOWN}, key=len, reverse=True)) + r")\b)")
_KNOWN = re.compile(f"{_WORD}|{_SPEC}")
_TOOLS = re.compile(r"起子|電批|螺絲刀|\b(?:electric )?screwdriver\b")
# 名稱到這裡真的結束了：句尾、標點，或接著看得懂的動詞、連接詞（不含方位：「治具上螺絲」說的是螺絲）
_NAME_ENDS = re.compile(rf"\s*(?:$|[|,，.。;；:：!！?？]|(?![上裡內]){_WORD})")
# 「兩個把手」「both sides」：可能說的是怎麼拿，不是拿幾個（`_Sentence` 看這一句的物件決定）
_PARTS = re.compile(
    rf"(?<![第\d])(?:\d{{1,3}}|[一二兩三四五六七八九十]{{1,3}})\s*[個隻只]?\s*(把手|手把|提把|握把|角落?|邊|側|端)(?={_NAME_ENDS.pattern}|\s*(?:同時|一次))"
    r"|\b(?:both|all|one|an?|two|three|four|\d+)\s+(side|end|edge|corner|handle)\b"
    r"(?=\s*(?:$|[^\w\s]|(?:and|at|in|to|with|of|from|on|onto|by|then|the|a|an|while|simultaneously)\b))")
_NAME_ENDS_AT = re.compile(rf"[|,，.。;；:：!！?？]|(?![上裡內]){_WORD}")
_AND = r"\s*(?:(?:[,，、;；/&+]|and\b|with\b|和|與|及|跟|並且?)\s*)*(?:(?:the|a|an)\s+)?"


# 「Pick up 2 screws at once」的數量片語從數字開始：緊接在片語前的動詞是它自己的
_OWN_VERB = re.compile(rf"{PICK_VERB}\s*(?:the\s+)?\|")


def _alt(names: Iterable[str]) -> str:
    """名稱的樣式（長的先比）；中文與英數之間可以有空白，英數不可以只對到半個字。"""
    def one(n: str) -> str:
        body = "".join((r"\s?" if i and n[i - 1].isascii() != ch.isascii() else "") + re.escape(ch) for i, ch in enumerate(n))
        return (r"(?<![a-z\d])" if n[0].isascii() else "") + body + (r"(?![a-z\d])" if n[-1].isascii() else "")
    return "|".join(one(n) for n in sorted(set(names) - {""}, key=len, reverse=True)) or r"(?!)"


class Wording:
    """一句話裡和次數有關的判讀，只看文字；一次清單每句只算一次。"""

    def __init__(self, text: str):
        self.text = _norm(text)
        self.picks, self.locks = object_counts(self.text), lock_counts(self.text)
        self.hits = [*self.picks, *self.locks]
        self.by_hand = by_hand(self.text)
        self.hands = list(_HANDS.finditer(self.text))
        self.parts = [m.group(1) or m.group(2) for m in _PARTS.finditer(self.text)]

    def taken(self, parts: bool) -> tuple[list[CountHint], list[CountHint]]:
        """（一次拿 N 個, 有寫雙手時沒寫「一次」的拿 N 個）。「both hands」不是數量；`parts`：把手、角、邊算不算數量。"""
        if not self.hands and (parts or not self.parts):
            return self.picks, []
        text = self.text
        for rx in (_HANDS, *(() if parts else (_PARTS,))):
            text = rx.sub(lambda m: "□" * len(m.group(0)), text)  # 長度不變，位置才對得回原句
        once = object_counts(text)
        plain = [h for h in plain_picks(text) if not any(p.start < h.end and h.start < p.end for p in once)] if self.hands else []
        return [replace(h, evidence=self.text[h.start: h.end][:40]) for h in once], plain

    @property
    def may_remind(self) -> bool:
        return bool(self.hits or (self.hands and plain_picks(self.text)))

    @cached_property
    def numbers(self) -> set[float]:
        return {float(h.n) for h in self.hits if h.n} | {q.value for q in extract_item_counts(self.text)}

    def clause_at(self, pos: int) -> str:
        return next((c.group(0).strip()[:40] for c in _HAND_CLAUSE.finditer(self.text) if c.start() <= pos < c.end()), "")

    @cached_property
    def rest(self) -> str:
        """去掉數量片語以後的句子。"""
        text = self.text
        for p in sorted(self.hits, key=lambda p: p.start, reverse=True):
            text = f"{text[: p.start]} | {p.between} | {text[p.end:]}"
        return text

    def hand_owners(self, names: Iterable[str]) -> HandOwners:
        """每個「雙手」說的是哪個動作。中文說的是同一個子句裡後面第一個動作，英文的 with both hands 是前面最近的動作；
        子句裡沒有動作（「，用雙手」）是 None。"""
        text = re.sub(_alt(names), lambda m: "□" * len(m.group(0)), self.text) if self.hands else ""  # 名稱裡的字不算動作（治具夾）
        owners = []
        for c in _HAND_CLAUSE.finditer(text):
            hands = [h for h in self.hands if c.start() <= h.start() < c.end()]
            verbs = [c.start() + m.start() for m in _HAND_VERB.finditer(c.group(0))] if hands else []
            for h in hands:
                before, after = [v for v in verbs if v < h.start()], [v for v in verbs if v >= h.end()]
                order = (after[:1] + before[-1:]) if not h.group(0).isascii() else (before[-1:] + after[:1])
                owners.append((h, c.span(), next(iter(order), None)))
        return HandOwners(text, [m.start() for m in re.finditer(PICK_VERB, text)], owners)

    def says_lock(self, names: Iterable[str]) -> bool:
        """句子有寫鎖附（名稱裡的字不算：鎖固螺絲），而且不是徒手。"""
        return not self.by_hand and re.search(LOCK_VERB, re.sub(_alt(names), " ", self.text)) is not None

    def locks_again(self, names: Iterable[str]) -> bool:
        """句子不只一次說鎖附（「鎖 4 顆螺絲，鎖緊」）：一列要重複幾次不確定。名稱裡的字不算（鎖固螺絲）。"""
        return len(self.locks) + len(re.findall(LOCK_VERB, re.sub(_alt(names), " ", self.rest))) > 1


@dataclass(frozen=True)
class HandOwners:
    text: str
    picks: list[int]  # 拿取動詞的位置
    owners: list[tuple[re.Match[str], tuple[int, int], int | None]]  # （雙手, 所在子句, 它說的動作的位置）

    def of(self, hit: CountHint) -> tuple[HandsOn | None, bool]:
        """（雙手是不是在拿這個數量的東西, 有沒有寫各、each）；句中沒有雙手是 None。"""
        inside = [v for v in self.picks if hit.start <= v < hit.end]
        own = (inside[0] if hit.n else inside[-1]) if inside else max((v for v in self.picks if v < hit.start), default=-1)
        found: dict[HandsOn, bool] = {}
        for h, (start, end), owner in self.owners:
            on: HandsOn = "this" if owner is None or owner == own else "unsure" if start <= own < end else "other"
            found[on] = found.get(on, False) or _EACH.search(self.text, min(h.start(), hit.start), max(h.end(), hit.end)) is not None
        return next(((on, found[on]) for on in ("this", "unsure", "other") if on in found), (None, False))


@dataclass(frozen=True)
class HandsAsk:
    """雙手的提醒。`split`：請人拆成兩句（False＝分不清楚，只請人確認）；`total`：兩手合計拿幾個；`evidence`：沒寫「一次」時的依據。"""

    key: uuid.UUID | None
    split: bool
    total: int | None
    evidence: list[str] | None


# ── 列 ──

@dataclass(frozen=True)
class Member:
    """同一次解析拆出的一列。`content`：草稿內容，或已寫入列的 hand／object_vocab_id／frequency／cycle。"""

    id: uuid.UUID
    content: dict[str, Any]
    written: bool = False
    frequency_touched: bool = False  # 人改過「這一句做幾次」（處理紀錄，含採用）；改回 1 也算
    repeat_touched: bool = False  # 人改過鎖附那一格的重複次數
    dismissed: bool = False  # 按過「略過」
    names: tuple[str, ...] = ()  # 目標物的名稱（詞彙的中英名、解析時的文字；`names_of`）
    other_names: tuple[str, ...] = ()  # 從哪裡、到哪裡、元件的名稱：只用來看懂句子

    @property
    def frequency(self) -> float:
        return float(self.content.get("frequency") or 1)

    @property
    def cycle(self) -> dict[str, Any]:
        c = self.content.get("cycle")
        return c if isinstance(c, dict) else {}

    def _get(self, slot: str, key: str) -> Any:
        s = self.cycle.get(slot)
        return s.get(key) if isinstance(s, dict) else None

    def repeat_of(self, slot: str) -> int:
        r = self._get(slot, "repeat_count")
        return r if isinstance(r, int) and r > 1 else 1

    @property
    def fix_repeat(self) -> int:
        return self.repeat_of("x4")

    @property
    def is_screw_fix(self) -> bool:
        return self.cycle.get("seq") == "CM" and self._get("x4", "x_code") == SCREW_FIX_X_CODE

    @property
    def takes(self) -> bool:
        """這一列有拿（G 格有抓取碼）；拿和放可以寫在同一列。"""
        return self.motion in ("pick", "place") and bool(self._get("g2", "g_code")) and self.grasps

    @property
    def grasps(self) -> bool:
        """G 格有拿（CM 也算：拿標籤貼上）；只是碰到不算。只有「拿」的列 G 格還空著，也當成有拿（等人補代碼）。"""
        code = self._get("g2", "g_code")
        return code not in _CONTACT_G if code else self.motion == "pick"

    @cached_property
    def motion(self) -> str:
        """動作類型（同 `plan_adapter.derive_action_type` 的分法，由目前的格位看）。"""
        if not self.cycle:
            return "unknown"
        if self.cycle.get("seq") == "CM":
            if self._get("m3", "m_components"):
                return "controlled_move"
            return "process" if (self._get("x4", "x_code") or "x_none") != "x_none" else "inspect"
        return "place" if self._get("p5", "p_base_code") else "pick"

    @cached_property
    def action(self) -> tuple[Any, ...]:
        """「同一個動作」：距離與左右手不同也算，選的動作不同（對準、放置）不算。"""
        return self.motion, self._get("g2", "g_code"), self._get("p5", "p_base_code"), str(self._get("p5", "p_addon_codes") or ""), \
            self._get("x4", "x_code"), str([c.get("verb_code") for c in self._get("m3", "m_components") or [] if isinstance(c, dict)])


@dataclass(frozen=True)
class Plan:
    """按「採用：這一句做 N 次」會改哪些列。`kept`：其他列與不改的原因。"""

    n: int
    origin: uuid.UUID
    changed: tuple[uuid.UUID, ...]
    kept: dict[uuid.UUID, KeepReason]


@dataclass(frozen=True)
class Reading:
    """`notes`：要提醒的草稿列 → `row_checks.ObjectCount` 的 detail。"""

    plan: Plan | None = None
    notes: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    # 句子寫「一次拿 N 個 X」，卻沒有拿 X 的那一列：掛在哪一列、`row_checks.PickMissing` 的 detail
    missing: tuple[uuid.UUID, dict[str, Any]] | None = None


def unchosen_fix(cycles: Sequence[dict[str, Any]], wording: Wording, names: Iterable[str]) -> int | None:
    """句子寫鎖附，AI 卻回「滑出螺絲」（M 格 `m_screw`）而 X 格沒選動作，整句又只有這一列像鎖附：回它的位置。
    它就是鎖附列，只是代碼沒選對；這裡只用來擋次數與提醒，不改代碼。句子有「滑出」「鎖孔」時不判斷：可能真的是滑出，或說的是孔。"""
    if "滑出" in wording.text or "鎖孔" in wording.text:
        return None

    def x_code(c: dict[str, Any]) -> Any:
        return (c.get("x4") or {}).get("x_code")

    def slides_screw(c: dict[str, Any]) -> bool:
        return c.get("seq") == "CM" and (x_code(c) or "x_none") == "x_none" \
            and [m.get("verb_code") for m in (c.get("m3") or {}).get("m_components") or []] == ["m_screw"]

    found = [i for i, c in enumerate(cycles) if slides_screw(c)]
    if len(found) != 1 or any(x_code(c) == SCREW_FIX_X_CODE for c in cycles) or not wording.says_lock(names):
        return None
    return found[0]


class _Sentence:
    """一句話與它的列；`read` 用一次就丟。"""

    def __init__(self, members: Sequence[Member], wording: Wording, excel: Any, withheld: bool, canonical: Canonical, kind_of: KindOf):
        self.members, self.w, self.excel = members, wording, excel
        self.keys: dict[uuid.UUID, uuid.UUID | None] = {}
        self.tools: set[uuid.UUID] = set()
        for m in members:
            raw = m.content.get("object_vocab_id")
            key = self.keys[m.id] = canonical(uuid.UUID(str(raw))) if raw else None
            if (key is not None and kind_of(key) == vk.TOOL) or is_tool_name(m.names):
                self.tools.add(m.id)
        self.names = {n for m in members for n in (*m.names, *m.other_names)}
        self.unchosen = unchosen_fix([m.cycle for m in members], wording, self.names)
        self.fixes = [m for i, m in enumerate(members) if m.is_screw_fix or i == self.unchosen]
        self.rest = [m for m in members if m not in self.fixes]
        self.objects: dict[uuid.UUID | None, set[str]] = {}
        for m in members:
            self.objects.setdefault(self.keys[m.id], set()).update(m.names)
        named = {n for ns in self.objects.values() for n in ns}
        # 把手、角：這一句的目標物就是它才算數量；緊接目標物的名稱（「箱子兩個把手」）＝怎麼拿那個物件；都不是＝分不清楚
        counts = any(n.endswith(p) for n in named for p in wording.parts)
        held = re.compile(rf"(?:{_alt(named)})\s*(?:的|by\b|at\b|on\b)?\s*(?:{_PARTS.pattern})"
                          rf"|(?:{_PARTS.pattern})\s*of\s*(?:(?:the|a|an)\s+)?(?:{_alt(named)})")
        self.vague = bool(wording.parts) and not counts and _PARTS.search(held.sub(" ", wording.text)) is not None
        self.picks, plain = wording.taken(counts or self.vague)
        self.hits = [*self.picks, *wording.locks]
        self.excel_n = excel if withheld and isinstance(excel, (int, float)) else None
        # 每個數量說的物件；對不出唯一一個是 None。「鎖 8 顆」沒寫名稱時，就是唯一的鎖附物件
        fixed = {self.keys[m.id] for m in self.fixes}
        said = self._said = re.compile(rf"\s*(?:{_SPEC}\s*)?(?:{_alt({x for ns in self.objects.values() for n in ns for x in (n, _bare(n))})})(?:\s*{_SPEC})?")
        beside = self._beside = re.compile(_AND + f"(?:{_alt(self.names)})")
        self.counted = [self._counted(h, said, beside) for h in self.picks]
        self.locked = [k if (k := self._counted(h, said, beside)) or len(fixed) != 1 else next(iter(fixed)) for h in wording.locks]
        self.asked = self._hands_ask(plain)
        # 同物件同動作的列數；每個物件的拿取列數
        self.same = Counter((self.keys[m.id], m.action) for m in self.rest)
        self.picked = Counter(self.keys[m.id] for m in self.rest if m.motion == "pick")

    def _counted(self, hit: CountHint, said: re.Pattern[str], beside: re.Pattern[str]) -> uuid.UUID | None:
        """數量說的是哪個物件：名稱要完整（含 M3 這類規格）對上唯一一個物件，而且後面不能緊接或並列另一個名稱。"""
        tail = self.w.text[hit.end:]
        m = said.fullmatch(hit.noun) if hit.noun else said.match(tail)
        if m is None or not hit.n:
            return None
        tail = tail if hit.noun else tail[m.end():]
        if beside.match(tail) or not _NAME_ENDS.match(tail):
            return None
        name, bare = _glue(m.group(0)), _bare(m.group(0))
        near = {k: ns for k, ns in self.objects.items() if any(_bare(n) == bare for n in ns)}
        exact = {k for k, ns in near.items() if name in ns}
        # 句子有規格：對到同規格的，或唯一一個沒寫規格的名稱。句子沒規格：名稱帶規格的列也可能是它，不猜
        keys = exact | {k for k, ns in near.items() if ns <= {bare}} if name != bare else set(near) if exact else set()
        return keys.pop() if len(keys) == 1 else None

    @cached_property
    def clear(self) -> bool:
        return self._readable(self.w.rest)

    def _readable(self, text: str) -> bool:
        """整句看得懂：去掉數量片語、名稱與看得懂的字之後，沒有剩下任何字。"""
        for rx in (re.compile(_alt(n for n in self.names if not says_how_many(n))), _TOOLS, _KNOWN):
            text = rx.sub(" ", text)
        return not any(c.isalnum() for c in text)

    def _picked_again(self, key: uuid.UUID) -> bool:
        """數量片語以外，句中還有拿取動詞，而且後面緊接的不是別的物件或工具：當作又拿了一次（名稱可能省略）。"""
        mine = {x for n in self.objects[key] for x in (n, _bare(n))}
        named = _alt(x for ns in self.objects.values() for n in ns for x in (n, _bare(n)))
        # 名稱裡的字不算動詞（治具夾）；「拿起子」是「拿＋起子」，所以先試「動詞＋名稱」
        token = re.compile(rf"{PICK_VERB}\s*(?:(?:the|a|an)\s+)?(?:{_SPEC}\s*)?(?:(?P<name>{named})|{_TOOLS.pattern})"
                           rf"|(?:{_alt(self.names)})|(?P<verb>{PICK_VERB})")
        return any(m.group("verb") or (m.group("name") and _glue(m.group("name")) in mine)
                   for m in token.finditer(_OWN_VERB.sub("|", self.w.rest)))

    # ── 採用 ──

    def _hands_ask(self, plain: list[CountHint]) -> HandsAsk | None:
        """句子說雙手各拿一個（或分不清楚）的那個數量；列標了雙手、句子沒寫時，看「一次拿 N 個」。"""
        owners = self.w.hand_owners(self.names)
        for h in (*self.picks, *plain):
            on, each = owners.of(h)
            once = h in self.picks
            key = self._counted(h, self._said, self._beside)
            if on is None and any(m.content.get("hand") == "BH" and (self.keys[m.id] == key if key is not None else m.id not in self.tools)
                                  for m in self.members):
                on = "this"
            if on in (None, "other") or not (each or h.n != 1):
                continue
            split = on == "this" and not self.vague
            if split or not once:  # 寫了「一次」又分不清楚的照一般提醒
                return HandsAsk(key, split, (h.n * (2 if each else 1) or None) if split else None,
                                None if once else [self.w.clause_at(h.start)])
        return None

    def adoption(self) -> Plan | BlockReason:
        # 有寫雙手，或有列標雙手：雙手各拿 1 個是兩句，不能在這一句上乘 N。說的是別的動作也不給，只是不叫人拆
        if self.w.hands or any(m.content.get("hand") == "BH" for m in self.members):
            return "both_hands" if self.asked is not None and self.asked.split else "sentence"
        if len(self.w.hits) != 1 or not self.counted or not (n := self.picks[0].n):
            return "sentence"
        key = self.counted[0]
        # 只有一列時不說「看不出是哪一列」
        unsure: BlockReason = "object" if len(self.members) > 1 else "row_object"
        if key is None:
            return unsure
        if not self.clear or self._picked_again(key):
            return "sentence"
        target = [m for m in self.rest if self.keys[m.id] == key]
        origin = next((m for m in target if m.motion == "pick" and m.grasps and m.id not in self.tools), None)
        if origin is None and [m for m in self.rest if m.id not in self.tools] == target and len(target) == 1 and target[0].takes:
            (origin,) = target  # AI 通常把拿和放寫在同一列：句中沒有其他零件的列時，就是這一列
        if origin is None:
            return "several_rows" if len(target) > 1 else unsure
        if any(m.written or m.frequency_touched or m.frequency != 1 or any(m.repeat_of(s) > 1 for s in m.cycle) for m in target):
            return "row_quantity"
        # 只有「拿」「放」各一列才知道都要做 N 次；別的動作（旋轉、按壓…）或認不出物件的同種動作都不確定
        motions = {m.motion for m in target}
        if len(motions) != len(target) or not motions <= {"pick", "place"} or any(
                self.keys[m.id] is None and m.id not in self.tools and m.motion in motions for m in self.rest):
            return "several_rows"
        if self.excel is not None and self.excel not in (1, n):
            return "excel_differs"
        changed = tuple(m.id for m in target)
        kept: dict[uuid.UUID, KeepReason] = {
            m.id: ("screw_fix" if m.is_screw_fix else "tool" if m.id in self.tools
                   else "unknown_object" if self.keys[m.id] is None else "different_object")
            for m in self.members if m.id not in changed}
        return Plan(n, origin.id, changed, kept)

    # ── 提醒：少了拿的那一列 ──

    @cached_property
    def missing(self) -> tuple[uuid.UUID, dict[str, Any]] | None:
        """「一次拿 N 個 X」沒有對應的拿取列（AI 漏拆）：（掛提醒的列, detail）。認不出物件的列，或名稱對不上任何一處的列
        可能就是它，不算漏；名稱在句中別處寫到的列，說的是那裡的物件，不是它。"""
        open_ = [m for m in (*self.rest, *self.fixes) if not m.written]
        for hit, key in zip(self.picks, self.counted, strict=True):
            ends = _NAME_ENDS_AT.search(self.w.text, hit.end)
            own = self.w.text[hit.start: ends.start() if ends else None]
            others = re.compile(_alt(n for m in self.members for n in m.names if not re.search(_alt([n]), own)))
            elsewhere = {_glue(x) for x in others.findall(self.w.text.replace(own, " | "))}

            def takes_it(m: Member) -> bool:
                if key is not None and self.keys[m.id] == key:
                    return m.grasps
                if m.id in self.tools:
                    return False
                return self.keys[m.id] is None or (key is None and m.grasps and not elsewhere & set(m.names))  # noqa: B023

            takers = [m for m in self.rest if takes_it(m)]
            if hit.n and not takers and open_:
                name = min(self.objects.get(key) or [""], key=len) if key is not None else (hit.noun or _glue(self.w.text[hit.end: ends.start() if ends else None]))[:12]
                return open_[0].id, {"n": hit.n, "name": name or None, "evidence": self.w.clause_at(hit.start)}
        return None

    # ── 提醒：鎖附以外的列 ──

    def _related(self) -> list[Member]:
        """次數可能要跟著 N 走的列：數到的物件、認不出物件的列，以及「一次拿 N 個」卻沒拿過就要放的別的物件（可能是 AI 寫錯名稱）。
        對不出 N 說誰時，工具以外的列都算；一列都沒有就拿第一列，不能整句沒有提醒。"""
        counted = {*self.counted, *self.locked, *([self.asked.key] if self.asked is not None else [])}

        def related(m: Member) -> bool:
            key = self.keys[m.id]
            if key is not None and key in counted:
                return True
            if m.id in self.tools:
                return False
            return key is None or None in counted or (bool(self.picks) and m.motion == "place" and not self.picked[key])

        rows = [m for m in self.rest if related(m)]
        if rows or self.fixes:
            return rows
        return [m for m in self.rest if m.id not in self.tools][:1] or self.rest[:1]

    def _done(self, m: Member) -> bool:
        if m.written or m.dismissed or m.frequency_touched:
            return True
        # 旋轉、按壓…：用起子旋轉時整句乘 N 不一定對，要人看過
        return m.motion in ("pick", "place", "unknown") and m.frequency != 1 and m.frequency in self.w.numbers

    def row_notes(self, adoption: Plan | BlockReason) -> dict[uuid.UUID, dict[str, Any]]:
        """拿放與其他動作各自提醒一列。"""
        related = self._related() if self.hits or self.asked is not None else []
        todo = [m for m in related if not self._done(m) and not (self.missing and m.id in self.tools)] if self.hits else []
        plan = adoption if isinstance(adoption, Plan) else None
        # 拿的那一列已經處理過，剩下的列只請 IE 確認：這時「為什麼不能採用」已經沒有意義
        taking = [m for m in self.rest if m.motion == "pick"] or [m for m in self.rest if m.takes]
        handled = plan is not None or not self.picks or any(m.frequency_touched or m.dismissed for m in taking)
        out: dict[uuid.UUID, dict[str, Any]] = {}
        moves = [m for m in todo if m.motion in ("pick", "place", "unknown")]
        if self.asked is not None:
            out |= self._hands_note(self.asked, [m for m in related if m.motion in ("pick", "place", "unknown")])
            moves = []
        others = [m for m in todo if m.motion not in ("pick", "place", "unknown")]
        for rows in (moves, others):
            if rows:
                row = next((m for m in rows if plan is not None and m.id == plan.origin), rows[0])
                key = self.keys[row.id]
                advice: Advice = "adopt" if plan is not None and row.id == plan.origin \
                    else "ask_rows" if key is not None and self.same[key, row.action] > 1 else "ask"
                out |= self._note(row, advice, None if handled or out else adoption, n=self.hits[0].n)
        return out

    def _hands_note(self, ask: HandsAsk, moves: list[Member]) -> dict[uuid.UUID, dict[str, Any]]:
        """先拿、後放，同物件同動作的列一起看：每一列都處理過才不再提醒；左、右手都有列時，次數合計還要等於句中的數量（按「略過」的列不再提醒）。
        只有一隻手的列、合計又不到句中的數量：另一隻手那一句還沒補，改過次數也繼續提醒。
        左、右手都有列就是已經拆開了：只請人確認每一列的次數，不叫人再拆。
        次數剛好是 N（Excel 預填）不算處理過：拆開後兩句各做 N 次會多算。"""
        groups: dict[tuple[bool, str, uuid.UUID | None], list[Member]] = {}
        for m in moves:
            groups.setdefault((m.motion != "pick", m.motion, self.keys[m.id]), []).append(m)
        for _key, rows in sorted(groups.items(), key=lambda g: g[0][0]):
            hands, done = {m.content.get("hand") for m in rows}, sum(m.frequency for m in rows)
            both = {"LH", "RH"} <= hands
            open_ = [m for m in rows if not (m.written or m.dismissed)]
            missing = bool(ask.total) and hands in ({"LH"}, {"RH"}) and done < (ask.total or 0)
            short = missing or (ask.total and both and done != ask.total)
            fresh = next((m for m in open_ if not m.frequency_touched), None)
            row = fresh or (open_[0] if open_ and short else None)
            if row is not None:
                reason: BlockReason | None = None if both else "other_hand" if fresh is None else "both_hands" if ask.split else "sentence"
                return self._note(row, "ask_rows" if both else "ask", reason, n=None, evidence=ask.evidence)
        return {}

    # ── 提醒：鎖附列，只看 x4.repeat_count ──

    def _fix_n(self) -> tuple[float | None, bool]:
        """（鎖附該做幾次, 夠不夠確定可以直接說出來）。先看「鎖 N 顆」，再看物件相符的「一次拿 N 個」；對不上就不說。"""
        keys = {self.keys[m.id] for m in self.fixes}
        if self.w.locks:
            ns = {h.n for h in self.w.locks}
            if 0 in ns:  # 寫了次數，但看不出是不是鎖附的
                return None, False
            # 同一個（或看不出是誰的）物件，拿的數量和鎖的不同：衝突
            clash = any(h.n not in ns and (k is None or k in keys) for h, k in zip(self.picks, self.counted, strict=True))
            return (None, False) if len(ns) > 1 or clash else (ns.pop(), self.clear)
        if len(self.picks) == 1 and keys == {self.counted[0]} != {None}:
            return self.picks[0].n, self.clear
        return self.excel_n, False

    def fix_note(self) -> dict[uuid.UUID, dict[str, Any]]:
        if not self.fixes or not (self.hits or self.excel_n):
            return {}
        n, sure = self._fix_n()
        if self.unchosen is not None:
            m = self.members[self.unchosen]
            # 確定才說數字：整句看得懂（「放回起子」不影響次數）、只鎖一次；或句子沒寫數量，用 Excel 的
            sure = (self._readable(self.w.rest.replace("放回", " ")) if self.hits else True) and not self.w.locks_again(self.names)
            return {} if m.written or m.dismissed else self._note(m, "choose_fix", None, n=n if sure and n and n <= MAX_HINT_COUNT else None)

        def done(m: Member) -> bool:
            if m.written or m.dismissed:
                return True
            if self.w.by_hand:
                return m.frequency_touched or m.repeat_touched
            return (m.fix_repeat > 1 and m.frequency * m.fix_repeat == n) or (m.repeat_touched and m.frequency == 1)

        row = next((m for m in self.fixes if not done(m)), None)
        if row is None:
            return {}
        if len(self.fixes) > 1:
            advice: Advice = "ask_rows" if self.hits else "ask"
        else:
            advice = "repeat" if sure and not self.w.by_hand and not self.w.locks_again(self.names) else "ask"
        return self._note(row, advice, None, n=n)

    def tool_note(self, ids: AbstractSet[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        """工具的列分不出是每支一列還是拿、放各一列：每一列的次數都有人改過，或任何一列按「略過」才停。"""
        rows = [m for m in self.members if m.id in ids]
        row = next((m for m in rows if not (m.written or m.frequency_touched)), None)
        return {} if row is None or any(m.dismissed for m in rows) else self._note(row, "ask_tool_rows", None, n=None)

    def _note(self, row: Member, advice: Advice, reason: Any, *, n: float | None,
              evidence: list[str] | None = None) -> dict[uuid.UUID, dict[str, Any]]:
        return {row.id: {"n": n if advice in ("adopt", "repeat", "choose_fix") else None, "advice": advice, "reason": reason,
                         "screw_fix": row.is_screw_fix, "frequency": row.frequency, "repeat": row.fix_repeat,
                         "evidence": evidence or list(dict.fromkeys(h.evidence for h in self.hits))[:5]}}


def read(members: Sequence[Member], wording: Wording, *, excel: Any = None, withheld: bool = False, canonical: Canonical,
         kind_of: KindOf, tool_rows: AbstractSet[uuid.UUID] = frozenset()) -> Reading:
    """`excel`：Excel 的數量（沒填是 None）；`withheld`：Excel 數量因為是鎖附而沒有預填；`tool_rows`：`TOOL_ROWS_UNSURE` 的列。"""
    s = _Sentence(members, wording, excel, withheld, canonical, kind_of)
    adoption = s.adoption()
    notes = {**s.tool_note(tool_rows), **s.row_notes(adoption), **s.fix_note()}
    plan = adoption if isinstance(adoption, Plan) and notes.get(adoption.origin, {}).get("advice") == "adopt" else None
    return Reading(plan, notes, s.missing)
