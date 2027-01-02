"""句子寫了數量時，各列要做幾次（ADR-049 2026-12-31、2027-01-01 追記）：能不能採用、提醒哪一列。純函式。

句子矩陣在 `tests/_sentence_cases.py`，這裡用真的解析後處理（`_run`）得到各列，再跑同一套判斷；
`tests/integration/test_sentence_counts.py` 用同一張表走 API 到工時表總 TMU。
"""
from __future__ import annotations

import random
import re
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import get_args

import pytest
from _sentence_cases import CASES, Case
from test_quantity_suggestions import _result, _run

from ddm_v2.services.v2 import object_count_plan as ocp
from ddm_v2.services.v2.object_count_plan import Advice, BlockReason, KeepReason, Member, names_of

pytestmark = pytest.mark.unit

PICK = {"seq": "GM", "g2": {"g_code": "g_grasp"}}
CYCLES = {"P": PICK, "L": PICK, "B": PICK, "D": {**PICK, "p5": {"p_base_code": "p_place"}},
          "A": {**PICK, "p5": {"p_base_code": "p_place_none"}}, "H": {**PICK, "p5": {"p_base_code": "p_hold"}},
          "F": {"seq": "CM", "g2": {"g_code": "g_grasp"}, "x4": {"x_code": "x_screw_fix"}},
          "R": {"seq": "CM", "g2": {"g_code": "g_grasp"}, "m3": {"m_components": [{"verb_code": "m_rotate", "revolutions": 1}]}},
          "M": {"seq": "CM", "g2": {"g_code": "g_grasp"}, "m3": {"m_components": [{"verb_code": "m_push", "distance_cm": 10}]}}}
TYPES = {"P": "acquire", "L": "acquire", "B": "acquire", "F": "process", "R": "controlled_move", "M": "controlled_move"}
HAND = {"L": "LH", "B": "BH"}


def _id(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, name)


def _members(case: Case) -> tuple[list[Member], list[dict]]:
    """解析後的草稿列（含 Excel 數量預填）與快照。"""
    kinds = [r.split(" ", 1) for r in case.rows]
    acts = [(TYPES.get(k, "move_place"), None if o == "-" else o) for k, o in kinds]
    parsed = _run(_result(case.text, acts, [CYCLES[k] for k, _o in kinds]), case.excel)
    out = []
    for p, (k, _), (_t, name) in zip(parsed, kinds, acts, strict=True):
        content = {**p.item.content.model_dump(mode="json"), "object_vocab_id": str(_id(name)) if name else None, "hand": HAND.get(k, "RH")}
        out.append((Member(uuid.uuid4(), content, names=names_of([name]), other_names=names_of([case.to]) if k in "DA" else ()), p.snapshot))
    return [m for m, _s in out], [s for _m, s in out]


def _read(members: list[Member], text: str, snaps: list[dict]):
    q = [s["quantity"] for s in snaps if "quantity" in s]
    return ocp.read(members, ocp.Wording(text), excel=q[0]["excel"] if q else None,
                    withheld=any(x["reason"] == ocp.SCREW_FIX_REPEAT for x in q), canonical=lambda v: v, kind_of=lambda _v: None)


def _settle(case: Case):
    """解析 → 能採用就採用 →（採用過沒有, 各列, 還有提示的列）。"""
    members, snaps = _members(case)
    reading = _read(members, case.text, snaps)
    plan = reading.plan
    if plan is not None:
        assert reading.notes[plan.origin]["advice"] == "adopt" and set(plan.changed) | set(plan.kept) == {m.id for m in members}
        members = [replace(m, content={**m.content, "frequency": plan.n}, frequency_touched=True) if m.id in plan.changed else m for m in members]
        reading = _read(members, case.text, snaps)
        assert reading.plan is None
    asked = {*reading.notes, *([reading.missing[0]] if reading.missing else [])}  # 少了拿的那一列也是提醒
    left = tuple(i for i, m in enumerate(members) if m.id in asked)
    return plan, members, left, reading


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_matrix(case):
    plan, members, left, _r = _settle(case)
    assert (plan is not None, tuple(m.frequency for m in members), left) == (case.adopt, case.freqs, case.left)
    assert all(m.fix_repeat == 1 for m in members), "鎖附的重複次數不自動寫入"


def _head_would_remind(case: Case) -> bool:
    """改版前的 `object_count`：句子有沒被否定的「一次拿 N 個」就提醒。這裡放寬成任何數量（含「鎖 N 顆」）。"""
    return bool(ocp.Wording(case.text).hits)


def _assert_no_lost_reminder(case: Case) -> None:
    """句子寫了數量，解析完就一定有提醒；例外只有：有列已被 Excel 預填成句中的數量（否定句不算有數量）。"""
    members, snaps = _members(case)
    r = _read(members, case.text, snaps)
    if _head_would_remind(case) and not r.notes and r.missing is None:
        w = ocp.Wording(case.text)
        held = not w.locks and not w.taken(False)[0]  # 「主板兩個角」說的是怎麼拿
        assert held or any(m.frequency != 1 and m.frequency in w.numbers for m in members), case


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_no_reminder_is_lost(case):
    _assert_no_lost_reminder(case)


# ── 兩條通則 ──
# 一句話由片段組成，每個片段帶著「正確答案」；AI 拆解的各種樣子由列的組合產生。
# 1. 自動或採用的結果絕不多算，也不碰工具。 2. 任何少算都至少有一個待處理的提示。

NOISE = ["，共 {k} 顆", "，重複 {k} 次", " x {k}", "，每盒各一次", "，總數 {k}", "，再拿 {k} 個", "，放到 {k} 個孔", "，不可掉落", "，全部做兩輪",
         ", {k} times", ", then repeat", " for each tray", "，分 {k} 批", "，避開禁止區", "，不良品另外放", "，不同顏色分開", "，不足時補料"]


