"""寫了數量但沒寫「一次」→ 請人確認次數（Howard 2027-01-02 裁決第 2 題）。純函式。"""
from __future__ import annotations

import itertools
import re
import uuid
from dataclasses import replace

import pytest
from test_object_count_plan import _ask, _m

from ddm_v2.nlp.quantities import _NOT_UNIT_ZH, _STATED_EN, stated_counts
from ddm_v2.services.v2.object_count_plan import Wording

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text,n,times", [
    ("拿 3 個把手", 3, False), ("按壓 3 次", 3, True), ("拿四張標籤", 4, False), ("擦拭 2 次", 2, True), ("擦拭兩次", 2, True), ("擦拭二次", 2, True),
    ("按 2 下", 2, True), ("鎖附螺絲 x8", 8, True), ("拿排線插入，共 3 條", 3, False), ("按壓3次確認到位", 3, True), ("拿 4 顆 M3 螺絲", 4, False),
    ("擦拭 3 遍", 3, True), ("按壓兩回", 2, True), ("拿 2 卷膠帶", 2, False), ("拿 3 袋螺絲", 3, False), ("搬 2 箱主板", 2, False), ("拿兩份文件", 2, False),
    ("拿 2 台風扇", 2, False), ("Clean 2 slots", 2, False), ("Press 3 times", 3, True), ("Wipe twice", 2, True), ("Take four labels", 4, False), ("Install 4 M3 screws", 4, False),
])
def test_a_stated_count_is_read(text, n, times):
    assert [(c.n, c.times) for c in stated_counts(Wording(text).text)] == [(n, times)]


@pytest.mark.parametrize("text", [
    # 尺寸、時間、角度、力
    "移動 30 cm", "拿 M3x8 螺絲", "規格 10x20 mm", "按壓 3 秒", "等待 5 分鐘", "旋轉 90 度", "用 5 Nm 鎖緊", "Move 30 cm", "Press 3 seconds", "停 3 個小時",
    # 編號、序數、型號
    "拿 A3 支架", "拿 A4 條碼", "拿 3 號治具", "放到第 2 個料盒", "第二次擦拭", "DIMM2 條碼", "插入 PCIe x16 插槽", "Station 3 clamps",
    # 名稱的一部分、人數、手
    "二次側接頭", "進行二次確認", "三次元量測", "三片式外殼", "拿 2 支架", "十字起子", "2 個人搬", "兩手拿主板", "Insert 4 pin connector", "Use 2 hands",
    # 否定、上限、每 N 個、就是 1
    "Insert 8 GB module", "Insert 2 TB SSD", "Install 12 V battery", "Install 2 U server", "Move 3 meters", "Move 3 feet", "Move 1 foot", "Connect 3 phase motor",
    "Take 2 sided tape", "Take 4 inches", "拿 2 片裝散熱片", "拿兩件組工具", "拿 2 回路開關",
    "不可拿 3 個", "最多拿 3 個", "每 3 個檢查一次", "Do not take 3 screws", "拿一個螺絲", "按壓 1 次",
])
def test_numbers_that_are_not_counts_are_left_alone(text):
    assert stated_counts(Wording(text).text) == [] and _ask(_m(), text=text).notes == {}


@pytest.mark.parametrize("text,kind", [("拿 3 個把手", "P"), ("按壓 3 次", "M"), ("拿四張標籤", "P"), ("擦拭 2 次", "M")])
def test_the_four_examples_of_the_ruling(text, kind):
    """提醒確認，不給採用、不說建議值；改過次數、按「略過」就不再提醒。"""
    n = stated_counts(Wording(text).text)[0].n
    m = _m("把手" if "把手" in text else "標籤", kind=kind)
    r = _ask(m, text=text)
    assert r.plan is None and r.notes[m.id]["advice"] == "confirm" and r.notes[m.id]["n"] is None and r.notes[m.id]["evidence"] == [text]
    for done in (replace(m, content={**m.content, "frequency": n}), replace(m, frequency_touched=True), replace(m, dismissed=True), replace(m, written=True)):
        assert _ask(done, text=text).notes == {}
    other = replace(m, content={**m.content, "frequency": n + 1})
    assert _ask(other, text=text).notes[m.id]["frequency"] == n + 1, "次數和句子不同：還是請人確認"


