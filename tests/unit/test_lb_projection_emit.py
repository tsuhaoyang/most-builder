"""emit.to_row：整數欄一律以 int 寫出（LB 讀整數欄不接受 `3.0`），不合就丟錯。"""
from __future__ import annotations

from decimal import Decimal

import pytest

from ddm_v2.lb_projection.emit import COLUMNS, LbTask, to_row, write_csv

pytestmark = pytest.mark.unit


def _t(**kw):
    base = {"task_id": 1, "action": "a", "source_wi_row_id": "r", "action_type": "op"}
    base.update(kw)
    return LbTask(**base)


def test_row_has_all_columns_in_order_and_ints_as_text() -> None:
    row = to_row(_t(task_id=3, group=30, atomic_group=21, duration=2160, quantity=8, fixed_station=6, predecessors=[1, 2]))
    assert list(row) == list(COLUMNS)
    assert (row["task_id"], row["group"], row["atomic_group"], row["duration"], row["quantity"], row["fixed_station"]) == (
        "3", "30", "21", "2160", "8", "6")
    assert row["predecessors"] == "1,2"
    assert row["offline_flag"] == "0"
    assert row["group"] != "" and to_row(_t())["group"] == ""  # None → 空


@pytest.mark.parametrize("value", [3.0, Decimal("3"), Decimal("3.0"), 3])
def test_integral_numbers_become_int_text(value) -> None:
    row = to_row(_t(task_id=value, group=value, atomic_group=value, duration=value, quantity=value, fixed_station=value,
                    predecessors=[value]))
    assert {row[c] for c in ("task_id", "group", "atomic_group", "duration", "quantity", "fixed_station", "predecessors")} == {"3"}


@pytest.mark.parametrize("field", ["task_id", "group", "atomic_group", "duration", "quantity", "fixed_station", "offline_flag"])
@pytest.mark.parametrize("bad", [True, 1.5, Decimal("2.5"), "3", float("nan"), float("inf"), object()])
def test_non_integers_raise(field, bad) -> None:
    with pytest.raises(ValueError):
        to_row(_t(**{field: bad}))


@pytest.mark.parametrize("bad", [0, -1])
def test_task_id_and_predecessors_must_be_positive(bad) -> None:
    with pytest.raises(ValueError):
        to_row(_t(task_id=bad))
    with pytest.raises(ValueError):
        to_row(_t(predecessors=[bad]))


@pytest.mark.parametrize("bad", [True, 1.5, "2"])
def test_predecessor_values_are_strict_too(bad) -> None:
    with pytest.raises(ValueError):
        to_row(_t(predecessors=[bad]))


def test_write_csv_is_newline_utf8_no_bom_and_header() -> None:
    text = write_csv([_t(task_id=1), _t(task_id=2, predecessors=[1, 1 + 0])])
    lines = text.split("\n")
    assert lines[0] == ",".join(COLUMNS)
    assert text.endswith("\n") and "\r" not in text and not text.startswith("\ufeff")
    assert '"1,1"' in lines[2]  # 多值前置整格加引號