# 說的是好幾個地方的位置名稱（中英、數量、範圍、其餘）
COUNTED = ["四孔", "四角", "其餘治具", "剩餘治具", "其他治具", "整排", "半數治具", "左右治具", "A1~A4", "A1 and B1", "remaining tray", "other tray",
           "rest", "全部治具", "多孔治具", "逐孔", "孔群", "various tray", "A1 thru A4", "治具x2", "both trays", "每盒", "兩側", "十二孔"]


def _random_case(rng: random.Random) -> tuple[Case, list[float]]:
    """（句子與拆解, 每一列真正該做的次數）。雜訊片段讓真正的次數變大或不確定，但不會比 N 小。"""
    n = rng.choice([2, 3, 4, 8])
    part, other = rng.sample(["螺絲", "上蓋", "墊片", "標籤", "screws", "labels", "M3 螺絲", "DIMM2"], 2)
    where = rng.choice(["治具", "治具", "治具", f"{n} 個孔", "每個孔", "雙孔治具", *rng.sample(COUNTED, 3)])
    tool = rng.choice(["起子", "電批", "screwdriver"])
    count = rng.choice([f"一次拿 {n} 個{part}", f"同時取{n}顆{part}", f"{n} 個一次拿{part}"] if not part.isascii() else
                       [f"Pick up {n} {part} at once", f"take {n} {part} at a time"])
    if rng.random() < .15:
        count = rng.choice([f"鎖 {n} 顆{part}", f"用{tool}鎖 {n} 顆{part}", f"一次拿{part} {n} 顆", f"從不同料盒一次拿 {n} 個{part}"])
    text, rows, truth = "", [], []

    def add(row: str, times: float) -> None:
        rows.append(row)
        truth.append(times)

    if rng.random() < .4:
        text += rng.choice([f"拿{tool}，", f"Pick up the {tool}, "])
        add(f"P {tool}", 1)
    if rng.random() < .25:
        text += f"拿{other}，"
        add(f"P {other}", 1)
    text += count
    split = rng.choice([1, 1, 1, 1, n, n - 1 or 1])  # AI 把拿的動作拆成幾列
    label = rng.choice([part] * 6 + ["-", {"螺絲": "screws"}.get(part, "零件") if "鎖" not in count else part])
    kind = rng.choice("PPPPH")
    for _ in range(split):
        add(f"{kind} {label}", n / split)
    if rng.random() < .5:
        text += rng.choice([f"，放到{where}", f"，對準放到{where}"]) if not part.isascii() else f" and place on the {where}"
        for kind in rng.choice(["D", "D", "AD"]):
            for _ in range(rng.choice([1, 1, split])):
                add(f"{kind} {rng.choice([part, part, part, '-'])}", n)
    if rng.random() < .3:
        text += rng.choice(["，鎖附", f"，用{tool}鎖上", "，用手鎖上", f"，用{tool}鎖 {n} 顆"])
        add(f"F {part}", n)
        if rng.random() < .3:  # 省略名稱再鎖一次
            text += rng.choice(["，鎖緊", "，鎖附", ", tighten"])
            add(f"F {part}", n)
    if rng.random() < .2:
        text += rng.choice(["，鎖緊", f"，用{tool}鎖緊"])
        add(rng.choice([f"R {part}", "R -", f"M {part}"]), n)
    if rng.random() < .35:
        text += rng.choice(NOISE).format(k=rng.choice([2, n, n * 2]))
    if rng.random() < .15:  # 同一句再拿一次（和放一次）：每一列都還是要做 N 次
        text += ("，" if not part.isascii() else ", ") + rng.choice([count, "拿起", "取用", "pick it up", "take"])  # 也有省略名稱的
        add(f"P {part}", n)
        if rng.random() < .6:
            text += f"，放到{where}" if not part.isascii() else f" and place on the {where}"
            add(f"D {part}", n)
    # 沒寫「一次」時 Excel 規則 1 會把數量填到每一列；AI 只拆出一部分時會多填（原本就有的行為，已預填的列都標「請確認」）
    excel = rng.choice([None, None, None, n, 1] if "一次" in count or split == 1 else [None, 1])
    return Case(text, tuple(rows), False, (), (), excel=excel, to=where), truth


def test_never_too_much_and_never_silently_too_little():
    rng = random.Random(20270101)
    adopted = under = 0
    for _ in range(6000):
        case, truth = _random_case(rng)
        _assert_no_lost_reminder(case)
        plan, members, left, _r = _settle(case)
        adopted += plan is not None
        # 「放」拆成幾列時，每列分到的次數合計才是 N：逐組比合計
        short = False
        groups: dict[tuple, list[int]] = {}
        for i, r in enumerate(case.rows):
            groups.setdefault((r[0], r), []).append(i)
        for (kind, row), idx in groups.items():
            got = sum(members[i].frequency * members[i].fix_repeat for i in idx)
            passes: dict[int, float] = {}  # 拿一輪、放一輪：同一輪的「放」共用 N
            for i in idx:
                nth = sum(r[0] in "PH" for r in case.rows[:i]) if kind in "DA" else i
                passes[nth] = max(passes.get(nth, 0), truth[i])
            want = sum(passes.values())
            assert got <= max(want, len(idx)), (case, row, got, want)
            short |= got < want
        for i, r in enumerate(case.rows):
            if any(t in r for t in ("起子", "電批", "screwdriver")):
                assert members[i].frequency == 1, case
        under += short
        assert not short or left, (case, [m.frequency for m in members])
    assert adopted > 500 and under > 500, "兩種情況都要真的走到"


# ── 白名單的其他條件 ──

def _m(obj="螺絲", kind="P", freq=1, repeat=None, **kw) -> Member:
    cyc = CYCLES[kind]
    if repeat:
        slot = "x4" if kind == "F" else "g2"
        cyc = {**cyc, slot: {**cyc[slot], "repeat_count": repeat}}
    kw = {"names": names_of([obj]), **kw}
    return Member(uuid.uuid4(), {"object_vocab_id": str(_id(obj)) if obj else None, "frequency": freq, "cycle": cyc,
                                 "hand": HAND.get(kind, "RH")}, **kw)