def test_the_repeat_of_a_slot_counts_too():
    assert _ask(_m(repeat=3), text="拿 3 個螺絲").notes == {}
    assert _ask(_m(repeat=3, freq=2), text="拿 6 個螺絲").notes == {}


def test_pick_and_place_rows_are_both_looked_at():
    pick, place = _m("把手"), _m("把手", "D")
    text = "拿 3 個把手放到機殼"
    assert list(_ask(pick, place, text=text).notes) == [pick.id]
    done = replace(pick, content={**pick.content, "frequency": 3}, frequency_touched=True)
    assert list(_ask(done, place, text=text).notes) == [place.id], "只改了拿，放的那一列還是 1 次"
    assert _ask(done, replace(place, dismissed=True), text=text).notes == {}


def test_another_object_is_not_asked_about():
    board, screw = _m("主板"), _m("螺絲")
    assert list(_ask(board, screw, text="拿主板，拿 3 個螺絲").notes) == [screw.id]


def test_a_count_of_times_goes_to_the_row_that_moves():
    pick, press = _m("標籤", "D"), _m("標籤", "M")
    text = "拿標籤貼到機殼，按壓 3 次"
    assert list(_ask(pick, press, text=text).notes) == [press.id]
    assert _ask(pick, replace(press, content={**press.content, "frequency": 3}), text=text).notes == {}


def test_rows_already_split_into_n_are_not_asked_about():
    assert _ask(_m(), _m(), _m(), text="拿 3 個螺絲").notes == {}


def test_holding_by_the_handles_is_not_a_count():
    assert _ask(_m("機殼"), text="抓住 2 個把手搬機殼").notes == {}


def test_sentences_that_say_at_once_keep_their_own_reminder():
    (note,) = _ask(_m(), text="一次拿 4 個螺絲").notes.values()
    assert note["advice"] == "adopt"


@pytest.mark.parametrize("unit", _NOT_UNIT_ZH)
def test_every_unit_still_works_after_the_sentence_is_normalized(unit):
    """句子會先轉成繁體標準字（台→臺）：量詞表的每一個字都要用正規化後的句子驗證。"""
    for text in (f"拿 3 {unit}螺絲", f"拿三{unit}螺絲"):
        assert [c.n for c in stated_counts(Wording(text).text)] == [3], Wording(text).text


def _english_verbs():
    """`_STATED_EN` 裡的每個動詞：直接從樣式取出，以後加的也會驗到。"""
    table = re.search(r"\(\?:(place\|[a-z|?]+)\)", _STATED_EN.pattern)
    assert table is not None
    return [*table.group(1).replace("?", "").split("|"), "pick", "pick up", "picks", "picking", "take", "takes", "taking", "grab", "grabs", "grasp", "get", "gets"]


@pytest.mark.parametrize("verb", _english_verbs())
def test_every_english_verb_still_works_after_the_sentence_is_normalized(verb):
    """句子會先去掉英文複數的 s（press 變成 pres）。"""
    text = f"{verb.capitalize()} 2 buttons"
    assert [(c.n, c.times) for c in stated_counts(Wording(text).text)] == [(2, False)], Wording(text).text
    m = _m("button", kind="M")
    assert _ask(m, text=text).notes[m.id]["advice"] == "confirm"


def test_press_after_a_pick_is_about_the_press():
    pick, press = _m("label"), _m("label", "M")
    assert list(_ask(pick, press, text="Take the label and press 3 times").notes) == [press.id]


# ── 「重複 N 次」：說的是整段動作 ──

@pytest.mark.parametrize("how", ["改次數", "略過"])
@pytest.mark.parametrize("text,rows,asked", [
    ("拿螺絲放到治具，重複 3 次", ["螺絲 P", "螺絲 D"], [0, 1]),
    ("拿螺絲放到治具，按壓按鈕，重複以上動作 3 次", ["螺絲 P", "螺絲 D", "按鈕 M"], [0, 1, 2]),
    ("拿螺絲放到治具，按壓按鈕，重覆以上動作，共 3 次", ["螺絲 P", "螺絲 D", "按鈕 M"], [0, 1, 2]),
    ("拿起子，鎖附螺絲，擦拭機殼，重複 3 次", ["起子 P", "螺絲 F", "機殼 M"], [1, 2]),
    ("Take the screw, press the button, repeat 3 times", ["screw P", "button M"], [0, 1]),
])
def test_repeat_looks_at_every_row_but_the_tool(text, rows, asked, how):
    """不論先處理哪一列，還有沒看過的列就繼續提醒；全部看過才消失。"""
    for order in itertools.permutations(asked):
        now = [_m(*r.split()) for r in rows]
        for done in range(len(order) + 1):
            notes = {k for k, m in enumerate(now) if _ask(*now, text=text).notes.get(m.id, {}).get("advice") == "confirm"}
            assert notes == set(sorted(set(asked) - set(order[:done]))[:1]), (order, done)
            if done < len(order):
                now[order[done]] = (_set if how == "改次數" else _skip)(now[order[done]], 3)


