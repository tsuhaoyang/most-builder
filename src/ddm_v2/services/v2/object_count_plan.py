"""句子寫了數量（「一次拿 N 個」「鎖 N 顆」）時，同一句的各列要做幾次（ADR-049 2026-12-31、2027-01-01 追記）。純函式，不碰資料庫。

標準 WI 一次只能拿一個。拿、放同一個零件的列用「這一句做幾次」（frequency）；鎖附（X 格 `x_screw_fix`）一律是電動，
只乘鎖附那一格（x4.repeat_count），不看句子有沒有寫工具（D3-024、ADR-049）；拿工具的列不動。

- **採用**（`Reading.plan`）是白名單：`_Sentence.adoption` 的條件全部成立才給，任何一條不確定就只提醒。句子要「整句看得懂」：
  除了那一個「一次拿 N 個」，只剩這一句的名稱與 `_KNOWN` 的動詞、連接詞；多出任何字（共 8 顆、重複、每個、4 個孔…）都不給。
- **提醒**（`Reading.notes`）由目前內容推算，不存：拿放、其他動作、鎖附三類各自一次只提醒第一個可能少算的列；
  次數對了、人改過次數，或按過「略過」就換下一列，全部處理完才消失。AI 把同一個動作拆成好幾列時一律請人確認：
  從句子分不出是「N 個各一列」還是「再做一次」。
"""
from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Literal

from ddm_v2.nlp.normalization import normalize
from ddm_v2.nlp.quantities import (
    LOCK_VERB,
    PICK_VERB,
    CountHint,
    extract_item_counts,
    lock_counts,
    object_counts,
    says_how_many,
    tool_word,
)
from ddm_v2.services.v2 import vocab_kinds as vk

SCREW_FIX_X_CODE = "x_screw_fix"  # 規則集唯一的「鎖附」代碼（X 格）
# Excel 規則 1 不把數量預填到鎖附列時，`parse_snapshot.quantity.reason` 的值
SCREW_FIX_REPEAT = "screw_fix_repeat"

# 待 Howard 裁決 Q2：雙手一列算拿幾個。None＝還不知道，不給採用；1＝和單手一樣；2＝一列已經拿 2 個（只提醒，不給採用）
BOTH_HANDS_PICKS: Literal[1, 2] | None = None

# 提醒的內容。adopt：可以按「採用」；repeat：鎖附那一格重複 N 次；ask：請 IE 確認，不建議數字；
# ask_rows：同上，而且 AI 把同一個動作拆成好幾列，每一列都要確認
Advice = Literal["adopt", "repeat", "ask", "ask_rows"]
# 為什麼不能採用
BlockReason = Literal["sentence", "both_hands", "object", "several_rows", "row_quantity", "excel_differs"]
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
_BOTH_HANDS = re.compile(r"[雙兩]手|\b(?:both|two) hands?\b", re.IGNORECASE)
# 螺絲規格：M3、M3x8。不是數量
_SPEC = r"(?<![a-z\d.])m\d+(?:\.\d+)?(?:[x×*]\d+(?:\.\d+)?)?(?:mm)?(?![a-z\d.*×])"


def _glue(s: str) -> str:
    """中文旁邊的空白沒有意義：「M3 螺絲」＝「M3螺絲」。"""
    return re.sub(r"\s+(?=[^\x00-\x7f])|(?<=[^\x00-\x7f])\s+", "", s.strip())