def _ask(*members, text="一次拿 4 個螺絲", excel=None, canonical=lambda v: v, kind_of=lambda _v: None, **kw):
    return ocp.read(members, ocp.Wording(text), excel=excel, canonical=canonical, kind_of=kind_of, **kw)


@pytest.mark.parametrize("other", [
    {"frequency_touched": True}, {"freq": 3}, {"freq": 0.5}, {"repeat": 4}, {"written": True}, {"written": True, "freq": 4},
])
def test_a_row_of_the_object_whose_count_is_not_pristine_blocks_adoption(other):
    pick, place = _m(), _m(kind="D", **other)
    r = _ask(pick, place)
    assert r.plan is None and r.notes[pick.id]["reason"] == "row_quantity"


@pytest.mark.parametrize("excel,ok", [(None, True), (1, True), (4, True), (4.0, True), (12, False), (4.5, False), ("4 個", False)])
def test_excel(excel, ok):
    r = _ask(_m(), excel=excel)
    assert (r.plan is not None) is ok
    assert next(iter(r.notes.values()))["reason"] == (None if ok else "excel_differs")


def test_merged_vocabulary_counts_as_one_object_and_vocab_kind_marks_tools():
    pick, place = _m(), _m("舊螺絲", "D")
    merged = _ask(pick, place, canonical=lambda v: _id("螺絲") if v == _id("舊螺絲") else v)
    assert merged.plan is not None and set(merged.plan.changed) == {pick.id, place.id}
    jig = _m("治具夾")
    assert _ask(jig, _m(), text="拿治具夾，一次拿 4 個螺絲", kind_of=lambda v: "tool" if v == _id("治具夾") else None).plan.kept == {jig.id: "tool"}
    assert _ask(_m(), text="一次拿 4 個螺絲", kind_of=lambda _v: "tool").notes, "數量說的是工具：只提醒"


def test_one_reminder_at_a_time_until_every_row_is_handled():
    """「拿、放」都沒落實：一次只提醒一列；處理完一列換下一列，全部處理完才消失。"""
    rows = [_m(), _m(kind="A"), _m(kind="D")]
    seen = []
    while (notes := _ask(*rows, text="一次拿 4 個螺絲，重複").notes):
        (i,) = [i for i, m in enumerate(rows) if m.id in notes]
        seen.append((i, notes[rows[i].id]["reason"]))
        rows[i] = replace(rows[i], **({"dismissed": True} if i == 1 else {"frequency_touched": True}))
    assert seen == [(0, "sentence"), (1, None), (2, None)]


# ── 鎖附：只看 x4.repeat_count ──

@pytest.mark.parametrize("fix,advice", [
    ({}, "repeat"),
    ({"repeat": 8}, None),
    ({"repeat": 4, "freq": 2}, None),  # 乘積等於 N
    ({"freq": 8}, "repeat"),  # 整句做 8 次、鎖附 1 次：要改用動作重複
    ({"freq": 8, "frequency_touched": True}, "repeat"),
    ({"freq": 8, "repeat": 8, "frequency_touched": True, "repeat_touched": True}, "repeat"),  # 64 次
    ({"repeat": 3}, "repeat"),
    ({"repeat": 3, "repeat_touched": True}, None),  # IE 決定的
    ({"dismissed": True}, None),
])
@pytest.mark.parametrize("text", ["拿起子，一次拿 8 顆螺絲，鎖附", "拿起子，鎖 8 顆螺絲", "鎖 8 顆螺絲"])  # 沒寫工具也一樣（D3-024）
def test_fix_row(text, fix, advice):
    m = _m(kind="F", **fix)
    note = _ask(_m("起子"), _m(frequency_touched=True), m, text=text).notes.get(m.id)
    assert (note and (note["advice"], note["n"])) == (advice and (advice, 8))


@pytest.mark.parametrize("text,objects", [
    ("一次拿 4 個墊片，鎖 2 顆螺絲，再鎖 3 顆螺絲", "螺絲"),  # 兩個「鎖 N 顆」
    ("一次拿 2 顆螺絲，用起子鎖 8 顆螺絲", "螺絲"),  # 同一個物件，拿 2、鎖 8
    ("拿起子，一次拿 4 個墊片，鎖附螺絲", "螺絲"),  # N 說的是墊片
    ("拿起子，一次拿 8 顆螺絲，鎖附，共 16 顆", "螺絲"),
    ("用手拿起子，鎖 8 顆螺絲", "螺絲"),  # 寫了「用手」：請 IE 確認
])
def test_fix_row_gets_a_neutral_reminder_when_n_is_not_certain(text, objects):
    pick, m = _m("墊片" if "墊片" in text else "螺絲"), _m(objects, "F")
    note = _ask(pick, m, text=text).notes[m.id]
    assert (note["advice"], note["n"]) == ("ask", None)
    assert m.id not in _ask(pick, replace(m, repeat_touched=True), text=text).notes


def test_lock_n_about_another_object_than_the_pick_is_certain():
    m = _m(kind="F")
    note = _ask(_m("墊片"), m, text="一次拿 4 個墊片，用起子鎖 2 顆螺絲").notes[m.id]
    assert (note["advice"], note["n"]) == ("repeat", 2)


def test_several_rows_of_the_same_motion_always_ask_until_each_is_handled():
    """AI 拆成好幾列：合計剛好等於 N 也請人確認，不建議數字；逐列處理完才消失。"""
    for kind, text, done in (("P", "一次拿 2 個螺絲", {"frequency_touched": True}), ("F", "拿起子，鎖 2 顆螺絲", {"repeat_touched": True})):
        rows = [_m(kind=kind) for _ in range(2)]
        for i, handled in enumerate((done, {"dismissed": True})):
            ((row_id, note),) = _ask(*rows, text=text).notes.items()
            assert (row_id, note["advice"], note["n"]) == (rows[i].id, "ask_rows", None)
            rows[i] = replace(rows[i], **handled)
        assert _ask(*rows, text=text).notes == {}
    rows = [_m(kind="F", repeat=4) for _ in range(2)]
    assert list(_ask(*rows, text="拿起子，鎖 8 顆螺絲").notes) == [rows[0].id]
    assert _ask(_m(), _m(kind="A"), _m(kind="D"), text="一次拿 2 個螺絲，對準放到治具").notes.popitem()[1]["advice"] == "ask", "不同動作不算拆成好幾列"