def test_repeat_only_moves_its_own_count():
    """「按壓 2 次，重複以上動作 3 次」：2 只說按壓；名稱裡的「重複」不算。"""
    pick, press = _m("螺絲"), _m("按鈕", "M")
    text = "拿螺絲，按壓按鈕 2 次，重複以上動作 3 次"
    notes = _ask(pick, press, text=text).notes
    assert notes[press.id]["evidence"] == ["按壓按鈕 2 次"] and notes[pick.id]["evidence"] == ["重複以上動作 3 次"]
    named, button = _m("重複貼標籤"), _m("按鈕", "M")
    assert list(_ask(named, button, text="拿重複貼標籤，按壓按鈕 3 次").notes) == [button.id]


def test_repeat_is_done_only_when_every_action_was_split():
    a, b, press = _m("螺絲"), _m("螺絲"), _m("按鈕", "M")
    text = "拿螺絲，按壓按鈕，重複 2 次"
    assert list(_ask(a, b, press, text=text).notes) != [], "只有拿的列拆成兩列，按壓還是一列"
    assert _ask(a, b, press, _m("按鈕", "M"), text=text).notes == {}


@pytest.mark.parametrize("name,text", [("6 個孔支架", "拿 6 個孔支架"), ("兩件組工具", "拿兩件組工具"), ("2 片裝散熱片", "拿 2 片裝散熱片"), ("支架 3 個孔", "拿支架 3 個孔")])
def test_a_number_in_the_name_is_not_a_count(name, text):
    assert _ask(_m(name), text=text).notes == {}
    assert _ask(_m(name), text=text.replace("拿", "拿 4 個")).notes, "前面另外寫的數量照算"


def test_a_name_that_is_only_a_count_and_an_object_is_still_a_count():
    assert _ask(_m("3 個把手"), text="拿 3 個把手").notes


# ── 一句有好幾個數量：各自判斷 ──

def _set(m, n):
    return replace(m, content={**m.content, "frequency": n}, frequency_touched=True)


def _skip(m, _n):
    return replace(m, dismissed=True)


# 句子、每一列（物件 種類）、每個數量：該做幾次、說的是哪幾列
MULTI = [
    ("拿 3 個螺絲，按壓 3 次", ["螺絲 P", "按鈕 M"], [(3, [0]), (3, [1])]),
    ("拿 3 個螺絲，按壓 2 次", ["螺絲 P", "螺絲 M"], [(3, [0]), (2, [1])]),
    ("拿 3 個墊片放到治具，按壓按鈕 2 次", ["墊片 P", "墊片 D", "按鈕 M"], [(3, [0, 1]), (2, [2])]),
    ("拿墊片放到治具，按壓按鈕 2 次", ["墊片 P", "墊片 D", "按鈕 M"], [(2, [2])]),
    ("拿 3 個螺絲和 2 個墊片", ["螺絲 P", "墊片 P"], [(3, [0]), (2, [1])]),
    ("拿螺絲 3 顆，拿墊片 2 片", ["螺絲 P", "墊片 P"], [(3, [0]), (2, [1])]),
    ("擦拭機殼 2 次，按壓按鈕 3 次", ["機殼 M", "按鈕 M"], [(2, [0]), (3, [1])]),
    ("Take 3 screws, press the button 2 times", ["screws P", "button M"], [(3, [0]), (2, [1])]),
]


