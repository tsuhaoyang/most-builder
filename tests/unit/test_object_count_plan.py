"""句子寫了數量時，各列要做幾次（ADR-049 2026-12-31、2027-01-01 追記）：能不能採用、提醒哪一列。純函式。

句子矩陣在 `tests/_sentence_cases.py`，這裡用真的解析後處理（`_run`）得到各列，再跑同一套判斷；
`tests/integration/test_sentence_counts.py` 用同一張表走 API 到工時表總 TMU。
"""
from __future__ import annotations

import random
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
    left = tuple(i for i, m in enumerate(members) if m.id in reading.notes)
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
    if _head_would_remind(case) and not _read(members, case.text, snaps).notes:
        assert any(m.frequency != 1 and m.frequency in ocp.Wording(case.text).numbers for m in members), case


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


# ── 待 Howard 裁決 Q2：換答案只改一個常數 ──

@pytest.mark.parametrize("picks,n,adopt,hinted", [(None, 2, False, True), (1, 2, True, True), (2, 2, False, False), (2, 4, False, True)])
def test_q2_answers(monkeypatch, picks, n, adopt, hinted):
    monkeypatch.setattr(ocp, "BOTH_HANDS_PICKS", picks)
    r = _ask(_m(kind="B"), text=f"雙手同時拿 {n} 個螺絲")
    assert (r.plan is not None, bool(r.notes)) == (adopt, hinted)


def test_every_code_has_a_text_in_both_languages():
    root = Path(__file__).resolve().parents[2] / "src/frontend/src/shared/i18n/resources"
    for lang in ("zh-TW", "en"):
        src = (root / f"{lang}.ts").read_text(encoding="utf-8")
        for block, codes in (("countKeep", KeepReason), ("countBlocked", BlockReason), ("countAdvice", Advice)):
            body = src.split(f"      {block}: {{", 1)[1].split("\n      }", 1)[0]
            missing = [c for c in get_args(codes) if f"\n        {c}:" not in body]
            assert not missing, f"{lang} {block} 缺 {missing}"