@pytest.mark.parametrize("text", ["一次拿螺絲 4 個，鎖附，鎖緊螺絲", "用起子鎖附 4 顆螺絲，鎖緊螺絲", "鎖 4 顆螺絲，然後鎖緊", "Tighten 4 screws, then tighten"])
def test_fastened_again_in_one_row_is_only_a_question(text):
    m = _m("screws" if text.isascii() else "螺絲", "F")
    note = _ask(m, text=text).notes[m.id]
    assert (note["advice"], note["n"]) == ("ask", None)


def test_a_name_with_a_fastening_word_is_not_fastening_again():
    m = _m("鎖固螺絲", "F")
    assert _ask(m, text="鎖 4 顆鎖固螺絲").notes[m.id]["advice"] == "repeat"


def test_fixing_by_hand_is_only_ever_a_question():
    """產線沒有徒手鎖附（D3-024）；句子明寫徒手時不套電動的算法，也不自動預填。"""
    text, fix = "一次拿 4 個螺絲，徒手鎖上", _m(kind="F")
    assert (_ask(_m(), fix, text=text).notes[fix.id]["advice"], _ask(_m(), fix, text=text).notes[fix.id]["n"]) == ("ask", None)
    for touched in ({"freq": 4, "frequency_touched": True}, {"repeat": 4, "repeat_touched": True}):
        done = _m(kind="F", **touched)
        assert done.id not in _ask(_m(), done, text=text).notes
    (out,) = _run(_result("徒手鎖 4 顆螺絲", [("process", "螺絲")], [CYCLES["F"]]), 4)
    assert out.item.content.frequency == 1 and "repeat_suggestion" not in out.snapshot
    (out,) = _run(_result("安裝 4 顆螺絲", [("process", "螺絲")], [CYCLES["F"]]), 4)
    assert out.item.content.frequency == 1 and out.snapshot["repeat_suggestion"]["n"] == 4 and out.snapshot["quantity"]["reason"] == ocp.SCREW_FIX_REPEAT


@pytest.mark.parametrize("how", ["用扳手鎖上", "手鎖", "手旋鎖上", "tighten by fingers", "hand-tighten", "hand tighten"])
def test_more_words_for_fastening_by_hand(how):
    fix = _m(kind="F")
    assert _ask(_m(), fix, text=f"一次拿 4 個螺絲，{how}").notes[fix.id]["advice"] == "ask" and ocp.by_hand(how)


@pytest.mark.parametrize("text", ["用電動扳手鎖附", "右手鎖附螺絲", "雙手旋緊", "鎖附螺絲"])
def test_words_that_do_not_mean_by_hand(text):
    assert not ocp.by_hand(text)


@pytest.mark.parametrize("text,sure", [
    ("鎖附螺絲 8 顆", True), ("鎖附螺絲 x 8", True), ("鎖附螺絲於物件上*8次", True), ("鎖附螺絲八顆", True), ("鎖附 M3 螺絲 8 顆", True),
    ("鎖附螺絲於每個物件上*8次", False), ("鎖附螺絲 8 顆，重複", False), ("徒手鎖附螺絲 8 顆", False),
])
def test_lock_count_written_after_the_name(text, sure):
    fix = _m(kind="F", other_names=names_of(["物件"]))
    note = _ask(fix, text=text).notes[fix.id]
    assert (note["advice"], note["n"]) == (("repeat", 8) if sure else ("ask", None))
    assert _ask(replace(fix, content={**fix.content, "cycle": _m(kind="F", repeat=8).cycle}), text=text).notes == {} or not sure


def test_two_objects_with_the_same_name_are_not_guessed():
    a, b = _m(), replace(_m(), content={**_m().content, "object_vocab_id": str(uuid.uuid4())})
    r = _ask(a, b)
    assert r.plan is None and r.notes[a.id]["reason"] == "object"


def test_a_long_sentence_is_read_in_linear_work():
    """1000 列：看過的列次數和列數成正比（不比秒數）。"""
    seen = 0

    class Rows(list):
        def __iter__(self):
            nonlocal seen
            for x in super().__iter__():
                seen += 1
                yield x

    for rows, text in (([_m() for _ in range(1000)], "一次拿 99 個螺絲"), ([_m("上蓋"), *(_m(kind="F") for _ in range(999))], "鎖 8 顆螺絲"),
                       ([_m(), *(_m(f"零件{i}甲") for i in range(999))], "一次拿 4 個螺絲")):
        s = ocp._Sentence(Rows(rows), ocp.Wording(text), None, False, lambda v: v, lambda _v: None)
        s.rest, s.fixes = Rows(s.rest), Rows(s.fixes)
        s.row_notes(s.adoption())
        s.fix_note()
    assert 0 < seen < 20 * 3000


# ── 雙手（Howard 2027-01-01 裁決 Q2：雙手各拿 1 個是兩句，右手一句、左手一句）──

@pytest.mark.parametrize("text", ["雙手同時拿 2 個螺絲", "雙手同時拿 4 個螺絲", "雙手一次拿 2 個螺絲", "Pick up 2 screws at once with both hands"])
@pytest.mark.parametrize("rows", [("B",), ("P",), ("P", "P"), ("P", "B")])
def test_both_hands_picking_n_is_never_adopted(text, rows):
    """不算 1 次也不算 2 次：只提醒拆成兩句，不給採用、不說建議數字。"""
    r = _ask(*(_m("螺絲" if "螺絲" in text else "screws", kind=k) for k in rows), text=text)
    (note,) = r.notes.values()
    assert (r.plan, note["reason"], note["n"]) == (None, "both_hands", None)