@pytest.mark.parametrize("how", [_set, _skip], ids=["改次數", "略過"])
@pytest.mark.parametrize("text,rows,counts", MULTI, ids=[c[0] for c in MULTI])
def test_each_count_looks_only_at_its_own_rows(text, rows, counts, how):
    """不論先處理哪一列：只有那一列自己的數量會消失，其他數量照樣提醒；全部處理完才沒有提醒。"""
    fresh = [_m(*r.split()) for r in rows]
    need = {i: n for n, own in counts for i in own}
    for order in itertools.permutations(range(len(rows))):
        now, handled = list(fresh), set()
        for i in order:
            now[i] = how(now[i], need.get(i, 5))  # 沒有數量的列：改成 5 次也不影響別列
            handled.add(i)
            left = {next(j for j in own if j not in handled) for _n, own in counts if set(own) - handled}
            assert {k for k, m in enumerate(now) if m.id in _ask(*now, text=text).notes} == left, (order, handled)


def test_when_the_row_is_not_clear_the_reminder_stays():
    """對不出是哪一列：每個可能的列都看過才停；同一列有兩個數量時，改成別的次數分不出改的是哪一個。"""
    a, b = _m("機殼", "M"), _m("蓋板", "M")
    assert list(_ask(_set(a, 5), b, text="擦乾淨，按壓 3 次").notes) == [b.id]
    only = _m("螺絲")
    assert _ask(_set(only, 3), text="拿 3 個螺絲，按壓 2 次").notes[only.id]["evidence"] == ["按壓 2 次"]
    assert _ask(_skip(only, 0), text="拿 3 個螺絲，按壓 2 次").notes == {}


@pytest.mark.parametrize("text,rows,row,evidence", [
    ("鎖附螺絲 4 顆，擦拭機殼 2 次", ["螺絲 F", "機殼 M"], 1, "擦拭機殼 2 次"),
    ("一次拿 4 個螺絲放到治具，按壓 3 次", ["螺絲 P", "螺絲 D", "按鈕 M"], 2, "按壓 3 次"),
])
def test_other_counts_next_to_an_older_pattern_are_checked_too(text, rows, row, evidence):
    members = [_m(*r.split()) for r in rows]
    notes = _ask(*members, text=text).notes
    assert notes[members[row].id]["advice"] == "confirm" and notes[members[row].id]["evidence"] == [evidence]
    assert notes[members[0].id]["advice"] != "confirm", "舊句型的提醒不變"
    others = [m if i == row else replace(m, dismissed=True) for i, m in enumerate(members)]
    assert list(_ask(*others, text=text).notes) == [members[row].id]


def test_rows_split_by_the_ai_do_not_hide_another_count():
    a, b, press = _m("把手", "D"), _m("把手", "D"), _m("按鈕", "M")
    assert _ask(a, b, text="拿兩個把手放到治具").notes == {}
    assert list(_ask(a, b, press, text="拿兩個把手放到治具，按壓按鈕 3 次").notes) == [press.id]


# ── 次數說的是哪個動作：不可以掛在拿的列 ──

def _asked(text, *rows):
    return {i for i, m in enumerate(rows) if m.id in _ask(*rows, text=text).notes}


KNOWN = [
    ("拿抹布擦拭機殼 3 次", "抹布", "機殼"), ("拿條碼機掃描條碼 2 次", "條碼機", "條碼"), ("拿刷子清潔機殼 3 次", "刷子", "機殼"), ("拿開關測試 3 次", "開關", "開關"),
    ("拿標籤按 3 次", "標籤", "標籤"), ("拿剪刀剪線材 3 次", "剪刀", "線材"), ("拿刷子刷機殼 3 次", "刷子", "機殼"), ("拿主板檢查 3 次", "主板", "主板"),
    ("拿主板確認 3 次", "主板", "主板"), ("拿袋子拍 3 次", "袋子", "袋子"), ("拿槌子敲機殼 3 次", "槌子", "機殼"), ("拿螺絲固定 3 次", "螺絲", "螺絲"),
    ("Take the label and wipe 3 times", "label", "label"), ("Take the cloth and clean the cover 3 times", "cloth", "cover"),
    *[(f"Take the label and {v} the cover 3 times", "label", "cover") for v in ("scan", "check", "inspect", "test", "tap", "peel", "stick", "apply", "remove")],
]
# 動詞表沒有的動作，另一列的物件接在後面：看得出是那一列
UNKNOWN_NAMED = [
    ("拿抹布拋光機殼 3 次", "抹布", "機殼"), ("拿氣槍吹機殼 3 次", "氣槍", "機殼"), ("拿棒子搖晃瓶子 3 次", "棒子", "瓶子"),
    ("Take the cloth and polish the cover 3 times", "cloth", "cover"), ("Take the bar and shake the bottle 3 times", "bar", "bottle"),
]
# 看不出是哪一列：兩列都要看過
UNKNOWN = [("拿瓶子搖晃 3 次", "瓶子", "瓶子"), ("拿主板吹 3 次", "主板", "主板"), ("拿機殼拋光 3 次", "機殼", "機殼"),
           ("Take the bottle and shake 3 times", "bottle", "bottle"), ("Take the cover and polish 3 times", "cover", "cover")]


