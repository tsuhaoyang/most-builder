"""句子有沒有明寫用哪隻手（ADR-037 D3：手別來源 Excel → 使用者選的 → 句子明寫；AI 的手別只作提示，這裡不看）。純函式。

只認寫得清楚的：「左手／右手／雙手」後面緊接動作（可以隔「先、把、從」這類字），或「用左手」到句尾、標點。寫到手但不是這樣的
（拿右手螺絲、放到左手、從左手接過、左、右手、雙手各…、一手…）都算看不懂：留空，請人確認。明確是位置或手套（右手旁、左手件、左手套）的不算寫到手。

手別只填給寫了它的那個子句對應的列（目標物的名稱只出現在那個子句）；句子只有一列或一個子句時直接填。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from ddm_v2.nlp.normalization import normalize

Hand = Literal["LH", "RH", "BH"]

# 「左、右手」「左/右手」「左手和右手」：要在切子句之前看，不然頓號會把它切開
_PAIR = re.compile(r"(左)手?\s*[、/／&和與与及跟或]?\s*右手|(右)手?\s*[、/／&和與与及跟或]?\s*左手|\b(?:left and right|right and left|left or right|right or left) hands?\b",
                   re.IGNORECASE)
_NO_OTHER_PART = r"(?![套臂指腕掌背把柄冊機提動推錶邊側面])"
_SOME = re.compile(
    rf"左右手|(?:另外?一?[隻只]?|其中一[隻只]?|(?<![第同統])[一單每各][隻只]?)手{_NO_OTHER_PART}|換手"
    r"|\b(?:the other|other|one|each|either) hand\b")
_HAND = re.compile(r"(?P<BH>[雙兩]手|[兩2]\s*[隻只]手|\b(?:both|two) hands\b)|(?P<LH>左手|\bleft[- ]hand\b)|(?P<RH>右手|\bright[- ]hand\b)")
# 位置、零件側別、手套：不是用哪隻手
_PLACE = re.compile(r"(?:邊|側|旁|區|件|手?套(?![上入住])|[上下前後內外]方)|\s*side\b|-hand(?:ed)?\b|(?<=-hand)\s+(?:thread|screw)")

# 動作詞。單字後面排除會變成物品的字：夾具、推車、拉桿、托盤、固定座、握把、扶手…
_ACT_ZH = (
    r"(?:拿|取|放|貼|撕|捧|搬|撐|戴|使用|操作|安裝|組裝|對準|對齊|裝[上入到進]|蓋[上住]|套[上入住]|接[過住起]|交給|遞給|協助|輔助|移動|移[至到開]|"
    r"抓(?!手)|握(?!把)|扶(?!手)|持(?!續)|捏|舉|掀|拆|擦|刷|掃|檢查|確認|打開|關上|鎖(?![孔頭件座固])|固定(?![座架件夾環具])|保持|維持|"
    r"(?:夾|托|按|壓|推|拉|轉|旋|提|插|扣|卡|勾|翻)(?![具座盤板桿杆把爪子扣件架條鈕鍵車塊頭環圈器槽銷臂手]))")
_LINK_ZH = r"(?:(?:同時|同时|持續|繼續|負責|先|再|則|就|也|仍|來)\s*)*(?:把(?![手件])|將|從|自|(?=用)|" + _ACT_ZH + r"(?!(?:著|住|起)?的))"
_ACT_EN = (r"(?:pick|take|grab|grasp|get|hold|grip|press|push|pull|move|place|put|install|insert|align|support|carry|lift|turn|rotate|"
           r"open|close|tighten|fasten|attach|secure|remove|steady|keep|use)(?:s|es|ing)?\b")
_AFTER = re.compile(rf"\s*(?:{_LINK_ZH}|(?:(?:to|and|then|while|from|on|onto|into|in|at|first|simultaneously)\b|{_ACT_EN}))")
# 動作詞後面緊接區、台、位、件、盒（左手取料區、右手操作台、左手安裝件）：可能是名稱。「放到工位」「拿零件」不是
_NOUN_LIKE = re.compile(rf"\s*{_ACT_ZH}(?!(?:[^到至入在於上]?)[零工元組物配]件(?![區台臺檯盒架]))[^到至入在於,，]{{0,2}}[區台臺檯位件盒]")
_ENDS = re.compile(r"\s*(?:$|[)\]】:：!！?？|\n])")
# 手是交接的起點或終點（放到左手、從左手接過、交給右手），或只是名稱的一部分
_ENDPOINT = re.compile(r"(?:[到給至從由於在往向自放入交遞換接傳拿取抓夾]|\b(?:in|into|to|from|onto|on|of)(?:\s+(?:the|your|his|her|their))?)\s*$")
_USING = re.compile(r"(?:^|[用以(\[【\s|])\s*$")
# 「不可用左手」「用右手以外」：寫到手，但說的不是用它
_DENIED = re.compile(r"(?:不可以?|不能|不得|不要|勿|禁止|避免|\bnot|n't|\bwithout|\bnever)\s*(?:使用|用|以|(?:use|using|with)?\s*(?:the\s+|your\s+)?)?\s*$")
_EACH = re.compile(r"各|分別|每|\beach\b")
_CLAUSE = re.compile(r"(?:[^,，。;；\n.]|\.(?=\d))+")


@dataclass(frozen=True)
class _Clause:
    text: str
    hand: Hand | None  # 這個子句唯一寫清楚的手別
    written: bool  # 有沒有寫到手
    bare: bool  # 除了手沒有別的內容（「用左手，」）


def _kind(text: str, m: re.Match[str]) -> Hand | None:
    """這一處寫的是不是清楚的「用哪隻手」；看不懂是 None。"""
    before, after = text[: m.start()], text[m.end():]
    if _DENIED.search(before) or _ENDPOINT.search(before) or _NOUN_LIKE.match(after) or "-" in m.group(0):
        return None
    if not (_AFTER.match(after) or (_ENDS.match(after) and (_USING.search(before) or m.group(0).isascii()))):
        return None
    if m.lastgroup == "BH":
        return None if _EACH.search(text) else "BH"
    return "LH" if m.lastgroup == "LH" else "RH"


def _clauses(text: str | None) -> list[_Clause]:
    out = []
    for c in _CLAUSE.finditer(normalize(_PAIR.sub(" 左右手 ", text or ""))):
        part = c.group(0)
        kinds: set[Hand | None] = {None for _ in _SOME.finditer(part)}
        kinds |= {_kind(part, m) for m in _HAND.finditer(part) if not _PLACE.match(part, m.end())
                  and not (m.start() and part[m.start() - 1] == "左" and m.group(0) == "右手")}
        rest = re.sub(r"使用|[用以]|\b(?:use|using|with|by|the|your)\b", " ", _HAND.sub(" ", part))
        out.append(_Clause(part, next(iter(kinds)) if len(kinds) == 1 else None, bool(kinds), bool(kinds) and not any(ch.isalnum() for ch in rest)))
    return [c for c in out if c.written or any(ch.isalnum() for ch in c.text)]


def mentions_hand(text: str | None) -> bool:
    return any(c.written for c in _clauses(text))


def hands_of_rows(text: str | None, objects: Sequence[str | None]) -> list[Hand | None]:
    """每一列（依序，`objects`＝目標物在句中的文字）明寫的手別；沒寫或看不懂是 None（用 `mentions_hand` 分）。"""
    clauses, blank = _clauses(text), [None] * len(objects)
    spoken = [c for c in clauses if c.written]
    if not spoken or any(c.hand is None for c in spoken):
        return [*blank]
    one = spoken[0].hand if len({c.hand for c in spoken}) == 1 else None
    content = [c for c in clauses if not c.bare]
    if len(content) <= 1:
        return [one] * len(objects)
    names = [normalize(o or "") for o in objects]
    at = [_where(name, content, names) for name in names]
    if len(objects) == 1:
        elsewhere = bool(at[0]) and len(content) == len(clauses) and not any(content[i].written for i in at[0])
        return [None if elsewhere else one]
    # 手別自成一段，或寫了手別的子句沒有列對得上：看不出說的是哪一列
    if len(content) != len(clauses) or any(c.written and not any(i in hit for hit in at) for i, c in enumerate(content)):
        return [*blank]
    # 同一個物件有好幾列時，只有第一列是那個子句的動作；後面的列（放置…）留給人確認
    return [content[hit[0]].hand if len(hit) == 1 and names.index(name) == k else None for k, (name, hit) in enumerate(zip(names, at, strict=True))]


def _where(name: str, clauses: Sequence[_Clause], names: Sequence[str]) -> list[int]:
    """名稱出現在哪幾個子句；別列更長的名稱裡的字不算（「螺絲」不在「螺絲起子」裡）。"""
    if not name:
        return []
    longer = sorted({n for n in names if name in n and n != name}, key=len, reverse=True)
    hits = []
    for i, c in enumerate(clauses):
        text = c.text
        for n in longer:
            text = text.replace(n, " ")
        if name in text:
            hits.append(i)
    return hits