@pytest.mark.parametrize("text,name", [("雙手抓握主板", "主板"), ("雙手拿起主板放到治具", "主板"), ("Pick up the board with both hands", "board")])
def test_both_hands_on_one_object_is_still_one_sentence(text, name):
    r = _ask(_m(name, kind="B"), text=text)
    assert (r.plan, r.notes) == (None, {})


@pytest.mark.parametrize("text,name", [
    ("Pick up the board with both hands at once", "board"), ("Simultaneously pick up board with two hands", "board"),
    ("Pick up the board by both sides at once", "board"), ("雙手同時拿主板兩個角", "主板"), ("兩手同時拿主板兩側", "主板"),
    ("雙手拿 1 個主板", "主板"), ("雙手拿起主板兩個角", "主板"), ("Pick up a board with both hands", "board"), ("左右手拿 1 個主板", "主板"),
])
def test_hands_and_sides_are_not_a_quantity(text, name):
    """both、two 說的是手或邊，不是拿幾個。"""
    for row in (_m(name), _m(name, kind="B")):
        assert _ask(row, text=text).notes == {}


@pytest.mark.parametrize("text,name", [
    ("雙手拿 2 個螺絲", "螺絲"), ("雙手各拿 1 個螺絲", "螺絲"), ("左右手各拿 1 個螺絲", "螺絲"), ("左手和右手各拿一個螺絲", "螺絲"), ("用雙手從料盒拿取螺絲 2 顆", "螺絲"),
    ("雙手分別拿起一顆螺絲", "螺絲"), ("Pick up 2 screws with both hands", "screws"), ("Pick up one screw with each hand", "screw"),
    ("With both hands, pick up two screws", "screws"), ("Each hand picks up one screw", "screw"),
    ("右手和左手各拿 1 個螺絲", "螺絲"), ("雙手拿螺絲各 1 個", "螺絲"), ("一手拿一個螺絲", "螺絲"), ("雙手拿 2 個把手", "把手"), ("雙手一次拿 2 個把手", "把手"),
])
@pytest.mark.parametrize("freq", [1, 2])
def test_both_hands_picking_without_once_also_asks_for_two_sentences(text, name, freq):
    """沒寫「一次」也要提醒拆句，不給採用。Excel 已預填 2 次也一樣：拆完每句各 2 次會多算，要人確認。"""
    r = _ask(_m(name, freq=freq), _m(name, kind="D", freq=freq), text=text)
    ((row, note),) = r.notes.items()
    assert (r.plan, note["advice"], note["reason"], note["n"], note["frequency"]) == (None, "ask", "both_hands", None, freq)
    for done in ({"dismissed": True}, {"written": True}):
        assert _ask(_m(name, freq=freq, **done), text=text).notes == {}
    # 改過次數、只有右手、還不到 2 次：另一隻手那句還沒補，繼續提醒；到 2 次或按略過才停
    notes = list(_ask(_m(name, freq=freq, frequency_touched=True), text=text).notes.values())
    assert [(x["advice"], x["reason"]) for x in notes] == ([("ask", "other_hand")] if freq == 1 else [])
    assert _ask(_m(name, kind="B", freq=freq, frequency_touched=True), text=text).notes == {}, "列寫雙手：不知道是不是拆過，照舊"


@pytest.mark.parametrize("text,total", [("雙手各拿 1 個螺絲", 2), ("雙手拿 2 個螺絲", 2), ("雙手拿 4 個螺絲", 4), ("雙手一次拿 4 個螺絲", 4), ("雙手各拿 2 個螺絲", 4)])
def test_left_and_right_rows_must_add_up(text, total):
    """已有左、右手兩列：每一列都處理過、而且次數合計等於句中的數量才不再提醒。略過一定有效。"""
    def noted(*rows):
        return len(_ask(*rows, text=text).notes)

    half = total / 2
    touched, skipped = {"frequency_touched": True}, {"dismissed": True}
    assert noted(_m(freq=half), _m(kind="L", freq=half)) == noted(_m(freq=half, **touched), _m(kind="L", freq=half)) == 1
    assert noted(_m(freq=half, **touched), _m(kind="L", freq=half, **touched)) == 0
    assert noted(_m(freq=total, **touched), _m(kind="L", freq=total)) == 1
    assert noted(_m(freq=total, **touched), _m(kind="L", freq=total, **touched)) == 1
    assert noted(_m(freq=total, **skipped), _m(kind="L", freq=total)) == 1
    assert noted(_m(freq=total, **skipped), _m(kind="L", freq=total, **skipped)) == 0
    assert noted(_m(), _m()) == 1 and noted(_m(**touched), _m()) == 1 and noted(_m(**touched), _m(**touched)) == (total > 2)
    if total == 4:
        assert noted(_m(), _m(kind="L")) == 1


def test_only_one_hand_left_keeps_asking_for_the_other():
    for kind in ("P", "L"):
        (note,) = _ask(_m(kind=kind, freq=2, frequency_touched=True), text="雙手拿 4 個螺絲").notes.values()
        assert (note["advice"], note["reason"]) == ("ask", "other_hand")
    assert _ask(_m(freq=4, frequency_touched=True), text="雙手拿 4 個螺絲").notes == {}
    assert _ask(_m(freq=2, frequency_touched=True), text="一手拿一個螺絲").notes == {}


CYCLES["S"] = {"seq": "CM", "m3": {"m_components": [{"verb_code": "m_screw"}]}, "x4": {"x_code": "x_none"}}
CYCLES["T"] = {**CYCLES["S"], "m3": {"m_components": [{"verb_code": "m_screw"}, {"verb_code": "m_push"}]}}