@pytest.mark.parametrize("how", [_set, _skip], ids=["改次數", "略過"])
@pytest.mark.parametrize("text,obj,target", [*KNOWN, *UNKNOWN_NAMED])
def test_a_count_of_another_action_never_hangs_on_the_pick(text, obj, target, how):
    n = stated_counts(Wording(text).text)[0].n
    pick, act = _m(obj), _m(target, "M")
    assert _asked(text, pick, act) == {1}, "都沒改"
    assert _asked(text, how(pick, n), act) == {1}, "只改拿的列：動作還是 1 次"
    assert _asked(text, pick, how(act, n)) == set(), "只改動作的列就對了"
    for kind in "PM":  # 只有一列
        only = _m(obj, kind)
        assert _asked(text, only) == {0} and _asked(text, how(only, n)) == set()


@pytest.mark.parametrize("how", [_set, _skip], ids=["改次數", "略過"])
@pytest.mark.parametrize("text,obj,target", UNKNOWN)
def test_an_unknown_action_keeps_asking_until_its_row_was_looked_at(text, obj, target, how):
    pick, act = _m(obj), _m(target, "M")
    assert _asked(text, pick, act) == {1}, "先指動作的列"
    assert _asked(text, how(pick, 3), act) == {1}
    assert _asked(text, pick, how(act, 3)) == {0}
    assert _asked(text, how(pick, 3), how(act, 3)) == set()
    for kind in "PM":
        only = _m(obj, kind)
        assert _asked(text, only) == {0} and _asked(text, how(only, 3)) == set()


def test_an_unknown_action_is_done_when_its_rows_were_split():
    pick, a, b, c = _m("瓶子"), _m("瓶子", "M"), _m("瓶子", "M"), _m("瓶子", "M")
    assert _asked("拿瓶子搖晃 3 次", pick, a, b, c) == set()
    assert _asked("拿瓶子搖晃 3 次", pick, _m("瓶子"), _m("瓶子"), a) == {3}, "拆開的是拿的列，不是搖晃"


@pytest.mark.parametrize("text,rows,asked", [
    ("拿抹布 3 次，擦拭機殼", ["抹布 P", "機殼 M"], {0}),
    ("拿機殼上的標籤 3 次，擦拭機殼", ["標籤 P", "機殼 M"], {0}),
    ("Take the screw 3 times, press the button", ["screw P", "button M"], {0}),
])
def test_a_count_of_picks_or_places_stays_there(text, rows, asked):
    assert _asked(text, *[_m(*r.split()) for r in rows]) == asked


def test_a_count_of_placing_is_about_the_place_row():
    pick, place, press = _m("螺絲"), _m("螺絲", "D", other_names=("治具",)), _m("按鈕", "M")
    assert _asked("拿螺絲放到治具 3 次，按壓按鈕", pick, place, press) == {1}


def test_a_word_of_an_unknown_name_is_not_taken_for_sure_as_an_action():
    """「機殼旁的標籤」「新標籤」多了看不懂的字：不確定，兩列都看過才停。"""
    for text in ("拿機殼旁的標籤 3 次，擦拭機殼", "拿新標籤 3 次，擦拭機殼", "Remove the 標籤 3 times, press the 機殼"):
        rows = [_m("標籤"), _m("機殼", "M")]
        for first, second in ((0, 1), (1, 0)):
            now = list(rows)
            now[first] = _set(now[first], 3)
            assert _asked(text, *now) == {second}
            now[second] = _set(now[second], 3)
            assert _asked(text, *now) == set()


