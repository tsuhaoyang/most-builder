"""模擬 LB General 動作分類（lb_general_action_dictionary.json；LB ADR-051）。"""
from __future__ import annotations

import pytest

from ddm_v2.lb_projection.general_dictionary import ROLE_CATEGORY, classify_general_action, general_action_text

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text,expected", [
    ("take chassis from cart onto conveyor", "first_station_once"),
    ("Put the chassis ON THE CONVEYOR", "first_station_once"),
    ("transport unit", "outbound"),
    ("push to the next station", "outbound"),
    ("scan the S/N", "inbound"),
    ("take the scanner and scan the S/N", "inbound"),
    ("pick up the label", "inbound"),
    ("put down the scanner", "inbound"),
    # 優先序：first_station_once > outbound > inbound
    ("take it from cart", "first_station_once"),
    ("take the scanner to the next station", "outbound"),
    ("scan it from the cart", "first_station_once"),
])
def test_classification(text, expected) -> None:
    assert classify_general_action(text) == expected


@pytest.mark.parametrize("text", [
    "move the unit to fixture",
    "",
    "   ",
    "input the data",        # 'put' 不會命中 'input'（整詞比對）
    "remove the cover",      # 'move' 不在字典，也不是 'remove' 的子字串命中
    "pick the part",         # 'pick up' 要連續
    "pick it up",            # 詞不連續
    "fromcart",
])
def test_unmatched(text) -> None:
    assert classify_general_action(text) is None


def test_word_boundaries_use_letters_and_digits_only() -> None:
    assert classify_general_action("take-from/cart") == "first_station_once"  # 標點當分隔
    assert classify_general_action("transport2") is None  # 'transport2' 是一個詞


def test_action_text_falls_back_to_action_type_when_blank() -> None:
    assert general_action_text("  ", "scan") == "scan"
    assert general_action_text("take x", "scan") == "take x"
    assert general_action_text(None, None) == ""


def test_role_mapping() -> None:
    assert ROLE_CATEGORY == {"take_unit": "first_station_once", "scanner": "inbound", "transport": "outbound"}