@pytest.mark.parametrize("text,kinds,excel,n", [
    ("鎖附螺絲 8 顆", "S", None, 8), ("拿螺絲，鎖附螺絲 8 次，放回起子", "PS", None, 8), ("拿螺絲，用起子鎖附螺絲", "PS", 8, 8),
    ("拿螺絲，用起子鎖附螺絲", "PS", None, None),  # 沒有數量：不提醒
    ("拿螺絲，滑出螺絲 8 次", "PS", None, None),  # 句子沒寫鎖附：真的是滑出
    ("拿螺絲，鎖附螺絲 8 顆", "SS", None, None), ("拿螺絲，鎖附螺絲 8 顆", "SF", None, None), ("拿螺絲，鎖附螺絲 8 顆", "PT", None, None),
])
def test_a_fastening_row_without_the_fasten_motion_asks_to_choose_it(text, kinds, excel, n):
    notes = _ask(*(_m(kind=k) for k in kinds), text=text, excel=excel, withheld=excel is not None).notes.values()
    assert [x["n"] for x in notes if x["advice"] == "choose_fix"] == ([n] if n else [])


@pytest.mark.parametrize("text", ["拿螺絲，鎖附螺絲到某處 8 次", "鎖附螺絲 8 顆，鎖緊", "鎖附螺絲 8 顆，每個治具一次", "鎖附螺絲 8 顆，鎖附螺絲 4 顆"])
def test_an_unsure_count_is_not_given_when_asking_to_choose_it(text):
    (note,) = [x for x in _ask(_m(), _m(kind="S"), text=text).notes.values() if x["advice"] == "choose_fix"]
    assert note["n"] is None


@pytest.mark.parametrize("text", ["鎖附螺絲第 8 次", "鎖附螺絲後檢查 3 次", "鎖附螺絲並擦拭 2 次"])
def test_a_count_of_something_else_is_not_a_count_of_fastening(text):
    assert ocp.Wording(text).locks == []
    # 不當成鎖附的次數；寫了數量就請人確認（2027-01-02 裁決第 2 題），「第 8 次」是序號，不算
    assert [x["advice"] for x in _ask(_m(kind="S"), text=text).notes.values()] == ([] if "第" in text else ["confirm"])


@pytest.mark.parametrize("text", ["鎖附螺絲每 8 次", "鎖附螺絲旋轉 3 次", "鎖附螺絲到機殼並按壓 8 次", "鎖附螺絲到機殼按壓 8 次", "鎖附螺絲到機殼後檢查 8 次", "鎖附螺絲到機殼第 8 次"])
@pytest.mark.parametrize("kind,advice", [("S", "choose_fix"), ("F", "ask")])
def test_a_count_that_may_not_be_of_fastening_is_asked_without_a_number(text, kind, advice):
    (note,) = _ask(_m(kind=kind), text=text).notes.values()
    assert (note["advice"], note["n"]) == (advice, None)


# 名稱裡有動作字的：不可以當成另一個動作
NAMES_WITH_A_MOTION = ("後蓋", "後殼", "後板", "壓克力板", "轉接板", "推車", "旋轉軸", "測試點", "拉手", "檢查蓋", "壓縮機", "轉子", "插件", "壓條", "推桿", "插座", "貼片")


@pytest.mark.parametrize("text,n", [
    ("鎖附壓板螺絲 4 顆", 4), ("鎖附螺絲到後蓋 8 次", 8), ("鎖附螺絲到按鍵板 4 次", 4),
    *((f"鎖附{x}螺絲 4 顆", 4) for x in NAMES_WITH_A_MOTION), *((f"鎖附螺絲到{x}*4", 4) for x in NAMES_WITH_A_MOTION),
    *((f"鎖附螺絲於{x}上*8次", 8) for x in NAMES_WITH_A_MOTION), *((f"鎖附螺絲到{x} 4 次", 4) for x in NAMES_WITH_A_MOTION)])
def test_names_with_a_motion_word_in_them_still_count(text, n):
    assert [h.n for h in ocp.Wording(text).locks] == [n]


@pytest.mark.parametrize("text", ["滑出螺絲後鎖附螺絲 8 顆", "對準鎖孔，鎖附螺絲 8 顆"])
def test_sliding_out_or_a_screw_hole_is_not_judged(text):
    assert not [x for x in _ask(_m(kind="S"), text=text).notes.values() if x["advice"] == "choose_fix"]


@pytest.mark.parametrize("rows,missing", [
    (("-tool",), True), (("-tool", "F"), True), (("-tool", "P"), False), (("F",), True), (("-tool", "P-"), False), (("M",), False)])
def test_a_missing_pick_row(rows, missing):
    """沒有拿 X 的列才提醒；認不出物件的列可能就是它；改次數補不了，所以照樣提醒。"""
    members = {"-tool": _m("起子"), "F": _m(kind="F", frequency_touched=True, repeat_touched=True), "P": _m(), "P-": _m(None), "M": _m(kind="M")}
    found = _ask(*(members[r] for r in rows), text="拿起子，一次拿 8 顆螺絲鎖附").missing
    assert (found is not None) is missing
    if found:
        assert found[0] == members[rows[0]].id and found[1] == {"n": 8, "name": "螺絲", "evidence": "一次拿 8 顆螺絲鎖附"}


def test_a_repeat_the_field_cannot_hold_is_not_suggested():
    (note,) = _ask(_m(kind="S"), text="用起子鎖附螺絲", excel=120, withheld=True).notes.values()
    assert (note["advice"], note["n"]) == ("choose_fix", None), "重複欄位最多 99"


def test_choosing_it_or_skipping_stops_the_reminder():
    for done in ({"dismissed": True}, {"written": True}):
        assert _ask(_m(kind="S", **done), text="鎖附螺絲 8 顆").notes == {}
    (note,) = _ask(_m(kind="S", repeat_touched=True, frequency_touched=True), text="鎖附螺絲 8 顆").notes.values()
    assert note["advice"] == "choose_fix", "改次數不算：X 格還是沒選鎖附"