@pytest.mark.parametrize("text,rows,asked", [
    # 直接接一個動作：只看那個動作
    ("拿墊片，重複按壓按鈕 3 次", ["墊片 P", "按鈕 M"], {1}), ("拿墊片，重複擦拭機殼 3 次", ["墊片 P", "機殼 M"], {1}), ("拿墊片重複按壓按鈕，共 3 次", ["墊片 P", "按鈕 M"], {1}),
    ("按壓按鈕，重複拿取墊片 3 次", ["按鈕 M", "墊片 P"], {1}), ("拿墊片，重複旋轉按鈕 3 次", ["墊片 P", "按鈕 M"], {1}),
    ("Take the pad, repeat pressing the button 3 times", ["pad P", "button M"], {1}), ("Take the pad, repeatedly wipe the cover 3 times", ["pad P", "cover M"], {1}),
    # 以上、上述、動作、全部、共、數字，看不懂的字，好幾個動作：全部
    *[(f"拿墊片，按壓按鈕，重複{w} 3 次", ["墊片 P", "按鈕 M"], {0, 1}) for w in ("", "以上動作", "上述按壓動作", "動作", "全部", "，共", "拋光機殼", "用力按壓", "拿墊片並按壓按鈕", "拿墊片按壓按鈕", "按壓按鈕拋光")],
    ("Take the pad, press the button, repeat the above 3 times", ["pad P", "button M"], {0, 1}),
])
def test_what_repeat_is_about(text, rows, asked):
    """不論先處理哪一列：說到的每一列都看過才停，沒說到的列不問。"""
    for order in itertools.permutations(range(len(rows))):
        now, left = [_m(*r.split()) for r in rows], set(asked)
        for i in order:
            assert _asked(text, *now) == set(sorted(left)[:1]), order
            now[i] = _set(now[i], 3)
            left.discard(i)
        assert _asked(text, *now) == set()


# ── AI 把動作也回成拿放列、又沒有物件 ──

def _bare(kind):
    return _m(None, kind, names=())


@pytest.mark.parametrize("how", [_set, _skip], ids=["改次數", "略過"])
@pytest.mark.parametrize("text,rows", [
    ("拿蓋板蓋上機殼 3 次", ["蓋板 P", "- D"]), ("拿抹布擦拭機殼 3 次", ["抹布 D", "- D"]), ("拿抹布擦拭 3 次", ["抹布 D", "機殼 D"]),
    ("拿抹布擦拭機殼 3 次", ["抹布 P", "- D"]), ("拿抹布擦拭機殼 3 次", ["抹布 P", "- P"]), ("拿抹布拋光 3 次", ["抹布 D", "機殼 D"]),
    ("Take the cover and polish the case 3 times", ["cover P", "- D"]), ("Take the cloth and wipe the case 3 times", ["cloth D", "- D"]),
    ("Take the cloth and wipe 3 times", ["cloth D", "case D"]),
])
def test_an_action_returned_as_pick_and_place_is_still_asked_about(text, rows, how):
    def build():
        return [_bare(r.split()[1]) if r[0] == "-" else _m(*r.split()) for r in rows]

    take, act = build()
    assert _asked(text, take, act), "都沒改"
    assert _asked(text, how(take, 3), act) == {1}, "只改拿的列：動作還是 1 次，不可消失"
    assert _asked(text, take, how(act, 3)) <= {0}
    assert _asked(text, how(take, 3), how(act, 3)) == set()
    assert 3 in _asked(text, *[replace(take, id=uuid.uuid4()) for _ in range(3)], act), "拿的列拆成三列，動作還是一列"
    only = build()[0]
    assert _asked(text, only) == {0} and _asked(text, how(only, 3)) == set()


@pytest.mark.parametrize("text", ["拿抹布擦拭機殼 3 次，按壓按鈕", "拿蓋板蓋上機殼 3 次，按壓按鈕"])
def test_a_later_action_does_not_hide_the_row_without_an_object(text):
    take, act, press = _m("抹布" if "抹布" in text else "蓋板"), _bare("D"), _m("按鈕", "M")
    assert 1 in _asked(text, _set(take, 3), act, _set(press, 3))


def test_fixing_by_another_row_is_asked_about():
    take, place, fix = _m("蓋板"), _m("蓋板", "D"), _m("螺絲", "F")
    assert _asked("拿蓋板固定 3 次", _set(take, 3), _set(place, 3), fix) == {2}


def test_pressing_does_not_ask_about_a_place_row_without_an_object():
    assert _asked("拿標籤貼到機殼，按壓 3 次", _m("標籤"), _bare("D"), _m("標籤", "M")) == {2}