def _norm(s: str) -> str:
    """比對用：正規化（同解析：NFKC、繁體、小寫）、換行當標點、去掉英文複數。"""
    return _PLURAL.sub(r"\1", " ".join(normalize(s).replace("\n", "；").split()))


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
        self.by_hand, self.both_hands = by_hand(self.text), _BOTH_HANDS.search(self.text) is not None

    @cached_property
    def numbers(self) -> set[float]:
        return {float(h.n) for h in self.hits if h.n} | {q.value for q in extract_item_counts(self.text)}

    @cached_property
    def rest(self) -> str:
        """去掉數量片語以後的句子。"""
        text = self.text
        for p in sorted(self.hits, key=lambda p: p.start, reverse=True):
            text = f"{text[: p.start]} | {p.between} | {text[p.end:]}"
        return text

    def locks_again(self, names: Iterable[str]) -> bool:
        """句子不只一次說鎖附（「鎖 4 顆螺絲，鎖緊」）：一列要重複幾次不確定。名稱裡的字不算（鎖固螺絲）。"""
        return len(self.locks) + len(re.findall(LOCK_VERB, re.sub(_alt(names), " ", self.rest))) > 1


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
        self.fixes = [m for m in members if m.is_screw_fix]
        self.rest = [m for m in members if not m.is_screw_fix]
        self.objects: dict[uuid.UUID | None, set[str]] = {}
        for m in members:
            self.objects.setdefault(self.keys[m.id], set()).update(m.names)
        self.names = {n for m in members for n in (*m.names, *m.other_names)}
        self.both_hands = wording.both_hands or any(m.content.get("hand") == "BH" for m in members)
        self.excel_n = excel if withheld and isinstance(excel, (int, float)) else None
        # 每個數量說的物件；對不出唯一一個是 None。「鎖 8 顆」沒寫名稱時，就是唯一的鎖附物件
        fixed = {self.keys[m.id] for m in self.fixes}
        said = re.compile(rf"\s*(?:{_SPEC}\s*)?(?:{_alt({x for ns in self.objects.values() for n in ns for x in (n, _bare(n))})})(?:\s*{_SPEC})?")
        beside = re.compile(_AND + f"(?:{_alt(self.names)})")
        self.counted = [self._counted(h, said, beside) for h in wording.picks]
        self.locked = [k if (k := self._counted(h, said, beside)) or len(fixed) != 1 else next(iter(fixed)) for h in wording.locks]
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
        """整句看得懂：去掉數量片語、名稱與看得懂的字之後，沒有剩下任何字。"""
        text = self.w.rest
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

    def adoption(self) -> Plan | BlockReason:
        if self.both_hands and BOTH_HANDS_PICKS != 1:
            return "both_hands"
        if len(self.w.hits) != 1 or not self.counted or not (n := self.w.picks[0].n):
            return "sentence"
        key = self.counted[0]
        if key is None:
            return "object"
        if not self.clear or self._picked_again(key):
            return "sentence"
        target = [m for m in self.rest if self.keys[m.id] == key]
        origin = next((m for m in target if m.motion == "pick" and m.id not in self.tools), None)
        if origin is None:
            return "object"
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

    # ── 提醒：鎖附以外的列 ──

    def _related(self) -> list[Member]:
        """次數可能要跟著 N 走的列：數到的物件、認不出物件的列，以及「一次拿 N 個」卻沒拿過就要放的別的物件（可能是 AI 寫錯名稱）。
        對不出 N 說誰時，工具以外的列都算；一列都沒有就拿第一列，不能整句沒有提醒。"""
        counted = {*self.counted, *self.locked}

        def related(m: Member) -> bool:
            key = self.keys[m.id]
            if key is not None and key in counted:
                return True
            if m.id in self.tools:
                return False
            return key is None or None in counted or (bool(self.w.picks) and m.motion == "place" and not self.picked[key])

        rows = [m for m in self.rest if related(m)]
        if rows or self.fixes:
            return rows
        return [m for m in self.rest if m.id not in self.tools][:1] or self.rest[:1]

    def _done(self, m: Member) -> bool:
        if m.written or m.dismissed or m.frequency_touched:
            return True
        # 旋轉、按壓…：用起子旋轉時整句乘 N 不一定對，要人看過
        return m.motion in ("pick", "place", "unknown") and self._items(m) != 1 and self._items(m) in self.w.numbers

    @staticmethod
    def _items(m: Member) -> float:
        return m.frequency * (BOTH_HANDS_PICKS or 1 if m.content.get("hand") == "BH" else 1)

    def row_notes(self, adoption: Plan | BlockReason) -> dict[uuid.UUID, dict[str, Any]]:
        """拿放與其他動作各自提醒一列。"""
        todo = [m for m in self._related() if not self._done(m)] if self.w.hits else []
        plan = adoption if isinstance(adoption, Plan) else None
        # 拿的那一列已經處理過，剩下的列只請 IE 確認：這時「為什麼不能採用」已經沒有意義
        handled = plan is not None or not self.w.picks or any(m.motion == "pick" and (m.frequency_touched or m.dismissed) for m in self.rest)
        out: dict[uuid.UUID, dict[str, Any]] = {}
        moves = [m for m in todo if m.motion in ("pick", "place", "unknown")]
        others = [m for m in todo if m.motion not in ("pick", "place", "unknown")]
        for rows in (moves, others):
            if rows:
                row = next((m for m in rows if plan is not None and m.id == plan.origin), rows[0])
                key = self.keys[row.id]
                advice: Advice = "adopt" if plan is not None and row.id == plan.origin \
                    else "ask_rows" if key is not None and self.same[key, row.action] > 1 else "ask"
                out |= self._note(row, advice, None if handled or out else adoption, n=self.w.hits[0].n)
        return out

    # ── 提醒：鎖附列，只看 x4.repeat_count ──

    def _fix_n(self) -> tuple[float | None, bool]:
        """（鎖附該做幾次, 夠不夠確定可以直接說出來）。先看「鎖 N 顆」，再看物件相符的「一次拿 N 個」；對不上就不說。"""
        keys = {self.keys[m.id] for m in self.fixes}
        if self.w.locks:
            ns = {h.n for h in self.w.locks}
            # 同一個（或看不出是誰的）物件，拿的數量和鎖的不同：衝突
            clash = any(h.n not in ns and (k is None or k in keys) for h, k in zip(self.w.picks, self.counted, strict=True))
            return (None, False) if len(ns) > 1 or clash else (ns.pop(), self.clear)
        if len(self.w.picks) == 1 and keys == {self.counted[0]} != {None}:
            return self.w.picks[0].n, self.clear
        return self.excel_n, False

    def fix_note(self) -> dict[uuid.UUID, dict[str, Any]]:
        if not self.fixes or not (self.w.hits or self.excel_n):
            return {}
        n, sure = self._fix_n()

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
            advice: Advice = "ask_rows" if self.w.hits else "ask"
        else:
            advice = "repeat" if sure and not self.w.by_hand and not self.w.locks_again(self.names) else "ask"
        return self._note(row, advice, None, n=n)

    def _note(self, row: Member, advice: Advice, reason: Any, *, n: float | None) -> dict[uuid.UUID, dict[str, Any]]:
        return {row.id: {"n": n if advice in ("adopt", "repeat") else None, "advice": advice, "reason": reason,
                         "screw_fix": row.is_screw_fix, "frequency": row.frequency, "repeat": row.fix_repeat,
                         "evidence": list(dict.fromkeys(h.evidence for h in self.w.hits))[:5]}}


def read(members: Sequence[Member], wording: Wording, *, excel: Any = None, withheld: bool = False, canonical: Canonical,
         kind_of: KindOf) -> Reading:
    """`excel`：Excel 的數量（沒填是 None）；`withheld`：Excel 數量因為是鎖附而沒有預填。"""
    s = _Sentence(members, wording, excel, withheld, canonical, kind_of)
    adoption = s.adoption()
    notes = {**s.row_notes(adoption), **s.fix_note()}
    plan = adoption if isinstance(adoption, Plan) and notes.get(adoption.origin, {}).get("advice") == "adopt" else None
    return Reading(plan, notes)