def test_a_reminder_to_split_is_shown_on_a_row_that_is_still_open():
    done, open_ = _m(freq=4, written=True), _m(kind="L", freq=4)
    assert list(_ask(done, open_, text="雙手拿 4 個螺絲").notes) == [open_.id]
    done = _m(freq=4, frequency_touched=True)
    assert list(_ask(done, open_, text="雙手拿 4 個螺絲").notes) == [open_.id]


@pytest.mark.parametrize("text", ["雙手不要拿 2 個螺絲", "雙手不可拿 2 個螺絲", "雙手拿第 2 個螺絲", "雙手拿起第2個螺絲", "Pick up the 螺絲 2 cm with both hands",
                                  "Pick up 2 cm with both hands", "雙手拿螺絲 2 cm"])
def test_not_a_number_of_things_for_both_hands(text):
    assert _ask(_m(), text=text).notes == {}


@pytest.mark.parametrize("text", ["一次拿第 2 個螺絲", "鎖附第 2 顆螺絲"])
def test_an_ordinal_is_not_a_quantity(text):
    assert _ask(_m(), text=text).notes == {}


@pytest.mark.parametrize("text", ["雙手各拿 1 個螺絲", "雙手同時拿 2 個螺絲", "雙手拿主板和拿 2 個螺絲"])
def test_rows_already_split_by_hand_are_not_told_to_split(text):
    """AI 已拆成左、右手各一列：只請人確認每一列的次數，不再叫人拆，也不說建議數字。"""
    ((_row, note),) = _ask(_m(), _m(kind="L"), text=text).notes.items()
    assert (note["advice"], note["reason"], note["n"]) == ("ask_rows", None, None)


def test_a_row_marked_both_hands_is_asked_to_split_even_if_the_sentence_does_not_say_so():
    ((_row, note),) = _ask(_m(kind="B"), text="一次拿 2 個螺絲").notes.items()
    assert note["reason"] == "both_hands"


def test_the_reminder_starts_on_the_row_that_picks_up():
    place, pick = _m(kind="D"), _m()
    for text in ("雙手拿 2 個螺絲", "雙手一次拿 2 個螺絲"):
        assert list(_ask(place, pick, text=text).notes) == [pick.id]


@pytest.mark.parametrize("text", ["一次拿 4 個螺絲", "拿起主板，一次拿 4 個螺絲"])
def test_both_hands_on_another_row_does_not_ask_for_a_split(text):
    """雙手標在主板那一列、螺絲是單手：不給採用，也不叫人拆螺絲。"""
    board, screw = _m("主板", kind="B"), _m()
    r = _ask(board, screw, text=text)
    assert r.plan is None and r.notes[screw.id]["reason"] == "sentence"


def test_one_thing_at_a_time_with_an_unclear_part_is_not_a_split():
    """「一次拿兩個角」分不清角是什麼、又沒寫雙手：照一般提醒，列上標雙手也不叫人拆。"""
    for kind in ("P", "B"):
        ((_row, note),) = _ask(_m("主板", kind=kind), text="一次拿兩個角").notes.items()
        assert note["reason"] != "both_hands"


@pytest.mark.parametrize("text", ["雙手拿主板和一次拿 4 個螺絲", "雙手一次拿兩個角"])
def test_one_at_a_time_with_unclear_hands_gets_the_general_reminder(text):
    """寫了「一次」、但分不清雙手拿的是不是它：照一般提醒（同物件好幾列時請人看是哪一列），不走左右手那條。"""
    ((_row, note),) = _ask(_m(), _m(), text=text).notes.items()
    assert (note["advice"], note["reason"]) == ("ask_rows", "sentence")


def test_a_quantity_taken_at_once_is_not_counted_again_as_a_plain_one():
    w = ocp.Wording("雙手拿 2 個墊片，一次拿 4 個螺絲")
    once, plain = w.taken(True)
    assert ([h.n for h in once], [h.n for h in plain]) == ([4], [2])


def test_a_sentence_without_hands_or_parts_reads_its_quantity_as_written():
    w = ocp.Wording("一次拿 4 個螺絲")
    assert w.taken(True) == w.taken(False) == (w.picks, [])
    w = ocp.Wording("一次拿兩個角")
    assert w.taken(True) == (w.picks, []) and w.taken(False) == ([], [])


def test_only_rows_of_the_object_taken_by_both_hands_are_asked():
    board, screw = _m("主板"), _m()
    assert list(_ask(board, screw, text="先拿起主板，雙手拿 2 個螺絲").notes) == [screw.id]
    assert _ask(board, replace(screw, dismissed=True), text="先拿起主板，雙手拿 2 個螺絲").notes == {}


def test_the_reminder_quotes_the_part_of_the_sentence_it_is_about():
    r = _ask(_m(), _m("主板"), text="先拿起主板，雙手拿 2 個螺絲，放到治具")
    assert next(iter(r.notes.values()))["evidence"] == ["雙手拿 2 個螺絲"]
    r = _ask(_m(), _m("主板"), text="先拿起主板，雙手一次拿 2 個螺絲，放到治具")
    assert next(iter(r.notes.values()))["evidence"] == ["一次拿 2 個"]


@pytest.mark.parametrize("text,name", [
    ("雙手拿箱子兩個把手", "箱子"), ("雙手各拿箱子一個把手", "箱子"),
    ("Take one side of the board in each hand", "board"), ("Take 1 end of the board with each hand", "board"), ("雙手同時拿箱子兩個把手", "箱子"),
])
def test_holding_an_object_by_its_parts_is_not_a_quantity(text, name):
    assert _ask(_m(name, kind="B"), text=text).notes == {}


@pytest.mark.parametrize("text", ["Take 1 end with each hand", "雙手各拿一個把手", "雙手同時拿兩個角", "雙手移動到治具一次拿 4 個角", "雙手抓住兩個把手拿起主板", "一次拿 4 個角拿起主板"])
def test_parts_of_something_the_sentence_does_not_name_get_a_neutral_reminder(text):
    """把手、角沒有緊接目標物的名稱，不確定說的是什麼：不叫人拆，也不能沒有提醒。"""
    ((_row, note),) = _ask(_m("主板" if "主板" in text else "治具", kind="B"), text=text).notes.items()
    assert (note["advice"], note["reason"]) == ("ask", "sentence")


@pytest.mark.parametrize("text,name", [("一次拿 4 個角", "角"), ("Pick up 4 corners at once", "corners"), ("一次拿 2 個把手", "把手")])
def test_a_part_that_is_the_object_itself_is_counted(text, name):
    assert _ask(_m(name), text=text).plan is not None


@pytest.mark.parametrize("hand", ["P", "B"])
@pytest.mark.parametrize("text,board,name", [
    ("雙手抓握主板，一次拿 4 個螺絲", "主板", "螺絲"), ("雙手抓握主板並一次拿 4 個螺絲", "主板", "螺絲"), ("一次拿 4 個螺絲，雙手抓握主板", "主板", "螺絲"),
    ("Hold the board with both hands, pick up 4 screws at once", "board", "screws"),
    ("Hold the board with both hands and pick up 4 screws at once", "board", "screws"),
])
def test_hands_that_hold_something_else_do_not_ask_for_a_split(text, board, name, hand):
    """雙手說的是主板：螺絲照一般「一次拿 N 個」提醒，不叫人拆左右手；看不懂就不給採用。"""
    r = _ask(_m(board, kind="B"), _m(name, kind=hand), text=text)
    ((_row, note),) = r.notes.items()
    assert (r.plan, note["reason"]) == (None, "sentence")


@pytest.mark.parametrize("text", ["雙手拿 2 個螺絲" * 250, "雙手" * 1000, "pick up 2 screws with both hands " * 60, "拿" * 2000 + "雙手", "主板兩個角" * 400])
def test_long_sentences_about_hands_are_read_quickly(text):
    start = time.perf_counter()
    _ask(_m(), _m("主板", kind="B"), text=text)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("hand", ["P", "B"])
@pytest.mark.parametrize("text", [
    "雙手移到料盒，一次拿 2 個螺絲", "雙手移至料盒，一次拿 2 個螺絲", "一次拿 2 個螺絲，雙手放到治具", "一次拿 2 個螺絲，雙手放入治具", "一次拿 2 個螺絲，用雙手放到治具",
    "一次拿 2 個螺絲，雙手對準治具", "雙手拿起主板，一次拿 2 個螺絲", "一次拿 2 個螺絲，兩手安裝", "左右手移到料盒，一次拿 2 個螺絲", "一手移到料盒，一次拿 2 個螺絲",
])
def test_any_mention_of_both_hands_blocks_adoption(text, hand):
    """雙手寫在哪個動作上都一樣：一律不給採用；看不出是雙手各拿一個時只請人確認，不叫人拆。"""
    r = _ask(_m("主板"), _m(kind=hand), _m(kind="D"), _m("治具"), _m("料盒"), text=text)
    assert r.plan is None and {n["reason"] for n in r.notes.values()} <= {"sentence", None} and r.notes


def test_a_row_marked_both_hands_blocks_adoption():
    assert _ask(_m(kind="B"), text="一次拿 4 個螺絲").plan is None
    assert _ask(_m(), _m("主板", kind="B"), text="拿起主板，一次拿 4 個螺絲").plan is None


@pytest.mark.parametrize("text,board,name", [("雙手抓握主板並拿 2 個螺絲", "主板", "螺絲"), ("Hold the board with both hands and pick up 2 screws", "board", "screws")])
def test_unclear_hands_get_a_neutral_reminder_even_without_once(text, board, name):
    ((_row, note),) = _ask(_m(board, kind="B"), _m(name), text=text).notes.items()
    assert note["reason"] == "sentence"


def test_both_hands_text_asks_for_two_sentences_and_promises_nothing():
    """文案：請拆成右手、左手各一句；不可說系統會自動拆，也不可說哪一句工時算 0（SIMO 由人標，ADR-020）。"""
    root = Path(__file__).resolve().parents[2] / "src/frontend/src/shared/i18n/resources"
    for lang, want, never in (("zh-TW", ("右手", "左手", "兩句", "1 個", "次數各自設定", "略過"), ("自動", "SIMO", "算 0", "不計")),
                              ("en", ("right hand", "left hand", "two sentences", "one", "its own times", "dismiss"), ("automatic", "simo", "zero", " 0"))):
        (line,) = re.findall(r"\n        both_hands: '([^']*)'", (root / f"{lang}.ts").read_text(encoding="utf-8"))
        line = line if lang == "zh-TW" else line.lower()
        assert all(w in line for w in want) and not any(w in line for w in never), line


def test_the_neutral_reminder_also_says_what_to_do_when_each_hand_takes_one():
    root = Path(__file__).resolve().parents[2] / "src/frontend/src/shared/i18n/resources"
    for lang, want in (("zh-TW", "若是兩手各拿，請拆成右手一句、左手一句"), ("en", "If each hand picks up one, split it into one sentence for the right hand and one for the left hand")):
        assert re.search(rf"\n        sentence: '[^']*{want}", (root / f"{lang}.ts").read_text(encoding="utf-8")), lang


def test_every_code_has_a_text_in_both_languages():
    root = Path(__file__).resolve().parents[2] / "src/frontend/src/shared/i18n/resources"
    for lang in ("zh-TW", "en"):
        src = (root / f"{lang}.ts").read_text(encoding="utf-8")
        for block, codes in (("countKeep", KeepReason), ("countBlocked", BlockReason), ("countAdvice", Advice)):
            body = src.split(f"      {block}: {{", 1)[1].split("\n      }", 1)[0]
            missing = [c for c in get_args(codes) if f"\n        {c}:" not in body]
            assert not missing, f"{lang} {block} 缺 {missing}"
